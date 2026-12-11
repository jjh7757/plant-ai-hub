"""사원 동기화 SY.EMP.SYNC (AI 01 2.1절, 02 2.5절). ERP IF-AI-03은 가짜 응답(서명 검증)."""

import re

import httpx
import pytest
from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.jobs import run_task_now
from plant_common.mail import mailer

from hub.modules.ag.models import AgConversation, AgDelegation
from hub.modules.ifm.models import IfLog
from hub.modules.sy.emp_sync import SyncFailed, sync_employees
from hub.modules.sy.models import SyEmp, SyEnv, SyJobRun, SySession, SyUser
from hub.modules.sy.services import user_groups

from .helpers import FakeSystems, install_read_keys


def emp(no, name, status="재직", kind="내부사원", email=None, changed="2027-01-18T09:00:00"):
    return {"emp_no": no, "emp_name": name, "dept_cd": "D100", "dept_name": "정보보안팀", "employ_type": "정규직",
            "emp_kind": kind, "work_status": status, "email": email if email is not None else f"{no}@example.invalid",
            "changed_at": changed, "grade": 2, "origin": 1, "withheld": False}


class FakeErp:
    def __init__(self, rows, page_size=2):
        self.rows, self.page_size, self.queries = rows, page_size, []

    def __call__(self, req: httpx.Request):
        q = dict(req.url.params)
        self.queries.append(q)
        page = int(q.get("page", "1"))
        rows = self.rows
        if q.get("changed_since"):
            rows = [r for r in rows if r["changed_at"] >= q["changed_since"]]
        chunk = rows[(page - 1) * self.page_size: page * self.page_size]
        return httpx.Response(200, json={"system": "erp", "page": page, "page_size": self.page_size, "total": len(rows),
                                         "has_more": page * self.page_size < len(rows), "items": chunk,
                                         "field_kinds": {}})


@pytest.fixture()
def erp(db):
    install_read_keys(db, ("erp",))
    fake = FakeSystems()
    rows = [emp("120015", "서동민"), emp("150012", "김도윤"), emp("900001", "외부일꾼", kind="외부사원"),
            emp("150099", "퇴직자", status="퇴직"), emp("150050", "메일없음", email="")]
    e = FakeErp(rows)
    fake.on("erp", "/if/v1/erp/ai/employees", e)
    fake.install()
    e.fake = fake
    return e


def _user(s, emp_no):
    return s.scalars(select(SyUser).where(SyUser.emp_no == emp_no)).first()


def test_sync_creates_users_groups_and_setup_links(db, erp):
    with db() as s:
        r = sync_employees(s)
    assert r.received == 5 and r.created == 4 and r.links_sent == 3
    assert any("150050" in w for w in r.warnings)  # 메일이 없으면 링크를 못 보낸다
    with db() as s:
        assert _user(s, "150099") is None  # 퇴직자는 만들지 않는다
        dm = _user(s, "120015")
        assert dm.pw_hash is None and code_name(dm.login_status) == "사용"
        # 시연 seed: 서동민(120015)은 IT-OPS(01 2.2절)
        assert set(user_groups(s, dm.user_seq)) == {"EMP", "IT-OPS"}
        assert user_groups(s, _user(s, "900001").user_seq) == ["EXT"]
        assert s.get(SyEmp, "150012").dept_name == "정보보안팀"
        # 기준 시각(ERP changed_at)을 남긴다
        assert s.scalars(select(SyEnv).where(SyEnv.env_key == "SY_EMP_SYNC_MARK")).one().env_value.startswith("2027-01-18T09")
        # 보낸 기록은 계정 hub-to-erp, 응답 본문(개인정보)은 남기지 않는다
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-03")))
        assert logs and all(x.account_id == "hub-to-erp" and x.body is None for x in logs)
    links = [m for m in mailer().sent if "비밀번호 설정" in m.subject]
    assert len(links) == 3 and all(re.search(r"/setup#\S{20,}", m.body) for m in links)
    assert len(erp.queries) == 3  # 한 쪽 2행, 세 쪽


def test_incremental_sync_uses_mark_and_retire_stops_user(db, erp, make_user):
    with db() as s:
        sync_employees(s)
    # 김도윤이 로그인해 있고 대화가 열려 있다
    with db() as s:
        u = _user(s, "150012")
        from plant_common import clock
        from hub.modules.sy.services import add_member  # noqa: F401

        s.add(SySession(session_id="a" * 64, user_seq=u.user_seq, issued_at=clock.now(), last_access_at=clock.now()))
        from hub.modules.ag.models import AgAgent
        from plant_common.codes import code

        a = AgAgent(agent_cd="helpdesk", agent_name="헬프데스크", version="1", manifest="{}", requested_tools="",
                    run_mode=code("1031", "대화"), audience="EMP", status=code("1030", "설치"))
        s.add(a)
        s.flush()
        conv = AgConversation(agent_seq=a.agent_seq, user_seq=u.user_seq, emp_no="150012", started_at=clock.now())
        s.add(conv)
        s.flush()
        s.add(AgDelegation(deleg_hash="b" * 64, agent_seq=a.agent_seq, conversation_seq=conv.conversation_seq,
                           emp_no="150012", user_seq=u.user_seq, issued_at=clock.now(), expires_at=clock.now()))
    erp.rows[1] = emp("150012", "김도윤", status="퇴직", changed="2027-01-19T08:00:00")
    erp.queries.clear()
    with db() as s:
        r = sync_employees(s)
    assert erp.queries[0]["changed_since"].startswith("2027-01-18T09")  # 지난번 기준 시각 이후만
    assert r.stopped == 1
    with db() as s:
        u = _user(s, "150012")
        assert code_name(u.login_status) == "중지" and u.stopped_by_sync
        assert s.get(SySession, "a" * 64).revoked_at is not None
        assert s.scalars(select(AgConversation)).one().ended_at is not None
        assert s.get(AgDelegation, "b" * 64).revoked_at is not None
    # 복직하면 되살린다
    erp.rows[1] = emp("150012", "김도윤", status="재직", changed="2027-01-20T08:00:00")
    with db() as s:
        r = sync_employees(s)
    assert r.restored == 1
    with db() as s:
        assert code_name(_user(s, "150012").login_status) == "사용"


def test_unknown_work_status_is_closed(db, erp):
    erp.rows[:] = [emp("150012", "김도윤", status="정직?")]
    with db() as s:
        r = sync_employees(s)
    assert r.created == 0
    with db() as s:
        assert s.get(SyEmp, "150012").work_status is None and _user(s, "150012") is None


def test_sync_picks_account_by_id_and_fails_without_key(db):
    # 키가 없으면 실패(조용히 다른 계정을 쓰지 않는다)
    with db() as s:
        with pytest.raises(SyncFailed, match="hub-to-erp"):
            sync_employees(s)


def test_sync_rejected_by_erp(db, erp):
    erp.fake.routes.clear()
    erp.fake.on("erp", "/if/v1/erp/ai/employees", lambda req: httpx.Response(403, json={"code": "forbidden", "message": "허용 안 됨"}))
    with db() as s:
        with pytest.raises(SyncFailed, match="403"):
            sync_employees(s)


def test_sync_job_runs(app, db, erp):
    run_seq = run_task_now("SY.EMP.SYNC")
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.hub_result == "경고" and run.processed_count == 5  # 메일 없는 1명 경고
        assert "새 사용자 4" in run.hub_detail
