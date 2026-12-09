"""감사 기록과 보관 — MES 01 7.15절(`@audited`, `@purge`, `SY.LOG.PURGE`의 보관 기간), 4.8절(`SY.SESSION.PURGE`,
`SY.USER.DORMANT`)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.core import audited, purge
from mes.modules.ifm.models import IfKeyState, IfLog, IfOutbox
from mes.modules.sy import job_services as js
from mes.modules.sy.job_services import run_task_now
from mes.modules.sy.models import (
    SyAccountChangeLog, SyDataChangeLog, SyDocViewLog, SyJobRun, SyLoginLog, SyProgUseLog, SySession, SyUser,
)

NOW = datetime(2027, 1, 18, 3, 0, 0)


# ---------------------------------------------------------------- @audited (7.15절 데이터 변경)


def test_audited_marks_model_and_logs(db):  # 02~06은 남길 테이블을 @audited(table)로 등록한다
    old = (IfKeyState.__dict__.get("__change_log__"), IfKeyState.__dict__.get("__change_log_exclude__"))
    try:
        audited("if_key_state", exclude=["last_recv_changed_at"])
        assert IfKeyState.__change_log__ is True and "last_recv_changed_at" in IfKeyState.__change_log_exclude__
        with db() as s:
            s.add(IfKeyState(if_no="IF-MES-T9", if_key="K1", last_sent_seq=0, updated_at=clock.now()))
        with db() as s:
            st = s.get(IfKeyState, ("IF-MES-T9", "K1"))
            st.last_sent_seq = 5
            st.last_recv_changed_at = clock.now()
        with db() as s:
            logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "if_key_state")))
        assert [lg.work_kind for lg in logs] == ["추가", "수정"]
        ch = json.loads(logs[1].changes)
        assert ch == {"last_sent_seq": [0, 5]}  # 뺀 칸은 남지 않는다
    finally:
        for attr, v in zip(("__change_log__", "__change_log_exclude__"), old):
            if v is None:
                if attr in IfKeyState.__dict__:
                    delattr(IfKeyState, attr)
            else:
                setattr(IfKeyState, attr, v)


def test_audited_decorator_checks_table():
    class Fake:
        __tablename__ = "other"

    with pytest.raises(ValueError):
        audited("wo_order")(Fake)


# ---------------------------------------------------------------- 보관 기간 (7.15절 "보관")


def test_log_purge_retention(db):  # 로그인 2년, 데이터 변경 5년, 문서 열람 10년, 연동 기록 1년, 대기열 본문 30일
    ago = lambda **kw: NOW - timedelta(**kw)  # noqa: E731
    with db() as s:
        ok = code("1502", "성공", session=s)
        s.add_all([
            SyLoginLog(login_at=ago(days=365 * 2 + 5), input_user_id="old", client_ip="", result=ok),
            SyLoginLog(login_at=ago(days=365 * 2 - 5), input_user_id="keep", client_ip="", result=ok),
            SyDataChangeLog(table_name="t_old", row_key="1", work_kind="수정", changes="{}", actor_kind="시스템",
                            created_at=ago(days=365 * 5 + 3)),
            SyDataChangeLog(table_name="t_keep", row_key="1", work_kind="수정", changes="{}", actor_kind="시스템",
                            created_at=ago(days=365 * 4)),
            SyDocViewLog(viewed_at=ago(days=365 * 9), channel=code("1514", "POP", session=s), worker_seq=1,
                         doc_table="x", attach_group_seq=1, serl=1, sec_grade=code("1511", "사내", session=s),
                         result=code("1513", "보기", session=s), client_ip=""),
            IfLog(direction=code("1517", "받음", session=s), if_no="IF-MES-02", started_at=ago(days=400),
                  ended_at=ago(days=400), agent_result=code("1519", "성공", session=s)),
            IfOutbox(direction=code("1517", "보냄", session=s), if_no="IF-MES-03", if_key="OLD", payload='{"a":1}',
                     state=code("1516", "성공", session=s), try_count=0, done_at=ago(days=31)),
            IfOutbox(direction=code("1517", "보냄", session=s), if_no="IF-MES-03", if_key="NEW", payload='{"a":2}',
                     state=code("1516", "성공", session=s), try_count=0, done_at=ago(days=29)),
            IfOutbox(direction=code("1517", "보냄", session=s), if_no="IF-MES-03", if_key="FAIL", payload='{"a":3}',
                     state=code("1516", "실패", session=s), try_count=6, done_at=None),
        ])
    with clock.freeze(NOW):
        rs = run_task_now("SY.LOG.PURGE")
    with db() as s:
        assert {x.input_user_id for x in s.scalars(select(SyLoginLog))} >= {"keep"}
        assert not s.scalars(select(SyLoginLog).where(SyLoginLog.input_user_id == "old")).all()
        names = {x.table_name for x in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name.like("t_%")))}
        assert names == {"t_keep"}
        assert s.scalars(select(SyDocViewLog).where(SyDocViewLog.doc_table == "x")).one()  # 10년 안
        assert not s.scalars(select(IfLog).where(IfLog.if_no == "IF-MES-02")).all()
        obs = {o.if_key: o.payload for o in s.scalars(select(IfOutbox))}
        assert obs["OLD"] is None and obs["NEW"] == '{"a":2}' and obs["FAIL"] == '{"a":3}'  # 성공 30일 지난 본문만
        run = s.get(SyJobRun, rs)
        assert code_name(run.mes_result) == "성공" and run.processed_count >= 4
        assert "sy_login_log 1" in run.mes_detail and "대기열 본문 1" in run.mes_detail


def test_purge_registration_for_other_docs(db):  # 다른 문서의 기록 테이블은 @purge로 등록해 함께 지운다
    try:
        purge("if_key_state", "updated_at", "log.payload_days")
        assert js.PURGES["if_key_state"].unit == "days" and js.PURGES["sy_login_log"].unit == "years"
        with db() as s:
            s.add(IfKeyState(if_no="IF-MES-T8", if_key="OLD", last_sent_seq=1, updated_at=NOW - timedelta(days=40)))
            s.add(IfKeyState(if_no="IF-MES-T8", if_key="NEW", last_sent_seq=1, updated_at=NOW - timedelta(days=3)))
        with clock.freeze(NOW):
            run_task_now("SY.LOG.PURGE")
        with db() as s:
            assert [k.if_key for k in s.scalars(select(IfKeyState).where(IfKeyState.if_no == "IF-MES-T8"))] == ["NEW"]
    finally:
        js.PURGES.pop("if_key_state", None)


def test_registered_01_log_tables():  # 01이 가진 기록 테이블은 모두 등록되어 있다
    want = {"sy_login_log", "sy_pop_login_log", "sy_prog_use_log", "sy_account_change_log", "sy_auth_change_log",
            "sy_data_change_log", "sy_doc_view_log", "if_log", "nt_item", "nt_mail"}
    assert want <= set(js.PURGES)
    assert js.PURGES["sy_doc_view_log"].env_key == "log.doc_view_years"


# ---------------------------------------------------------------- 세션 정리·휴면 (4.8절)


def test_session_purge(db, make_user):  # SY.SESSION.PURGE: 마지막 요청 뒤 30분이 지난 세션은 세션만료
    u = make_user("tsp1")
    with db() as s:
        s.add(SySession(session_hash="a" * 64, user_seq=u.user_seq, issued_at=NOW - timedelta(hours=2),
                        last_access_at=NOW - timedelta(minutes=31), client_ip=""))
        s.add(SySession(session_hash="b" * 64, user_seq=u.user_seq, issued_at=NOW - timedelta(hours=1),
                        last_access_at=NOW - timedelta(minutes=5), client_ip=""))
        s.add(SyLoginLog(login_at=NOW - timedelta(hours=2), input_user_id="tsp1", user_seq=u.user_seq, client_ip="",
                         result=code("1502", "성공", session=s), session_hash="a" * 64))
    with clock.freeze(NOW):
        run_task_now("SY.SESSION.PURGE")
    with db() as s:
        old, new = s.get(SySession, "a" * 64), s.get(SySession, "b" * 64)
        assert code_name(old.end_kind) == "세션만료" and new.ended_at is None
        lg = s.scalars(select(SyLoginLog).where(SyLoginLog.session_hash == "a" * 64)).one()
        assert code_name(lg.logout_kind) == "세션만료" and lg.logout_at == NOW


def test_user_dormant(db, make_user):  # SY.USER.DORMANT: 마지막 로그인 뒤 휴면 기간(90일) → 휴면, 계정 변경 기록
    a, b = make_user("tdm1"), make_user("tdm2")
    with db() as s:
        s.get(SyUser, a.user_seq).last_login_at = NOW - timedelta(days=91)
        s.get(SyUser, b.user_seq).last_login_at = NOW - timedelta(days=10)
    with clock.freeze(NOW):
        run_task_now("SY.USER.DORMANT")
    with db() as s:
        assert code_name(s.get(SyUser, a.user_seq).user_status) == "휴면"
        assert code_name(s.get(SyUser, b.user_seq).user_status) == "영구사용"
        assert code_name(s.scalars(select(SyUser).where(SyUser.user_id == "mesadmin")).one().user_status) == "영구사용"
        lg = s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_seq == a.user_seq,
                                                        SyAccountChangeLog.target_kind == "사용자")).one()
        assert code_name(lg.work_kind) == "상태변경"


def test_logs_have_no_purge_outside_job(admin):  # 기록을 고치거나 지우는 API가 없다(01-25 저장·삭제 403)
    assert admin.post("/api/v1/mes/sy/01-25/save", json={"head": None, "sheets": {}}).status_code == 403
    assert admin.post("/api/v1/mes/sy/01-25/delete", json={"key": {"log_seq": 1}}).status_code == 403
    _ = SyProgUseLog
