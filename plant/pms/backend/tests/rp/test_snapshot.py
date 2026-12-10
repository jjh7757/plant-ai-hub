"""06 7.1 매일 집계 `rp_daily_snapshot`, 4.3 집계 실행의 상태, 4.7 시연 사례의 스냅샷 숫자.

다른 모듈의 처리는 `snapkit.p1_world`가 4.7절 견본 값으로 끼운다. 숫자가 설계서와 다르면 어느 쪽이 틀렸는지 주석에 적는다.
"""

from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.rp import services as rp
from pms.modules.rp.models import RpBatchRun, RpEarlyWarning, RpPjtDaily, RpUnitDaily
from tests.pj.pjkit import patch

from .rpkit import NOW
from .snapkit import D, NO1, NCR_NO, p1_world


def run(db, base=D, **kw):
    with db() as s, clock.freeze(datetime.combine(base, datetime.min.time().replace(hour=6, minute=30))):
        return rp.rp_daily_snapshot(s, base_date=base, **kw)


def row(db, pjt, base=D):
    with db() as s:
        return s.scalars(select(RpPjtDaily).where(RpPjtDaily.base_date == base, RpPjtDaily.pjt_seq == pjt)).one()


@pytest.fixture()
def w(monkeypatch, db, make_user, make_dept):
    return p1_world(monkeypatch, db, make_user, make_dept)


def test_4_7_snapshot_row_reproduces_the_demo_numbers(w, db):
    """# 06 4.7·6.4·7.1: P1 스냅샷 한 행. 진척 58.0/47.5, 지연, 작업 수, Over-run 1·2주 이상 1, 이슈 3·긴급 2, NCR 1, 모듈 12/15, 납기일 03-31(2호기), 공수 16,076, 비용."""
    r = run(db)
    assert r["status"] == "완료" and r["pjt_cnt"] == 1 and r["err_msg"] is None
    x = row(db, w["p1"])
    assert (float(x.progress_plan), float(x.progress_cur_plan), float(x.progress_act)) == (58.0, 50.7, 47.5)
    assert (x.baseline_no, code_name(x.delay_judge_cd), code_name(x.status_cd)) == ("BL00", "지연", "지연")
    assert (x.task_total, x.task_wait, x.task_doing, x.task_delay, x.task_done) == (40, 10, 24, 2, 4)  # 03 키 todo_cnt → task_wait 등(구현 안내 7절)
    assert (x.max_delay_days, x.overrun_cnt, x.overrun_2w_cnt, x.catchup_no) == (14, 1, 1, None)  # Catch-Up은 03 표에서 읽는다(여기서는 없음)
    assert (x.issue_open, x.issue_urgent, x.risk_attn, x.ncr_open, x.module_done, x.module_total) == (3, 2, 1, 1, 12, 15)
    assert (x.cur_gate_code, code_name(x.gate_status_cd)) == ("GR3", "진행")
    assert (x.next_due_date, x.due_risk_unit_cnt) == (date(2027, 3, 31), 0)  # 출하 전 호기 중 가장 이른 납품예정일 = 2호기. 위험·지연 호기 0
    assert float(x.act_mh) == 16076.0 and x.dept_seq == w["dept"] and x.pm_user_seq == w["pm"] and x.pmo_user_seq == w["pmo"]
    # 비용: 4.7절 06-07 합계(예산 3,400 / 품의 2,321 / 원가 1,559.88 백만, 잠정 포함, 잔액 10% 미만 3·초과 1)
    assert (x.budget_amt, x.appro_cum, x.cost_cum, x.has_provisional, x.low_bal_cnt, x.over_budget_cnt) == (
        3_400_000_000, 2_321_000_000, 1_559_880_000, True, 3, 1)


def test_7_7_sched_gap_days_is_42_for_bl00(w, db):
    """# 06 7.7·4.7: 실적 47.5%에 계획선이 닿은 날이 2026-12-07 → 2027-01-18 − 2026-12-07 = 42일 뒤짐."""
    assert row(db, w["p1"]) if run(db) else None
    assert row(db, w["p1"]).sched_gap_days == 42


