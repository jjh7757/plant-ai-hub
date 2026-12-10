"""리포트 자료 (PMS 06 5.4절 06-12 지연 프로젝트, 06-13 지연 작업, 7.11절). 화면 파일 `screens/s0612.py`·`s0613.py`가 부른다.

- 06-12는 기준일의 스냅샷(`rp_pjt_daily`·`rp_early_warning`·`rp_unit_daily`)을 읽는다. 지연 작업 수·Over-run 같은 실시간 값도 스냅샷에 남긴 값이다.
- 06-13은 03 `wk_delay_tasks`를 실시간으로 읽는다. 03이 지연이 아니어도 열린 Over-run이 있는 작업을 `is_delayed` 구분과 함께 주므로,
  기본 목록은 상태 `지연`인 말단 작업만 보이고 `Over-run 2주 이상` 배지(상태와 무관하게 Over-run 기준)를 누르면 지연이 아닌 작업도 함께 나온다(7.11절).
- 조회 범위는 `visible_projects`(7.12절). 일반(GENERAL) 그룹만 가진 사람은 06-13에서 자기 작업만 본다(01 8.1절 `(자기 작업)`).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from . import dash, snapshot
from .models import RpEarlyWarning, RpPjtDaily, RpUnitDaily

IN_PROGRESS = ("시작전", "진행중", "지연")


def _f(v) -> float | None:
    return None if v is None else float(v)


def _trend(s: Session, pjt_seq: int, base: date, weeks: int = 8) -> list[float | None]:
    """최근 8주(오래된 것부터) 실적 − 계획 차이(%p). 주 끝날 이전 가장 가까운 스냅샷의 값."""
    rows = list(s.scalars(select(RpPjtDaily).where(RpPjtDaily.pjt_seq == pjt_seq, RpPjtDaily.base_date <= base,
                                                   RpPjtDaily.base_date > base - timedelta(days=7 * weeks + 7)).order_by(RpPjtDaily.base_date)))
    out = []
    for i in range(weeks - 1, -1, -1):
        end = base - timedelta(days=7 * i)
        prior = [r for r in rows if r.base_date <= end]
        r = prior[-1] if prior else None
        out.append(None if r is None or r.progress_act is None or r.progress_plan is None else round(float(r.progress_act) - float(r.progress_plan), 1))
    return out


def _ew_without_hidden_cost(s: Session, user_seq: int, use: date, rows: list[RpPjtDaily]) -> dict[int, tuple[int, str | None]]:
    """`CT_VIEW`가 없는 프로젝트의 조기 경보 수·최고 등급을 예산 초과(6001006)를 뺀 값으로 다시 센다(스냅샷 날짜에 발생중이던 경보 기준).
    비용 경보가 없는 프로젝트나 `CT_VIEW`가 있는 프로젝트는 스냅샷의 값을 그대로 쓴다(결과에 넣지 않는다). 06-12의 건수 배지·열이 비용 경보의 유무를 드러내지 않게 한다."""
    pjts = {r.pjt_seq for r in rows}
    if not pjts:
        return {}
    cost_rule = code("6001", "예산 초과", session=s)

    def open_on_use(q):
        return q.where(RpEarlyWarning.pjt_seq.in_(pjts), RpEarlyWarning.first_date <= use,
                       (RpEarlyWarning.resolved_date.is_(None)) | (RpEarlyWarning.resolved_date > use))

    with_cost = set(s.scalars(open_on_use(select(RpEarlyWarning.pjt_seq).where(RpEarlyWarning.rule_cd == cost_rule)).distinct()))
    cache: dict = {}
    hidden = {p for p in with_cost if not dash.can_cost(s, user_seq, p, cache)}
    if not hidden:
        return {}
    out: dict[int, tuple[int, str | None]] = {p: (0, None) for p in hidden}
    for e in s.scalars(open_on_use(select(RpEarlyWarning)).where(RpEarlyWarning.rule_cd != cost_rule, RpEarlyWarning.pjt_seq.in_(hidden))):
        cnt, lvl = out[e.pjt_seq]
        better = lvl is None or dash.LEVEL_RANK[code_name(e.level_cd)] < dash.LEVEL_RANK[code_name(lvl)]
        out[e.pjt_seq] = (cnt + 1, e.level_cd if better else lvl)
    return out


def delay_projects(s: Session, user_seq: int, cond: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, Any]]:
    """06-12: `(줄, 배지 건수, 머리 {base_date, base_text, …})`. 줄은 `view`(delay·warn·urgent·all, 기본 delay)로 거른다."""
    from pms.modules.mf import services as mf
    from pms.modules.pj import services as pj

    from ..pj.models import PjProject
    from ..wk.models import WkCatchup

    st = snapshot.run_state(s)
    base = cond.get("base_date")
    if isinstance(base, str):
        base = date.fromisoformat(base[:10])
    base = base or st["base_date"]
    head = {"base_date": base, "has_snapshot": st["has_snapshot"], "failed_today": st["failed_today"],
            "base_text": f"집계 기준 {st['base_at']:%Y-%m-%d %H:%M}" if st.get("base_at") else "집계 기준 없음"}
    if base is None:
        return [], {"delay": 0, "warn": 0, "urgent": 0, "all": 0}, head
    use = snapshot.nearest_snapshot_date(s, base, after=True)
    if use is None:
        return [], {"delay": 0, "warn": 0, "urgent": 0, "all": 0}, head
    head["snap_date"] = use
    visible = dash.visible_set(s, user_seq)
    cache: dict = {}
    rows = [r for r in dash.scoped_rows(s, use, visible, cond, cache) if dash.status_name(r) in IN_PROGRESS]
    if cond.get("pm_user_seq"):
        rows = [r for r in rows if r.pm_user_seq == int(cond["pm_user_seq"])]
    if cond.get("status_cd"):
        rows = [r for r in rows if r.status_cd == cond["status_cd"]]
    judge_delay = code("3120", "지연", session=s)
    ew = _ew_without_hidden_cost(s, user_seq, use, rows)  # 권한 점검 11: `CT_VIEW`가 없으면 예산 초과 경보를 뺀 수·등급(스냅샷 행은 고치지 않는다)
    ew_cnt = lambda r: ew[r.pjt_seq][0] if r.pjt_seq in ew else r.ew_cnt  # noqa: E731
    ew_lvl = lambda r: ew[r.pjt_seq][1] if r.pjt_seq in ew else r.ew_max_level_cd  # noqa: E731
    kinds = {"delay": lambda r: r.delay_judge_cd == judge_delay, "warn": lambda r: ew_cnt(r) > 0, "urgent": lambda r: r.due_risk_unit_cnt > 0, "all": lambda r: True}
    badges = {k: sum(1 for r in rows if f(r)) for k, f in kinds.items()}
    view = cond.get("view") or "delay"
    if view not in kinds:
        from plant_common.errors import Invalid

        raise Invalid(f"보기는 delay·warn·urgent·all 중 하나여야 합니다: {view}")
    rows = [r for r in rows if kinds[view](r)]
    heads = {p["pjt_seq"]: p for p in pj.list_projects(s) or []}
    units = {u.unit_seq: u for u in s.scalars(select(RpUnitDaily).where(RpUnitDaily.base_date == use, RpUnitDaily.pjt_seq.in_([r.pjt_seq for r in rows] or [-1])))}
    out = []
    for r in rows:
        h = heads.get(r.pjt_seq) or {}
        u = units.get(r.next_due_unit_seq) if r.next_due_unit_seq else None
        uname = None
        if r.next_due_unit_seq:
            uname = next((x.get("unit_name") for x in mf.list_units(s, pjt_seq=r.pjt_seq) or [] if x["unit_seq"] == r.next_due_unit_seq), None)
        cu = None
        if r.catchup_no:
            c = s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == r.pjt_seq, WkCatchup.catchup_no == r.catchup_no)).first()
            cu = f"{r.catchup_no} {'WBS 반영' if c is not None and c.applied_at else '진행'}"
        plan, act = _f(r.progress_plan), _f(r.progress_act)
        gap = None if plan is None or act is None else round(act - plan, 1)
        out.append({
            "pjt_seq": r.pjt_seq, "pjt_name": h.get("pjt_name"), "pjt_no": h.get("erp_pjt_no"), "pm_name": h.get("pm_name"), "dept_seq": r.dept_seq,
            "dept_name": dash.dept_name(s, r.dept_seq, use), "stage_name": h.get("current_stage"),
            "gr_text": f"{r.cur_gate_code} {code_name(r.gate_status_cd)}" if r.cur_gate_code and r.gate_status_cd else r.cur_gate_code,
            "status": dash.status_name(r), "plan_rate": plan, "act_rate": act, "gap_pp": gap, "gap_red": r.delay_judge_cd == judge_delay,
            "sched_gap_days": r.sched_gap_days, "task_delay": r.task_delay, "max_delay_days": r.max_delay_days, "overrun_cnt": r.overrun_cnt,
            "overrun_2w_cnt": r.overrun_2w_cnt, "overrun_text": f"{r.overrun_cnt} (2주 이상 {r.overrun_2w_cnt})" if r.overrun_cnt else None,
            "catchup_text": cu or "없음", "due_unit": uname, "due_date": r.next_due_date, "d_text": dash.d_text(r.next_due_date, use),
            "float_days": u.float_days if u else None, "due_judge": code_name(u.due_judge_cd) if u else None,
            "ew_level_cd": ew_lvl(r), "ew_level": code_name(ew_lvl(r)) if ew_lvl(r) else None, "ew_cnt": ew_cnt(r),
            "ncr_open": r.ncr_open, "issue_open": r.issue_open, "trend": _trend(s, r.pjt_seq, use), "due_risk": r.due_risk_unit_cnt})
    out.sort(key=lambda x: (dash.LEVEL_RANK.get(x["ew_level"], 9), -(x["sched_gap_days"] if x["sched_gap_days"] is not None else -10 ** 6), x["pjt_seq"]))
    return out, badges, head


# ---------------------------------------------------------------- 06-13


def _general_only(s: Session, user_seq: int) -> bool:
    """`GENERAL` 그룹뿐인 사람은 자기 작업만 본다(01 8.1절)."""
    from ..sy.access import in_group

    return in_group(s, user_seq, "GENERAL") and not any(in_group(s, user_seq, g) for g in ("SYSADMIN", "EXEC", "PMO", "PM"))


def delay_tasks(s: Session, user_seq: int, cond: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """06-13: `(줄, 배지 건수)`. `view`(기본 `delay`)·`delay_type`(완료지연·착수지연)·`proc_cd`(작업 종류)·사업부·부서·조직 기준·프로젝트·담당자·호기."""
    from pms.modules.gr import services as gr
    from pms.modules.mf import services as mf
    from pms.modules.pj import services as pj
    from pms.modules.wk import services as wk

    from ..pj.models import PjProject, WbTask, WbTaskAssign
    from ..sy.models import SyUser
    from ..sy.org import dept_rollup
    from ..sy.services import config
    from ..wk.common import title_of, user_names

    today = clock.today()
    visible = dash.visible_set(s, user_seq)
    only_me = _general_only(s, user_seq)
    uid = user_seq if only_me else (int(cond["user_seq"]) if cond.get("user_seq") else None)
    pjts = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(visible or {-1})))}
    biz = None
    if cond.get("biz_unit_seq"):
        from ..sy.models import SyBizUnit

        b = s.get(SyBizUnit, int(cond["biz_unit_seq"]))
        biz = b.biz_unit_cd if b else "__none__"
    org = dash.org_norm(cond.get("org_basis"))
    dept = int(cond["dept_seq"]) if cond.get("dept_seq") else None
    alert = int(config("wk.overrun_alert_days", 14, session=s))
    base_rows: list[tuple[dict, WbTask, PjProject]] = []
    for pid, p in pjts.items():
        if cond.get("pjt_seq") and pid != int(cond["pjt_seq"]):
            continue
        if biz and p.biz_unit_cd != biz:
            continue
        for d in wk.wk_delay_tasks(s, pjt_seq=pid, user_seq=uid) or []:
            t = s.get(WbTask, d["task_seq"])
            if t is None:
                continue
            if cond.get("unit_seq") and t.unit_seq != int(cond["unit_seq"]):
                continue
            if cond.get("proc_cd") and t.proc_cd != cond["proc_cd"]:
                continue
            base_rows.append((d, t, p))
    if dept:
        # 담당 부서: 담당자의 소속 부서가 조건 부서 아래인가(01 `dept_rollup`, 조직 기준 선택)
        keep = []
        for d, t, p in base_rows:
            owners = [u for (u,) in s.execute(select(WbTaskAssign.user_seq).where(WbTaskAssign.task_seq == t.task_seq))]
            ok = False
            for u in owners:
                ud = s.get(SyUser, u)
                dseq = None
                if ud is not None:
                    if org.startswith("당시"):
                        from ..sy.services import dept_of

                        dseq = dept_of(u, today, session=s) or ud.dept_seq
                    else:
                        dseq = ud.dept_seq
                if dseq and dept in {n.dept_seq for n in dept_rollup(s, dseq, org, today)}:
                    ok = True
            if ok:
                keep.append((d, t, p))
        base_rows = keep
    is_delay = lambda d: d.get("status") == "지연"  # noqa: E731  7.11절: 기본 목록은 상태 지연
    ov2 = lambda d: bool(d.get("overrun")) and int(d["overrun"].get("days") or 0) >= alert  # noqa: E731
    view = cond.get("view") or "delay"
    kinds = {"delay": is_delay, "start": lambda d: is_delay(d) and d.get("delay_type") == "착수지연", "ov2w": ov2,
             "nocu": lambda d: ov2(d) and d.get("catchup") is None, "all": lambda d: True}
    if view not in kinds:
        from plant_common.errors import Invalid

        raise Invalid(f"보기는 {', '.join(kinds)} 중 하나여야 합니다: {view}")
    badges = {k: sum(1 for d, _, _ in base_rows if f(d)) for k, f in kinds.items()}
    if cond.get("delay_type"):
        base_rows = [x for x in base_rows if x[0].get("delay_type") == cond["delay_type"]]
    picked = [x for x in base_rows if kinds[view](x[0])]
    keys = [d["task_key"] for d, _, _ in picked]
    blk = mf.task_blockers(s, task_keys=keys) or {} if keys else {}
    out = []
    appr = {}
    for d, t, p in picked:
        a = pj.resolve_approver(s, task_key=t.task_key).get("user_seq") or p.pm_user_seq
        appr[t.task_seq] = a
    owners = {t.task_seq: [u for (u,) in s.execute(select(WbTaskAssign.user_seq).where(WbTaskAssign.task_seq == t.task_seq)
                                                   .order_by(WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq))] for _, t, _ in picked}
    names = user_names(s, [u for v in owners.values() for u in v] + list(appr.values()))
    for d, t, p in picked:
        b = blk.get(d["task_key"]) or {}
        ncrs = [n["ncr_no"] for n in b.get("ncrs") or []]
        mats = [f"{m['item_name']}" for m in b.get("mats") or []]
        if d.get("is_gate"):
            link = "게이트 지연"
        else:
            link = " · ".join(x for x in (
                [f"NCR {n}" for n in ncrs] + [f"경고 자재 {m}" for m in mats] + ([f"지연 이슈 #{d['issue_seq']}"] if d.get("issue_seq") else [])) if x)
        o, cu = d.get("overrun"), d.get("catchup")
        out.append({
            "pjt_seq": p.pjt_seq, "pjt_name": p.pjt_name, "pjt_no": p.erp_pjt_no, "task_seq": t.task_seq, "task_key": t.task_key,
            "disp_id": t.wbs_no or str(t.disp_id or ""), "task_name": title_of(s, t), "unit_seq": t.unit_seq, "unit_text": f"{t.unit_seq}호기" if t.unit_seq else "",
            "proc": code_name(t.proc_cd) if t.proc_cd else None, "assignee_name": ", ".join(names.get(u, "") for u in owners.get(t.task_seq, [])),
            "approver_name": names.get(appr.get(t.task_seq)), "plan_from": t.plan_from, "plan_to": t.plan_to, "act_from": t.act_from, "fc_to": t.fc_to,
            "done_rate": int(t.done_rate or 0), "status": d.get("status"), "work_status": d.get("work_status"), "is_delayed": bool(d.get("is_delayed")),
            "delay_type": d.get("delay_type"), "delay_days": d.get("delay_days") if d.get("status") == "지연" else None,
            "overrun_days": o["days"] if o else None, "overrun_date": o["reg_at"].date() if o and o.get("reg_at") else None, "overrun_red": ov2(d),
            "overrun_text": (f"{o['days']}일 ({o['reg_at']:%Y-%m-%d}, {o['status']})" if o and o.get("reg_at") else (f"{o['days']}일" if o else None)),
            "catchup_text": (f"{cu['catchup_no']} {cu.get('status') or ''}".strip() if cu else "없음"), "is_critical": bool(t.is_critical),
            "critical_mark": "●" if t.is_critical else "", "cause_text": link or None, "ncr_nos": ncrs, "is_gate": bool(d.get("is_gate")), "issue_seq": d.get("issue_seq")})
    out.sort(key=lambda r: (not r["is_critical"], -(r["delay_days"] or 0), r["pjt_seq"], r["task_seq"]))
    return out, badges
