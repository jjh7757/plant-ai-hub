"""코드도움 `mat`(05-14의 조달 선택). **자리만 둔다**: 조달 자재(`mf_mat`) 수신·`list_mat`을 만드는 다음 묶음(조달·납기)이 `rows`를 채운다.

채울 때: `ctx`는 `ncr`과 같다(`pjt_seq`, `task_key`, `scope`, `alert_only` 기본 참). 칸 `mat_seq`, `mat_cd`(품번), `mat_nm`(품명), 열 5.14절(품명(품번) · 호기 · 진행 단계 ·
최초/현재 납품예정일 · 지연 일수(ERP) · 제작 영향 일수 · 경고 · 최근 발주번호), 표시 문구 `고압 헤더 가공품 납품예정 01-22`.
"""

from __future__ import annotations

from plant_common.screen import HelpRequest, codehelp

from .... import lookups
from ..models import MfMat

lookups.register_lookup("mat", MfMat, "mat_seq", "item_no", "item_name")


@codehelp("mat", columns=[("mat_nm", "품명"), ("mat_cd", "품번"), ("erp_unit_no", "호기"), ("stage", "진행 단계"), ("orig_due_date", "최초 납품예정일"),
                          ("cur_due_date", "현재 납품예정일"), ("erp_delay_days", "지연 일수(ERP)"), ("alert_days", "제작 영향 일수"), ("alert_kind", "경고"),
                          ("last_po_no", "최근 발주번호")], value="mat_seq")
def mat_help(h: HelpRequest) -> list[dict]:
    return []
