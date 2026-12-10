"""IF-PMS-10 실적공수 수신 주소 (PMS 06 7.13절, 9.1절): `POST /if/v1/pms/labor-hours`.

서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 하고, 본문 처리는 `rs_receive_labor`(`labor.receive_labor`)다. 프로젝트가 아직 없으면 01
`hold_inbound("프로젝트 없음 번호")`로 보류하고 02가 프로젝트를 만든 직후 `release_hold`로 다시 처리한다.
연동 키는 `프로젝트번호|일자|사원|작업 키|원천`(첫 행 기준). 응답의 `errors[]`는 `{key, level, code, message}`다.
"""

from __future__ import annotations

from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ...sy.services import hold_inbound
from .. import labor
from ..services import rs_receive_labor


@if_endpoint("IF-PMS-10", "/pms/labor-hours", key_of=labor.key_of)
def receive_labor_hours(req: InboundRequest):
    res = rs_receive_labor(req.session, body=req.payload, if_request_id=req.request_id)
    if res.get("result") == "hold":
        return hold_inbound(res["hold_reason"], labor.key_of(req.payload))
    warns = [f"{e['key']}: {e['message']}" for e in res["errors"] if e["level"] == "warn"]
    bad = [e for e in res["errors"] if e["level"] == "error"]
    return InboundResult(processed=res["processed"], errors=res["errors"], warnings=warns + [f"처리하지 못한 행 {len(bad)}건"] * bool(bad),
                         if_key=labor.key_of(req.payload))
