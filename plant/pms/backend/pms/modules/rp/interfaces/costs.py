"""IF-PMS-07 비용 현황 수신 주소 (PMS 06 7.5절, 9.1절): `POST /if/v1/pms/costs`.

서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 하고, 본문 처리는 `ct_receive_cost`(`cost.receive_cost`)다. 프로젝트가 아직 없으면 01
`hold_inbound("프로젝트 없음 번호")`로 보류하고 02가 프로젝트를 만든 직후 `release_hold`로 다시 처리한다. 연동 키는 `프로젝트번호|연월|예산과목`(첫 행 기준).
응답의 `errors[]`는 `{key, level, code, message}`(`level` `warn`·`error`)이고 `result`는 `ok`다(공용 수신 장식자가 정한다).
"""

from __future__ import annotations

from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ...sy.services import hold_inbound
from .. import cost
from ..services import ct_receive_cost


@if_endpoint("IF-PMS-07", "/pms/costs", key_of=cost.key_of)
def receive_costs(req: InboundRequest):
    res = ct_receive_cost(req.session, body=req.payload, if_request_id=req.request_id)
    if res.get("result") == "hold":
        return hold_inbound(res["hold_reason"], cost.key_of(req.payload))
    warns = [f"{e['key']}: {e['message']}" for e in res["errors"] if e["level"] == "warn"] + list(res.get("notes", []))
    bad = [e for e in res["errors"] if e["level"] == "error"]
    return InboundResult(processed=res["processed"], errors=res["errors"], warnings=warns + [f"처리하지 못한 행 {len(bad)}건"] * bool(bad),
                         if_key=cost.key_of(req.payload))
