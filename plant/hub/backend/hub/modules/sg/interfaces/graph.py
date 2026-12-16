"""허브가 받는 시스템 그래프 (AI 10 5.2절, 연동 계약 4.4절).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-29 시스템 그래프 | `POST /if/v1/hub/ops/graph` | `ops-to-hub` |

서명 v2·허용 인터페이스(403)·같은 요청 ID(409)·본문 상한·연동 기록은 공용 수신 장식자(`@if_endpoint`)가 한다.
본문은 4.4절의 판 문서 그대로다. 모양·크기(1MiB·노드 500·엣지 5,000)·칸 규칙·엣지 양끝이 틀리면 422 `invalid_graph`,
`graph_hash`를 허브가 다시 계산한 값과 다르면 422 `hash_mismatch`. 같은 해시의 판이 이미 있으면 건너뛴다(`skipped`).
받은 판은 `대기`이고(조회 도구는 적용된 판만 쓴다), 응답은 `{processed, skipped, status, active_hash}`다.
새로 받으면 감사 `그래프반입`(해시·원본 해시·노드와 엣지 수), 거절하면 같은 사건에 결과 `거절`이 남는다.
"""

from __future__ import annotations

import logging
from typing import Any

from plant_common.errors import Invalid
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ...au import services as au
from .. import graph as sg

log = logging.getLogger("hub.sg")


def _key29(p: Any) -> str | None:
    h = p.get("graph_hash") if isinstance(p, dict) else None
    return h[:64] if isinstance(h, str) else None


def _refuse(req: InboundRequest, e: Invalid) -> None:
    """거절도 사건으로 남긴다(수신 트랜잭션은 되돌려지므로 따로 쓴다). 기록 실패가 거절을 바꾸지 않는다."""
    p = req.payload if isinstance(req.payload, dict) else {}
    h = p.get("graph_hash") if isinstance(p.get("graph_hash"), str) else ""
    try:
        au.record("그래프반입", actor_kind=au.IF, actor_id=req.account_id, target=f"IF-AI-29 {h[:12] or '-'}", result="거절",
                  detail={"reason": e.code, "message": e.message[:200]})
    except Exception:  # noqa: BLE001
        log.exception("그래프 거절 기록을 쓰지 못했습니다")


@if_endpoint("IF-AI-29", "/hub/ops/graph", key_of=_key29)
def graph(req: InboundRequest) -> InboundResult:
    s = req.session
    try:
        doc = sg.validate(req.payload)
        sg.check_hash(doc)
    except Invalid as e:
        _refuse(req, e)
        raise
    h = doc["graph_hash"]
    cur = sg.active(s)
    old = sg.by_hash(s, h)
    if old is not None:
        return InboundResult(skipped=1, if_key=h[:64], extra={"status": old.status, "active_hash": cur.graph_hash if cur else None})
    row = sg.store(s, doc, req.account_id)
    au.record_after_commit(s, "그래프반입", actor_kind=au.IF, actor_id=req.account_id, target=f"IF-AI-29 {h[:12]}", result="성공",
                           detail={"graph_hash": h, "sources": [x["sha256"] for x in doc["sources"]], "nodes": row.node_count,
                                   "edges": row.edge_count, "demo": doc["demo"]})
    return InboundResult(processed=1, if_key=h[:64], extra={"status": row.status, "active_hash": cur.graph_hash if cur else None})
