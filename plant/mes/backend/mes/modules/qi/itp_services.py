"""05 생산계획 ITP — MES 05 7.1절(ITP 만들기와 개정), 5.10절(05-02), 6.2절 `qi_itp`·`qi_itp_act`·`qi_itp_rev`, 4.3절 ITP 상태(5501).

세션 규약은 `mes/core.py` 머리말과 같다(키워드 `session=`, 커밋하지 않는다). 거절은 `plant_common.errors`(`Invalid` 422, `Conflict` 409,
`Forbidden` 403, `NotFound` 404)이고 `code`에 거절 코드를 싣는다. 이 파일은 `mes.core`를 import하지 않는다.

## 만드는 때와 템플릿 (7.1절)

ITP는 **자동으로 만들지 않는다.** 02가 생산계획의 작업지시를 받은 뒤 검사원·품질책임자가 05-02 [신규]로 만든다(`itp_create`). 받은 지 하루가
지나도 확정된 ITP가 없으면 `QI.DAILY`의 `QI-ITP-MISSING`이 뽑는다(`jobs/daily.py`). 템플릿은 생산계획 공정흐름유형의 유효 템플릿(`tpl_for_routing`)이
기본이고, 없으면 [기본값 채우기](`tpl_fill_default`, 01 `md_proc_insp_items`)로 활동을 만든다(이때 `tpl_seq` = 0, 정함).
활동의 공정 코드는 생산계획 공정흐름의 순서(`md_routing_step`)에서 찾아 `proc_seq`·`step_no`를 둔다. 같은 공정이 두 번이면 템플릿 순서대로 앞의
순서부터 짝짓는다. 흐름에 없는 공정이면 `step_no`를 비우고 사람이 고친다(실행 행은 `step_no`가 없으면 `proc_seq`가 같은 작업지시로 만든다, `point_services.expected_runs`).

## 상태 (4.3절, 5501)

```
작성 ─[검토 요청]→ 검토 ─[승인](QI.ITP.APPROVE, 작성자 아님)→ 공인검사원검토 ─[공인검사원 검토 기록]→ (A 포인트가 있으면) 발주처승인대기
     ─[발주처 승인 기록]→ 확정.        검토·공인검사원검토·발주처승인대기 ─[반려]→ 작성(개정이면 개정중)
확정 ─[개정](바뀐 점★)→ 개정중(Rev + 1, 앞 Rev는 유효) → 같은 길 → 확정. 포인트를 올리기만 한 개정은 [승인]에서 바로 확정(7.1절).
단 A 포인트가 하나라도 있는 ITP는 올리기만 한 개정도 `발주처승인대기`를 거친다(5.10절 규칙 ③, 닫는 쪽으로 정함)
```

- 공인검사원 검토는 생략할 수 없다(최초 확정, 포인트를 내리거나 활동을 무효로 한 개정). 서명본(첨부 파일 1개 이상)이 필수다.
- **유효한 ITP**(`itp_effective`) = 한 번이라도 확정된 Rev가 있고 상태가 `폐지`가 아닌 것. 개정 중(개정중·검토·…)에도 앞 Rev가 유효하다.
  확정된 Rev는 `qi_itp_rev.confirmed_at`이 있는 행이다.
- 활동 행은 `작성`·`개정중`에서만 고친다. 진행된 포인트(실행 행이 `미도래`가 아닌 것)가 있는 활동은 지울 수 없고, 포인트는 올리기만
  (R → W → H) 하며 공정·종류·검사항목·막는대상·순서는 바꿀 수 없다(5.10절 규칙 ⑤). 한 번 확정된 ITP의 활동을 지우면 행을 지우지 않고 무효(`is_void`)로 둔다.
- 개정 이력(`qi_itp_rev`): 확정할 때마다 그 Rev 행에 바뀐 점·바뀐 칸(JSON `[{act_no, act_name, field, before, after}]`)·승인자·확정일시를 남긴다.
  개정 중에는 같은 행의 `changes`에 앞 Rev의 활동 사본(`{"base": [...]}`)을 두었다가 확정 때 바뀐 칸 목록으로 바꾼다(정함).
- 확정하면 포인트 실행 행을 맞춘다(`point_services.point_sync`, 7.1절 "포인트 실행 행").
- **개정 중의 판정은 앞 Rev 값으로 한다**(7.1절 "개정 중에도 앞 Rev가 유효"). `effective_acts`가 개정 중(확정된 적이 있고 지금 Rev가 아직 확정되지 않음)에는
  `qi_itp_rev.changes.base`의 앞 Rev 사본으로 활동 목록을 만들어 `hold_check`·`insp_points`·`point_sync`·요청·이동표가 그것을 쓴다. 그래서 개정 중에
  H 칸을 비우거나 H → W로 내리거나 막는대상을 풀거나 활동을 지워도, 새 Rev가 확정될 때까지 앞 Rev의 H가 그대로 막는다. 올리는 변경(W → H, 활동 추가)도
  확정 때 함께 반영된다. 개정 중 지운 활동은 `is_void`만 켜고(미도래 실행 행도 그대로 둔다) 확정 때 `point_sync(reconcile)`가 그 행을 지운다.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Errors, FieldError, Forbidden, Invalid, NotFound

from ..md.models import MdProc, MdRouting, MdRoutingStep
from ..sy.services import grade_level, next_no
from ..wo.models import WoPlan, WoWorkorder
from . import tpl_services as ts
from .common import (
    COL_OF_PARTY, PARTY_COLS, RANK, Actor, cd, files_in, group_users, need, nm, notify, now, pending_group, row, sess, to_date,
)
from .models import QiItp, QiItpAct, QiItpPointRun, QiItpRev, QiItpTpl, QiTrv, QiWitness

EDIT_FUNC, APPROVE_FUNC = "QI.ITP.EDIT", "QI.ITP.APPROVE"
ACT_FIELDS = ts.ACT_FIELDS  # sort_no, act_name, act_kind, proc_cd, insp_item_seq, std_ref, accept_text, hydro_factor, hold_min, ...
POINT_COLS = ts.POINT_COLS
LOCKED_WHEN_RUN = ("sort_no", "act_kind", "proc_cd", "insp_item_seq", "block_target")
EDITABLE = ("작성", "개정중")

__all__ = [
    "itp_of_plan", "itp_effective", "itp_create", "itp_apply_template", "itp_save", "itp_submit", "itp_approve", "itp_reject",
    "itp_ai_review", "itp_owner_approve", "itp_revise", "itp_view", "itp_acts", "plan_steps", "has_a_point",
]


def status_name(itp: QiItp, s: Session) -> str:
    return nm(itp.status, s) or ""


def itp_of_plan(plan_seq: int, s: Session) -> QiItp | None:
    return s.scalars(select(QiItp).where(QiItp.plan_seq == plan_seq)).first()


def confirmed_revs(itp_seq: int, s: Session) -> list[QiItpRev]:
    return list(s.scalars(select(QiItpRev).where(QiItpRev.itp_seq == itp_seq, QiItpRev.confirmed_at.is_not(None))
                          .order_by(QiItpRev.rev_no)))


def itp_effective(itp: QiItp | None, s: Session) -> bool:
    """유효한 ITP: 확정된 Rev가 하나라도 있고 `폐지`가 아니다(개정 중에도 앞 Rev가 유효, 7.1절)."""
    if itp is None or status_name(itp, s) == "폐지":
        return False
    if status_name(itp, s) == "확정":
        return True
    return bool(confirmed_revs(itp.itp_seq, s))


def itp_acts(itp_seq: int, s: Session, *, include_void: bool = False) -> list[QiItpAct]:
    q = select(QiItpAct).where(QiItpAct.itp_seq == itp_seq)
    if not include_void:
        q = q.where(QiItpAct.is_void == False)  # noqa: E712
    return list(s.scalars(q.order_by(QiItpAct.sort_no)))


class ActSnap:
    """앞 Rev 활동 사본(`qi_itp_rev.changes.base` 한 줄)을 `QiItpAct`처럼 읽게 하는 껍데기. 없는 칸은 None."""

    def __init__(self, itp_seq: int, d: dict) -> None:
        self.__dict__.update(d)
        self.itp_seq = itp_seq
        self.is_void = False
        if isinstance(self.__dict__.get("hydro_factor"), str):
            self.hydro_factor = Decimal(self.hydro_factor)

    def __getattr__(self, name: str) -> Any:  # 사본에 없는 칸
        if name.startswith("__"):
            raise AttributeError(name)
        return None


def effective_acts(itp: QiItp, s: Session) -> list[Any]:
    """판정(`hold_check`·`insp_points`·실행 행)에 쓰는 활동 목록(무효 제외, 순서 순). 개정 중이면 앞 Rev의 사본(7.1절), 아니면 지금 활동 행.
    개정 중이라도 사본이 없으면(옛 자료) 지금 활동 행을 쓴다."""
    base = _base(itp, s) if confirmed_revs(itp.itp_seq, s) else None
    if base is None:
        return itp_acts(itp.itp_seq, s)
    return sorted((ActSnap(itp.itp_seq, b) for b in base), key=lambda a: a.sort_no)


def plan_steps(plan: WoPlan, s: Session) -> list[dict]:
    """생산계획 공정흐름의 순서 `[{step_no, proc_seq, proc_cd, proc_name}]`(순서 순, ERP에서 지운 순서 제외)."""
    out = []
    for st, p in s.execute(select(MdRoutingStep, MdProc).join(MdProc, MdProc.proc_seq == MdRoutingStep.proc_seq)
                           .where(MdRoutingStep.routing_seq == plan.routing_seq, MdRoutingStep.erp_deleted == False)  # noqa: E712
                           .order_by(MdRoutingStep.step_no)):
        out.append({"step_no": st.step_no, "proc_seq": p.proc_seq, "proc_cd": p.proc_cd, "proc_name": p.proc_name})
    return out


def _proc_seq(proc_cd: str | None, s: Session) -> int | None:
    if not proc_cd:
        return None
    return s.scalars(select(MdProc.proc_seq).where(MdProc.proc_cd == proc_cd)).first()


def _pair_steps(acts: list[dict], steps: list[dict], s: Session) -> None:
    """활동의 `proc_cd` → `proc_seq`·`step_no`. 같은 공정이 두 번이면 활동 순서대로 앞 순서부터(7.1절)."""
    used: dict[str, int] = {}
    for a in sorted(acts, key=lambda x: x.get("sort_no") or 0):
        pc = a.get("proc_cd")
        a["proc_seq"] = _proc_seq(pc, s)
        a["step_no"] = None
        if not pc:
            continue
        cands = [st for st in steps if st["proc_cd"] == pc]
        if not cands:
            continue
        i = used.get(pc, 0)
        a["step_no"] = cands[min(i, len(cands) - 1)]["step_no"]
        if a.get("act_kind") and nm(a["act_kind"], s) != "보수(발생 시)":
            used[pc] = i + 1


def has_a_point(itp_seq: int, s: Session) -> bool:
    a = cd("5502", "A", s)
    return any(getattr(x, c) == a for x in itp_acts(itp_seq, s) for c in POINT_COLS)


def _get(itp_seq: int, s: Session) -> QiItp:
    itp = s.get(QiItp, itp_seq) if itp_seq else None
    if itp is None:
        raise NotFound("ITP가 없습니다. 다시 조회하십시오.")
    return itp


# ================================================================ 만들기


def _tpl_rows(tpl_seq: int | None, plan: WoPlan, s: Session) -> tuple[int, list[dict]]:
    """(템플릿 키 또는 0, 활동 행 dict들)."""
    routing = s.get(MdRouting, plan.routing_seq)
    rcd = routing.routing_cd if routing else None
    if tpl_seq:
        t = s.get(QiItpTpl, int(tpl_seq))
        if t is None:
            raise NotFound("없는 템플릿입니다.")
        if nm(t.rev_status, s) != "유효":
            raise Conflict("유효한 템플릿 개정만 고를 수 있습니다(5.9절 규칙 ②).", code="tpl_not_valid")
        return t.tpl_seq, [{k: getattr(a, k) for k in ACT_FIELDS} | {"from_tpl_act_seq": a.tpl_act_seq} for a in ts.acts_of(t.tpl_seq, s)]
    found = ts.tpl_for_routing(rcd, session=s) if rcd else None
    if found:
        return found["tpl_seq"], [{k: a[k] for k in ACT_FIELDS} | {"from_tpl_act_seq": a["tpl_act_seq"]} for a in found["acts"]]
    return 0, ts.tpl_fill_default(rcd or "", routing_seq=plan.routing_seq, session=s)  # 7.1절: 템플릿이 없으면 [기본값 채우기](그 생산계획의 공정흐름 개정)


def _add_acts(itp: QiItp, rows: list[dict], plan: WoPlan, s: Session) -> None:
    rows = [dict(r) for r in rows]
    _pair_steps(rows, plan_steps(plan, s), s)
    for r in rows:
        s.add(QiItpAct(itp_seq=itp.itp_seq, sort_no=r["sort_no"], act_name=r["act_name"], act_kind=r["act_kind"], proc_seq=r["proc_seq"],
                       step_no=r["step_no"], insp_item_seq=r.get("insp_item_seq"), std_ref=r.get("std_ref"), accept_text=r.get("accept_text"),
                       hydro_factor=r.get("hydro_factor"), hold_min=r.get("hold_min"), record_form=r.get("record_form"),
                       block_target=r["block_target"], pt_self=r.get("pt_self"), pt_ai=r.get("pt_ai"), pt_owner=r.get("pt_owner"),
                       from_tpl_act_seq=r.get("from_tpl_act_seq"), added_rev=itp.rev_no, is_void=False, remark=r.get("remark")))
    s.flush()


def itp_create(plan_seq: int | str, tpl_seq: int | None = None, *, actor: Actor | None = None, sec_grade: str | None = None,
               remark: str | None = None, session: Session | None = None) -> QiItp:
    """05-02 [신규](생산계획에서): 생산계획 하나에 ITP 하나(`ITP-{생산계획번호}`, 5.10절 규칙 ①). 상태 `작성`, Rev 0.
    `plan_seq`는 키(int) 또는 생산계획번호(str). 이미 있으면 409 `itp_exists`. 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "ITP를 만들")
    if isinstance(plan_seq, str):
        plan = s.scalars(select(WoPlan).where(WoPlan.erp_plan_no == plan_seq.strip()).order_by(WoPlan.plan_seq)).first()
    else:
        plan = s.get(WoPlan, plan_seq) if plan_seq else None
    if plan is None:
        raise NotFound("없는 생산계획입니다.", code="not_found")
    if itp_of_plan(plan.plan_seq, s) is not None:
        raise Conflict(f"이 생산계획의 ITP가 이미 있습니다({itp_of_plan(plan.plan_seq, s).itp_no}).", code="itp_exists")
    grade = sec_grade or plan.sec_grade
    if grade_level(grade, session=s) < grade_level(plan.sec_grade, session=s):
        raise Invalid("ITP의 등급은 생산계획 등급 이상이어야 합니다(7.1절).", [FieldError("head", None, "sec_grade", "생산계획 등급보다 낮습니다.")])
    no = next_no("QI_ITP", None, plan.erp_plan_no, session=s) or f"ITP-{plan.erp_plan_no}"
    tseq, rows = _tpl_rows(tpl_seq, plan, s)
    itp = QiItp(itp_no=no, plan_seq=plan.plan_seq, plant_seq=plan.plant_seq, tpl_seq=tseq, rev_no=0, status=cd("5501", "작성", s),
                item_seq=plan.item_seq, pjt_no=plan.pjt_no, unit_no=plan.unit_no, wbs_key=plan.wbs_key, sec_grade=grade,
                data_origin=plan.data_origin, remark=(remark or "").strip()[:200] or None)
    s.add(itp)
    s.flush()
    _add_acts(itp, rows, plan, s)
    return itp


