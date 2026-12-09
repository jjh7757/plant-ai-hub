"""기록 정리 장치 `@purge`와 `SY.LOG.PURGE` (01 3.8절, 7.16절, 9.1절 "예약·기록"). 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import run_job

from gw.core import purge
from gw.modules.ex.models import ExOpenLog
from gw.modules.ifm.models import IfOutbox
from gw.modules.sy import purge_services as ps
from gw.modules.sy.models import SyJob, SyJobRun, SyLoginLog, SyRetention

TODAY = date(2027, 1, 18)  # 시연 기준일


def _ret(s, target: str) -> SyRetention:
    return s.scalars(select(SyRetention).where(SyRetention.target_cd == code("1528", target, session=s))).one()


def _login(s, when: datetime, who: str = "t-purge") -> None:
    s.add(SyLoginLog(login_at=when, input_user_id=who, client_ip="127.0.0.1", user_agent="t", result=code("1503", "성공", session=s)))


def _count(s, model, *conds) -> int:
    return s.scalar(select(func.count()).select_from(model).where(*conds)) or 0


def test_registered_tables_per_target(app):  # 3.8절: 한 대상에 테이블이 여럿이면 테이블마다 등록(03·04는 자기 registration.py에서)
    assert ps.registered_tables("로그인 기록") == ["sy_login_log"]
    assert set(ps.registered_tables("연동 기록")) == {"if_log", "if_outbox", "ex_draft_reject"}
    assert ps.registered_tables("문서 열람 이력") == ["ap_view_log", "ap_print_log"]
    assert ps.registered_tables("작성 화면 열기 기록") == ["ex_open_log"]
    assert set(ps.registered_tables("알림·메일 기록")) == {"nt_item", "nt_mail"}
    # 정리 안 함인 기록은 등록하지 않는다(7.16절 "보관")
    assert ps.registered_tables("결재 처리 이력") == [] and ps.registered_tables("직인 사용 기록") == []


def test_purge_signature_checks_table_and_column(app):  # 9.1절 @purge(table, date_column, target_cd)
    import pytest

    with pytest.raises(ValueError):
        purge("no_such_table", "x", "로그인 기록")
    with pytest.raises(ValueError):
        purge("sy_login_log", "no_such_column", "로그인 기록")
    purge("sy_login_log", "login_at", "로그인 기록")  # 같은 등록을 되풀이해도 한 줄
    assert ps.registered_tables("로그인 기록") == ["sy_login_log"]


def test_deletes_only_rows_past_retention(db):  # 7.16절 보관: 기간이 지난 행만 지우고 지운 건수를 last_purge_count에 남긴다
    old, fresh = datetime(2024, 12, 1), datetime(2026, 6, 1)  # 로그인 기록 2년 → 경계 2025-01-18
    with db() as s:
        for _ in range(3):
            _login(s, old)
        _login(s, fresh)
        s.flush()
        res = ps.run_purge(s, TODAY)
        r = next(x for x in res if x.target == "로그인 기록")
        assert r.count == 3 and r.tables == {"sy_login_log": 3}
        assert _count(s, SyLoginLog, SyLoginLog.input_user_id == "t-purge") == 1
        ret = _ret(s, "로그인 기록")
        assert ret.last_purge_count == 3 and ret.last_purge_at is not None


def test_minimum_wins_over_short_keep(db):  # 7.16절 최소 기간: 표를 직접 짧게 고쳐도 최소보다 이른 기록은 지우지 않는다
    with db() as s:
        r = _ret(s, "로그인 기록")  # 단위 년, 기본 2, 최소 1
        r.keep_value, r.min_value = 1, 2  # 직접 고친 잘못된 값(기간이 최소보다 짧다)
        s.flush()
        _login(s, datetime(2026, 6, 1))  # 최소(2년)보다 짧게 지난 기록
        _login(s, datetime(2025, 6, 1))  # 1년은 지났지만 최소(2년) 안 → 남는다
        _login(s, datetime(2024, 6, 1))  # 2년 넘음 → 지워진다
        s.flush()
        ps.run_purge(s, TODAY)
        left = sorted(x.login_at for x in s.scalars(select(SyLoginLog).where(SyLoginLog.input_user_id == "t-purge")))
        assert left == [datetime(2025, 6, 1), datetime(2026, 6, 1)]


def test_cutoff_units_and_month_end(app):  # 3.8절 단위 일·월·년, 달 끝 날짜 처리
    assert ps.minus_period(date(2027, 3, 31), 1, "월") == date(2027, 2, 28)
    assert ps.minus_period(date(2028, 2, 29), 1, "년") == date(2027, 2, 28)
    assert ps.minus_period(date(2027, 1, 18), 30, "일") == date(2026, 12, 19)
    r = SyRetention(keep_value=30, keep_unit="일", min_value=7)
    assert ps.cutoff_of(r, TODAY) == date(2026, 12, 19)
    assert ps.cutoff_of(SyRetention(keep_value=None, keep_unit="년", min_value=None), TODAY) is None


def test_outbox_body_blank_only_for_success(db):  # 3.8절 연동 대기열 본문: 성공 30일 뒤 본문만 비운다(행은 남김)
    old = datetime(2026, 12, 1)
    with db() as s:
        ids = {}
        for st in ("성공", "실패"):
            o = IfOutbox(direction=code("1515", "보냄", session=s), if_no="IF-GW-03", if_key="T-" + st, state=code("1514", st, session=s),
                         payload='{"a":1}', done_at=old)
            s.add(o)
            s.flush()
            ids[st] = o.outbox_seq
        res = ps.run_purge(s, TODAY)
        body = next(x for x in res if x.target == "연동 대기열 본문")
        assert body.count >= 1
        ok, bad = s.get(IfOutbox, ids["성공"]), s.get(IfOutbox, ids["실패"])
        s.refresh(ok), s.refresh(bad)
        assert ok.payload is None and bad.payload == '{"a":1}'


def test_cross_module_tables_use_target_period(db):  # 3.8절·04 3.5절: ex_open_log는 작성 화면 열기 기록(2년)의 기간으로 지운다
    with db() as s:
        ok = code("4502", "성공", session=s)
        s.add(ExOpenLog(opened_at=datetime(2024, 6, 1), req_draft_no="T-OLD", result=ok, client_ip="1"))
        s.add(ExOpenLog(opened_at=datetime(2026, 6, 1), req_draft_no="T-NEW", result=ok, client_ip="1"))
        s.flush()
        ps.run_purge(s, TODAY)
        left = {x.req_draft_no for x in s.scalars(select(ExOpenLog).where(ExOpenLog.req_draft_no.like("T-%")))}
        assert left == {"T-NEW"}


def test_no_period_kinds_are_untouched(db):  # 7.16절: 정리 안 함·기간 없음인 대상은 지우지 않는다
    with db() as s:
        r = _ret(s, "작성 화면 열기 기록")
        r.keep_value = None  # 기간 없음
        s.flush()
        s.add(ExOpenLog(opened_at=datetime(2010, 1, 1), req_draft_no="T-ANCIENT", result=code("4502", "성공", session=s), client_ip="1"))
        s.flush()
        res = ps.run_purge(s, TODAY)
        assert next(x for x in res if x.target == "작성 화면 열기 기록").skipped == "보관 기간 없음"
        assert _count(s, ExOpenLog, ExOpenLog.req_draft_no == "T-ANCIENT") == 1


def test_job_sy_log_purge_records_counts(app, db):  # 4.7절 SY.LOG.PURGE: 실행 기록에 대상마다 지운 건수
    with db() as s:
        for _ in range(2):
            _login(s, datetime(2020, 1, 1))
        job = s.scalars(select(SyJob).where(SyJob.task_name == "SY.LOG.PURGE")).one()
        job_seq = job.job_seq
    run_seq = run_job(job_seq)
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert run.gw_detail and "로그인 기록 2" in run.gw_detail and run.processed_count >= 2
        assert _count(s, SyLoginLog, SyLoginLog.input_user_id == "t-purge") == 0


def test_no_api_changes_or_deletes_records(app):  # 7.16절 고칠 수 없음: 기록을 지우거나 고치는 주소가 없다(정리 작업만 지운다)
    paths = app.openapi()["paths"]
    assert not any("purge" in p.lower() for p in paths)
    for p, methods in paths.items():  # 감사기록조회는 읽기 주소만 쓴다. 저장·삭제는 화면 틀이 거절한다(아래 01-24 테스트)
        if "/sy/01-24/" in p:
            assert p.rsplit("/", 1)[-1] in ("def", "query", "excel", "save", "delete") or "/actions/" in p or "/jump/" in p
