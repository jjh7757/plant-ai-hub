"""전표 화면이 쓰는 코드도움 (ERP 05 5.15~5.18절).

| 종류 | 대상 | ctx |
|---|---|---|
| `ac_slip_type` | 전표유형(`ac_slip_type`) | `manual_only`: 수기분개 유형만(전표입력의 새 전표), `include_unused`: 사용 중지 포함(조회조건) |
| `ac_slip_unit` | 전표관리단위(01 `da_slip_unit`) | `acc_unit_seq` |
| `ac_cc` | 코스트센터(06 `co_cost_center`, 읽기만) | `include_unused` |
| `ac_cost_item` | 원가항목값(7.3절): 원가항목이 프로젝트면 프로젝트, 호기면 호기, 품목이면 품목 | `cost_item_kind`(3004 코드값 또는 이름) |
| `ac_mgmt_value` | 계정세목 = 그 계정 관리항목1의 값(5.15절 규칙 ②) | `acct_seq` |

06의 코스트센터 코드도움이 생기면 `ac_cc`는 그것으로 바꿔도 된다(이름이 다르면 화면의 `help`만 고친다).
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code, code_name
from plant_common.screen import HelpRequest, codehelp

from erp.lookups import register_lookup

from ...da.models import DaItem, DaSlipUnit
from ..models import AcAccount, AcMgmtItemValue, AcSlipType

register_lookup("ac_slip_type", AcSlipType, "slip_type_seq", "slip_type_name", "slip_type_name")
register_lookup("ac_slip_unit", DaSlipUnit, "slip_unit_seq", "slip_unit_name", "slip_unit_name")


def _register_cc() -> None:
    from ...co.models import CoCostCenter

    register_lookup("ac_cc", CoCostCenter, "cc_seq", "cc_code", "cc_name")


_register_cc()


@codehelp("ac_slip_type", columns=[("ac_slip_type_nm", "전표유형"), ("type_kind_nm", "전표유형종류"), ("journal_method_nm", "전표분개방법")],
          value="ac_slip_type_seq")
def slip_type_help(h: HelpRequest) -> list[dict]:
    q = select(AcSlipType).order_by(AcSlipType.slip_type_seq)
    if not h.ctx.get("include_unused"):
        q = q.where(AcSlipType.use_yn == True)  # noqa: E712
    if h.ctx.get("manual_only"):
        q = q.where(AcSlipType.journal_method == code("3003", "수기분개", session=h.session))
    if h.q:
        q = q.where(AcSlipType.slip_type_name.contains(h.q))
    return [{"ac_slip_type_seq": t.slip_type_seq, "ac_slip_type_cd": t.slip_type_name, "ac_slip_type_nm": t.slip_type_name,
             "type_kind_nm": code_name(t.type_kind), "journal_method_nm": code_name(t.journal_method), "need_appr": bool(t.need_appr)}
            for t in h.session.scalars(q.limit(h.limit))]


@codehelp("ac_slip_unit", columns=[("ac_slip_unit_nm", "전표관리단위")], value="ac_slip_unit_seq")
def slip_unit_help(h: HelpRequest) -> list[dict]:
    q = select(DaSlipUnit).where(DaSlipUnit.use_yn == True).order_by(DaSlipUnit.sort_order, DaSlipUnit.slip_unit_seq)  # noqa: E712
    if h.ctx.get("acc_unit_seq"):
        q = q.where(DaSlipUnit.acc_unit_seq == int(h.ctx["acc_unit_seq"]))
    if h.q:
        q = q.where(DaSlipUnit.slip_unit_name.contains(h.q))
    return [{"ac_slip_unit_seq": u.slip_unit_seq, "ac_slip_unit_cd": u.slip_unit_name, "ac_slip_unit_nm": u.slip_unit_name,
             "acc_unit_seq": u.acc_unit_seq} for u in h.session.scalars(q.limit(h.limit))]


@codehelp("ac_cc", columns=[("ac_cc_cd", "코스트센터코드"), ("ac_cc_nm", "코스트센터")], value="ac_cc_seq")
def cc_help(h: HelpRequest) -> list[dict]:
    from ...co.models import CoCostCenter

    q = select(CoCostCenter).order_by(CoCostCenter.cc_code)
    if not h.ctx.get("include_unused"):
        q = q.where(CoCostCenter.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(CoCostCenter.cc_code.contains(h.q), CoCostCenter.cc_name.contains(h.q)))
    return [{"ac_cc_seq": c.cc_seq, "ac_cc_cd": c.cc_code, "ac_cc_nm": c.cc_name, "src_pjt_seq": c.src_pjt_seq}
            for c in h.session.scalars(q.limit(h.limit))]


def cost_item_kind_name(s, value) -> str | None:
    if not value:
        return None
    v = str(value)
    return code_name(v, session=s) if (len(v) == 7 and v.isdigit()) else v


def cost_item_label(s, kind_cd: str | None, seq: int | None) -> tuple[str | None, str | None]:
    """원가항목값의 (보이는 코드, 이름). 조회 응답의 `cost_item_cd`·`cost_item_nm`."""
    from ...pj.models import PjUnit
    from ...pj.services import current_project

    if not seq:
        return None, None
    kind = cost_item_kind_name(s, kind_cd)
    if kind == "프로젝트":
        p = current_project(s, seq)
        return (p.pjt_no, p.pjt_name) if p else (None, None)
    if kind == "호기":
        u = s.get(PjUnit, seq)
        return (u.unit_no, u.unit_name) if u else (None, None)
    if kind == "품목":
        i = s.get(DaItem, seq)
        return (i.item_no, i.item_name) if i else (None, None)
    return None, None


@codehelp("ac_cost_item", columns=[("ac_cost_item_cd", "원가항목값코드"), ("ac_cost_item_nm", "원가항목값")], value="ac_cost_item_seq")
def cost_item_help(h: HelpRequest) -> list[dict]:
    from ...pj.models import PjProject, PjUnit

    s = h.session
    kind = cost_item_kind_name(s, h.ctx.get("cost_item_kind"))
    ok = [code("7003", n, session=s) for n in ("확정", "완료", "중단")]
    out = []
    if kind == "프로젝트":
        q = select(PjProject).where(PjProject.is_current == True, PjProject.status_cd.in_(ok)).order_by(PjProject.pjt_no)  # noqa: E712
        if h.q:
            q = q.where(or_(PjProject.pjt_no.contains(h.q), PjProject.pjt_name.contains(h.q)))
        out = [{"ac_cost_item_seq": p.pjt_seq, "ac_cost_item_cd": p.pjt_no, "ac_cost_item_nm": p.pjt_name} for p in s.scalars(q.limit(h.limit))]
    elif kind == "호기":
        cur = select(PjProject.pjt_seq).where(PjProject.is_current == True, PjProject.status_cd.in_(ok))  # noqa: E712
        q = select(PjUnit).where(PjUnit.pjt_seq.in_(cur)).order_by(PjUnit.pjt_seq, PjUnit.unit_order)
        if h.q:
            q = q.where(or_(PjUnit.unit_no.contains(h.q), PjUnit.unit_name.contains(h.q)))
        out = [{"ac_cost_item_seq": u.unit_seq, "ac_cost_item_cd": u.unit_no, "ac_cost_item_nm": u.unit_name, "pjt_seq": u.pjt_seq}
               for u in s.scalars(q.limit(h.limit))]
    elif kind == "품목":
        q = select(DaItem).order_by(DaItem.item_no)
        if h.q:
            q = q.where(or_(DaItem.item_no.contains(h.q), DaItem.item_name.contains(h.q)))
        out = [{"ac_cost_item_seq": i.item_seq, "ac_cost_item_cd": i.item_no, "ac_cost_item_nm": i.item_name}
               for i in s.scalars(q.limit(h.limit))]
    return out


@codehelp("ac_mgmt_value", columns=[("ac_mgmt_value_cd", "계정세목코드"), ("ac_mgmt_value_nm", "계정세목")], value="ac_mgmt_value_seq")
def mgmt_value_help(h: HelpRequest) -> list[dict]:
    s = h.session
    acct = s.get(AcAccount, int(h.ctx["acct_seq"])) if h.ctx.get("acct_seq") else None
    if acct is None or not acct.mgmt1_seq:
        return []
    q = (select(AcMgmtItemValue).where(AcMgmtItemValue.mgmt_item_seq == acct.mgmt1_seq, AcMgmtItemValue.use_yn == True)  # noqa: E712
         .order_by(AcMgmtItemValue.sort_no, AcMgmtItemValue.value_seq))
    if h.q:
        q = q.where(or_(AcMgmtItemValue.value_code.contains(h.q), AcMgmtItemValue.value_name.contains(h.q)))
    return [{"ac_mgmt_value_seq": v.value_seq, "ac_mgmt_value_cd": v.value_code, "ac_mgmt_value_nm": v.value_name}
            for v in s.scalars(q.limit(h.limit))]
