"""IF-GW-04 처리 결과 회신 받기: `POST /if/v1/gw/approval-results` (그룹웨어 04 7.7절, 9.2절). ERP `sy/appr.py`의 `_reply`가 대기열로 보낸다.

대기열 수신이다(보류하지 않는다). 응답 200 `{result: ok, processed, skipped, held: 0, errors: [], warnings}`.
422 `{code: 본문형식·없는문서·키다름}`, 409 `{code: 완료아님}`. 늦게 온 작은 순번은 `ex_reply`에 `applied_yn` 0으로 남기고 200 `skipped` 1이다.
"""

from __future__ import annotations

from typing import Any

from gw.core import InboundRequest, InboundResult, if_endpoint

from ..results import receive_result


def _if_key(p: Any) -> str | None:
    if not isinstance(p, dict):
        return None
    return p.get("appr_doc_id") or f"{p.get('doc_kind_cd')}|{p.get('erp_doc_no')}|{p.get('appr_round')}"


@if_endpoint("IF-GW-04", "/gw/approval-results", key_of=_if_key)
def ex_receive_result(req: InboundRequest) -> InboundResult:
    return receive_result(req.session, req.request_id, req.payload)
