"""01 부서 저장·종료가 부르는 코스트센터 처리를 06에 잇는다 (ERP 06 4.5절, 01 5.5절·9.7절).

`sy/org_services.cost_center_process`가 부서를 저장한 같은 트랜잭션에서 등록된 처리 함수를 부른다. 이 파일을 불러오면
(`autodiscover`) 등록되고, 그 뒤로 부서를 저장하면 원천 종류 `부서`의 코스트센터가 생기고 종료하면 사용중지된다.
처리가 예외를 던지면 부서 저장도 되돌아간다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ...sy.org_services import register_cost_center_handler
from .. import services

# 01의 동작 이름 → 06 처리의 동작. 01은 생성·변경·사용중지만 부른다(5.5절)
_ACTIONS = {"생성": "생성", "변경": "변경", "사용중지": "사용중지", "삭제": "삭제"}


@register_cost_center_handler
def handle_dept_cost_center(s: Session, payload: dict[str, Any]) -> Any:
    """01이 넘기는 입력(`source_kind`, `source_key`, `action`, `name`, `biz_unit_seq`, `head_emp_seq`, `dept_seq`)을 06 처리에 옮긴다.

    부서장(`head_emp_seq`)은 책임자, 그 부서(`dept_seq`)는 책임부서다(4.5절 표). 원천이 부서가 아닌 호출은 건드리지 않는다
    (04 워크센터·02 프로젝트는 이 등록 자리를 거치지 않고 `services`를 직접 부른다).
    """
    if payload.get("source_kind") != "부서":
        return None
    kw: dict[str, Any] = {}
    if "name" in payload:
        kw["name"] = payload["name"]
    if "biz_unit_seq" in payload:
        kw["biz_unit_seq"] = payload["biz_unit_seq"]
    if "head_emp_seq" in payload:
        kw["resp_emp_seq"] = payload["head_emp_seq"]
    if "dept_seq" in payload:
        kw["resp_dept_seq"] = payload["dept_seq"]
    return services.cost_center_process(s, source_kind="부서", source_key=payload["source_key"],
                                        action=_ACTIONS[payload["action"]], **kw)
