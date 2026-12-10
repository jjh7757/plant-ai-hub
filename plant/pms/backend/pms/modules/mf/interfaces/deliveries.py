"""IF-PMS-09 납품 실적 수신 주소 (PMS 05 7.6절, 9.3절): `POST /if/v1/pms/deliveries`.

서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 하고 본문 처리는 `mf_receive_delivery`(`delivery_in.py`)다. 프로젝트가 없으면 01 `hold_inbound`로 보류하고
02가 프로젝트를 만든 직후 `release_hold`한다. 본문 키는 ERP가 아직 구현하지 않아 PMS가 정했다(`delivery_in.py` 머리 주석, `plant/pms/연동-요청.md`).
"""

from __future__ import annotations

from plant_common.integration.inbound import HoldInbound, InboundRequest, InboundResult, if_endpoint

from ..services import mf_receive_delivery


def _key(payload) -> str | None:
    if not isinstance(payload, dict):
        return None
    rows = payload.get("rows")
    first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else {}
    if not first and payload.get("inv_no"):  # ERP의 모양: 행 하나가 본문이다. 연동 키 = 거래명세서번호-행-구분 순번
        return f"{payload.get('inv_no')}-{payload.get('inv_serl')}-{payload.get('seq_no')}"
    return f"SHIP:{first.get('inv_no') or payload.get('erp_pjt_no') or payload.get('pjt_no')}"


@if_endpoint("IF-PMS-09", "/pms/deliveries", key_of=_key)
def receive_delivery(req: InboundRequest):
    res = mf_receive_delivery(req.session, body=req.payload, if_request_id=req.request_id)
    if isinstance(res, HoldInbound):
        return res
    return InboundResult(processed=res["processed"], skipped=res.get("skipped", 0), errors=res["errors"], warnings=res.get("warnings", []), if_key=_key(req.payload))
