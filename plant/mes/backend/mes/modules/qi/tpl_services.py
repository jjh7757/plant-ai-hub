"""05 ITP 템플릿 — MES 05 7.1절(ITP 만들기와 개정 중 템플릿), 5.9절, 6.2절 `qi_itp_tpl`·`qi_itp_tpl_act`, 3.3절 견본, 8.2절 기능 권한.

화면 05-01이 쓰고, 뒤의 ITP 관리(05-02)가 `tpl_for_routing`·`tpl_valid_list`로 유효 템플릿과 활동 행을 가져간다. 세션 규약은 `mes/core.py` 머리말과 같다
(키워드 `session=`, 커밋하지 않는다). 거절은 `plant_common.errors`의 `Invalid`(422)·`Conflict`(409)·`Forbidden`(403)·`NotFound`(404)다.
이 파일은 `mes.core`를 import하지 않는다(순환을 막는다).

## 개정 흐름(개정상태 01 `1510`: 작성·검토·승인·유효·폐지 — 템플릿은 `승인`을 거치지 않고 바로 `유효`)

작성 → [검토 요청] 검토 → [승인](`QI.ITP.APPROVE`, 작성한 사람 아님) 유효 → [개정] 새 Rev 작성(앞 Rev는 계속 유효) → … → 새 Rev 승인 때 앞 Rev가 폐지.
[반려] 검토 → 작성, [폐지] 템플릿코드의 모든 개정이 폐지. **작성이 아닌 개정은 고칠 수 없다**(5.9절 "유효 개정의 수정 금지"). [개정] 때 `바뀐 점`이 필수다(7.1절).
개정해도 이미 만든 생산계획 ITP는 바뀌지 않는다(ITP가 만들 때의 템플릿 행 `tpl_seq`를 기억한다, 5.9절 규칙 ③).

## 활동 행 규칙(5.9절 시트·규칙 ④, 7.1절 활동과 작업지시, 7.2절 막는대상, 3.1절 코드)

| 규칙 | 오류가 나는 칸 |
|---|---|
| 순서(`sort_no`)는 양의 정수, 한 템플릿 안에서 유일 | `sort_no` |
| 활동 이름·활동종류(5503)·막는대상(5504) 필수, 포인트(5502)는 자체·공인검사원·발주처 칸마다 H·W·SW·R·A 또는 비움 | `act_name`·`act_kind`·`block_target`·`pt_*` |
| 공정(`proc_cd`)을 적었으면 템플릿 공정흐름유형 중 하나의 공정 순서에 있어야 한다. 비우면 공정에 매지 않는 활동 | `proc_cd` |
| H 포인트가 있는 활동은 막는대상이 `없음`일 수 없다(5.9절 규칙 ④, 7.2절: H는 작업지시 시작의 문이다) | `block_target` |
| 검사항목은 서류검토·열처리확인·보수(발생 시) 활동만 비울 수 있다(5.9절 "서류검토는 비울 수 있음") | `insp_item_seq` |
| 수압 계수(`hydro_factor`)·최소 유지(`hold_min`)는 수압시험 활동만(6.2절) | `hydro_factor`·`hold_min` |

H는 포기할 수 없다는 규칙(7.2절)은 포인트 실행(`qi_itp_point_run`)의 규칙이라 템플릿에는 없다.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound

from ..md.models import MdInspItem, MdProc, MdRouting, MdRoutingStep
from ..md.services import md_proc_insp_items
from ..sy.services import Who, code, code_name, has_func
from .models import QiItpTpl, QiItpTplAct

EDIT_FUNC, APPROVE_FUNC = "QI.ITP.EDIT", "QI.ITP.APPROVE"
POINT_KINDS = ("H", "W", "SW", "R", "A")
NO_ITEM_KINDS = ("서류검토", "열처리확인", "보수(발생 시)")
HEAD_FIELDS = ("tpl_name", "routing_cds", "code_basis", "change_note", "remark")
ACT_FIELDS = ("sort_no", "act_name", "act_kind", "proc_cd", "insp_item_seq", "std_ref", "accept_text", "hydro_factor", "hold_min",
              "record_form", "block_target", "pt_self", "pt_ai", "pt_owner", "remark")
POINT_COLS = ("pt_self", "pt_ai", "pt_owner")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _user() -> int | None:
    return ctxmod.current().user_seq


def _uid(who: Who, by: int | None) -> int | None:
    if by is not None:
        return by
    return getattr(who, "user_seq", None) if who is not None and not isinstance(who, int) else _user()


def status_name(t: QiItpTpl, s: Session) -> str:
    return code_name(t.rev_status, session=s) or ""


def split_routings(text: str | None) -> list[str]:
    return [x.strip() for x in (text or "").replace(";", ",").split(",") if x.strip()]


def routing_procs(routing_cds: list[str], s: Session) -> tuple[set[str], list[str]]:
    """공정흐름유형들의 공정 코드 합집합과, 없는 유형 코드 목록. 한 유형에 차수가 여럿이면 모든 차수의 공정을 합친다(차수 선택은 02가 한다)."""
    procs: set[str] = set()
    missing: list[str] = []
    for cd in routing_cds:
        rs = list(s.scalars(select(MdRouting).where(MdRouting.routing_cd == cd, MdRouting.use_yn == True)))  # noqa: E712
        if not rs:
            missing.append(cd)
            continue
        for st, pcd in s.execute(select(MdRoutingStep, MdProc.proc_cd).join(MdProc, MdProc.proc_seq == MdRoutingStep.proc_seq)
                                 .where(MdRoutingStep.routing_seq.in_([r.routing_seq for r in rs]), MdRoutingStep.erp_deleted == False)):  # noqa: E712
            procs.add(pcd)
    return procs, missing


# ================================================================ 검사


def _check_head(s: Session, h: dict, errs: Errors) -> set[str]:
    """머리 검사. 돌려주는 것: 템플릿 공정흐름유형들의 공정 코드(활동 검사에 쓴다)."""
    if not (h.get("tpl_name") or "").strip():
        errs.add("head", None, "tpl_name", "템플릿명은 필수 항목입니다.")
    cds = split_routings(h.get("routing_cds"))
    if not cds:
        errs.add("head", None, "routing_cds", "공정흐름유형은 필수 항목입니다.")
        return set()
    if len(", ".join(cds)) > 100:
        errs.add("head", None, "routing_cds", "공정흐름유형이 너무 깁니다(100자).")
    procs, missing = routing_procs(cds, s)
    if missing:
        errs.add("head", None, "routing_cds", f"없는 공정흐름유형입니다: {', '.join(missing)}")
    if len((h.get("change_note") or "")) > 500:
        errs.add("head", None, "change_note", "바뀐 점은 500자까지입니다.")
    return procs


def _check_act(s: Session, a: dict, procs: set[str], errs: Errors, row: int | None, block: str = "acts") -> None:
    try:
        no = int(a.get("sort_no") or 0)
    except (TypeError, ValueError):
        no = 0
    if no <= 0:
        errs.add(block, row, "sort_no", "순서는 1 이상의 정수여야 합니다.")
    if not (a.get("act_name") or "").strip():
        errs.add(block, row, "act_name", "활동 이름은 필수 항목입니다.")
    kind = code_name(a.get("act_kind"), session=s) if a.get("act_kind") else None
    if kind is None or not str(a["act_kind"]).startswith("5503"):
        errs.add(block, row, "act_kind", "활동종류가 올바르지 않습니다.")
        kind = None
    bt = code_name(a.get("block_target"), session=s) if a.get("block_target") else None
    if bt is None or not str(a["block_target"]).startswith("5504"):
        errs.add(block, row, "block_target", "막는대상이 올바르지 않습니다.")
        bt = None
    has_h = False
    for col in POINT_COLS:
        v = a.get(col)
        if v in (None, ""):
            continue
        n = code_name(v, session=s)
        if n not in POINT_KINDS or not str(v).startswith("5502"):
            errs.add(block, row, col, "포인트 구분은 H·W·SW·R·A 중 하나이거나 비워야 합니다.")
        has_h = has_h or n == "H"
    if has_h and bt == "없음":  # 5.9절 규칙 ④
        errs.add(block, row, "block_target", "H 포인트가 있는 활동은 막는대상을 '없음'으로 둘 수 없습니다.")
    pc = (a.get("proc_cd") or "").strip()
    if pc:
        if s.scalars(select(MdProc.proc_seq).where(MdProc.proc_cd == pc)).first() is None:
            errs.add(block, row, "proc_cd", f"없는 공정입니다: {pc}")
        elif procs and pc not in procs:
            errs.add(block, row, "proc_cd", f"공정 {pc}은(는) 이 템플릿의 공정흐름유형에 없습니다.")
    item = s.get(MdInspItem, int(a["insp_item_seq"])) if a.get("insp_item_seq") else None
    if a.get("insp_item_seq") and (item is None or item.erp_deleted):
        errs.add(block, row, "insp_item_seq", "없는 검사항목입니다.")
    elif item is None and kind is not None and kind not in NO_ITEM_KINDS:
        errs.add(block, row, "insp_item_seq", f"{kind} 활동은 검사항목이 필요합니다(서류검토·열처리확인·보수만 비울 수 있습니다).")
    hf, hm = a.get("hydro_factor"), a.get("hold_min")
    if kind is not None and kind != "수압시험":
        if hf not in (None, ""):
            errs.add(block, row, "hydro_factor", "수압 계수는 수압시험 활동에만 넣습니다.")
        if hm not in (None, ""):
            errs.add(block, row, "hold_min", "최소 유지(분)는 수압시험 활동에만 넣습니다.")
    else:
        if hf not in (None, "") and Decimal(str(hf)) <= 0:
            errs.add(block, row, "hydro_factor", "수압 계수는 0보다 커야 합니다.")
        if hm not in (None, "") and int(hm) < 1:
            errs.add(block, row, "hold_min", "최소 유지(분)는 1 이상이어야 합니다.")


def _norm_act(a: dict) -> dict:
    out = {k: a.get(k) for k in ACT_FIELDS}
    for k in ("act_name", "proc_cd", "std_ref", "accept_text", "record_form", "remark"):
        out[k] = (out.get(k) or "").strip() or None
    for k in ("insp_item_seq", "hold_min", "sort_no"):
        out[k] = int(out[k]) if out.get(k) not in (None, "") else None
    out["hydro_factor"] = Decimal(str(out["hydro_factor"])) if out.get("hydro_factor") not in (None, "") else None
    for k in POINT_COLS:
        out[k] = out.get(k) or None
    return out


def _act_dict(a: QiItpTplAct) -> dict:
    return {k: getattr(a, k) for k in ("tpl_act_seq", *ACT_FIELDS)}


def acts_of(tpl_seq: int, s: Session) -> list[QiItpTplAct]:
    return list(s.scalars(select(QiItpTplAct).where(QiItpTplAct.tpl_seq == tpl_seq).order_by(QiItpTplAct.sort_no)))


def validate_all(s: Session, t: QiItpTpl) -> None:
    """검토 요청·승인 때 저장된 템플릿 전체를 다시 검사한다(공정흐름유형이 바뀐 뒤에도 맞는지 포함)."""
    errs = Errors()
    procs = _check_head(s, {"tpl_name": t.tpl_name, "routing_cds": t.routing_cds, "change_note": t.change_note}, errs)
    acts = acts_of(t.tpl_seq, s)
    if not acts:
        errs.add("acts", None, "sort_no", "활동 행이 없습니다.")
    for i, a in enumerate(acts):
        _check_act(s, _act_dict(a), procs, errs, i)
    errs.raise_if_any()


# ================================================================ 저장


def _editable(t: QiItpTpl, s: Session) -> None:
    st = status_name(t, s)
    if st != "작성":
        raise Conflict(f"'{st}' 상태의 템플릿은 고칠 수 없습니다. [개정]으로 새 Rev를 만드십시오." if st == "유효" else
                       f"'{st}' 상태의 템플릿은 고칠 수 없습니다(작성 상태만 고칠 수 있습니다).")


def tpl_save(tpl_seq: int | None, head: dict, act_ops: list[dict] | None = None, *, tpl_cd: str | None = None,
             session: Session | None = None) -> QiItpTpl:
    """템플릿 저장(5.9절). `tpl_seq` 없음 = 새 템플릿(`tpl_cd` 필수, Rev 0, 작성). 있으면 `작성` 개정만 고친다(409).

    `head`: tpl_name·routing_cds·code_basis·change_note·remark. `act_ops`: 활동 행의 바뀐 것 — `_state` `A`(새 행) | `U`(`tpl_act_seq`) | `D`(`tpl_act_seq`),
    칸은 `ACT_FIELDS`. 바뀐 행은 기존 행에 합쳐 전체를 검사한다. 오류 행 번호는 `act_ops`의 순서다(기존 행만의 문제는 `row` 없이 낸다)."""
    s = _s(session)
    ops = [o for o in (act_ops or []) if o.get("_state") in ("A", "U", "D")]
    if tpl_seq:
        t = s.get(QiItpTpl, tpl_seq)
        if t is None:
            raise NotFound("이미 지워졌거나 없는 템플릿입니다. 다시 조회하십시오.")
        _editable(t, s)
        merged_head = {k: head.get(k, getattr(t, k)) for k in HEAD_FIELDS}
    else:
        t = None
        cd = (tpl_cd or "").strip()
        if not cd:
            raise Invalid("템플릿코드는 필수 항목입니다.", [])
        if len(cd) > 20:
            raise Invalid("템플릿코드는 20자까지입니다.", [])
        merged_head = {k: head.get(k) for k in HEAD_FIELDS}
    errs = Errors()
    procs = _check_head(s, merged_head, errs)
    existing = {a.tpl_act_seq: _act_dict(a) for a in acts_of(t.tpl_seq, s)} if t else {}
    final: dict[Any, tuple[int | None, dict]] = {k: (None, v) for k, v in existing.items()}  # 키 → (op 행 번호, 값)
    new_n = 0
    for i, o in enumerate(ops):
        st = o["_state"]
        if st == "A":
            final[("new", new_n)] = (i, _norm_act(o))
            new_n += 1
        else:
            seq = int(o["tpl_act_seq"]) if o.get("tpl_act_seq") else None
            if seq not in existing:
                errs.add("acts", i, "sort_no", "이미 지워졌거나 없는 활동 행입니다. 다시 조회하십시오.")
            elif st == "D":
                final.pop(seq, None)
            else:
                final[seq] = (i, _norm_act({**existing[seq], **{k: o.get(k) for k in ACT_FIELDS if k in o}}))
    seen: dict[int, Any] = {}
    for key, (i, a) in final.items():
        if i is not None:
            _check_act(s, a, procs, errs, i)
        elif a.get("sort_no") is None or a.get("act_name") is None:
            errs.add("acts", None, "sort_no", f"순서 {a.get('sort_no')}의 활동이 올바르지 않습니다.")
        no = a.get("sort_no")
        if no is not None:
            if no in seen:
                errs.add("acts", i, "sort_no", f"순서 {no}이(가) 겹칩니다.")
            seen[no] = key
    errs.raise_if_any()
    if t is None:
        if s.scalars(select(QiItpTpl.tpl_seq).where(QiItpTpl.tpl_cd == cd)).first() is not None:
            raise Conflict(f"이미 있는 템플릿코드입니다: {cd}")
        t = QiItpTpl(tpl_cd=cd, rev_no=0, rev_status=code("1510", "작성", session=s), tpl_name="", routing_cds="")
        s.add(t)
    t.tpl_name = (merged_head["tpl_name"] or "").strip()
    t.routing_cds = ",".join(split_routings(merged_head["routing_cds"]))
    for k in ("code_basis", "change_note", "remark"):
        t.__setattr__(k, (merged_head.get(k) or "").strip() or None)
    s.flush()
    for o in ops:  # 지우기 먼저(순서 번호를 맞바꾸는 저장을 위해), 그다음 고치기·넣기
        if o["_state"] == "D" and o.get("tpl_act_seq") in existing:
            s.delete(s.get(QiItpTplAct, int(o["tpl_act_seq"])))
    s.flush()
    for key, (i, a) in final.items():
        if i is None:
            continue
        if isinstance(key, tuple):
            s.add(QiItpTplAct(tpl_seq=t.tpl_seq, **a))
        else:
            row = s.get(QiItpTplAct, key)
            for k in ACT_FIELDS:
                setattr(row, k, a[k])
        s.flush()
    return t


# ================================================================ 개정 흐름


def tpl_submit(tpl_seq: int, *, session: Session | None = None) -> QiItpTpl:
    """[검토 요청]: `작성` → `검토`. 활동 행이 있어야 하고 모든 규칙을 다시 검사한다. 개정(Rev ≥ 1)은 `바뀐 점`이 필수다(7.1절)."""
    s = _s(session)
    t = s.get(QiItpTpl, tpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _editable(t, s)
    if t.rev_no > 0 and not (t.change_note or "").strip():
        raise Invalid("개정은 바뀐 점을 적어야 검토를 요청할 수 있습니다.", [])
    validate_all(s, t)
    t.rev_status = code("1510", "검토", session=s)
    s.flush()
    return t


def _need_func(who: Who, func: str, s: Session, what: str) -> None:
    if who is not None and not has_func(who, func, session=s):
        raise Forbidden(f"{what} 권한({func})이 없습니다.")


def tpl_reject(tpl_seq: int, who: Who = None, *, session: Session | None = None) -> QiItpTpl:
    """[반려]: `검토` → `작성`(5.9절·4.3절). 기능 `QI.ITP.APPROVE`."""
    s = _s(session)
    t = s.get(QiItpTpl, tpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _need_func(who, APPROVE_FUNC, s, "반려")
    if status_name(t, s) != "검토":
        raise Conflict(f"'검토' 상태의 템플릿만 반려할 수 있습니다(지금 {status_name(t, s)}).")
    t.rev_status = code("1510", "작성", session=s)
    s.flush()
    return t


def tpl_approve(tpl_seq: int, who: Who = None, *, by: int | None = None, session: Session | None = None) -> QiItpTpl:
    """[승인]: `검토` → `유효`. 기능 `QI.ITP.APPROVE`, 작성한 사람은 승인하지 못한다(403, 5.9절 규칙 ①·8.2절 행 조건).
    같은 템플릿코드의 앞 유효 개정은 같은 트랜잭션에서 `폐지`한다. 활동 규칙을 다시 검사한다."""
    s = _s(session)
    t = s.get(QiItpTpl, tpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _need_func(who, APPROVE_FUNC, s, "승인")
    if status_name(t, s) != "검토":
        raise Conflict(f"'검토' 상태의 템플릿만 승인할 수 있습니다(지금 {status_name(t, s)}).")
    user = _uid(who, by)
    if user and user == t.created_by:
        raise Forbidden("작성한 사람은 승인할 수 없습니다.")
    validate_all(s, t)
    valid, dead = code("1510", "유효", session=s), code("1510", "폐지", session=s)
    for old in s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == t.tpl_cd, QiItpTpl.rev_status == valid, QiItpTpl.tpl_seq != t.tpl_seq)):
        old.rev_status = dead
    t.rev_status = valid
    t.approved_by, t.approved_at = user or 0, clock.now()
    s.flush()
    return t


def tpl_revise(tpl_seq: int, change_note: str, *, session: Session | None = None) -> QiItpTpl:
    """[개정]: 유효 개정에서 새 Rev(앞 Rev + 1, `작성`)를 만들고 활동 행을 복사한다. 앞 Rev는 새 Rev가 승인될 때까지 유효하다.
    `바뀐 점` 필수(422). 유효가 아닌 개정(409)이나 진행 중인 개정(작성·검토)이 이미 있으면(409) 만들 수 없다."""
    s = _s(session)
    src = s.get(QiItpTpl, tpl_seq)
    if src is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    if status_name(src, s) != "유효":
        raise Conflict("유효한 개정에서만 새 Rev를 만들 수 있습니다.")
    if not (change_note or "").strip():
        raise Invalid("바뀐 점을 적으십시오.", [])
    live = [code("1510", n, session=s) for n in ("작성", "검토", "승인")]
    if s.scalars(select(QiItpTpl.tpl_seq).where(QiItpTpl.tpl_cd == src.tpl_cd, QiItpTpl.rev_status.in_(live))).first() is not None:
        raise Conflict("진행 중인 개정이 있습니다. 끝낸 뒤 새 Rev를 만드십시오.")
    top = max(s.scalars(select(QiItpTpl.rev_no).where(QiItpTpl.tpl_cd == src.tpl_cd)))
    new = QiItpTpl(tpl_cd=src.tpl_cd, tpl_name=src.tpl_name, rev_no=top + 1, routing_cds=src.routing_cds, code_basis=src.code_basis,
                   rev_status=code("1510", "작성", session=s), change_note=change_note.strip()[:500], remark=src.remark)
    s.add(new)
    s.flush()
    _copy_acts(s, src.tpl_seq, new.tpl_seq)
    return new


def _copy_acts(s: Session, src_seq: int, dst_seq: int) -> None:
    for a in acts_of(src_seq, s):
        s.add(QiItpTplAct(tpl_seq=dst_seq, **{k: getattr(a, k) for k in ACT_FIELDS}))
    s.flush()


def tpl_copy(tpl_seq: int, new_cd: str, new_name: str | None = None, *, session: Session | None = None) -> QiItpTpl:
    """[복사]: 활동 행까지 새 템플릿코드의 Rev 0(`작성`)으로 복사한다. 이미 있는 코드는 409."""
    s = _s(session)
    src = s.get(QiItpTpl, tpl_seq)
    if src is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    cd = (new_cd or "").strip()
    if not cd or len(cd) > 20:
        raise Invalid("새 템플릿코드를 20자 이내로 넣으십시오.", [])
    if s.scalars(select(QiItpTpl.tpl_seq).where(QiItpTpl.tpl_cd == cd)).first() is not None:
        raise Conflict(f"이미 있는 템플릿코드입니다: {cd}")
    new = QiItpTpl(tpl_cd=cd, tpl_name=(new_name or src.tpl_name).strip(), rev_no=0, routing_cds=src.routing_cds, code_basis=src.code_basis,
                   rev_status=code("1510", "작성", session=s), remark=src.remark)
    s.add(new)
    s.flush()
    _copy_acts(s, src.tpl_seq, new.tpl_seq)
    return new


def tpl_obsolete(tpl_seq: int, who: Who = None, *, session: Session | None = None) -> int:
    """[폐지]: 그 템플릿코드의 모든 개정을 `폐지`로. 유효 개정이 없으면(409) 할 수 없다. 이미 만든 생산계획 ITP는 그대로다. 폐지한 개정 수."""
    s = _s(session)
    t = s.get(QiItpTpl, tpl_seq)
    if t is None:
        raise NotFound("없는 템플릿입니다. 다시 조회하십시오.")
    _need_func(who, APPROVE_FUNC, s, "폐지")
    valid, dead = code("1510", "유효", session=s), code("1510", "폐지", session=s)
    revs = list(s.scalars(select(QiItpTpl).where(QiItpTpl.tpl_cd == t.tpl_cd)))
    if not any(r.rev_status == valid for r in revs):
        raise Conflict("유효한 개정이 없는 템플릿은 폐지할 수 없습니다.")
    n = 0
    for r in revs:
        if r.rev_status != dead:
            r.rev_status = dead
            n += 1
    s.flush()
    return n


# ================================================================ 기본값 채우기 (5.9절 아래 탭)


def tpl_fill_default(routing_cds: str | list[str], *, start: int = 10, step: int = 10, routing_seq: int | None = None,
                     session: Session | None = None) -> list[dict]:
    """[기본값 채우기]: 공정흐름유형의 공정 순서대로 01 `md_proc_insp_items`(공정별검사항목)의 검사항목마다 활동 행을 만든다. 저장하지 않는다.

    같은 공정의 같은 검사항목은 한 행으로 합치고 검사주체(자체·공인검사원·발주처)의 입회구분(H·W·SW·R)을 그 주체 칸의 포인트로 옮긴다(입회구분이 없으면 칸을 비운다).
    활동종류(정함): 방법이 RT·UT·MT·PT면 비파괴검사, 검사항목이 수압이면 수압시험, 최종검사 항목이 마지막 공정(`is_last_default`)에 있으면 최종검사, 그 밖은 공정검사.
    막는대상(정함): H가 있으면 `다음 공정 시작`, 없으면 `없음`(사람이 고친다). 반환: `ACT_FIELDS` 키의 dict 목록(순서 10씩).
    `routing_seq`(생산계획 ITP를 만들 때): 그 생산계획의 공정흐름 개정(`wo_plan.routing_seq`)을 쓴다 — 코드가 같은 공정흐름의 **최신 개정**이 아니다(개정이 다르면
    공정 목록이 생산계획의 작업지시 순서와 어긋난다). 템플릿 화면의 [기본값 채우기]처럼 개정을 모를 때는 코드마다 최신 개정."""
    s = _s(session)
    cds = split_routings(routing_cds) if isinstance(routing_cds, str) else list(routing_cds)
    col_of = {"자체": "pt_self", "공인검사원": "pt_ai", "발주처": "pt_owner"}
    out: list[dict] = []
    seen_proc: set[str] = set()
    no = start
    pinned = s.get(MdRouting, routing_seq) if routing_seq else None
    for cd in cds:
        r = pinned if (pinned is not None and pinned.routing_cd == cd) else s.scalars(
            select(MdRouting).where(MdRouting.routing_cd == cd, MdRouting.use_yn == True).order_by(MdRouting.routing_rev.desc())).first()  # noqa: E712
        if r is None:
            continue
        for st, proc in s.execute(select(MdRoutingStep, MdProc).join(MdProc, MdProc.proc_seq == MdRoutingStep.proc_seq)
                                  .where(MdRoutingStep.routing_seq == r.routing_seq, MdRoutingStep.erp_deleted == False)  # noqa: E712
                                  .order_by(MdRoutingStep.step_no)):
            if proc.proc_cd in seen_proc:
                continue
            seen_proc.add(proc.proc_cd)
            by_item: dict[int, dict] = {}
            for pi in md_proc_insp_items(proc.proc_seq, session=s):
                it: MdInspItem = pi["insp_item"]
                row = by_item.get(it.insp_item_seq)
                if row is None:
                    if it.method in ("RT", "UT", "MT", "PT"):
                        kind = "비파괴검사"
                    elif "수압" in (it.method or "") or "수압" in it.insp_item_name:
                        kind = "수압시험"
                    elif it.is_final and proc.is_last_default:
                        kind = "최종검사"
                    else:
                        kind = "공정검사"
                    row = {k: None for k in ACT_FIELDS}
                    row.update(act_name=it.insp_item_name, act_kind=code("5503", kind, session=s), proc_cd=proc.proc_cd,
                               insp_item_seq=it.insp_item_seq, block_target=code("5504", "없음", session=s))
                    by_item[it.insp_item_seq] = row
                kind_name = pi["insp_party_name"]
                if kind_name in col_of and pi.get("witness_name") in POINT_KINDS:
                    row[col_of[kind_name]] = code("5502", pi["witness_name"], session=s)
            for row in by_item.values():
                if any(row[c] and code_name(row[c], session=s) == "H" for c in POINT_COLS):
                    row["block_target"] = code("5504", "다음 공정 시작", session=s)
                row["sort_no"] = no
                no += step
                out.append(row)
    return out


# ================================================================ 읽기 (05-02가 쓴다)


def tpl_get(tpl_seq: int, *, session: Session | None = None) -> dict | None:
    """템플릿 머리 + 활동 행(순서 순). 없으면 None. 활동 행은 `act_kind_name`·`block_target_name`·`pt_*_name`·`insp_item_cd`를 더 가진다."""
    s = _s(session)
    t = s.get(QiItpTpl, tpl_seq)
    if t is None:
        return None
    return _view(t, s)


def _view(t: QiItpTpl, s: Session) -> dict:
    items = {i.insp_item_seq: i for i in s.scalars(select(MdInspItem))}
    acts = []
    for a in acts_of(t.tpl_seq, s):
        d = _act_dict(a)
        d.update(act_kind_name=code_name(a.act_kind, session=s), block_target_name=code_name(a.block_target, session=s),
                 pt_self_name=code_name(a.pt_self, session=s) if a.pt_self else None,
                 pt_ai_name=code_name(a.pt_ai, session=s) if a.pt_ai else None,
                 pt_owner_name=code_name(a.pt_owner, session=s) if a.pt_owner else None,
                 insp_item_cd=items[a.insp_item_seq].insp_item_cd if a.insp_item_seq in items else None)
        acts.append(d)
    return {"tpl_seq": t.tpl_seq, "tpl_cd": t.tpl_cd, "tpl_name": t.tpl_name, "rev_no": t.rev_no, "routing_cds": split_routings(t.routing_cds),
            "code_basis": t.code_basis, "rev_status": t.rev_status, "rev_status_name": status_name(t, s), "change_note": t.change_note,
            "approved_by": t.approved_by, "approved_at": t.approved_at, "acts": acts}


def tpl_valid_list(routing_cd: str | None = None, *, session: Session | None = None) -> list[dict]:
    """유효(5.9절 규칙 ②: 05-02에서 고를 수 있는 것) 템플릿 머리 목록(활동 행 없음). `routing_cd`가 있으면 그 공정흐름유형을 가진 것만. 템플릿코드 순."""
    s = _s(session)
    q = select(QiItpTpl).where(QiItpTpl.rev_status == code("1510", "유효", session=s)).order_by(QiItpTpl.tpl_cd)
    out = []
    for t in s.scalars(q):
        cds = split_routings(t.routing_cds)
        if routing_cd and routing_cd not in cds:
            continue
        out.append({"tpl_seq": t.tpl_seq, "tpl_cd": t.tpl_cd, "tpl_name": t.tpl_name, "rev_no": t.rev_no, "routing_cds": cds,
                    "code_basis": t.code_basis, "approved_at": t.approved_at})
    return out


def tpl_for_routing(routing_cd: str, at: date | datetime | None = None, *, session: Session | None = None) -> dict | None:
    """그 공정흐름유형의 유효 템플릿과 활동 행(7.1절 "템플릿 고르기"). 없으면 None(그러면 [기본값 채우기]로 시작한다).

    `at`이 없으면 지금 `유효`인 개정, 있으면 그날 유효했던 개정(승인일 ≤ 그날인 가장 높은 Rev. 승인일이 없는 견본은 처음부터 유효였던 것으로 본다.
    폐지로 끝난 템플릿은 폐지한 날 — 마지막 수정일 — 부터 없는 것으로 본다. 정함). 같은 유형을 가진 템플릿이 여럿이면 템플릿코드가 앞선 것 하나.
    반환: `tpl_get`과 같은 dict."""
    s = _s(session)
    cd = (routing_cd or "").strip()
    if not cd:
        return None
    if at is None:
        found = tpl_valid_list(cd, session=s)
        return _view(s.get(QiItpTpl, found[0]["tpl_seq"]), s) if found else None
    day = at.date() if isinstance(at, datetime) else at
    dead = code("1510", "폐지", session=s)
    valid = code("1510", "유효", session=s)
    by_cd: dict[str, list[QiItpTpl]] = {}
    for t in s.scalars(select(QiItpTpl).where(QiItpTpl.rev_status.in_([valid, dead])).order_by(QiItpTpl.tpl_cd, QiItpTpl.rev_no)):
        if cd in split_routings(t.routing_cds):
            by_cd.setdefault(t.tpl_cd, []).append(t)
    for tcd in sorted(by_cd):
        revs = by_cd[tcd]
        eff = [r for r in revs if r.approved_at is None or r.approved_at.date() <= day]
        if not eff:
            continue
        best = eff[-1]
        if best.rev_status == dead and best is revs[-1]:  # 더 새 개정 없이 폐지로 끝났다
            if best.updated_at is not None and best.updated_at.date() <= day:
                continue
        return _view(best, s)
    return None
