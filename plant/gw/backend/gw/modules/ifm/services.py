"""연동(ifm)이 다른 문서에 주는 처리와 화면이 함께 쓰는 도우미 (그룹웨어 01 9.1절 "연동", 7.13·7.14절).

02~04는 `from gw.core import …`로 가져온다. 구현은 이 폴더의 파일에 나뉘어 있다.

| 처리 | 구현 |
|---|---|
| `@if_endpoint(if_no, path, method='POST', sync=False, secret_response=False)` | `inbound.py` |
| `hold_inbound(reason, rows=None)`, `release_hold(reason)`, `InboundRequest`, `InboundResult`, `SyncResult` | `inbound.py`, 이 파일 |
| `if_enqueue(if_no, if_key, payload, src_table, src_seq, sec_grade)`, `if_next_seq`, `if_seq_ok` | `outbound.py` |
| `@if_result_listener(if_no)`, `if_cancel_rest`, `if_dispatch_soon` | `outbound.py` |
| `if_outbound(if_no, path)` 송신 경로 더하기(IF-GW-03은 이미 있다) | `outbound.py` |
| 인증키 발급·재발급·입력·폐기·점검과 재확인 | `keys.py` |

공용 `plant_common.integration`의 `if_endpoint`·`enqueue`·`dispatch_due`는 그룹웨어의 6.9절·7.13절과 맞지 않아(받음 계정의 서명 키 칸,
순번·순서·동기 호출·결과 알림이 없음) 쓰지 않는다. 같은 이름의 그룹웨어 것을 쓴다.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.db import current_session
from plant_common.integration import InboundRequest, InboundResult
from plant_common.integration.iflog import body_for_log, scrub
from plant_common.system import cfg

from .inbound import ENDPOINTS, HoldInbound, SyncResult, build_gw_if_router, hold_inbound, if_endpoint
from .models import IfOutbox
from .outbound import (
    OUTBOUND, DispatchStats, dispatch_due, if_cancel_rest, if_dispatch_soon, if_enqueue, if_next_seq, if_outbound,
    if_result_listener, if_seq_ok,
)

__all__ = [
    "if_endpoint", "if_enqueue", "if_next_seq", "if_seq_ok", "if_result_listener", "if_cancel_rest", "if_dispatch_soon",
    "hold_inbound", "release_hold", "if_outbound", "InboundRequest", "InboundResult", "SyncResult", "HoldInbound",
    "build_gw_if_router", "dispatch_due", "DispatchStats", "ENDPOINTS", "OUTBOUND",
]

# 연동 계약 4.1절의 인터페이스 이름. 작업처리결과모니터링의 즉시·수신 행은 예약명 자리에 이 이름을 보인다(5.20절).
INTERFACE_NAMES = {
    "IF-GW-01": "조직·사원 동기화", "IF-GW-02": "결재상신", "IF-GW-03": "결재 상태 통지", "IF-GW-04": "처리 결과 회신",
    "IF-GW-05": "결재상태 조회",
}


def interface_name(if_no: str | None) -> str:
    return INTERFACE_NAMES.get(if_no or "", if_no or "")


def release_hold(reason: str, *, session: Session | None = None) -> int:
    """그 사유로 보류된 받은 건을 대기로 돌린다(마감·부모 대기가 풀렸을 때). 다음 송신 작업이 받는 처리를 다시 부른다. 돌린 건수."""
    s = session or current_session()
    n = 0
    for r in s.scalars(select(IfOutbox).where(IfOutbox.direction == code("1515", "받음"),
                                              IfOutbox.state == code("1514", "보류"), IfOutbox.hold_reason == reason)):
        r.state, r.next_try_at = code("1514", "대기"), clock.now()
        n += 1
    s.flush()
    return n


# ================================================================ 화면이 같이 쓰는 도우미


def day_range(d_from: date | None, d_to: date | None) -> tuple[datetime | None, datetime | None]:
    """기간 조건 → [시작, 끝) 시각. 끝 날짜의 하루를 모두 포함한다."""
    lo = datetime.combine(d_from, time(0)) if d_from else None
    hi = datetime.combine(d_to, time(0)) + timedelta(days=1) if d_to else None
    return lo, hi


def view_body(body: str | None, is_summary: bool, *, if_no: str | None, if_key: str | None,
              sec_grade: Any = None) -> tuple[Any, bool]:
    """기록·대기열 본문을 화면에 낼 값으로 바꾼다(7.13절 "본문 기록").

    - 이미 요약만 남았으면(`body_is_summary`) 그 요약을 보인다.
    - 요약이 아닌데 등급이 대외비 이상이면 요약으로 바꿔 보인다.
    - 요약이 아닌 본문도 휴대전화·비밀번호·인증키·토큰·작성 화면 주소 칸은 가려서 보인다(`scrub`).
    """
    parsed: Any = None
    if body:
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            parsed = body
    if is_summary:
        return parsed, True
    if cfg().is_secret(sec_grade):
        text, _ = body_for_log(if_no or "", if_key, parsed if parsed is not None else "", sec_grade)
        return json.loads(text), True
    return scrub(parsed), False
