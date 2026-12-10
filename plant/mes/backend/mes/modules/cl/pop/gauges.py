"""계측기 유효 확인 POP 주소 (MES 05 9.3절 `GET /api/v1/pop/cl/gauges/{번호}/valid?d=`, 7.16절, 쓰는 곳 P05-03·P05-04·P05-06 — QR 읽기).

| 주소 | 기능 | 응답 |
|---|---|---|
| `GET /api/v1/pop/cl/gauges/{번호}/valid?d=` | — (조회, 프로그램 `P05-03`) | `gauge_valid`의 결과 그대로: `{valid, gauge_name, calib_date, due_date, cert_no, message, block}` |

- `d`(쓴 날, `YYYY-MM-DD`)를 빼면 서버의 오늘. 형식이 틀리면 422.
- `{번호}`는 계측기번호(QR 값 = 계측기번호, 05-13 라벨). 등록되지 않은 번호도 200이고 `valid`가 거짓, `message` "등록되지 않은 계측기 …"다(읽기만 하고 거절하지 않는다).
- 알림(`CL-BLOCKED`)은 내지 않는다 — 막는 쪽이 저장을 막을 때 낸다(`cl.services.gauge_valid`의 `notify_ctx`).
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from plant_common import clock
from plant_common.screen.values import to_json_value

from ...qi.common import to_date
from ...sy.pop_services import PopCtx, pop_api
from ..services import gauge_valid

router = APIRouter(prefix="/api/v1/pop/cl", tags=["pop-cl"])


@router.get("/gauges/{gauge_no}/valid", summary="계측기 유효 확인 (QR 읽기)")
@pop_api(program="P05-03")
def get_gauge_valid(gauge_no: str, ctx: PopCtx, d: str | None = Query(None)):
    day = to_date(d, "쓴 날", field="d", block="params") if d else None  # 형식이 틀리면 422 bad_value
    return to_json_value(gauge_valid(gauge_no, day or (ctx.now or clock.now()), session=ctx.session))
