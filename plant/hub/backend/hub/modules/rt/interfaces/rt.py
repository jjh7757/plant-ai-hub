"""허브가 받는 RT 선판독 요청 (AI 09 4.1절, 연동 계약 4.4절).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-26 RT 선판독 요청 | `POST /if/v1/hub/rt/requests` | `mes-to-hub` |

서명 v2·허용 인터페이스(403)·같은 요청 ID(409)·본문 상한·연동 기록은 공용 수신 장식자(`@if_endpoint`)가 한다.
같은 계정의 같은 본문 `request_id`가 다시 오면 건너뛴다(`skipped`). 형식이 틀리면 한 줄이라도 통째로 422. 영상은 받지 않는다(첨부 ID와 해시뿐).
"""

from __future__ import annotations

from typing import Any

from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from .. import services


def _key26(p: Any) -> str | None:
    return str(p.get("request_id"))[:100] if isinstance(p, dict) and isinstance(p.get("request_id"), str) else None


@if_endpoint("IF-AI-26", "/hub/rt/requests", key_of=_key26)
def rt_requests(req: InboundRequest) -> InboundResult:
    return services.receive(req.session, req.account_id, req.payload)
