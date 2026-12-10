"""공정 부적합(NCR) 조회와 사람이 하는 일 (설계서 05 5.4~5.6절, 7.3절 "100% 막기", 8.3절).

- `list_ncr`: 05-04·05-06·05-14·04·03·06이 쓰는 NCR 목록. 열은 5.4절 전부(받은 값은 읽기 전용).
- `task_blockers`: 작업별 미결 NCR과 `block_100`(03이 100% 요청·승인을 막는다). 조달 쪽(`mats`)은 다음 묶음이 채운다.
- `link_task`: NCR ↔ 작업 수동 연결·해제(`MF_LINK` + 행 조건), 이슈 `issue_update`를 같은 트랜잭션에서.
- `can_link`: 8.3절 `MF_LINK`의 행 조건(PM·PL, 또는 검사·시험 STAGE 작업의 담당자).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Forbidden, Invalid, NotFound

from ..sy.access import can, project_access
from ..sy.services import config, dept_of
from .common import TaskIndex, cd, projects_by_seq, status_name, strip_unit_head, task_label, today, user_names
from .models import MfInsp, MfModule, MfNcr, MfUnit


# ---------------------------------------------------------------- 목록 (9.1절 `list_ncr`)


def _scope(pjt_seq, pjt_seqs) -> list[int]:
    return [pjt_seq] if pjt_seq is not None else list(pjt_seqs or [])


def age_of(n: MfNcr, base: date | None = None) -> int:
    """경과일수 = 기준일(종결이면 종결일) − 발행일(5.4절 규칙 2)."""
    if n.issue_date is None:
        return 0
    end = (n.closed_date if (not n.is_open and n.closed_date) else (base or today()))
    return max((end - n.issue_date).days, 0)


def select_ncrs(s: Session, *, pjt_seq=None, pjt_seqs=None, status: str = "open", task_key=None, unit_seq=None, module_seq=None) -> list[MfNcr]:
    ids = _scope(pjt_seq, pjt_seqs)
    if not ids:
        return []
    q = select(MfNcr).where(MfNcr.pjt_seq.in_(ids), MfNcr.is_gone.is_(False))  # ERP에서 없어진 부적합은 목록에 없다(7.3절 6)
    if status == "open":
        q = q.where(MfNcr.is_open.is_(True))
    elif status not in ("all", "", None):
        q = q.where(MfNcr.status_cd == status)
    if task_key:
        q = q.where(MfNcr.task_key == task_key)
    if unit_seq is not None:
        q = q.where(MfNcr.unit_seq == unit_seq)
    if module_seq is not None:
        q = q.where(MfNcr.module_seq == module_seq)
    return list(s.scalars(q.order_by(MfNcr.issue_date.desc(), MfNcr.ncr_seq.desc())))


def _overrun_info(s: Session, ncr_seqs: list[int]) -> dict[int, dict]:
    """03 `wk_overrun_ref`(구분 `NCR`)가 이 NCR을 근거로 단 열린 Over-run(계획반영 포함). 03 테이블은 읽기만 한다(5.4절 규칙 5)."""
    if not ncr_seqs:
        return {}
    try:
        from ..wk.models import WkOverrun, WkOverrunRef
        from ..wk.services import OVERRUN_OPEN
    except ImportError:
        return {}
    opens = [cd(s, "3070", n) for n in OVERRUN_OPEN]
    rows = s.execute(select(WkOverrunRef.ref_seq, WkOverrun).join(WkOverrun, WkOverrun.overrun_seq == WkOverrunRef.overrun_seq)
                     .where(WkOverrunRef.ref_type == "NCR", WkOverrunRef.ref_seq.in_(ncr_seqs), WkOverrun.status_cd.in_(opens))).all()
    by: dict[int, list] = {}
    for ref, o in rows:
        by.setdefault(ref, []).append(o)
    names = user_names(s, {o.reg_by for v in by.values() for o in v})
    out = {}
    for ref, lst in by.items():
        top = max(lst, key=lambda o: (o.overrun_days, o.overrun_seq))
        out[ref] = {"overrun_seq": top.overrun_seq, "overrun_days": top.overrun_days, "overrun_status": code_name(top.status_cd, session=s),
                    "overrun_by_name": names.get(top.reg_by), "overrun_reg_on": top.reg_at.date() if top.reg_at else None, "overrun_count": len(lst),
                    "overrun_text": f"{top.overrun_days}일, {code_name(top.status_cd, session=s)}" + (f" 외 {len(lst) - 1}건" if len(lst) > 1 else "")}
    return out


def build_rows(s: Session, ncrs: list[MfNcr], *, stage_seq: int | None = None) -> list[dict]:
    if not ncrs:
        return []
    from ..sy.models import SyUser

    pjts = projects_by_seq(s, {n.pjt_seq for n in ncrs})
    idx = TaskIndex(s, list(pjts))
    units = {u.unit_seq: u for u in s.scalars(select(MfUnit).where(MfUnit.unit_seq.in_({n.unit_seq for n in ncrs if n.unit_seq} or [-1])))}
    mods = {m.module_seq: m for m in s.scalars(select(MfModule).where(MfModule.module_seq.in_({n.module_seq for n in ncrs if n.module_seq} or [-1])))}
    insp = {(i.pjt_seq, i.insp_no): i for i in s.scalars(select(MfInsp).where(MfInsp.pjt_seq.in_(list(pjts)), MfInsp.is_gone.is_(False)))}
    issues, gates = {}, {}
    try:
        from ..gr.models import GrGate, IsIssue
        from ..gr.qutil import issue_label

        issues = {i.issue_seq: i for i in s.scalars(select(IsIssue).where(IsIssue.issue_seq.in_({n.issue_seq for n in ncrs if n.issue_seq} or [-1])))}
        gates = {g.gate_seq: g for g in s.scalars(select(GrGate).where(GrGate.gate_seq.in_({i.blocker_gate_seq for i in issues.values() if i.blocker_gate_seq} or [-1])))}
    except ImportError:
        issue_label = None
    pm_dept = {u.user_seq: u.dept_seq for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({p.pm_user_seq for p in pjts.values() if p.pm_user_seq} or [-1])))}
    over = _overrun_info(s, [n.ncr_seq for n in ncrs])
    out = []
    for n in ncrs:
        t = idx.get(n.task_key)
        if stage_seq is not None and (t is None or idx.stage_of(t) != stage_seq):
            continue
        p = pjts.get(n.pjt_seq)
        u, m = units.get(n.unit_seq), mods.get(n.module_seq)
        ins = insp.get((n.pjt_seq, n.found_insp_no)) if n.found_insp_no else None
        iss = issues.get(n.issue_seq) if n.issue_seq else None
        g = gates.get(iss.blocker_gate_seq) if iss is not None and iss.blocker_gate_seq else None
        row = {
            "ncr_seq": n.ncr_seq, "pjt_seq": n.pjt_seq, "ncr_no": n.ncr_no, "proc_name": n.proc_name, "task_key": n.task_key, "link_src": n.link_src,
            "unit_seq": n.unit_seq, "module_seq": n.module_seq, "disp_kind_cd": n.disp_kind_cd,
            "disp_kind": code_name(n.disp_kind_cd, session=s) if n.disp_kind_cd else None, "status_cd": n.status_cd,
            "status": status_name(s, n.status_cd, n.status_raw), "is_open": bool(n.is_open), "issue_date": n.issue_date, "age_days": age_of(n),
            "content": n.content, "closed_date": n.closed_date, "issue_seq": n.issue_seq, "gr_blocker": bool(n.gr_blocker),
            "action_dept_seq": (t.dept_seq if t is not None and t.dept_seq else (pm_dept.get(p.pm_user_seq) if p else None)),
            # 5.4절 열(받은 값 + PMS가 붙인 값)
            "pjt_no": p.erp_pjt_no if p else None, "pjt_name": p.pjt_name if p else None, "erp_unit_no": u.erp_unit_no if u else None,
            "unit_name": u.unit_name if u else None, "module_no": m.module_no if m else None, "module_name": strip_unit_head(idx.by_seq[m.task_seq].task_name) if m and m.task_seq in idx.by_seq else None,
            "task_label": task_label(t), "task_name": t.task_name if t else None, "insp_judge": code_name(ins.judge_cd, session=s) if ins and ins.judge_cd else (ins.judge_raw if ins else None),
            "target_desc": n.target_desc, "defect_type": n.defect_type, "defect_cause": n.defect_cause, "repair_rev": n.repair_rev, "qty": n.qty,
            "rework_wo_no": n.rework_wo_no, "found_insp_no": n.found_insp_no, "status_raw": n.status_raw, "sec_grade": n.sec_grade, "recv_at": n.recv_at,
            "issue_label": issue_label(iss.issue_no) if iss is not None and issue_label else None,
            "gate_text": f"{g.gate_code} {g.gate_name}" if g is not None else None,
        }
        row.update(over.get(n.ncr_seq) or {"overrun_seq": None, "overrun_days": None, "overrun_status": None, "overrun_by_name": None,
                                           "overrun_reg_on": None, "overrun_count": 0, "overrun_text": None})
        out.append(row)
    return out


def list_ncr(s: Session, *, pjt_seq=None, pjt_seqs=None, status="open", stage_seq=None, task_key=None, unit_seq=None) -> list[dict]:
    return build_rows(s, select_ncrs(s, pjt_seq=pjt_seq, pjt_seqs=pjt_seqs, status=status, task_key=task_key, unit_seq=unit_seq), stage_seq=stage_seq)


# ---------------------------------------------------------------- task_blockers (7.3절 "100% 막기", 9.1절)


def blockers(s: Session, *, task_keys: list[str], include_children: bool = False) -> dict:
    keys = list(dict.fromkeys(k for k in task_keys if k))
    out = {k: {"ncrs": [], "mats": [], "block_100": False} for k in keys}
    if not keys:
        return out
    from ..pj.models import WbTask

    scope: dict[str, list[str]] = {k: [k] for k in keys}  # 돌려줄 키 → 모을 작업 키
    if include_children:
        tasks = list(s.scalars(select(WbTask).where(WbTask.task_key.in_(keys))))
        idx = TaskIndex(s, {t.pjt_seq for t in tasks})
        for t in tasks:
            scope[t.task_key] = idx.subtree_keys(idx.by_seq[t.task_seq])
    all_keys = {x for v in scope.values() for x in v}
    ncrs = list(s.scalars(select(MfNcr).where(MfNcr.task_key.in_(all_keys), MfNcr.is_open.is_(True)).order_by(MfNcr.issue_date, MfNcr.ncr_seq)))
    by_task: dict[str, list[MfNcr]] = {}
    for n in ncrs:
        by_task.setdefault(n.task_key, []).append(n)
    for k, ks in scope.items():
        seen: set[int] = set()
        for tk in ks:
            for n in by_task.get(tk, []):
                if n.ncr_seq in seen:
                    continue
                seen.add(n.ncr_seq)
                out[k]["ncrs"].append({"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "status_cd": n.status_cd, "status": status_name(s, n.status_cd, n.status_raw),
                                       "disp_kind_cd": n.disp_kind_cd, "disp_kind": code_name(n.disp_kind_cd, session=s) if n.disp_kind_cd else None,
                                       "age_days": age_of(n), "task_key": tk})
        out[k]["block_100"] = bool(out[k]["ncrs"])
    # 조달 경고 자재(7.5절): 연결된 조달·소요 작업에 걸린 열린 경고. 100%는 막지 않는다(`block_100`은 NCR만의 값, 7.3절)
    from .mat import mats_by_task

    mats = mats_by_task(s, all_keys)
    for k, ks in scope.items():
        seen_mat: set[int] = set()
        for tk in ks:
            for it in mats.get(tk, []):
                if it["mat_seq"] not in seen_mat:
                    seen_mat.add(it["mat_seq"])
                    out[k]["mats"].append(dict(it))
    return out


# ---------------------------------------------------------------- 권한 (8.3절)


def can_link(s: Session, user_seq: int, pjt_seq: int) -> bool:
    """`MF_LINK`: PM·PL은 늘, 팀원은 검사·시험 STAGE 작업의 담당자일 때만(행 조건, 8.3절)."""
    if not can(s, user_seq, pjt_seq, "MF_LINK"):
        return False
    roles = set(project_access(s, user_seq, pjt_seq)["roles"])
    if roles & {"PM", "PL"}:
        return True
    from ..pj.models import WbStage, WbTaskAssign

    stage = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "검사·시험"))
    if stage is None:
        return False
    idx = TaskIndex(s, [pjt_seq])
    mine = [r for r in s.scalars(select(WbTaskAssign.task_seq).where(WbTaskAssign.user_seq == user_seq))]
    return any(t in idx.by_seq and idx.stage_of(idx.by_seq[t]) == stage for t in mine)


def require_link(s: Session, user_seq: int, pjt_seq: int) -> None:
    if not can_link(s, user_seq, pjt_seq):
        raise Forbidden("NCR를 작업에 연결할 권한이 없습니다(PM·PL, 또는 검사·시험 STAGE 작업의 담당자).")


# ---------------------------------------------------------------- 수동 연결·해제 (5.4절 규칙 4, 7.3절 표 2행)


def link_task(s: Session, *, ncr_seq: int, task_key: str | None, user_seq: int) -> dict:
    """NCR를 작업에 연결(수동)하거나 task_key가 비면 풀어 `미연결`로 둔다. 연결하면 이후 같은 NCR이 다른 작업 키로 와도 유지한다(받은 키는 따로 보관)."""
    n = s.get(MfNcr, ncr_seq)
    if n is None:
        raise NotFound("부적합을 찾을 수 없습니다.")
    require_link(s, user_seq, n.pjt_seq)
    idx = TaskIndex(s, [n.pjt_seq])
    task = None
    if task_key:
        task = idx.get(task_key)
        if task is None:
            raise Invalid("그 프로젝트의 작업이 아닙니다.")
        n.task_key, n.link_src, n.link_by, n.link_at, n.link_dept_seq = task.task_key, "M", user_seq, clock.now(), dept_of(user_seq, session=s)
        if task.unit_seq is not None:
            n.unit_seq = task.unit_seq
    else:
        n.task_key, n.link_src, n.link_by, n.link_at, n.link_dept_seq = None, "N", None, None, None
    mod = idx.module_of(task) if task is not None else None
    n.module_seq = mod.module_seq if mod else None
    s.flush()
    if n.issue_seq and config("MF_NCR_ISSUE_AUTO", True, session=s):
        from pms.modules.gr import services as gr

        from .quality_in import issue_title

        gr.issue_update(s, src_cd="NCR", src_key=str(n.ncr_seq), acted_by=user_seq,
                        changes={"title": issue_title(s, n, task), "task_seq": task.task_seq if task else None})
    return {"ncr_seq": n.ncr_seq, "task_key": n.task_key, "link_src": n.link_src, "module_seq": n.module_seq, "unit_seq": n.unit_seq}
