"""IF-PMS-08 조달·품질 현황 수신 주소 (PMS 05 7.1절, 9.3절): `POST /if/v1/pms/procurement-quality`.

서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 하고 본문 처리는 `mf_receive_pq`다. 본문 `kind`가 `materials`(자재, 연동 키 `MAT:{프로젝트번호}`)와
`quality`(품질, 검사 번호·부적합 번호)를 가른다. 프로젝트가 없으면 01 `hold_inbound("프로젝트 없음 번호")`로 보류하고 02가 프로젝트를 만든 직후 `release_hold`한다.
"""

from __future__ import annotations

from plant_common.integration.inbound import HoldInbound, InboundRequest, InboundResult, if_endpoint

from ..services import mf_receive_pq


def _key(payload) -> str | None:
    if not isinstance(payload, dict) or not payload.get("pjt_no"):
        return None
    if payload.get("kind") == "materials":
        return f"MAT:{payload['pjt_no']}"
    rows = payload.get("rows")
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    return f"{'INSP' if first.get('row_type') == 'insp' else 'NCR'}:{first.get('insp_no') or first.get('ncr_no') or payload['pjt_no']}"


@if_endpoint("IF-PMS-08", "/pms/procurement-quality", key_of=_key)
def receive_pq(req: InboundRequest):
    res = mf_receive_pq(req.session, body=req.payload, if_request_id=req.request_id)
    if isinstance(res, HoldInbound):
        return res
    return InboundResult(processed=res["processed"], skipped=res.get("skipped", 0), errors=res["errors"], warnings=res.get("warnings", []),
                         if_key=_key(req.payload))
