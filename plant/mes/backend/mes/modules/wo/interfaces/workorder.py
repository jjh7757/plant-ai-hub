"""IF-MES-02 작업지시·IF-MES-08 재작업지시 받는 주소 (MES 02 9.3절, 01 9.3절).

| 주소 | 인터페이스 | 받는 처리 | 응답 |
|---|---|---|---|
| `POST /if/v1/mes/work-orders` | IF-MES-02 | `receive.wo_receive` | 200 반영·무시·보류, 409 `result_exists`, 422 `invalid_body`·`key_changed`·`canceled_wo` |
| `POST /if/v1/mes/rework-orders` | IF-MES-08 | `receive.wo_receive_rework` | 200, 422 `invalid_body`·`key_changed`·`canceled_wo`·`ncr_not_found`·`ncr_state` |

연동 키는 작업지시번호(`wo_no`)다. 기록·보류의 키도 같다. 계정 `erp-to-mes`만 부른다(허용 인터페이스, 01 seed).
"""

from __future__ import annotations

from mes.modules.ifm.services import if_endpoint

from ..receive import IF02, IF08, wo_receive, wo_receive_rework


def _key(body):
    return body.get("wo_no") if isinstance(body, dict) else None


if_endpoint(IF02, "/mes/work-orders", key_of=_key)(wo_receive)
if_endpoint(IF08, "/mes/rework-orders", key_of=_key)(wo_receive_rework)
