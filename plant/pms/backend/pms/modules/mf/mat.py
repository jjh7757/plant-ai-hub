"""조달 자재 조회와 사람이 하는 일 (설계서 05 5.7·5.8절, 7.4·7.5절, 8.3절).

- `mat_rows`: 05-07·05-08·05-11·05-14·`list_mat`이 같이 쓰는 자재 줄. 5.7절 열 전부(받은 값은 읽기 전용).
- `list_mat`: 9.1절 `list_mat`(03 지연 관리 원인 탭·05-14, 06 조달 지연). `mats_by_task`: `task_blockers`의 `mats`.
- `can_link_mat`·`link_mat`: 8.3절 `MF_LINK`(PM·PL, 또는 조달 STAGE 작업의 담당자). 연결·풀기 뒤 그 줄의 경고를 바로 다시 계산한다(5.8절 규칙 ①).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Forbidden, Invalid, NotFound

from ..sy.access import can, project_access
from ..sy.services import dept_of
from .common import TaskIndex, cd, projects_by_seq, task_label, user_names
from .mat_alert import SEVERITY, recompute_mat, unit_label
from .models import MfMat, MfMatAlert, MfMatLink, MfUnit

STAGE_NAMES = ("요청 전", "요청", "품의", "발주", "납품", "입고")
ALERT_STATE = {0: "정상", 1: "주의", 2: "경고", 9: "확인함"}


def stage_bar(stage: str | None) -> str:
    return " ".join(f"{n} {'●' if n == stage else '○'}" for n in STAGE_NAMES)


# ---------------------------------------------------------------- 권한 (8.3절)

def can_link_mat(s: Session, user_seq: int, pjt_seq: int) -> bool:
    """`MF_LINK`: PM·PL은 늘, 팀원은 조달 STAGE 작업의 담당자일 때만(행 조건)."""
    if not can(s, user_seq, pjt_seq, "MF_LINK"):
        return False
    if set(project_access(s, user_seq, pjt_seq)["roles"]) & {"PM", "PL"}:
        return True
    from ..pj.models import WbStage, WbTaskAssign

    stage = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "조달"))
    if stage is None:
        return False
    idx = TaskIndex(s, [pjt_seq])
    mine = list(s.scalars(select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == user_seq)))
    return any(t in idx.by_seq and idx.stage_of(idx.by_seq[t]) == stage for t in mine)


def require_link_mat(s: Session, user_seq: int, pjt_seq: int) -> None:
    if not can_link_mat(s, user_seq, pjt_seq):
        raise Forbidden("자재를 작업에 연결하거나 경고를 확인할 권한이 없습니다(PM·PL, 또는 조달 STAGE 작업의 담당자).")


# ---------------------------------------------------------------- 연결·풀기 (5.7절 `작업 연결`·`연결 풀기`, 5.8절 `작업 연결` 탭)

def link_mat(s: Session, *, mat_seq: int, proc_task_key: str | None, use_task_key: str | None, user_seq: int, note: str | None = None) -> dict:
    """자재의 조달 작업·소요 작업을 정한다(둘 다 비워 둘 수 있다). 둘 다 비면 연결을 푼다(줄을 지운다). 같은 프로젝트의 작업이어야 한다."""
    m = s.get(MfMat, mat_seq)
    if m is None:
        raise NotFound("자재를 찾을 수 없습니다.")
    require_link_mat(s, user_seq, m.pjt_seq)
    idx = TaskIndex(s, [m.pjt_seq])
    for label, k in (("조달 작업", proc_task_key), ("소요 작업", use_task_key)):
        if k and idx.get(k) is None:
            raise Invalid(f"{label}이(가) 그 프로젝트의 작업이 아닙니다.")
    row = s.get(MfMatLink, mat_seq)
    if not proc_task_key and not use_task_key:
        if row is not None:
            s.delete(row)
            s.flush()
    else:
        if row is None:
            row = MfMatLink(mat_seq=mat_seq)
            s.add(row)
        row.proc_task_key, row.use_task_key = proc_task_key or None, use_task_key or None
        row.linked_by, row.linked_at, row.act_dept_seq = user_seq, clock.now(), dept_of(user_seq, session=s)
        if note is not None:
            row.note = note[:200]
        s.flush()
    recompute_mat(s, mat_seq)
    return {"mat_seq": mat_seq, "proc_task_key": proc_task_key or None, "use_task_key": use_task_key or None}


# ---------------------------------------------------------------- 줄 만들기

def select_mats(s: Session, *, pjt_seqs: list[int], include_gone: bool = False, unit_seq: int | None = None) -> list[MfMat]:
    if not pjt_seqs:
        return []
    q = select(MfMat).where(MfMat.pjt_seq.in_(pjt_seqs))
    if not include_gone:
        q = q.where(MfMat.is_gone.is_(False))
    if unit_seq is not None:
        q = q.where(MfMat.unit_seq == unit_seq)
    return list(s.scalars(q.order_by(MfMat.pjt_seq, MfMat.unit_seq, MfMat.erp_bom_serl, MfMat.mat_seq)))


def _overrun_by_mat(s: Session, mat_seqs: list[int]) -> dict[int, dict]:
    """03 `wk_overrun_ref`(구분 `조달`, 번호 = `mat_seq`)로 단 열린 Over-run(계획반영 포함). 03 테이블은 읽기만 한다(5.7절 열)."""
    if not mat_seqs:
        return {}
    try:
        from ..wk.models import WkOverrun, WkOverrunRef
        from ..wk.services import OVERRUN_OPEN
    except ImportError:
        return {}
    opens = [cd(s, "3070", n) for n in OVERRUN_OPEN]
    rows = s.execute(select(WkOverrunRef.ref_seq, WkOverrun).join(WkOverrun, WkOverrun.overrun_seq == WkOverrunRef.overrun_seq)
                     .where(WkOverrunRef.ref_type == "조달", WkOverrunRef.ref_seq.in_(mat_seqs), WkOverrun.status_cd.in_(opens))).all()
    by: dict[int, list] = {}
    for ref, o in rows:
        by.setdefault(ref, []).append(o)
    names = user_names(s, {o.reg_by for v in by.values() for o in v})
    out = {}
    for ref, lst in by.items():
        top = max(lst, key=lambda o: (o.overrun_days, o.overrun_seq))
        st = code_name(top.status_cd, session=s)
        out[ref] = {"overrun_days": top.overrun_days, "overrun_status": st, "overrun_by_name": names.get(top.reg_by),
                    "overrun_text": f"{top.overrun_days}일, {st}" + (f"({names.get(top.reg_by)})" if names.get(top.reg_by) else "") + (f" 외 {len(lst) - 1}건" if len(lst) > 1 else "")}
    return out


def _date_text(d) -> str:
    return d.strftime("%m-%d") if d else ""


def mat_rows(s: Session, mats: list[MfMat]) -> list[dict]:
    """5.7절 열 전부 + `list_mat`(9.1절) 출력 키. 한 번에 읽어 행마다 쿼리하지 않는다."""
    if not mats:
        return []
    ids = [m.mat_seq for m in mats]
    pjts = projects_by_seq(s, {m.pjt_seq for m in mats})
    idx = TaskIndex(s, list(pjts))
    units = {u.unit_seq: u for u in s.scalars(select(MfUnit).where(MfUnit.unit_seq.in_({m.unit_seq for m in mats if m.unit_seq} or [-1])))}
    links = {x.mat_seq: x for x in s.scalars(select(MfMatLink).where(MfMatLink.mat_seq.in_(ids)))}
    open_alerts: dict[int, list[MfMatAlert]] = {}
    for a in s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq.in_(ids), MfMatAlert.closed_at.is_(None)).order_by(MfMatAlert.alert_seq)):
        open_alerts.setdefault(a.mat_seq, []).append(a)
    over = _overrun_by_mat(s, ids)
    from ..sy.models import SyUser

    pm_dept = {u.user_seq: u.dept_seq for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({p.pm_user_seq for p in pjts.values() if p.pm_user_seq} or [-1])))}
    linkers = user_names(s, {x.linked_by for x in links.values()})
    out = []
    for m in mats:
        p = pjts.get(m.pjt_seq)
        link = links.get(m.mat_seq)
        proc = idx.get(link.proc_task_key) if link else None
        use = idx.get(link.use_task_key) if link else None
        stage = code_name(m.stage_cd, session=s) if m.stage_cd else None
        alerts = []
        for a in open_alerts.get(m.mat_seq, []):
            name = code_name(a.alert_kind_cd, session=s)
            alerts.append({"alert_seq": a.alert_seq, "kind_cd": a.alert_kind_cd, "kind": name, "days": a.cur_days, "severity": SEVERITY.get(name, 0),
                           "acked": a.ack_at is not None and a.ack_days is not None})
        top = max(alerts, key=lambda x: (x["severity"], x["days"] if x["kind"] != "미발주" else -x["days"]), default=None)
        impact = next((x["days"] for x in alerts if x["kind"] == "제작 영향"), 0)
        over_plan = next((x["days"] for x in alerts if x["kind"] == "작업 계획 초과"), 0)
        level = m.alert_level or 0
        r = {
            "mat_seq": m.mat_seq, "pjt_seq": m.pjt_seq, "pjt_no": p.erp_pjt_no if p else None, "pjt_name": p.pjt_name if p else None,
            "unit_seq": m.unit_seq, "erp_unit_no": m.erp_unit_no or None, "unit_text": unit_label(units.get(m.unit_seq)) if m.unit_seq else "",
            "erp_bom_serl": m.erp_bom_serl, "supply_kind_cd": m.supply_kind_cd, "supply_kind": code_name(m.supply_kind_cd, session=s) if m.supply_kind_cd else None,
            "item_no": m.item_no, "item_name": m.item_name, "spec": m.spec, "qty_unit": m.qty_unit, "need_qty": m.need_qty,
            "stage_cd": m.stage_cd, "stage": stage, "stage_bar": stage_bar(stage), "req_qty": m.req_qty, "appr_qty": m.appr_qty, "po_qty": m.po_qty,
            "dlv_qty": m.dlv_qty, "in_qty": m.in_qty, "last_po_no": m.last_po_no, "vendor_name": m.vendor_name,
            "orig_due_date": m.orig_due_date, "cur_due_date": m.cur_due_date, "due_shift_days": m.due_shift_days, "erp_delay_days": m.erp_delay_days,
            "alert_level": level, "alert_state": ALERT_STATE.get(level, str(level)), "alerts": alerts,
            "alert_kind_cd": top["kind_cd"] if top else None, "alert_kind": top["kind"] if top else None, "alert_days": top["days"] if top else None,
            "alert_text": (f"{ALERT_STATE.get(level)} · {top['kind']}" if top else ALERT_STATE.get(level, "")) if level else "",
            "proc_task_key": link.proc_task_key if link else None, "use_task_key": link.use_task_key if link else None,
            "proc_task_seq": proc.task_seq if proc else None, "use_task_seq": use.task_seq if use else None,
            "proc_task_label": task_label(proc), "use_task_label": task_label(use),
            "proc_text": f"{task_label(proc)} ({_date_text(proc.plan_to)})" if proc else "", "use_text": f"{task_label(use)} ({_date_text(use.plan_from)})" if use else "",
            "proc_plan_to": proc.plan_to if proc else None, "use_plan_from": use.plan_from if use else None,
            "plan_over_days": over_plan, "impact_days": impact, "linked": bool(proc or use),
            "linked_by_name": linkers.get(link.linked_by) if link else None, "linked_at": link.linked_at if link else None, "link_note": link.note if link else None,
            "is_gone": bool(m.is_gone), "sec_grade": m.sec_grade, "recv_at": m.recv_at, "last_batch_id": m.last_batch_id,
            "action_dept_seq": (proc.dept_seq if proc is not None and proc.dept_seq else (use.dept_seq if use is not None and use.dept_seq else None)),
            "overrun_days": None, "overrun_status": None, "overrun_by_name": None, "overrun_text": None,
        }
        r.update(over.get(m.mat_seq) or {})
        out.append(r)
    return out


# ---------------------------------------------------------------- 9.1절 `list_mat`·`task_blockers`

def list_mat(s: Session, *, pjt_seq: int | None = None, pjt_seqs: list[int] | None = None, alert: str = "alert", unit_seq: int | None = None,
             task_key: str | None = None) -> list[dict]:
    ids = [pjt_seq] if pjt_seq is not None else list(pjt_seqs or [])
    mats = select_mats(s, pjt_seqs=ids, unit_seq=unit_seq)
    if alert == "alert":
        mats = [m for m in mats if m.alert_level in (1, 2)]
    rows = mat_rows(s, mats)
    if task_key:
        rows = [r for r in rows if task_key in (r["proc_task_key"], r["use_task_key"])]
    return rows


def mats_by_task(s: Session, task_keys: set[str]) -> dict[str, list[dict]]:
    """작업 키마다 그 작업에 (조달·소요 작업으로) 연결된 자재 중 열린 경고가 있는 것: `{mat_seq, item_name, alert_kind_cd, alert_kind, days}`.
    한 자재는 가장 심한 열린 경고 하나로 센다(심한 정도, 일수 순)."""
    if not task_keys:
        return {}
    keys = list(task_keys)
    links = list(s.execute(select(MfMatLink, MfMat).join(MfMat, MfMat.mat_seq == MfMatLink.mat_seq)
                           .where((MfMatLink.proc_task_key.in_(keys)) | (MfMatLink.use_task_key.in_(keys)), MfMat.is_gone.is_(False))).all())
    if not links:
        return {}
    alerts: dict[int, list[MfMatAlert]] = {}
    for a in s.scalars(select(MfMatAlert).where(MfMatAlert.mat_seq.in_([m.mat_seq for _, m in links]), MfMatAlert.closed_at.is_(None))):
        alerts.setdefault(a.mat_seq, []).append(a)
    out: dict[str, list[dict]] = {}
    for link, m in sorted(links, key=lambda x: x[1].mat_seq):
        rows = alerts.get(m.mat_seq)
        if not rows:
            continue
        best = max(rows, key=lambda a: (SEVERITY.get(code_name(a.alert_kind_cd, session=s), 0), a.cur_days or 0))
        item = {"mat_seq": m.mat_seq, "item_name": m.item_name, "alert_kind_cd": best.alert_kind_cd, "alert_kind": code_name(best.alert_kind_cd, session=s),
                "days": best.cur_days}
        for k in {link.proc_task_key, link.use_task_key}:
            if k in task_keys:
                out.setdefault(k, []).append(item)
    return out
