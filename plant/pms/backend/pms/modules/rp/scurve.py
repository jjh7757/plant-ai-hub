"""S-Curve와 일정 차이 (PMS 06 7.7절). 점을 찍기만 하고 값은 03 `wk_rate_series`(계획·실적·예상)와 02 `list_baselines`·`list_projects`에서 받는다.

- 일정 차이(일): 기준일 T의 실적 진척률 a에 대해 계획선이 **처음으로 a 이상이 되는 날** t를 찾아 `T − t`(양수 = 뒤짐, 음수 = 앞섬). 계획선은 날짜에 대해
  줄지 않으므로 일 단위 날짜를 이분 탐색한다(주 점 사이를 보간하지 않는다). a가 0 이하이면 계획이 0을 넘은 첫날부터 센다(계획이 아직 0이면 0일).
- `s_curve()`: 06-02 구역 F의 자료. 가로축은 계획시작 ~ max(기준선 계획완료, 02 예상 완료일, 오늘)의 주(월요일) 점.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock


def _plan_fn(s: Session, pjt_seq: int, baseline: str) -> Callable[[date], float | None]:
    from pms.modules.wk import services as wk

    def at(d: date) -> float | None:
        r = wk.wk_rate_series(s, pjt_seq=pjt_seq, dates=[d], baseline=baseline) or []
        v = r[0].get("plan_rate") if r else None
        return None if v is None else float(v)

    return at


def first_reach(at: Callable[[date], float | None], lo: date, hi: date, target: float) -> date | None:
    """`at(d) >= target`이 처음 참인 날(`lo`~`hi`). 끝날에도 모자라거나 값이 없으면 None."""
    top = at(hi)
    if top is None or top < target:
        return None
    first = at(lo)
    if first is not None and first >= target:
        return lo
    while (hi - lo).days > 1:
        mid = lo + timedelta(days=(hi - lo).days // 2)
        v = at(mid)
        if v is not None and v >= target:
            hi = mid
        else:
            lo = mid
    return hi


def sched_gap_days(s: Session, *, pjt_seq: int, base_date: date, baseline_no: str | None, actual_rate: float | None, plan_from: date | None,
                   plan_to: date | None) -> int | None:
    """7.7절 일정 차이. 판정 줄이 없거나(실적 None) 계획선을 모르면 None."""
    if actual_rate is None or plan_from is None:
        return None
    bl = baseline_no or "BL00"
    at = _plan_fn(s, pjt_seq, bl)
    hi = max(plan_to or base_date, base_date)
    a = float(actual_rate)
    if a <= 0:
        cur = at(base_date)
        if cur is None or cur <= 0:
            return 0
        t = first_reach(at, plan_from, base_date, 0.1)
    else:
        t = first_reach(at, plan_from, hi, a)
    if t is None:
        return None
    return (base_date - t).days


def mondays(d0: date, d1: date) -> list[date]:
    out = []
    d = d0 - timedelta(days=d0.weekday())
    if d < d0:
        d += timedelta(days=7)
    out.append(d0)
    while d <= d1:
        if d != d0:
            out.append(d)
        d += timedelta(days=7)
    if out[-1] != d1:
        out.append(d1)
    return out


def s_curve(s: Session, *, pjt_seq: int, baseline: str | None = None, today: date | None = None) -> dict[str, Any]:
    """06-02 구역 F 자료. `baseline`은 `BL00`·`BL01`…(기본 초기계획 `BL00`)이나 02 `list_baselines`의 번호.

    반환: `{baselines: [{bl_no, bl_name, saved_at, reason_text, catchup_seq}], baseline, points: [{date, plan, actual, forecast}],
    today, plan_rate, actual_rate, gap_pp, gap_days, text, markers: [{date, bl_no, bl_name, reason_text, catchup_seq}], forecast_end}`.
    예상선은 03 `wk_rate_series`가 기준선 `예상`을 주는 동안(오늘부터 02 예상 완료일) 그리고 받지 못하면 예상 완료일 점 하나(100%)다.
    """
    from pms.modules.pj import services as pj
    from pms.modules.wk import services as wk

    from ..pj.models import PjProject
    from .models import RpPjtDaily

    day = today or clock.today()
    bls = pj.list_baselines(s, pjt_seq=pjt_seq) or []
    bl = baseline or "BL00"
    if bls and not any(b["bl_no"] == bl for b in bls):
        bl = bls[0]["bl_no"]
    proj = s.get(PjProject, pjt_seq)
    head = next((p for p in (pj.list_projects(s) or []) if p["pjt_seq"] == pjt_seq), None) or {}
    plan_from = head.get("plan_from") or (proj.erp_plan_from if proj else None) or day
    bl_head = (pj.get_baseline(s, pjt_seq=pjt_seq, which=bl) or {}).get("head") or {}
    end = max([d for d in (bl_head.get("plan_to"), head.get("fc_finish"), head.get("plan_to"), day) if d])
    dates = mondays(plan_from, end)
    if day not in dates:
        dates = sorted(set(dates) | {day})
    series = wk.wk_rate_series(s, pjt_seq=pjt_seq, dates=dates, baseline=bl) or []
    snaps = {r.base_date: float(r.progress_act) for r in s.scalars(select(RpPjtDaily).where(RpPjtDaily.pjt_seq == pjt_seq)) if r.progress_act is not None}
    fc = {}
    future = [d for d in dates if d >= day]
    if future:
        try:
            fc = {r["date"]: r.get("plan_rate") for r in (wk.wk_rate_series(s, pjt_seq=pjt_seq, dates=future, baseline="예상") or [])}
        except Exception:  # noqa: BLE001  예상 기준선을 못 받으면 점 하나로 대신한다
            fc = {}
    points = []
    for r in series:
        d = r["date"]
        act = r.get("actual_rate")
        if act is None and d <= day:  # 03이 그 날 판정을 못 줬으면 06 스냅샷의 가장 가까운 지난 값
            prior = [k for k in snaps if k <= d]
            act = snaps[max(prior)] if prior else None
        points.append({"date": d, "plan": r.get("plan_rate"), "actual": act if d <= day else None,
                       "forecast": (act if d == day else fc.get(d)) if d >= day else None})
    if not any(p["forecast"] is not None and p["date"] > day for p in points) and head.get("fc_finish"):
        points.append({"date": head["fc_finish"], "plan": None, "actual": None, "forecast": 100.0})
    now_pt = next((p for p in points if p["date"] == day), {})
    plan_now, act_now = now_pt.get("plan"), now_pt.get("actual")
    gap_pp = None if plan_now is None or act_now is None else round(act_now - plan_now, 1)
    gap_days = sched_gap_days(s, pjt_seq=pjt_seq, base_date=day, baseline_no=bl, actual_rate=act_now, plan_from=plan_from, plan_to=bl_head.get("plan_to"))
    text = None
    if plan_now is not None and act_now is not None:
        text = f"계획 {plan_now:.1f}% · 실적 {act_now:.1f}% · {gap_pp:+.1f}%p"
        if gap_days:
            text += f" · {abs(gap_days)}일 {'뒤짐' if gap_days > 0 else '앞섬'}"
    markers = [{"date": b["saved_at"].date(), "bl_no": b["bl_no"], "bl_name": b["bl_name"], "reason_text": b.get("reason_text"),
                "catchup_seq": b.get("catchup_seq")} for b in bls if b.get("saved_at") and b["bl_no"] != "BL00"]
    return {"baselines": [{k: b.get(k) for k in ("bl_no", "bl_name", "saved_at", "reason_text", "catchup_seq")} for b in bls], "baseline": bl, "points": points,
            "today": day, "plan_rate": plan_now, "actual_rate": act_now, "gap_pp": gap_pp, "gap_days": gap_days, "text": text, "markers": markers,
            "forecast_end": head.get("fc_finish")}
