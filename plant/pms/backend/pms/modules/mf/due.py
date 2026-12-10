"""납기 판정·호기별 납기 예측·납기 준수율·납품 예정 알림 (설계서 05 7.6·7.7·7.8절, 9.1절 `unit_due_status`·`otd_rate`).

예상 출하일과 출하 여유는 02 `unit_forecast`(마지막 `recalc_forecast`의 값)를 **읽기만** 한다. 이 파일은 그 값을 다시 계산하지 않는다(개요 4.4절).

**납기 판정 5008** (미납품 호기, 매일 배치, 위에서부터):
지연 = 기준일 > 현재 납품예정일 / 위험 = 출하 여유 < 0 / 주의 = 0 ≤ 여유 < `MF_DUE_WARN_DAYS`이고 현재 납품예정일 − 기준일 ≤ `MF_DUE_WARN_WINDOW` / 예정 = 그 밖(출하 마일스톤이 없는 호기 포함).
납품한 호기는 준수(납품일 ≤ 기준 납기)·지연납품이고 출고를 받을 때 정해진다(`delivery_in.py`).

**납기 준수율 7.7절**: 셈의 단위는 호기. 기준 납기가 기간 안이고 기준 납기 ≤ 기준일인 호기가 대상. 홀드(ERP 중단) 프로젝트의 미납품 호기는 뺀다.
준수 = 납품일 ≤ 기준 납기, 미준수 = 지연납품 + 기준일에 아직 미납품인 호기. 준수율 = 준수 ÷ 대상 × 100(소수 첫째 자리 반올림), 대상 0이면 None.
"""

from __future__ import annotations

import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import NotFound

from ..sy.notify import nt_put
from ..sy.services import config, config_list
from .common import TaskIndex, cd
from .mat_alert import unit_label
from .models import MfMat, MfMatLink, MfNcr, MfUnit

DONE_JUDGES = ("준수", "지연납품")
CAUSE_ORDER = {"NCR": 0, "조달": 1, "Over-run": 2, "작업 지연": 3}


# ---------------------------------------------------------------- 판정 (7.6절)

def decide(unit: MfUnit, fc: dict | None, base: date, warn_days: int, window: int) -> str:
    """미납품 호기의 판정 이름. `fc`는 02 `unit_forecast`의 그 호기 줄(없으면 출하 마일스톤이 없는 호기)."""
    due = unit.deliv_plan_date
    if due is not None and base > due:
        return "지연"
    fl = fc.get("due_float") if fc else None
    if fl is not None and fl < 0:
        return "위험"
    if fl is not None and 0 <= fl < warn_days and due is not None and (due - base).days <= window:
        return "주의"
    return "예정"


def forecasts(s: Session, pjt_seq: int) -> dict[int, dict]:
    """02 `unit_forecast`를 호기 키로. 프로젝트를 02가 못 찾으면 빈 값."""
    from ..pj import services as pj

    try:
        return {r["unit_seq"]: r for r in pj.unit_forecast(s, pjt_seq=pjt_seq)}
    except NotFound:
        return {}


def due_params(s: Session) -> tuple[int, int]:
    return int(config("MF_DUE_WARN_DAYS", 14, session=s)), int(config("MF_DUE_WARN_WINDOW", 90, session=s))


def judge_unit(s: Session, u: MfUnit, fc: dict | None, base: date, warn: int, window: int) -> str:
    """판정을 정해 `mf_unit`에 남긴다(판정 때 읽은 예상 출하일·출하 여유 포함). 알림은 부르는 쪽이 한다. 반환: 새 판정 이름."""
    name = decide(u, fc, base, warn, window)
    u.ship_ms_key = fc["task_key"] if fc else None
    u.judge_ship_date = fc.get("fc_to") if fc else None
    u.judge_float_days = fc.get("due_float") if fc else None
    u.due_judge_cd = cd(s, "5008", name)
    u.judged_at = clock.now()
    return name