def itp_apply_template(itp_seq: int, tpl_seq: int | None = None, *, actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[템플릿 적용]: 한 번도 확정되지 않은 `작성` ITP의 활동을 템플릿(없으면 기본값 채우기)으로 바꾼다. 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "템플릿을 적용할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) != "작성" or confirmed_revs(itp.itp_seq, s):
        raise Conflict("확정된 적이 없는 작성 상태의 ITP에만 템플릿을 적용할 수 있습니다. 개정은 활동 행을 고치십시오.", code="bad_state")
    plan = s.get(WoPlan, itp.plan_seq)
    tseq, rows = _tpl_rows(tpl_seq, plan, s)
    for a in itp_acts(itp.itp_seq, s, include_void=True):
        s.delete(a)
    s.flush()
    itp.tpl_seq = tseq
    _add_acts(itp, rows, plan, s)
    return itp


# ================================================================ 활동 저장


def _runs_of(act_seq: int, s: Session) -> list[QiItpPointRun]:
    return list(s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq == act_seq)))


def _progressed(act_seq: int, s: Session) -> bool:
    first = cd("5505", "미도래", s)
    return any(r.status != first for r in _runs_of(act_seq, s))


def _act_view(a: QiItpAct, s: Session) -> dict:
    p = s.get(MdProc, a.proc_seq) if a.proc_seq else None
    d = {k: getattr(a, k) for k in ACT_FIELDS if k != "proc_cd"}
    d.update(act_seq=a.act_seq, proc_cd=p.proc_cd if p else None, proc_seq=a.proc_seq, step_no=a.step_no, is_void=a.is_void,
             added_rev=a.added_rev, from_tpl_act_seq=a.from_tpl_act_seq, std_doc_rev_seq=a.std_doc_rev_seq)
    return d


