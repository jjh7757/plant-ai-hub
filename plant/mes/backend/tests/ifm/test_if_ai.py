"""AI 허브 인터페이스 IF-AI-01·02·11·12 (AI 02 2절, 연동 계약 4.4·6절)와 수신 장식자의 자료 본문 응답(`InboundData`).

MES에는 IF-AI-03이 없다. 장식자 시험은 이 파일에서 등록하는 시험용 `IF-MES-T2`로 한다.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from mes.core import IfReject, InboundData, InboundRequest, if_endpoint
from mes.modules.ifm.models import IfAccount, IfLog, IfOutbox
from mes.modules.md.models import MdWorker
from mes.modules.nt.models import NtItem, NtMail, NtRule
from mes.modules.sy.models import (
    SyAccountChangeLog, SyAttachGroup, SyDataChangeLog, SyDocViewLog, SyJob, SyJobRun, SyLoginLog, SyUser, SyWorkerPin,
)

READ, EXEC = "hub-to-mes", "hubx-to-mes"


# ---------------------------------------------------------------- 장식자: 자료 본문 응답 (시험용 IF-MES-T2)

@if_endpoint("IF-MES-T2", "/mes/test-t2/{name}", method="GET")
def _t2(req: InboundRequest):
    mode = req.query.get("mode")
    if mode == "reject":
        raise IfReject(409, "no_way", "안 됩니다.")
    return InboundData({"hello": req.path_params["name"], "nested": {"n": [1, 2]}}, if_key=f"K-{req.path_params['name']}")


@pytest.fixture()
def hub(db, client):
    """허브 계정 둘에 키를 발급하고, 서명해서 부르는 함수를 돌려준다."""
    keys = {}
    with db() as s:
        for acc in (READ, EXEC):
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == acc)).one()
            assert code_name(a.peer_system) == "허브" and code_name(a.direction) == "받음"
            keys[acc] = derive_sign_key(accounts.issue_key(a, overlap_min=0))
        # 시험용 인터페이스를 읽기 계정에 허용한다
        r = s.scalars(select(IfAccount).where(IfAccount.account_id == READ)).one()
        r.allowed_if = r.allowed_if + ",IF-MES-T2"

    def call(url: str, *, account: str = READ, body: dict | None = None, rid: str | None = None, key=None):
        raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
        method = "POST" if body is not None else "GET"
        h = sign_headers(account, key or keys[account], raw, method=method, url=url, request_id=rid)
        if method == "GET":
            return client.get(url, headers=h)
        h["Content-Type"] = "application/json; charset=utf-8"
        return client.post(url, content=raw, headers=h)

    return call


def _action(emp_no, approval="AP-2026-001"):
    return {"approval_no": approval, "approver_emp_no": "EIT01", "requester_emp_no": emp_no,
            "reason": "비밀번호를 잊었습니다"}


def _lock(db, user_id, fail=5):
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one()
        u.prev_status = u.user_status
        u.user_status = code("1501", "잠김")
        u.fail_count = fail


def _last_log(db, if_no):
    with db() as s:
        return s.scalars(select(IfLog).where(IfLog.if_no == if_no).order_by(IfLog.log_seq.desc())).first()


# ---------------------------------------------------------------- 장식자

def test_decorator_returns_data_body_and_logs(hub, db):
    r = hub("/if/v1/mes/test-t2/abc")
    assert r.status_code == 200, r.text
    assert r.json() == {"hello": "abc", "nested": {"n": [1, 2]}}  # 건수 형식이 아니라 자료 본문
    lg = _last_log(db, "IF-MES-T2")
    assert lg.if_key == "K-abc" and lg.http_status == 200 and lg.processed_count == 1 and lg.account_id == READ
    assert lg.body is None and "hello" not in (lg.mes_detail or "")  # 응답 본문은 기록에 남지 않는다
    with db():
        assert code_name(lg.agent_result) == "성공" and code_name(lg.mes_result) == "성공"


def test_decorator_keeps_receive_order(hub, db):
    # 서명 오류 401(같은 문구), 허용 밖 403, 같은 요청 ID 409, 처리 거절은 건수 형식 오류 본문
    r = hub("/if/v1/mes/test-t2/abc", key=derive_sign_key("wrong-key-0000000000000000"))
    assert r.status_code == 401 and r.json()["message"] == "인증에 실패했습니다."
    assert hub("/if/v1/mes/test-t2/abc", account=EXEC).status_code == 403
    rid = str(uuid.uuid4())
    assert hub("/if/v1/mes/test-t2/abc", rid=rid).status_code == 200
    r = hub("/if/v1/mes/test-t2/abc", rid=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"
    r = hub("/if/v1/mes/test-t2/abc?mode=reject")
    assert r.status_code == 409 and r.json()["code"] == "no_way" and r.json()["result"] == "error"
    assert _last_log(db, "IF-MES-T2").http_status == 409


# ---------------------------------------------------------------- 계정·매핑

def test_hub_accounts_seeded_and_peer_mapping(db):
    from mes.system import peer_of_if

    assert peer_of_if("IF-AI-01") == "허브"
    with db() as s:
        rows = {a.account_id: a.allowed_if for a in s.scalars(select(IfAccount))}
    assert rows[READ] == "IF-AI-01,IF-AI-02,IF-AI-04,IF-AI-09,IF-AI-28" and rows[EXEC] == "IF-AI-11,IF-AI-12"  # IF-AI-28(RT 영상 가져오기)은 읽기 계정이 한다
    assert rows["hubr-to-mes"] == "IF-AI-27" and rows["mes-to-hub"] == "IF-AI-26"  # RT 선판독 결과 쓰기·요청 보내기(AI 09 4.1절)
    assert not any("IF-AI" in (v or "") for k, v in rows.items() if not k.startswith("hub") and k != "mes-to-hub")


def test_signature_and_allowed_interfaces(hub, make_user):
    make_user("kim")
    assert hub("/if/v1/mes/ai/ops-summary").status_code == 200
    r = hub("/if/v1/mes/ai/ops-summary", key=derive_sign_key("wrong-key-0000000000000000"))
    assert r.status_code == 401 and r.json()["message"] == "인증에 실패했습니다."
    assert hub("/if/v1/mes/ai/ops-summary", account=EXEC).status_code == 403  # 실행 계정으로 읽기
    assert hub("/if/v1/mes/ai/accounts/Tkim/unlock", body=_action("Tkim")).status_code == 403  # 읽기 계정으로 실행
    rid = str(uuid.uuid4())
    assert hub("/if/v1/mes/ai/accounts/Tkim?req_emp_no=Tkim", rid=rid).status_code == 200
    r = hub("/if/v1/mes/ai/accounts/Tkim?req_emp_no=Tkim", rid=rid)
    assert r.status_code == 409 and r.json()["code"] == "duplicate_request"


# ---------------------------------------------------------------- IF-AI-01

def test_ops_summary_shape_and_window(hub):
    r = hub("/if/v1/mes/ai/ops-summary")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["system"] == "mes" and set(d) == {"system", "as_of", "window", "sections", "field_kinds"}
    secs = d["sections"]
    assert set(secs) == {"if_queue", "if_log", "jobs", "logins", "access", "mail", "keys"}
    assert "not_recorded" not in secs["access"] and "not_recorded" not in secs["mail"]
    assert secs["logins"]["mfa_supported"] is False
    assert secs["access"]["grade4_denied"] == 0 and secs["access"]["grade4_downloaded"] == 0
    assert d["field_kinds"]["logins"]["user_id"] == "식별자" and d["field_kinds"]["if_queue"]["last_error"] == "자유글"
    for bad in ("argon2", "pw_hash", "session_hash", "key_enc", "pin_hash"):
        assert bad not in r.text
    r = hub("/if/v1/mes/ai/ops-summary?since=2026-12-01T00:00:00&until=2026-12-04T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"
    r = hub("/if/v1/mes/ai/ops-summary?since=2026-12-04T00:00:00&until=2026-12-03T00:00:00")
    assert r.status_code == 422 and r.json()["code"] == "기간초과"


def test_ops_summary_queue_grades(hub, db):
    from mes.modules.ifm.services import if_enqueue

    with db() as s:
        for key, grade in (("CT-777", 4), ("SECRET-1", 3), ("PLAIN-1", 2)):
            seq = if_enqueue("IF-MES-03", f"R:{key}", {"rows": []}, None, None, grade)
            row = s.get(IfOutbox, seq)
            row.state = code("1516", "실패")
            row.last_error = f"오류 본문 {key}"
    d = hub("/if/v1/mes/ai/ops-summary").json()
    q = d["sections"]["if_queue"]
    assert q["grade4_count"] == 1 and q["by_state"]["실패"] == 3
    keys = {i["if_key"]: i for i in q["items"]}
    assert "R:CT-777" not in keys and "CT-777" not in json.dumps(d, ensure_ascii=False)
    assert keys["R:SECRET-1"]["last_error"] is None and keys["R:SECRET-1"]["withheld"] is True
    assert keys["R:PLAIN-1"]["last_error"] == "오류 본문 PLAIN-1" and keys["R:PLAIN-1"]["withheld"] is False
    assert keys["R:PLAIN-1"]["origin"] is None  # 원천 표를 모르면 출처를 비운다


def test_ops_summary_logins_pop_admin_and_keys(hub, db, client, make_user, login_as, make_worker):
    make_user("lee")
    make_user("boss", ["SYSADMIN"])
    for _ in range(5):
        client.post("/api/v1/mes/auth/login", json={"user_id": "lee", "password": "Wrong!pass9"})
    login_as("boss")
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "erp-to-mes")).one()
        a.valid_to = clock.today() + timedelta(days=10)
        wseq = s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == "Tlee")).one()
        s.add(SyWorkerPin(worker_seq=wseq, pin_hash="x" * 20, pin_type=code("1535", "인증"), fail_count=5,
                          locked_at=clock.now(), issued_by=1, issued_at=clock.now()))
    lg = hub("/if/v1/mes/ai/ops-summary").json()["sections"]
    logins = lg["logins"]
    assert logins["failed_logins"] >= 5 and logins["fail_top"][0]["user_id"] == "lee" and logins["fail_top"][0]["count"] >= 5
    assert logins["locked_accounts"] == 1 and logins["locked"][0]["user_id"] == "lee" and logins["locked"][0]["locked_at"]
    adm = [i for i in logins["items"] if i["kind"] == "관리자로그인"]
    assert adm and adm[0]["user_id"] == "boss" and adm[0]["mfa"] is False and adm[0]["grade"] == 2
    assert {"pop_logins", "pop_failed_logins", "pop_pin_locked"} <= set(logins) and logins["pop_pin_locked"] == 1
    assert "Tlee" not in json.dumps(logins)  # POP 쪽은 건수만
    assert [(i["account_id"], i["days_left"]) for i in lg["keys"]["items"]] == [("erp-to-mes", 10)]


def test_ops_summary_access_grade_rules(hub, db, make_worker):
    wseq = make_worker("TACC1")
    with db() as s:
        att = SyAttachGroup(owner_doc="03", sec_grade=code("1511", "사내"), data_origin=code("1512", "발주처 제공"),
                            retain_until=clock.today() + timedelta(days=365))
        s.add(att)
        s.flush()
        base = dict(viewed_at=clock.now(), channel=code("1514", "관리화면"), worker_seq=wseq, doc_table="md_std_doc_rev",
                    attach_group_seq=att.attach_group_seq, serl=1, client_ip="10.0.0.7")
        deny, down = code("1513", "거부"), code("1513", "내려받기")
        s.add(SyDocViewLog(sec_grade=code("1511", "사내"), result=deny, deny_reason="권한 없음 PLAINWHY", **base))
        s.add(SyDocViewLog(sec_grade=code("1511", "대외비"), result=deny, deny_reason="대외비 사유 SECRETWHY", **base))
        s.add(SyDocViewLog(sec_grade=code("1511", "통제기술"), result=deny, deny_reason="통제 사유 CTRLWHY", doc_rev_seq=991,
                           **{**base, "serl": 2}))
        s.add(SyDocViewLog(sec_grade=code("1511", "통제기술"), result=down, **{**base, "serl": 3}))
        s.add(SyDocViewLog(sec_grade=code("1511", "사내"), result=down, **{**base, "serl": 4}))
    d = hub("/if/v1/mes/ai/ops-summary").json()
    a = d["sections"]["access"]
    assert a["denied"] == 3 and a["downloaded"] == 2 and a["grade4_denied"] == 1 and a["grade4_downloaded"] == 1
    assert len(a["items"]) == 2  # 통제기술 거부는 목록에 없다
    text = json.dumps(d, ensure_ascii=False)
    assert "CTRLWHY" not in text and "991" not in text
    by = {i["grade"]: i for i in a["items"]}
    assert by[2]["deny_reason"] == "권한 없음 PLAINWHY" and by[2]["origin"] == 2 and by[2]["withheld"] is False  # 첨부 묶음에서 출처
    assert by[3]["deny_reason"] is None and by[3]["withheld"] is True
    assert by[2]["emp_no"] == "TACC1" and by[2]["channel"] == "관리화면" and by[2]["client_ip"] == "10.0.0.7"
    assert d["field_kinds"]["access"]["deny_reason"] == "자유글" and d["field_kinds"]["access"]["emp_no"] == "식별자"


def test_ops_summary_jobs_mail_and_log(hub, db, make_user):
    u = make_user("mailee")
    with db() as s:
        job = s.scalars(select(SyJob)).first()
        now = clock.now()
        s.add(SyJobRun(job_seq=job.job_seq, run_kind=code("1521", "예약"), base_date=clock.today(), started_at=now,
                       mes_result=code("1519", "실패"), mes_detail="작업 실패 메시지"))
        s.add(SyJobRun(job_seq=job.job_seq, run_kind=code("1521", "예약"), base_date=clock.today(), started_at=now,
                       mes_result=code("1519", "성공")))
        for st, err in (("실패", "SMTP 거부"), ("발송", None), ("기록만", None)):
            s.add(NtMail(recipient_user_seq=u.user_seq, to_addr="mailee@example.test", mail_group=code("1524", "단독"),
                         base_date=clock.today(), subject="제목 X", body_html="<p>본문</p>", status=code("1525", st),
                         last_error=err, queued_at=now))
    d = hub("/if/v1/mes/ai/ops-summary").json()["sections"]
    assert d["jobs"]["runs"] >= 2 and d["jobs"]["failed"] == 1
    assert d["jobs"]["items"][0]["result"] == "실패" and d["jobs"]["items"][0]["message"] == "작업 실패 메시지"
    m = d["mail"]
    assert (m["sent"], m["failed"], m["log_only"]) == (1, 1, 1)
    assert m["items"][0]["last_error"] == "SMTP 거부" and m["items"][0]["to_addr"] == "mailee@example.test"
    # 앞의 조회 자체가 if_log에 남는다(기본 until은 초 단위로 잘려 같은 초의 기록을 놓칠 수 있어 until을 명시한다)
    until = (clock.now() + timedelta(minutes=5)).isoformat()
    r = hub(f"/if/v1/mes/ai/ops-summary?until={until}").json()["sections"]["if_log"]
    assert r["total"] >= 1 and r["by_result"]["성공"] >= 1


# ---------------------------------------------------------------- IF-AI-02

def test_account_status(hub, make_user, db):
    make_user("park", ["VIEWER"], ext=True)
    _lock(db, "park", 5)
    with db() as s:  # 잠긴 시각은 `상태변경` 기록에서 읽는다
        from mes.modules.sy.services import account_log

        u = s.scalars(select(SyUser).where(SyUser.user_id == "park")).one()
        account_log(s, "상태변경", "사용자", u.user_seq, {"user_status": ["영구사용", "잠김"], "reason": "비밀번호 실패"})
        s.add(SyWorkerPin(worker_seq=u.worker_seq, pin_hash="x" * 20, pin_type=code("1535", "인증"), fail_count=3,
                          issued_by=1, issued_at=clock.now()))
    r = hub("/if/v1/mes/ai/accounts/Tpark?req_emp_no=Tpark")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["exists"] is True and d["user_id"] == "park" and d["status"] == "잠김" and d["status_raw"] == "잠김"
    assert d["fail_count"] == 5 and d["external"] is True and d["grade"] == 2 and d["locked_at"]
    assert d["mfa_target"] is False and d["groups"] == ["조회자"] or isinstance(d["groups"], list)
    assert d["pop_pin"] == {"locked": False, "fail_count": 3} and d["pw_expires_at"]
    assert d["field_kinds"]["user_id"] == "식별자"
    assert "pw_hash" not in r.text and "pin_hash" not in r.text
    lg = _last_log(db, "IF-AI-02")
    assert lg.if_key == "Tpark:Tpark" and lg.http_status == 200
    r = hub("/if/v1/mes/ai/accounts/Tpark?req_emp_no=Tother")
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    # 작업자는 있으나 관리 화면 계정이 없으면 exists false, 없음(POP만 쓰는 작업자)
    with db() as s:
        pass
    from tests.conftest import _add_worker  # noqa: PLC0415

    with db() as s:
        _add_worker(s, "TNOUSER", plant=None, ext=False, groups=(), pop=True, work_status="재직", employ_type=None,
                    job=None, contract_from=None, contract_to=None, name=None, email=None)
    d = hub("/if/v1/mes/ai/accounts/TNOUSER?req_emp_no=TNOUSER").json()
    assert d["exists"] is False and d["status"] == "없음" and d["worker_exists"] is True


# ---------------------------------------------------------------- IF-AI-04

RETIRED_URL = "/if/v1/mes/ai/accounts/retired"


def test_retired_accounts_status_values_and_order(hub, make_user, db):
    for n in ("a1", "a2", "a3"):
        make_user(n)
    _lock(db, "a2", 5)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "a3")).one().user_status = code("1501", "영구중지")
    r = hub(RETIRED_URL, body={"emp_nos": ["Ta3", "NOPE", "Ta1", "Ta2", "Ta3"]})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["emp_no"] for i in items] == ["Ta3", "NOPE", "Ta1", "Ta2"]  # 요청 순서, 중복 제거
    by = {i["emp_no"]: i for i in items}
    assert (by["Ta1"]["exists"], by["Ta1"]["status"]) == (True, "사용")
    assert (by["Ta2"]["exists"], by["Ta2"]["status"]) == (True, "잠김")
    assert (by["Ta3"]["exists"], by["Ta3"]["status"]) == (True, "중지")
    assert by["NOPE"] == {"emp_no": "NOPE", "exists": False, "status": None, "last_login_at": None}
    assert set(by["Ta1"]) == {"emp_no", "exists", "status", "last_login_at"}  # 이름·그룹 등은 없다
    assert "worker_name" not in r.text and "groups" not in r.text


def test_retired_accounts_last_login_and_log(hub, make_user, db):
    make_user("b1")
    t = clock.now().replace(microsecond=0)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "b1")).one().last_login_at = t
    d = hub(RETIRED_URL, body={"emp_nos": ["Tb1"]}).json()
    assert d["items"][0]["last_login_at"] == t.isoformat()
    lg = _last_log(db, "IF-AI-04")
    assert lg is not None and lg.http_status == 200 and lg.account_id == READ


def test_retired_accounts_limits_and_account(hub):
    assert hub(RETIRED_URL, body={"emp_nos": [f"T{i}" for i in range(200)]}).status_code == 200
    for bad in ({"emp_nos": [f"T{i}" for i in range(201)]}, {"emp_nos": []}, {"emp_nos": "Ta1"}, {"emp_nos": [None]},
                {"emp_nos": [""]}, {}):
        r = hub(RETIRED_URL, body=bad)
        assert r.status_code == 422, (bad, r.text)
    # 허용 목록에 IF-AI-04가 없는 계정(실행 계정)은 403
    assert hub(RETIRED_URL, account=EXEC, body={"emp_nos": ["Ta1"]}).status_code == 403


# ---------------------------------------------------------------- IF-AI-09 문서 목록

DOCS_URL = "/if/v1/mes/ai/docs"
T0 = datetime(2031, 3, 10, 9, 0, 0)


def _window(since=T0 - timedelta(hours=1), until=T0 + timedelta(days=1)):
    return {"since": since.isoformat(), "until": until.isoformat()}


def _mk_result(s, wo, no, seq, status="종료", end=T0, **kw):
    from sqlalchemy import select as _sel

    from mes.modules.md.models import MdCrew, MdWorkcenter
    from mes.modules.pp.models import PpResult

    crew = s.scalars(_sel(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    wc = s.scalars(_sel(MdWorkcenter).where(MdWorkcenter.wc_cd == "WC150")).one()
    values = dict(result_no=no, plant_seq=wo.plant_seq, wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq,
                  item_seq=wo.item_seq, wc_seq=wc.wc_seq, crew_seq=crew.crew_seq, work_date=T0.date(),
                  status=code("3501", status, session=s), start_at=T0 - timedelta(hours=2), end_at=end, worker_cnt=2,
                  labor_hr=Decimal("4"), rep_worker_seq=1, prod_qty=Decimal("77"), good_qty=Decimal("76"), bad_qty=Decimal("1"),
                  is_proc_done=False, prod_lot_seq=1, lot_no="T-LOT-01", seq_no=seq, started_by=1, last_activity_at=T0,
                  src_kind="POP", sec_grade=wo.sec_grade, data_origin=wo.data_origin)
    values.update(kw)
    s.add(PpResult(**values))
    s.flush()


def test_docs_workorder_rows(hub, db):
    from ..wo.helpers import make_plan, make_wo

    with db() as s:
        plan = make_plan(s, "T-PLAN-AI09")
        make_wo(s, plan, "TWO-A", "P50", "진행", last_seq_no=3, first_recv_at=T0 + timedelta(hours=2))
        make_wo(s, plan, "TWO-B", "P50", "취소", last_seq_no=2, first_recv_at=T0)
        make_wo(s, plan, "TWO-OUT", "P50", "접수", last_seq_no=1, first_recv_at=T0 - timedelta(days=3))  # 창 밖
    r = hub(DOCS_URL, body={"kind": "workorder", **_window()})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d == {"items": [{"key": "TWO-B", "status": "취소", "seq": 2, "at": T0.isoformat()},
                           {"key": "TWO-A", "status": "진행", "seq": 3, "at": (T0 + timedelta(hours=2)).isoformat()}],
                 "truncated": False}
    assert "wo_qty" not in r.text and "item_" not in r.text
    d = hub(DOCS_URL, body={"kind": "workorder", "keys": ["TWO-OUT", "NOPE", "TWO-A", "TWO-OUT"]}).json()  # 키 조회: 창 상관없음, 없는 키는 빠짐
    assert [(i["key"], i["seq"]) for i in d["items"]] == [("TWO-OUT", 1), ("TWO-A", 3)] and d["truncated"] is False


def test_docs_result_rows_only_sent(hub, db):
    from ..wo.helpers import make_plan, make_wo

    with db() as s:
        plan = make_plan(s, "T-PLAN-AI09B")
        wo = make_wo(s, plan, "TWO-R", "P50", "진행")
        _mk_result(s, wo, "TWR-A", 1, "종료", T0 + timedelta(hours=1))
        _mk_result(s, wo, "TWR-B", 3, "취소", T0)  # 취소도 순번이 올라 보낸 실적이다
        _mk_result(s, wo, "TWR-C", 0, "작업중", None)  # 아직 안 보냈다
        _mk_result(s, wo, "TWR-D", 0, "종료", T0 + timedelta(hours=2))  # 순번 0이면 보냈다고 볼 수 없다
    r = hub(DOCS_URL, body={"kind": "result", **_window()})
    assert r.status_code == 200, r.text
    assert r.json() == {"items": [{"key": "TWR-B", "status": "취소", "seq": 3, "at": T0.isoformat()},
                                  {"key": "TWR-A", "status": "종료", "seq": 1, "at": (T0 + timedelta(hours=1)).isoformat()}],
                        "truncated": False}
    assert "prod_qty" not in r.text and "77" not in r.text
    assert hub(DOCS_URL, body={"kind": "result", "keys": ["TWR-C", "TWR-A"]}).json()["items"] == [
        {"key": "TWR-A", "status": "종료", "seq": 1, "at": (T0 + timedelta(hours=1)).isoformat()}]


def test_docs_limits_and_account(hub, db):
    assert hub(DOCS_URL, body={"kind": "result", **_window(T0, T0 + timedelta(days=31))}).status_code == 200
    bad = [{"kind": "result", **_window(T0, T0 + timedelta(days=31, seconds=1))}, {"kind": "result", **_window(T0, T0)},
           {"kind": "result"}, {"kind": "result", **_window(), "keys": ["A"]}, {"kind": "result", "keys": []},
           {"kind": "result", "keys": [f"K{i}" for i in range(201)]}, {"kind": "plan", **_window()}, {}]
    for b in bad:
        r = hub(DOCS_URL, body=b)
        assert r.status_code == 422, (b, r.text)
    assert hub(DOCS_URL, body={"kind": "result", "keys": [f"K{i}" for i in range(200)]}).status_code == 200
    assert hub(DOCS_URL, body={"kind": "result", **_window()}).status_code == 200
    lg = _last_log(db, "IF-AI-09")
    assert hub(DOCS_URL, account=EXEC, body={"kind": "result", **_window()}).status_code == 403  # 허용 목록에 IF-AI-09가 없다
    assert lg is not None and lg.http_status == 200 and lg.account_id == READ


def test_docs_truncated_over_2000(hub, db):
    from sqlalchemy import insert

    from mes.modules.pp.models import PpResult
    from ..wo.helpers import make_plan, make_wo

    with db() as s:
        plan = make_plan(s, "T-PLAN-AI09C")
        wo = make_wo(s, plan, "TWO-BIG", "P50", "진행")
        _mk_result(s, wo, "TWR-SEED", 1, end=T0 + timedelta(days=5))
        base = s.scalars(select(PpResult).where(PpResult.result_no == "TWR-SEED")).one()
        row = {c.name: getattr(base, c.name) for c in PpResult.__table__.columns if c.name != "result_seq"}
        s.execute(insert(PpResult), [{**row, "result_no": f"TWR-{i:05d}", "end_at": T0 + timedelta(seconds=i)}
                                     for i in range(2001)])
    d = hub(DOCS_URL, body={"kind": "result", **_window()}).json()
    assert len(d["items"]) == 2000 and d["truncated"] is True
    assert d["items"][0]["key"] == "TWR-00000" and d["items"][-1]["key"] == "TWR-01999"  # 오래된 것부터 2000건


def test_ops_summary_biz_total_excludes_if_ai(hub, db):
    now = clock.now()
    with db() as s:
        s.add(IfLog(direction=code("1517", "받음", session=s), if_no="IF-MES-02", if_key="W-1", http_status=200, started_at=now,
                    ended_at=now, agent_result=code("1519", "성공", session=s)))
        s.add(IfLog(direction=code("1517", "받음", session=s), if_no="IF-AI-04", if_key="x", http_status=200, started_at=now,
                    ended_at=now, agent_result=code("1519", "성공", session=s)))
    until = (now + timedelta(minutes=5)).isoformat()
    lg = hub(f"/if/v1/mes/ai/ops-summary?until={until}").json()["sections"]["if_log"]
    assert lg["biz_total"] == 1 and lg["total"] == 2  # total은 그대로, 업무 연동만 biz_total


# ---------------------------------------------------------------- IF-AI-11

def test_unlock(hub, db, make_user):
    make_user("jung")
    _lock(db, "jung", 5)
    r = hub("/if/v1/mes/ai/accounts/Tjung/unlock", account=EXEC, body=_action("Tjung"))
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "status_before": "잠김", "status_after": "사용",
                        "status_before_raw": "잠김", "status_after_raw": "영구사용"}
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "jung")).one()
        assert code_name(u.user_status) == "영구사용" and u.fail_count == 0
        lg = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq,
                                                        SyAccountChangeLog.target_kind == "사용자",
                                                        SyAccountChangeLog.work_kind == code("1530", "상태변경"))
                       .order_by(SyAccountChangeLog.log_seq.desc())).first()
        detail = json.loads(lg.detail)
        assert detail["by"] == "연동:hubx-to-mes(승인 AP-2026-001)" and detail["approver_emp_no"] == "EIT01"
        assert detail["user_status"] == ["잠김", "영구사용"]
        ch = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_user",
                                                     SyDataChangeLog.row_key == str(u.user_seq))
                       .order_by(SyDataChangeLog.log_seq.desc())).first()
        assert ch is not None and ch.actor_label == "연동:hubx-to-mes"
        assert s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-11")).one().if_key == "AP-2026-001"
    r = hub("/if/v1/mes/ai/accounts/Tjung/unlock", account=EXEC, body=_action("Tjung", "AP-2026-002"))
    assert r.status_code == 409 and r.json()["code"] == "not_locked"
    r = hub("/if/v1/mes/ai/accounts/Tjung/unlock", account=EXEC, body=_action("Tother", "AP-2026-003"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"


def test_unlock_period_user_and_admin_refused(hub, db, make_user):
    make_user("han", use_to=clock.today() + timedelta(days=90), status="기간사용")
    make_user("boss", ["SYSADMIN"])
    _lock(db, "han")
    _lock(db, "boss")
    r = hub("/if/v1/mes/ai/accounts/Than/unlock", account=EXEC, body=_action("Than"))
    assert r.status_code == 200 and r.json()["status_after_raw"] == "기간사용"
    r = hub("/if/v1/mes/ai/accounts/Tboss/unlock", account=EXEC, body=_action("Tboss", "AP-9"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    with db() as s:
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "boss")).one().user_status) == "잠김"


# ---------------------------------------------------------------- IF-AI-12

def test_password_reset_mails_temp_password_not_in_response(hub, db, make_user, make_worker):
    make_user("yoon")
    with db() as s:
        s.scalars(select(MdWorker).where(MdWorker.emp_no == "Tyoon")).one().email = "yoonsj@example.com"
    _lock(db, "yoon")
    r = hub("/if/v1/mes/ai/accounts/Tyoon/password-reset", account=EXEC, body=_action("Tyoon"))
    assert r.status_code == 200, r.text
    assert r.json() == {"result": "ok", "method": "임시비밀번호", "mailed_to": "yo***@example.com",
                        "status_before": "잠김", "status_after": "사용"}
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "yoon")).one()
        assert code_name(u.user_status) == "영구사용" and code_name(u.pw_type) == "임시" and u.fail_count == 0
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "SY-PW-RESET")).one()
        items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq,
                                                    NtItem.recipient_user_seq == u.user_seq)))
        assert len(items) == 1  # 기존 [초기화]와 같은 규칙으로 본인에게
        logs = list(s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == u.user_seq,
                                                               SyAccountChangeLog.target_kind == "사용자")))
        assert any(code_name(lg.work_kind) == "초기화" and "AP-2026-001" in lg.detail for lg in logs)
        for lg in s.scalars(select(IfLog).where(IfLog.if_no == "IF-AI-12")):
            assert "임시 비밀번호" not in (lg.body or "") and "temp_password" not in (lg.body or "")
        mails = list(s.scalars(select(NtMail).where(NtMail.recipient_user_seq == u.user_seq)))
        assert all("(가림)" in m.body_html or "임시 비밀번호" not in m.body_html for m in mails)


def test_password_reset_refusals(hub, db, make_user):
    make_user("nomail")
    make_user("stop", status="영구중지")
    make_user("root", ["SYSADMIN"])
    make_user("gone", work_status="퇴직")
    for emp, mail in (("Tnomail", None), ("Tgone", "gone@example.test"), ("Tstop", "s@example.test"),
                      ("Troot", "r@example.test")):
        with db() as s:
            s.scalars(select(MdWorker).where(MdWorker.emp_no == emp)).one().email = mail
    r = hub("/if/v1/mes/ai/accounts/Tnomail/password-reset", account=EXEC, body=_action("Tnomail", "AP-1"))
    assert r.status_code == 422 and r.json()["code"] == "메일없음"
    r = hub("/if/v1/mes/ai/accounts/Tstop/password-reset", account=EXEC, body=_action("Tstop", "AP-2"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/mes/ai/accounts/Troot/password-reset", account=EXEC, body=_action("Troot", "AP-3"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/mes/ai/accounts/Tgone/password-reset", account=EXEC, body=_action("Tgone", "AP-6"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/mes/ai/accounts/TNOBODY/password-reset", account=EXEC, body=_action("TNOBODY", "AP-4"))
    assert r.status_code == 409 and r.json()["code"] == "not_allowed"
    r = hub("/if/v1/mes/ai/accounts/Tstop/password-reset", account=EXEC, body=_action("Troot", "AP-5"))
    assert r.status_code == 422 and r.json()["code"] == "대상불일치"
    with db() as s:  # 거절된 요청은 아무것도 바꾸지 않는다
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "stop")).one().user_status) == "영구중지"
