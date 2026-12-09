"""IF-PMS-06 제작 실적 수신 주소 (PMS 03 7.12절, 9.1절): `POST /if/v1/pms/actuals`.

서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 하고, 본문 처리는 `wk_receive_actuals`다. 프로젝트가 아직 없으면 01 `hold_inbound("프로젝트 없음 번호")`로
보류하고 02가 프로젝트를 만든 직후 `release_hold`로 다시 처리한다. 연동 키는 `프로젝트번호|작업 키|통지 순번`(첫 줄 기준, ERP와 같다).
"""

from __future__ import annotations

from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ...sy.services import hold_inbound
from ..services import wk_receive_actuals


def _key(payload) -> str | None:
    if not isinstance(payload, dict) or not payload.get("erp_pjt_no"):
        return None
    rows = payload.get("rows")
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    return f"{payload['erp_pjt_no']}|{first.get('task_key')}|{first.get('notice_no')}"


@if_endpoint("IF-PMS-06", "/pms/actuals", key_of=_key)
def receive_actuals(req: InboundRequest):
    res = wk_receive_actuals(req.session, body=req.payload, if_request_id=req.request_id)
    if res.get("result") == "hold":
        return hold_inbound(res["hold_reason"], _key(req.payload))
    warns = [f"{w['task_key']}: {w['message']}" for w in res["warnings"]]
    return InboundResult(processed=res["processed"], skipped=res.get("skipped", 0), errors=res["errors"], warnings=warns, if_key=_key(req.payload))