def _rank(v: str | None, s: Session) -> int:
    return RANK.get(nm(v, s) if v else None, 0)


def _plan_procs(plan: WoPlan, s: Session) -> set[str]:
    return {st["proc_cd"] for st in plan_steps(plan, s)}


def itp_save(itp_seq: int, head: dict | None = None, act_ops: list[dict] | None = None, *, actor: Actor | None = None,
             session: Session | None = None) -> QiItp:
    """05-02 [저장]. `head`: `remark`·`sec_grade`(생산계획 등급 이상). `act_ops`: 활동 행의 바뀐 것 — `_state` `A` | `U`(`act_seq`) | `D`(`act_seq`),
    칸은 템플릿 활동과 같다(`proc_cd` 글). 활동은 `작성`·`개정중`에서만(409 `bad_state`). 규칙은 머리말. 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "ITP를 저장할")
    itp = _get(itp_seq, s)
    st = status_name(itp, s)
    ops = [o for o in (act_ops or []) if o.get("_state") in ("A", "U", "D")]
    head = head or {}
    if ops and st not in EDITABLE:
        raise Conflict(f"'{st}' 상태의 ITP는 활동을 고칠 수 없습니다(작성·개정중만). 확정된 ITP는 [개정]하십시오.", code="bad_state")
    plan = s.get(WoPlan, itp.plan_seq)
    errs = Errors()
    if "sec_grade" in head and head.get("sec_grade") and head["sec_grade"] != itp.sec_grade:
        if st not in EDITABLE:
            raise Conflict("등급은 작성·개정중에만 바꿀 수 있습니다.", code="bad_state")
        if grade_level(head["sec_grade"], session=s) < grade_level(plan.sec_grade, session=s):
            errs.add("head", None, "sec_grade", "ITP의 등급은 생산계획 등급 이상이어야 합니다(7.1절).")
    procs = _plan_procs(plan, s)
    existing = {a.act_seq: a for a in itp_acts(itp.itp_seq, s)}
    final: dict[Any, tuple[int | None, dict]] = {k: (None, _act_view(a, s)) for k, a in existing.items()}
    deletes: list[int] = []
    n_new = 0
    for i, o in enumerate(ops):
        if o["_state"] == "A":
            final[("new", n_new)] = (i, ts._norm_act(o))
            n_new += 1
            continue
        seq = int(o["act_seq"]) if o.get("act_seq") else None
        if seq not in existing:
            errs.add("acts", i, "sort_no", "이미 지워졌거나 없는 활동 행입니다. 다시 조회하십시오.")
            continue
        if o["_state"] == "D":
            if _progressed(seq, s):
                raise Conflict(f"진행된 포인트가 있는 활동은 지울 수 없습니다(순서 {existing[seq].sort_no}).", code="act_progressed")
            final.pop(seq, None)
            deletes.append(seq)
            continue
        old = final[seq][1]
        new = ts._norm_act({**old, **{k: o.get(k) for k in ACT_FIELDS if k in o}})
        if _progressed(seq, s):  # 5.10절 규칙 ⑤: 진행된 행은 포인트를 올리기만
            for k in LOCKED_WHEN_RUN:
                if (new.get(k) or None) != (old.get(k) or None):
                    errs.add("acts", i, k, "진행된 포인트가 있는 활동은 이 칸을 바꿀 수 없습니다.")
            for c in POINT_COLS:
                if new.get(c) != old.get(c) and _rank(new.get(c), s) <= _rank(old.get(c), s):
                    errs.add("acts", i, c, "진행된 포인트는 올리기만(R → W → H) 할 수 있습니다.")
        final[seq] = (i, new)
    seen: dict[int, Any] = {}
    for key, (i, a) in final.items():
        if i is not None:
            ts._check_act(s, a, procs, errs, i)
        no = a.get("sort_no")
        if no is not None:
            if no in seen:
                errs.add("acts", i, "sort_no", f"순서 {no}이(가) 겹칩니다.")
            seen[no] = key
    errs.raise_if_any()
    if "remark" in head:
        itp.remark = (head.get("remark") or "").strip()[:200] or None
    if head.get("sec_grade"):
        itp.sec_grade = head["sec_grade"]
    ever = bool(confirmed_revs(itp.itp_seq, s))
    for seq in deletes:  # 지우기 먼저(순서 맞바꾸기)
        a = existing[seq]
        if ever:  # 개정 중 삭제: 무효로만 둔다. 앞 Rev가 유효하므로 미도래 실행 행은 새 Rev 확정 때(point_sync reconcile) 지운다
            a.is_void = True
            a.sort_no = -a.act_seq  # 무효 행은 순서 번호를 비워 준다(고유 키)
        else:
            for r in _runs_of(seq, s):
                s.delete(r)
            s.delete(a)
    s.flush()
    steps = plan_steps(plan, s)
    changed = [(key, i, a) for key, (i, a) in final.items() if i is not None]
    for _key, _i, a in changed:
        _pair_steps([a], steps, s)
    for key, _i, a in changed:  # 순서를 바꾸는 행은 잠시 음수로(고유 키)
        if not isinstance(key, tuple):
            existing[key].sort_no = -100000 - key
    s.flush()
    for key, _i, a in changed:
        vals = {k: a.get(k) for k in ACT_FIELDS if k != "proc_cd"}
        vals.update(proc_seq=a["proc_seq"], step_no=a["step_no"])
        if isinstance(key, tuple):
            s.add(QiItpAct(itp_seq=itp.itp_seq, added_rev=itp.rev_no, is_void=False, **vals))
        else:
            for k, v in vals.items():
                setattr(existing[key], k, v)
    s.flush()
    return itp


# ================================================================ 확정의 길


def _validate_all(itp: QiItp, s: Session) -> None:
    plan = s.get(WoPlan, itp.plan_seq)
    procs = _plan_procs(plan, s)
    acts = itp_acts(itp.itp_seq, s)
    errs = Errors()
    if not acts:
        errs.add("acts", None, "sort_no", "활동 행이 없습니다.")
    for i, a in enumerate(acts):
        ts._check_act(s, _act_view(a, s), procs, errs, i)
    errs.raise_if_any()


def _cur_rev(itp: QiItp, s: Session) -> QiItpRev | None:
    return s.get(QiItpRev, (itp.itp_seq, itp.rev_no))


def _author(itp: QiItp, s: Session) -> int | None:
    rv = _cur_rev(itp, s)
    if itp.rev_no > 0 and rv is not None:
        return rv.created_by
    return itp.created_by


def itp_submit(itp_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[검토 요청]: `작성`·`개정중` → `검토`. 모든 활동 규칙을 다시 검사한다. `QI-ITP-APPROVE`(품질책임자). 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "검토를 요청할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) not in EDITABLE:
        raise Conflict(f"작성·개정중인 ITP만 검토를 요청할 수 있습니다(지금 {status_name(itp, s)}).", code="bad_state")
    _validate_all(itp, s)
    itp.status = cd("5501", "검토", s)
    s.flush()
    notify("QI-ITP-APPROVE", group_users("QAMGR", itp.plant_seq, s),
           {"plant_seq": itp.plant_seq, "ref_table": "qi_itp", "ref_seq": itp.itp_seq, "sec_grade": itp.sec_grade},
           {"itp_no": itp.itp_no, "rev": itp.rev_no}, f"ITP:{itp.itp_no}:{itp.rev_no}", s=s)
    return itp


def _snapshot(itp_seq: int, s: Session) -> list[dict]:
    out = []
    for a in itp_acts(itp_seq, s):
        d = _act_view(a, s)
        out.append({k: (str(v) if isinstance(v, Decimal) else v) for k, v in d.items()})
    return out


def _base(itp: QiItp, s: Session) -> list[dict] | None:
    rv = _cur_rev(itp, s)
    if rv is None or rv.confirmed_at is not None:
        return None
    try:
        data = json.loads(rv.changes or "{}")
    except ValueError:
        return None
    return data.get("base") if isinstance(data, dict) else None


BLOCK_RANK = {"없음": 0, "이음 단위": 1, "이 공정 시작": 2, "다음 공정 시작": 2}  # 막는대상 순위(작업지시를 막는 것이 높다)


def _has_h(d: dict, s: Session) -> bool:
    h = cd("5502", "H", s)
    return any(d.get(c) == h for c in POINT_COLS)


def _diff(base: list[dict], cur: list[dict], s: Session) -> tuple[list[dict], bool]:
    """(바뀐 칸 목록, 포인트를 내리거나 활동을 무효로 했는지). 포인트 순위 H > W > SW > R·A > 비움, 같은 순위의 다른 구분도 내림으로 본다."""
    by = {b["act_seq"]: b for b in base}
    now_ = {c["act_seq"]: c for c in cur}
    out: list[dict] = []
    down = False
    fields = [k for k in ACT_FIELDS] + ["step_no"]
    for seq, b in by.items():
        c = now_.get(seq)
        if c is None:
            out.append({"act_no": b["sort_no"], "act_name": b["act_name"], "field": "무효", "before": b["act_name"], "after": None})
            down = True
            continue
        for k in fields:
            bv, cv = b.get(k), c.get(k)
            if (str(bv) if bv is not None else None) != (str(cv) if cv is not None else None):
                show = (lambda v: nm(v, s) if k in POINT_COLS or k in ("act_kind", "block_target") else v)
                out.append({"act_no": c["sort_no"], "act_name": c["act_name"], "field": k, "before": show(bv), "after": show(cv)})
                if k in POINT_COLS and _rank(cv, s) <= _rank(bv, s):
                    down = True
                if k == "block_target" and _has_h(b, s) and BLOCK_RANK.get(nm(cv, s) or "", 0) <= BLOCK_RANK.get(nm(bv, s) or "", 0):
                    down = True  # 게이트를 푸는(또는 다른 작업지시로 옮기는) 개정도 내림(5.10절 규칙 ⑤의 취지, 닫는 쪽으로 정함)
    for seq, c in now_.items():
        if seq not in by:
            out.append({"act_no": c["sort_no"], "act_name": c["act_name"], "field": "추가", "before": None, "after": c["act_name"]})
    return out, down


def needs_ai_review(itp: QiItp, s: Session) -> bool:
    """공인검사원 검토가 필요한가: 최초 확정, 또는 포인트를 내리거나 활동을 무효로 한 개정(7.1절)."""
    base = _base(itp, s)
    if itp.rev_no == 0 or base is None:
        return True
    return _diff(base, _snapshot(itp.itp_seq, s), s)[1]


def itp_approve(itp_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[승인](내부 승인): `검토` → `공인검사원검토`(포인트를 올리기만 한 개정이면 바로 확정, 단 A 포인트가 있으면 `발주처승인대기`). 기능 `QI.ITP.APPROVE`, 작성한 사람은 안 됨(403)."""
    s = sess(session)
    need(actor, APPROVE_FUNC, s, "ITP를 승인할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) != "검토":
        raise Conflict(f"'검토' 상태의 ITP만 승인할 수 있습니다(지금 {status_name(itp, s)}).", code="bad_state")
    uid = actor.user_seq if actor else None
    if uid and uid == _author(itp, s):
        raise Forbidden("작성한 사람은 승인할 수 없습니다(8.2절 행 조건).", code="self_approve")
    _validate_all(itp, s)
    itp.int_approved_by, itp.int_approved_at = uid or 0, now()
    if needs_ai_review(itp, s):
        itp.status = cd("5501", "공인검사원검토", s)
        s.flush()
    elif has_a_point(itp.itp_seq, s):  # 5.10절 규칙 ③은 개정에도 걸린다: 올리기만 한 개정도 A 포인트가 있으면 발주처 승인 기록을 거친다(닫는 쪽으로 정함)
        itp.status = cd("5501", "발주처승인대기", s)
        s.flush()
    else:
        _confirm(itp, s)
    return itp


def itp_reject(itp_seq: int, reason: str | None = None, *, actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[반려]: 검토·공인검사원검토·발주처승인대기 → 작성(확정된 적이 있으면 개정중). 기능 `QI.ITP.APPROVE`."""
    s = sess(session)
    need(actor, APPROVE_FUNC, s, "ITP를 반려할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) not in ("검토", "공인검사원검토", "발주처승인대기"):
        raise Conflict(f"검토 중인 ITP만 반려할 수 있습니다(지금 {status_name(itp, s)}).", code="bad_state")
    itp.status = cd("5501", "개정중" if confirmed_revs(itp.itp_seq, s) else "작성", s)
    itp.int_approved_by = itp.int_approved_at = None
    if reason:  # 6.2절 `qi_itp`에 반려 사유 칸이 없다 — 앞 비고는 두고 뒤에 덧붙인다(200자)
        keep = (itp.remark or "").split(" / [반려] ")[0].strip()
        why = f"[반려] {reason.strip()}"[:120]
        itp.remark = f"{keep[:200 - len(why) - 3]} / {why}" if keep else why
    s.flush()
    return itp


def _witness(witness_seq: Any, party: str, s: Session, field: str) -> QiWitness:
    w = s.get(QiWitness, int(witness_seq)) if witness_seq not in (None, "") else None
    if w is None:
        raise Invalid(f"{party}을(를) 외부입회자 명부(05-18)에서 고르십시오.", [FieldError("params", None, field, "필수 항목입니다.")],
                      code="need_witness")
    if nm(w.insp_party, s) != party:
        raise Invalid(f"고른 입회자는 {party}가 아닙니다.", [FieldError("params", None, field, f"{party}가 아닙니다.")], code="bad_value")
    return w


def _signed_group(given: int | None, current: int | None, actor: Actor | None, s: Session) -> int:
    for g in (given, current, pending_group(s, "qi_itp", actor.user_seq if actor else None)):
        if g and files_in(g, s):
            return int(g)
    raise Invalid("서명본을 첨부하십시오(첨부파일관리 탭).", [FieldError("head", None, "attach_group_seq", "서명본이 필요합니다.")],
                  code="need_signed_copy")


def itp_ai_review(itp_seq: int, witness_seq: int, review_at: Any, note: str | None = None, attach_group_seq: int | None = None, *,
                  actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[공인검사원 검토 기록](대리 기록, 7.1절): `공인검사원검토` → (A 포인트가 있으면) `발주처승인대기` / 확정. 검토자 = 외부입회자(공인검사원),
    검토일★, 의견(지정한 hold point 요약), 서명본★. 지정받은 hold point는 먼저 시트의 공인검사원 칸에 반영해 둔다(5.10절 규칙 ②). 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "공인검사원 검토를 기록할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) != "공인검사원검토":
        raise Conflict(f"'공인검사원검토' 상태에서만 기록합니다(지금 {status_name(itp, s)}).", code="bad_state")
    w = _witness(witness_seq, "공인검사원", s, "witness_seq")
    d = to_date(review_at, "검토일", field="review_at", block="params")
    if d is None:
        raise Invalid("검토일은 필수 항목입니다.", [FieldError("params", None, "review_at", "필수 항목입니다.")], code="need_date")
    g = _signed_group(attach_group_seq, itp.ai_attach_group_seq, actor, s)
    from .common import claim

    claim(g, "qi_itp", itp.itp_seq, s)
    itp.ai_review_by, itp.ai_review_at, itp.ai_review_note, itp.ai_attach_group_seq = w.witness_seq, d, (note or "").strip()[:500] or None, g
    if has_a_point(itp.itp_seq, s):
        itp.status = cd("5501", "발주처승인대기", s)
        s.flush()
    else:
        _confirm(itp, s)
    return itp


def itp_owner_approve(itp_seq: int, witness_seq: int, approved_at: Any, attach_group_seq: int | None = None, *,
                      actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[발주처 승인 기록](A 포인트, 7.1절): `발주처승인대기` → 확정. 승인자 = 외부입회자(발주처), 승인일★, 서명본★(공인검사원 검토와 다른 묶음 —
    프로젝트 ITP 승인서를 근거로 첨부해도 된다, 7.20절). 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "발주처 승인을 기록할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) != "발주처승인대기":
        raise Conflict(f"'발주처승인대기' 상태에서만 기록합니다(지금 {status_name(itp, s)}).", code="bad_state")
    w = _witness(witness_seq, "발주처", s, "witness_seq")
    d = to_date(approved_at, "승인일", field="approved_at", block="params")
    if d is None:
        raise Invalid("승인일은 필수 항목입니다.", [FieldError("params", None, "approved_at", "필수 항목입니다.")], code="need_date")
    cur = itp.owner_attach_group_seq if itp.owner_attach_group_seq != itp.ai_attach_group_seq else None
    given = attach_group_seq if attach_group_seq != itp.ai_attach_group_seq else None
    g = _signed_group(given, cur, actor, s)
    from .common import claim

    claim(g, "qi_itp", itp.itp_seq, s)
    itp.owner_approved_by, itp.owner_approved_at, itp.owner_attach_group_seq = w.witness_seq, d, g
    _confirm(itp, s)
    return itp


def _confirm(itp: QiItp, s: Session) -> None:
    """확정: 상태 `확정`, 개정 이력, 무효 행 정리, 포인트 실행 행 맞추기(7.1절), 이동표 행."""
    from . import point_services as ps

    base = _base(itp, s)
    diff = _diff(base, _snapshot(itp.itp_seq, s), s)[0] if base is not None else []
    rv = _cur_rev(itp, s)
    if rv is None:
        rv = QiItpRev(itp_seq=itp.itp_seq, rev_no=itp.rev_no, reason="최초 확정" if itp.rev_no == 0 else "개정", changes="[]")
        s.add(rv)
    rv.changes = json.dumps(diff, ensure_ascii=False, default=str)
    rv.int_approved_by, rv.ai_review_by, rv.owner_approved_by = itp.int_approved_by, itp.ai_review_by, itp.owner_approved_by
    rv.confirmed_at = now()
    rv.attach_group_seq = itp.owner_attach_group_seq or itp.ai_attach_group_seq
    itp.status = cd("5501", "확정", s)
    s.flush()
    ps.point_sync(itp.itp_seq, reconcile=True, session=s)
    if s.get(QiTrv, itp.itp_seq) is None:
        s.add(QiTrv(itp_seq=itp.itp_seq, trv_status="진행"))
        s.flush()


def itp_revise(itp_seq: int, reason: str, *, actor: Actor | None = None, session: Session | None = None) -> QiItp:
    """[개정]: 확정 ITP만(5.10절 규칙 ⑤) → `개정중`, Rev + 1, 바뀐 점★. 앞 Rev는 새 Rev가 확정될 때까지 유효하다. 기능 `QI.ITP.EDIT`."""
    s = sess(session)
    need(actor, EDIT_FUNC, s, "ITP를 개정할")
    itp = _get(itp_seq, s)
    if status_name(itp, s) != "확정":
        raise Conflict("확정된 ITP만 개정할 수 있습니다.", code="bad_state")
    if not (reason or "").strip():
        raise Invalid("바뀐 점을 적으십시오.", [FieldError("params", None, "reason", "필수 항목입니다.")], code="need_reason")
    snap = _snapshot(itp.itp_seq, s)
    itp.rev_no += 1
    itp.status = cd("5501", "개정중", s)
    itp.int_approved_by = itp.int_approved_at = None
    itp.ai_review_by = itp.ai_review_at = itp.ai_review_note = itp.ai_attach_group_seq = None
    itp.owner_approved_by = itp.owner_approved_at = itp.owner_attach_group_seq = None
    s.add(QiItpRev(itp_seq=itp.itp_seq, rev_no=itp.rev_no, reason=reason.strip()[:500],
                   changes=json.dumps({"base": snap}, ensure_ascii=False, default=str)))
    s.flush()
    return itp


# ================================================================ 읽기


def itp_view(itp_seq: int, *, session: Session | None = None) -> dict | None:
    """ITP 머리 + 활동(무효 제외) + 개정 이력. 활동에는 작업지시·막는 작업지시·주체별 진행을 더한다(05-02 시트)."""
    from . import point_services as ps

    s = sess(session)
    itp = s.get(QiItp, itp_seq) if itp_seq else None
    if itp is None:
        return None
    out = row(itp)
    plan = s.get(WoPlan, itp.plan_seq)
    tpl = s.get(QiItpTpl, itp.tpl_seq) if itp.tpl_seq else None
    out.update(status_name=status_name(itp, s), erp_plan_no=plan.erp_plan_no if plan else None, effective=itp_effective(itp, s),
               tpl_cd=tpl.tpl_cd if tpl else None, tpl_rev=tpl.rev_no if tpl else None)
    runs = ps.runs_view(itp.itp_seq, session=s)
    by_act: dict[int, list[dict]] = {}
    for r in runs:
        by_act.setdefault(r["act_seq"], []).append(r)
    acts = []
    for a in itp_acts(itp.itp_seq, s):
        d = _act_view(a, s)
        rs = by_act.get(a.act_seq, [])
        d["wo_nos"] = sorted({r["wo_no"] for r in rs if r.get("wo_no")})
        d["block_wo_nos"] = sorted({r["block_wo_no"] for r in rs if r.get("block_wo_no")})
        for col, party in PARTY_COLS.items():
            st = [r["status_name"] for r in rs if r["insp_party_name"] == party]
            d[f"{col}_run"] = ", ".join(st) if st else None
        acts.append(d)
    out["acts"] = acts
    out["revs"] = [row(r) for r in s.scalars(select(QiItpRev).where(QiItpRev.itp_seq == itp.itp_seq).order_by(QiItpRev.rev_no))]
    out["runs"] = runs
    return out


def plans_without_itp(plant_seqs: list[int], *, session: Session | None = None) -> list[WoPlan]:
    """작업지시가 있는데 ITP가 없는 생산계획(5.10절 조회조건 ☐ITP 없는 생산계획)."""
    s = sess(session)
    have = select(QiItp.plan_seq)
    with_wo = select(WoWorkorder.plan_seq).distinct()
    return list(s.scalars(select(WoPlan).where(WoPlan.plant_seq.in_(plant_seqs or [-1]), WoPlan.plan_seq.in_(with_wo),
                                               WoPlan.plan_seq.not_in(have)).order_by(WoPlan.erp_plan_no)))


def first_wo_recv(plan_seq: int, s: Session) -> datetime | None:
    return s.scalar(select(func.min(WoWorkorder.first_recv_at)).where(WoWorkorder.plan_seq == plan_seq))


__all__ += ["needs_ai_review", "plans_without_itp", "first_wo_recv", "status_name", "confirmed_revs", "COL_OF_PARTY"]