def judge_project(s: Session, *, pjt_seq: int, base_date: date | None = None, notify: bool = True) -> dict:
    """프로젝트의 미납품 호기를 판정한다(매일 배치 4·5단계). 나빠진 판정(예정·주의 → 위험·지연, 위험 → 지연)이면 PM과 PMO에게 MF-03.
    첫 판정(이전 판정 없음)은 `예정`에서 바뀐 것으로 본다. 출력 `{"judged", "changed": [{unit_seq, before, after}], "notified": [item_seq], "forecast_at"}`."""
    from .services import _pm_of

    base = base_date or clock.today()
    warn, window = due_params(s)
    fc = forecasts(s, pjt_seq)
    units = list(s.scalars(select(MfUnit).where(MfUnit.pjt_seq == pjt_seq, MfUnit.ship_status == "N").order_by(MfUnit.unit_order, MfUnit.unit_seq)))
    changed: list[dict] = []
    notified: list[int] = []
    pm = _pm_of(s, pjt_seq) if notify else None
    for u in units:
        before = code_name(u.due_judge_cd, session=s) if u.due_judge_cd else None
        f = fc.get(u.unit_seq)
        after = judge_unit(s, u, f, base, warn, window)
        if before == after:
            continue
        changed.append({"unit_seq": u.unit_seq, "before": before, "after": after})
        prev = before or "예정"
        worse = (after in ("위험", "지연") and prev in ("예정", "주의")) or (after == "지연" and prev == "위험")
        if notify and worse and pm:
            from ..pj.models import PjProject

            p = s.get(PjProject, pjt_seq)
            to = list(dict.fromkeys(x for x in (p.pm_user_seq, p.pmo_user_seq) if x))
            notified += nt_put(
                "MF-03", to, {"pjt_seq": pjt_seq, "ref_table": "mf_unit", "ref_seq": u.unit_seq},
                {"pjt_no": pm["pjt_no"], "pjt_name": pm["pjt_name"], "unit_text": unit_label(u), "before_judge": prev, "after_judge": after,
                 "due_date": u.deliv_plan_date.isoformat() if u.deliv_plan_date else "", "float_days": u.judge_float_days if u.judge_float_days is not None else "-",
                 "pjt_seq": pjt_seq, "unit_seq": u.unit_seq},
                dedup_key=f"{u.unit_seq}:{after}", base_date=base, session=s)
    s.flush()
    return {"judged": len(units), "changed": changed, "notified": notified, "forecast_at": next((r.get("forecast_at") for r in fc.values()), None)}


# ---------------------------------------------------------------- 지연 원인 (9.1절 `unit_due_status`)

def _causes(s: Session, pjt_seq: int, units: list[MfUnit], warn: int) -> dict[int, list[dict]]:
    """호기마다: 그 호기 작업 중 02의 여유가 `MF_DUE_WARN_DAYS`보다 작은 미완료 작업에 걸린 미결 NCR·경고 자재·유효 Over-run·지연."""
    idx = TaskIndex(s, [pjt_seq])
    done_cd = cd(s, "3010", "완료")
    risky: dict[int, dict[str, object]] = {}
    for u in units:
        risky[u.unit_seq] = {t.task_key: t for t in idx.rows if t.unit_seq == u.unit_seq and t.total_float is not None and t.total_float < warn
                             and t.status_cd != done_cd and t.act_to is None}
    keys = {k for v in risky.values() for k in v}
    out: dict[int, list[dict]] = {u.unit_seq: [] for u in units}
    if not keys:
        return out
    ncrs = list(s.scalars(select(MfNcr).where(MfNcr.pjt_seq == pjt_seq, MfNcr.is_open.is_(True), MfNcr.task_key.in_(keys))))
    links = list(s.execute(select(MfMatLink, MfMat).join(MfMat, MfMat.mat_seq == MfMatLink.mat_seq)
                           .where(MfMat.pjt_seq == pjt_seq, MfMat.is_gone.is_(False), MfMat.alert_level.in_((1, 2)))).all())
    overruns: list[dict] = []
    delays: dict[str, int] = {}
    try:
        from ..wk.models import WkTaskState
        from ..wk.services import wk_open_overruns

        overruns = wk_open_overruns(s, pjt_seq)
        delays = {st.task_key: st.delay_days for st in s.scalars(select(WkTaskState).where(WkTaskState.pjt_seq == pjt_seq, WkTaskState.delay_days > 0))}
    except ImportError:
        pass
    for u in units:
        mine = risky[u.unit_seq]
        lst = out[u.unit_seq]
        for n in ncrs:
            if n.task_key in mine:
                lst.append({"kind": "NCR", "ref_key": n.ncr_seq, "task_key": n.task_key, "action_dept_seq": mine[n.task_key].dept_seq})
        for link, m in links:
            k = link.proc_task_key if link.proc_task_key in mine else (link.use_task_key if link.use_task_key in mine else None)
            if k:
                t = idx.get(link.proc_task_key) or idx.get(link.use_task_key)
                lst.append({"kind": "조달", "ref_key": m.mat_seq, "task_key": k, "action_dept_seq": t.dept_seq if t is not None else None})
        for o in overruns:
            if o["task_key"] in mine:
                lst.append({"kind": "Over-run", "ref_key": o["overrun_seq"], "task_key": o["task_key"], "action_dept_seq": mine[o["task_key"]].dept_seq})
        for k, days in delays.items():
            if k in mine:
                lst.append({"kind": "작업 지연", "ref_key": k, "task_key": k, "action_dept_seq": mine[k].dept_seq})
        lst.sort(key=lambda c: CAUSE_ORDER[c["kind"]])
    return out


