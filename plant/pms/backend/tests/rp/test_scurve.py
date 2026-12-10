"""06 7.7 S-Curve(계획·실적·예상선, 일정 차이)와 7.2 비교 기준일. 계획선은 4.7절 견본(`snapkit.plan_at`: 2026-12-07 47.5%, 2027-01-18 58.0%)이다."""

from datetime import date, datetime, timedelta

import pytest

from plant_common import clock

from pms.modules.rp import dash, scurve
from tests.pj.pjkit import patch

from .snapkit import D, p1_world, plan_at, rate_series


@pytest.fixture()
def w(monkeypatch, db, make_user, make_dept):
    return p1_world(monkeypatch, db, make_user, make_dept)


def gap(db, w, actual, *, base=D, bl="BL00"):
    with db() as s:
        return scurve.sched_gap_days(s, pjt_seq=w["p1"], base_date=base, baseline_no=bl, actual_rate=actual, plan_from=date(2026, 3, 2), plan_to=date(2027, 9, 30))


def test_7_7_sched_gap_days_behind_is_42_for_4_7(w, db):
    """# 06 7.7·4.7: 실적 47.5%에 계획선이 처음 닿은 날 2026-12-07 → 2027-01-18까지 42일 뒤짐(양수)."""
    assert gap(db, w, 47.5) == 42
    assert plan_at(date(2026, 12, 6)) < 47.5 <= plan_at(date(2026, 12, 7))  # 견본이 정말 그 날 처음 닿는다


def test_7_7_sched_gap_days_ahead_is_negative(w, db):
    """# 06 7.7: 실적이 계획보다 앞서면 계획선이 그 값에 닿을 날이 미래라 음수(n일 앞섬)."""
    n = gap(db, w, 70.0)
    assert n < 0 and n == (D - next(D + timedelta(days=i) for i in range(1, 300) if plan_at(D + timedelta(days=i)) >= 70.0)).days


def test_7_7_sched_gap_edge_cases(w, db):
    """# 06 7.7: 실적 0이면 계획이 0을 넘은 첫날부터 센다(계획이 0이면 0일). 계획선이 끝내 그 값에 닿지 않거나 실적을 모르면 None."""
    assert gap(db, w, 0.0) > 0
    assert gap(db, w, 0.0, base=date(2026, 3, 2)) == 0
    assert gap(db, w, None) is None
    assert gap(db, w, 100.1) is None


def test_7_7_s_curve_points_forecast_and_text(w, db, monkeypatch):
    """# 06 7.7: 가로축은 계획시작~max(기준선 계획완료, 예상 완료, 오늘)의 월요일 점 + 오늘. 예상선은 오늘 실적에서 시작해 예상 완료까지, 지난 실적선은 오늘 전까지만."""
    with db() as s, clock.freeze(datetime(2027, 1, 18, 9)):
        sc = scurve.s_curve(s, pjt_seq=w["p1"], today=D)
    pts = {p["date"]: p for p in sc["points"]}
    assert D in pts and (pts[D]["plan"], pts[D]["actual"], pts[D]["forecast"]) == (58.0, 47.5, 47.5)
    assert all(p["actual"] is None for d, p in pts.items() if d > D) and all(p["forecast"] is None for d, p in pts.items() if d < D)
    assert all(d.weekday() == 0 for d in pts if d not in (date(2026, 3, 2), D, date(2027, 9, 30))) and min(pts) == date(2026, 3, 2) and max(pts) >= date(2027, 9, 30)
    assert (sc["text"], sc["gap_pp"], sc["gap_days"]) == ("계획 58.0% · 실적 47.5% · -10.5%p · 42일 뒤짐", -10.5, 42)


def test_7_7_forecast_falls_back_to_one_point_when_03_lacks_forecast_baseline(w, db, monkeypatch):
    """# 06 7.7·11.1: 03이 기준선 `예상`을 못 주면 예상선 대신 예상 완료일에 점 하나(100%)만 찍는다."""
    def no_fc(s=None, *, pjt_seq, dates, baseline="BL00"):
        if baseline == "예상":
            raise ValueError("예상 기준선 없음")
        return rate_series(s, pjt_seq=pjt_seq, dates=dates, baseline=baseline)

    patch(monkeypatch, "wk", wk_rate_series=no_fc)
    from pms.modules.pj.models import PjProject

    with db() as s:
        s.get(PjProject, w["p1"]).fc_finish = date(2027, 10, 15)
        sc = scurve.s_curve(s, pjt_seq=w["p1"], today=D)
    last = sc["points"][-1]
    assert (last["date"], last["forecast"], last["plan"]) == (date(2027, 10, 15), 100.0, None)


def test_7_2_compare_date_is_first_of_month_or_previous_when_base_is_the_first(db):
    """# 06 7.2: 비교 기준일 = 최근 집계일이 속한 달의 1일(최근 집계일이 1일이면 그 전 달 1일). 그 날 이후 가장 가까운 스냅샷."""
    from pms.modules.rp.models import RpBatchRun, RpPjtDaily
    from plant_common.codes import code

    with db() as s:
        s.add(RpBatchRun(batch_name="rp_daily_snapshot", base_date=date(2027, 1, 1), run_kind_cd=code("6005", "정기", session=s), status_cd=code("6004", "완료", session=s),
                         started_at=datetime(2027, 1, 1, 6)))
        s.flush()
        rid = s.scalar(__import__("sqlalchemy").select(RpBatchRun.run_seq))
        for d in (date(2026, 12, 1), date(2027, 1, 1), date(2027, 1, 18)):
            s.add(RpPjtDaily(base_date=d, run_seq=rid, pjt_seq=1, sec_grade=code("1008", "사내", session=s), status_cd=code("2001", "진행중", session=s)))
        s.flush()
        assert dash._compare_date(s, date(2027, 1, 18)) == date(2027, 1, 1)
        assert dash._compare_date(s, date(2027, 1, 1)) == date(2026, 12, 1)
        assert dash.delta_text(2) == "2건 증가" and dash.delta_text(-1) == "1건 감소" and dash.delta_text(0) == "변동 없음"