def test_4_3_rerun_same_day_overwrites_without_duplicates(w, db):
    """# 06 7.1 5·4.3: 같은 기준일을 다시 돌리면 그 날 행을 지우고 다시 쓴다(중복 없음). 실행 기록은 둘 남는다."""
    a, b = run(db), run(db, run_kind="수동", run_by=w["pm"])
    assert a["run_seq"] != b["run_seq"]
    with db() as s:
        assert s.scalar(select(func.count()).select_from(RpPjtDaily).where(RpPjtDaily.base_date == D, RpPjtDaily.pjt_seq == w["p1"])) == 1
        runs = list(s.scalars(select(RpBatchRun).where(RpBatchRun.base_date == D).order_by(RpBatchRun.run_seq)))
        assert [code_name(r.run_kind_cd) for r in runs[-2:]] == ["정기", "수동"] and runs[-1].run_by == w["pm"]
        assert s.scalars(select(RpPjtDaily.run_seq).where(RpPjtDaily.base_date == D, RpPjtDaily.pjt_seq == w["p1"])).one() == b["run_seq"]


def test_4_3_one_project_failing_does_not_stop_the_others(w, db, monkeypatch, make_user):
    """# 06 7.1 4·4.3: 프로젝트 하나의 처리가 예외를 던져도 나머지는 계속하고 실패는 경고(err_msg)로 남는다."""
    from tests.pj.screenkit import mkproj

    with db() as s:
        bad = mkproj(s, "SNAP-BAD-1", name="깨지는 프로젝트")
        bad_seq = bad.pjt_seq
    import pms.modules.wk.services as wk

    good = wk.wk_task_counts

    def boom(s, *, pjt_seq=None, user_seq=None, base_date=None):
        if pjt_seq == bad_seq:
            raise RuntimeError("판정 줄 깨짐")
        return good(s, pjt_seq=pjt_seq, user_seq=user_seq, base_date=base_date)

    patch(monkeypatch, "wk", wk_task_counts=boom)
    r = run(db)
    assert r["status"] == "완료" and r["pjt_cnt"] == 1 and any("SNAP-BAD-1" in x for x in r["warnings"])
    with db() as s:
        assert s.scalar(select(func.count()).select_from(RpPjtDaily).where(RpPjtDaily.base_date == D, RpPjtDaily.pjt_seq == bad_seq)) == 0
        assert s.scalars(select(RpBatchRun).where(RpBatchRun.run_seq == r["run_seq"])).one().err_msg.count("SNAP-BAD-1") == 1
    assert row(db, w["p1"]).pjt_seq == w["p1"]


def test_4_3_total_failure_deletes_that_days_rows_and_marks_failed(w, db, monkeypatch):
    """# 06 4.3: 전체가 무너지면 그 기준일의 스냅샷 행을 모두 지우고 `실패`로 남는다. 화면은 바로 전 날짜 스냅샷을 쓴다."""
    run(db, base=date(2027, 1, 17))
    import pms.modules.pj.services as pj

    monkeypatch.setattr(pj, "list_projects", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("02 목록 실패")))
    r = run(db)
    assert r["status"] == "실패" and "02 목록 실패" in r["err_msg"] and r["pjt_cnt"] == 0
    with db() as s:
        assert s.scalar(select(func.count()).select_from(RpPjtDaily).where(RpPjtDaily.base_date == D)) == 0
        assert s.scalar(select(func.count()).select_from(RpPjtDaily).where(RpPjtDaily.base_date == date(2027, 1, 17))) >= 1
        from pms.modules.rp import snapshot

        st = snapshot.run_state(s, D)
        assert st["failed_today"] is True and st["base_date"] == date(2027, 1, 17)