def unit_due_status(s: Session, *, pjt_seqs: list[int], base_date: date | None = None) -> dict:
    ids = list(dict.fromkeys(pjt_seqs or []))
    if not ids:
        return {"units": [], "projects": []}
    warn, _ = due_params(s)
    units_by: dict[int, list[MfUnit]] = {}
    for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq.in_(ids)).order_by(MfUnit.pjt_seq, MfUnit.unit_order, MfUnit.unit_seq)):
        units_by.setdefault(u.pjt_seq, []).append(u)
    out_units: list[dict] = []
    out_projects: list[dict] = []
    for pid in ids:
        units = units_by.get(pid, [])
        if not units:
            continue
        fc = forecasts(s, pid)
        todo = [u for u in units if u.ship_status != "Y"]
        causes = _causes(s, pid, todo, warn) if todo else {}
        for u in units:
            f = fc.get(u.unit_seq) or {}
            out_units.append({
                "unit_seq": u.unit_seq, "pjt_seq": pid, "erp_unit_no": u.erp_unit_no, "unit_name": u.unit_name, "due_date": u.deliv_plan_date,
                "ship_ms_key": f.get("task_key") or u.ship_ms_key, "fc_ship_date": f.get("fc_to"), "float_days": f.get("due_float"),
                "judge_cd": u.due_judge_cd, "judge": code_name(u.due_judge_cd, session=s) if u.due_judge_cd else None, "judged_at": u.judged_at,
                "deliv_date": u.deliv_date, "causes": causes.get(u.unit_seq, []),
                "ship_status": u.ship_status, "orig_due_date": u.orig_deliv_date, "unit_order": u.unit_order, "forecast_at": f.get("forecast_at")})
        cnt = {n: sum(1 for u in todo if u.due_judge_cd == cd(s, "5008", n)) for n in ("주의", "위험", "지연")}
        out_projects.append({"pjt_seq": pid, "latest_due_date": max((u.deliv_plan_date for u in units if u.deliv_plan_date), default=None),
                             "caution_cnt": cnt["주의"], "risk_cnt": cnt["위험"], "delay_cnt": cnt["지연"], "unit_cnt": len(units), "shipped_cnt": len(units) - len(todo)})
    return {"units": out_units, "projects": out_projects}


# ---------------------------------------------------------------- 납기 준수율 (7.7절)

def _month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def otd_base_due(u: MfUnit, due_base: str, cfg_base: str) -> date | None:
    """기준 납기. 납품한 호기는 납품 때 고정한 값(`base_due_date`)을 쓴다(설정 기준과 같을 때). 다른 기준을 물으면 최초는 `orig_deliv_date`, 현재는 `deliv_plan_date`."""
    if u.ship_status == "Y" and u.base_due_date is not None and due_base == cfg_base:
        return u.base_due_date
    return u.orig_deliv_date if due_base == "최초" else u.deliv_plan_date


