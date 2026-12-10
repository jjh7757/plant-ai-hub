"""05 부적합 화면의 코드도움: 불량유형 `defect_type`·불량원인 `defect_cause`(01 `md_defect_type`·`md_defect_cause`, ERP 기준정보).
행은 `{종류}_seq`·`{종류}_cd`·`{종류}_nm`(화면 정의 규격 2.5절, `mes.lookups`와 같은 이름). 불량유형은 사용 중인 것만."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ...md.models import MdDefectCause, MdDefectType

if "defect_type" not in lookups.LOOKUPS:
    lookups.register_lookup("defect_type", MdDefectType, "defect_type_seq", "defect_type_cd", "defect_type_name")
if "defect_cause" not in lookups.LOOKUPS:
    lookups.register_lookup("defect_cause", MdDefectCause, "defect_cause_seq", "defect_cause_cd", "defect_cause_name")


@codehelp("defect_type", columns=[("defect_type_cd", "불량유형코드"), ("defect_type_nm", "불량유형")], value="defect_type_seq")
def defect_type_help(h: HelpRequest) -> list[dict]:
    q = select(MdDefectType).where(MdDefectType.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(MdDefectType.defect_type_cd.contains(h.q) | MdDefectType.defect_type_name.contains(h.q))
    return [{"defect_type_seq": d.defect_type_seq, "defect_type_cd": d.defect_type_cd, "defect_type_nm": d.defect_type_name}
            for d in h.session.scalars(q.order_by(MdDefectType.defect_type_cd).limit(h.limit))]


@codehelp("defect_cause", columns=[("defect_cause_cd", "불량원인코드"), ("defect_cause_nm", "불량원인")], value="defect_cause_seq")
def defect_cause_help(h: HelpRequest) -> list[dict]:
    q = select(MdDefectCause)
    if h.q:
        q = q.where(MdDefectCause.defect_cause_cd.contains(h.q) | MdDefectCause.defect_cause_name.contains(h.q))
    return [{"defect_cause_seq": d.defect_cause_seq, "defect_cause_cd": d.defect_cause_cd, "defect_cause_nm": d.defect_cause_name}
            for d in h.session.scalars(q.order_by(MdDefectCause.defect_cause_cd).limit(h.limit))]