def test_7_1_runs_with_pending_defaults_from_other_modules(db, make_user, make_dept):
    """# 06 7.1: 상대 모듈의 처리가 `@pending` 기본값(0·빈 목록)만 줘도 죽지 않고 0·null로 쓴다(가짜를 끼우지 않은 실제 처리)."""
    from tests.pj.screenkit import mkproj

    with db() as s:
        p = mkproj(s, "SNAP-PLAIN-1")
        seq = p.pjt_seq
    r = run(db)
    assert r["status"] == "완료" and r["pjt_cnt"] >= 1
    x = row(db, seq)
    assert (x.progress_plan, x.progress_act, x.sched_gap_days, x.task_total, x.issue_open, x.ncr_open, x.next_due_date, x.budget_amt) == (None, None, None, 0, 0, 0, None, 0)
    assert x.ew_cnt == 0 and x.ew_max_level_cd is None


def test_6_4_targets_exclude_old_closed_include_hold_and_this_year_closed(db, monkeypatch):
    """# 06 6.4: 대상 = 종료되지 않은 것(홀드 포함) + 기준일이 속한 해에 종료한 것. 지난 해에 종료한 것은 뺀다."""
    from datetime import datetime as dt

    from pms.modules.pj.models import PjProject
    from tests.pj.screenkit import mkproj

    with db() as s:
        hold = mkproj(s, "SNAP-T-HOLD", status="홀드", mgmt="홀드").pjt_seq
        new = mkproj(s, "SNAP-T-NEW").pjt_seq
        done = mkproj(s, "SNAP-T-DONE", status="종료", mgmt="종료")
        done.closed_at = dt(2027, 1, 5)
        old = mkproj(s, "SNAP-T-OLD", status="종료", mgmt="종료")
        old.closed_at = dt(2026, 12, 20)
        ids = (hold, new, done.pjt_seq, old.pjt_seq)
    run(db)
    with db() as s:
        got = set(s.scalars(select(RpPjtDaily.pjt_seq).where(RpPjtDaily.base_date == D, RpPjtDaily.pjt_seq.in_(ids))))
        assert got == {ids[0], ids[1], ids[2]}
        d = s.scalars(select(RpPjtDaily).where(RpPjtDaily.base_date == D, RpPjtDaily.pjt_seq == ids[2])).one()
        assert d.closed_date == date(2027, 1, 5)


def test_6_4_unit_snapshot_rows_and_retention(w, db, monkeypatch):
    """# 06 6.4(rp_unit_daily)·보관: 호기 스냅샷을 같이 쓰고, 보관 기간(3년)이 지난 행은 매월 1일 것만 남긴다."""
    import pms.modules.mf.services as mf

    with db() as s:
        ok = code("5008", "주의", session=s)
    real = mf.unit_due_status

    def with_codes(s, *, pjt_seqs, base_date=None):
        r = real(s, pjt_seqs=pjt_seqs, base_date=base_date)
        for u in r["units"]:
            u["judge_cd"] = ok
        return r

    patch(monkeypatch, "mf", unit_due_status=with_codes)
    with db() as s:
        s.add(RpBatchRun(batch_name="rp_daily_snapshot", base_date=date(2023, 5, 3), run_kind_cd=code("6005", "정기", session=s), status_cd=code("6004", "완료", session=s),
                         started_at=NOW))
        s.flush()
        rid = s.scalar(select(RpBatchRun.run_seq).where(RpBatchRun.base_date == date(2023, 5, 3)))
        for d in (date(2023, 5, 3), date(2023, 5, 1)):
            s.add(RpPjtDaily(base_date=d, run_seq=rid, pjt_seq=w["p1"], sec_grade=code("1008", "사내", session=s), status_cd=code("2001", "지연", session=s)))
    r = run(db)
    assert r["unit_cnt"] == 4  # 호기마다 한 행(납품한 1호기 포함)
    with db() as s:
        assert s.scalar(select(func.count()).select_from(RpUnitDaily).where(RpUnitDaily.base_date == D, RpUnitDaily.pjt_seq == w["p1"])) == 4
        days = sorted(s.scalars(select(RpPjtDaily.base_date).where(RpPjtDaily.pjt_seq == w["p1"], RpPjtDaily.base_date < date(2024, 1, 1))))
        assert days == [date(2023, 5, 1)]  # 5월 3일은 지워지고 1일만 남는다