def otd_units(s: Session, *, date_from: date, date_to: date, base_date: date | None = None, pjt_seqs: list[int] | None = None,
              biz_unit_cd: str | None = None, cust_cd: str | None = None, due_base: str | None = None) -> list[dict]:
    """범위의 모든 호기 줄과 준수율 셈(`counted`, `outcome` 준수·지연납품·미납품 지연). 05-10 `호기별 출하` 탭과 `otd_rate`가 같이 쓴다."""
    from ..pj.models import PjProject

    base = base_date or min(date_to, clock.today())
    cfg = str(config("MF_OTD_BASE", "현재", session=s) or "현재")
    which = due_base or cfg
    hold = cd(s, "2002", "홀드")
    q = select(MfUnit, PjProject).join(PjProject, PjProject.pjt_seq == MfUnit.pjt_seq)
    if pjt_seqs is not None:
        q = q.where(MfUnit.pjt_seq.in_(pjt_seqs or [-1]))
    if biz_unit_cd:
        q = q.where(PjProject.biz_unit_cd == biz_unit_cd)
    if cust_cd:
        q = q.where(PjProject.cust_cd == cust_cd)
    out = []
    for u, p in s.execute(q.order_by(MfUnit.pjt_seq, MfUnit.unit_order, MfUnit.unit_seq)).all():
        bd = otd_base_due(u, which, cfg)
        shipped = u.ship_status == "Y"
        counted = bd is not None and date_from <= bd <= date_to and bd <= base and not (p.mgmt_status_cd == hold and not shipped)
        outcome = None
        if counted:
            outcome = ("준수" if (u.deliv_date is not None and u.deliv_date <= bd) else "지연납품") if shipped else "미납품 지연"
        out.append({"unit": u, "project": p, "base_due": bd, "counted": counted, "outcome": outcome})
    return out


def _round1(x: Decimal) -> float:
    return float(x.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _tally(rows: list[dict]) -> dict:
    t = sum(1 for r in rows if r["counted"])
    ok = sum(1 for r in rows if r["outcome"] == "준수")
    late = sum(1 for r in rows if r["outcome"] == "지연납품")
    un = sum(1 for r in rows if r["outcome"] == "미납품 지연")
    return {"target_cnt": t, "ok_cnt": ok, "late_cnt": late, "unshipped_late_cnt": un, "rate": _round1(Decimal(ok) * 100 / Decimal(t)) if t else None}


def otd_rate(s: Session, *, date_from: date, date_to: date, base_date: date | None = None, pjt_seqs: list[int] | None = None,
             biz_unit_cd: str | None = None, cust_cd: str | None = None, due_base: str | None = None, monthly: bool = False) -> dict:
    base = base_date or min(date_to, clock.today())
    kw = dict(pjt_seqs=pjt_seqs, biz_unit_cd=biz_unit_cd, cust_cd=cust_cd, due_base=due_base)
    out = _tally(otd_units(s, date_from=date_from, date_to=date_to, base_date=base, **kw))
    out["target_rate"] = int(config("MF_OTD_TARGET", 85, session=s))
    months: list[dict] = []
    if monthly:
        y, m = date_from.year, date_from.month
        while (y, m) <= (date_to.year, date_to.month):
            first, last = date(y, m, 1), _month_end(date(y, m, 1))
            rows = otd_units(s, date_from=max(first, date_from), date_to=min(last, date_to), base_date=min(last, base), **kw)
            months.append({"ym": f"{y}{m:02d}", **_tally(rows)})
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    out["months"] = months
    return out


# ---------------------------------------------------------------- MF-04 대상 추출 (7.8절, 09:00 NT.DAILY)

def extract_due_soon(s: Session, *, base_date: date) -> list[tuple]:
    """미납품 호기의 현재 납품예정일이 기준일의 D-n(`MF_DUE_SOON_DAYS`, 기본 30·7)인 호기마다 PM에게. 진행 프로젝트만."""
    from ..pj.models import PjProject

    days = []
    for x in config_list("MF_DUE_SOON_DAYS", ["30", "7"], session=s):
        try:
            days.append(int(x))
        except ValueError:
            continue
    if not days:
        return []
    going = cd(s, "2002", "진행")
    out: list[tuple] = []
    q = (select(MfUnit, PjProject).join(PjProject, PjProject.pjt_seq == MfUnit.pjt_seq)
         .where(MfUnit.ship_status == "N", MfUnit.deliv_plan_date.is_not(None), PjProject.mgmt_status_cd == going).order_by(MfUnit.unit_seq))
    for u, p in s.execute(q).all():
        left = (u.deliv_plan_date - base_date).days
        if left not in days or not p.pm_user_seq:
            continue
        params = {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "unit_text": unit_label(u), "due_date": u.deliv_plan_date.isoformat(), "days_left": left,
                  "pjt_seq": p.pjt_seq, "unit_seq": u.unit_seq}
        out.append(([p.pm_user_seq], {"pjt_seq": p.pjt_seq, "ref_table": "mf_unit", "ref_seq": u.unit_seq}, params, f"{u.unit_seq}:{left}:{u.deliv_plan_date.isoformat()}", None, None))
    return out
