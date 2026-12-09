"""코드도움: 검사항목(`insp_item`), 불량유형(`defect_type`), 불량원인(`defect_cause`) (ERP 04 5.2절).

행의 칸 이름 약속은 ERP 01과 같다(`{종류}_seq`, `{종류}_cd`, `{종류}_nm`). 사용 중지 행은 새 입력에 내지 않는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.screen import HelpRequest, codehelp

from ....lookups import register_lookup
from ..models import QcDefectCause, QcDefectType, QcInspItem

register_lookup("insp_item", QcInspItem, "insp_item_seq", "insp_item_cd", "insp_item_name")
register_lookup("defect_type", QcDefectType, "defect_type_seq", "defect_type_cd", "defect_type_name")
register_lookup("defect_cause", QcDefectCause, "defect_cause_seq", "defect_cause_cd", "defect_cause_name")

# `ctx.insp_kind` 이름 → 검사항목의 검사종류 체크 칸
_KIND_FLAG = {"수입검사": QcInspItem.is_incoming, "공정검사": QcInspItem.is_process, "최종검사": QcInspItem.is_final}


@codehelp("insp_item", columns=[("insp_item_cd", "검사항목코드"), ("insp_item_nm", "검사항목명"), ("method", "검사방법")],
          value="insp_item_seq")
def insp_item_help(h: HelpRequest) -> list[dict]:
    """`ctx.insp_kind`(수입검사·공정검사·최종검사)를 주면 그 검사종류가 체크된 항목만 낸다. 공정별검사항목등록(`FrmWQCProcInspItem`)에서
    부르면 기본으로 공정검사다(5.2.2절 "공정검사 체크된 것")."""
    q = select(QcInspItem).order_by(QcInspItem.insp_item_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(QcInspItem.use_yn == True)  # noqa: E712
    flag = _KIND_FLAG.get(str(h.ctx.get("insp_kind") or ("공정검사" if h.program_id == "FrmWQCProcInspItem" else "")))
    if flag is not None:
        q = q.where(flag == True)  # noqa: E712
    if h.q:
        q = q.where(or_(QcInspItem.insp_item_cd.contains(h.q), QcInspItem.insp_item_name.contains(h.q)))
    return [{"insp_item_seq": i.insp_item_seq, "insp_item_cd": i.insp_item_cd, "insp_item_nm": i.insp_item_name,
             "method": i.method} for i in h.session.scalars(q.limit(h.limit))]


@codehelp("defect_type", columns=[("defect_type_cd", "불량유형코드"), ("defect_type_nm", "불량유형명")], value="defect_type_seq")
def defect_type_help(h: HelpRequest) -> list[dict]:
    q = select(QcDefectType).order_by(QcDefectType.defect_type_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(QcDefectType.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(QcDefectType.defect_type_cd.contains(h.q), QcDefectType.defect_type_name.contains(h.q)))
    return [{"defect_type_seq": d.defect_type_seq, "defect_type_cd": d.defect_type_cd, "defect_type_nm": d.defect_type_name}
            for d in h.session.scalars(q.limit(h.limit))]


@codehelp("defect_cause", columns=[("defect_cause_cd", "불량원인코드"), ("defect_cause_nm", "불량원인명")], value="defect_cause_seq")
def defect_cause_help(h: HelpRequest) -> list[dict]:
    q = select(QcDefectCause).order_by(QcDefectCause.defect_cause_cd)
    if not h.ctx.get("include_unused"):
        q = q.where(QcDefectCause.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(or_(QcDefectCause.defect_cause_cd.contains(h.q), QcDefectCause.defect_cause_name.contains(h.q)))
    return [{"defect_cause_seq": d.defect_cause_seq, "defect_cause_cd": d.defect_cause_cd, "defect_cause_nm": d.defect_cause_name}
            for d in h.session.scalars(q.limit(h.limit))]
