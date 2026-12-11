"""네 시스템 부르기: 읽기 계정(`hub-to-{sys}`)만, 계정 ID로 고른다 (AI 00 4절, 02 1절).

- 상대 시스템 이름으로 고르는 공용 `send_account_for`는 쓰지 않는다. 한 시스템에 허브 계정이 둘(`hub-to-*`, `hubx-to-*`)이라
  어느 것이 나올지 정해지지 않기 때문이다.
- 실행 계정(`hubx-to-*`)은 여기서 부를 수 없다. 그 서명 키는 `HUB_EXEC_ENC_KEY`로 묶여 있어 서버의 `HUB_ENC_KEY`로는 풀리지도
  않지만(키 분리), 코드에서도 한 번 더 막는다.
- 대기열 없는 동기 호출이다. 보낸 기록(`if_log`)은 부른 쪽 트랜잭션이 끝난 뒤 따로 쓴다(`write_if_log_later`).
- 시험은 공용 `client.set_transport(httpx.MockTransport(...))`로 가짜 응답을 끼운다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.integration import accounts
from plant_common.integration.client import IfClient, IfResponse
from plant_common.integration.iflog import result_value, write_if_log_later

from ...system import SYSTEMS

READ_PREFIX = "hub-to-"
EXEC_PREFIX = "hubx-to-"
TIMEOUT_SEC = 15.0


class PeerUnavailable(Exception):
    def __init__(self, account_id: str, reason: str):
        super().__init__(reason)
        self.account_id = account_id
        self.reason = reason


def read_account_id(system: str) -> str:
    if system not in SYSTEMS:
        raise ValueError(f"모르는 시스템: {system}")
    return READ_PREFIX + system


def call(s: Session, account_id: str, if_no: str, method: str, path: str, *, params: dict | None = None,
         payload: Any = None, if_key: str | None = None) -> IfResponse:
    """계정 ID로 서명(v2)해 부른다. 계정이 없거나 쓸 수 없으면 `PeerUnavailable`(기록에도 남긴다)."""
    if account_id.startswith(EXEC_PREFIX):
        raise PermissionError("실행 계정(hubx-to-*)은 허브 서버에서 부를 수 없습니다(승인 실행기만, 01 5.3절).")
    started = clock.now_ms()
    a = accounts.find_account(s, account_id, "보냄")
    send = accounts.direction_code("보냄")
    base = dict(direction=send, if_no=if_no, if_key=(if_key or path)[:100], account_id=account_id, started_at=started)
    if a is None or not accounts.is_usable(a) or not a.base_url:
        reason = "보냄 계정이 없거나 쓸 수 없습니다(키·상대주소·유효기간을 확인하십시오)."
        write_if_log_later(s, **base, agent_result=result_value("실패"), agent_detail=reason, body=None)
        raise PeerUnavailable(account_id, reason)
    if if_no not in accounts.allowed_ifs(a):
        reason = f"이 계정에는 {if_no}가 허용되어 있지 않습니다."
        write_if_log_later(s, **base, peer_system=a.peer_system, agent_result=result_value("실패"), agent_detail=reason)
        raise PeerUnavailable(account_id, reason)
    try:
        key = accounts.sign_key_for_send(a)
    except ValueError:
        reason = "서명 키를 풀 수 없습니다(암호화 키를 확인하십시오)."
        write_if_log_later(s, **base, peer_system=a.peer_system, agent_result=result_value("실패"), agent_detail=reason)
        raise PeerUnavailable(account_id, reason) from None
    resp = IfClient(base_url=a.base_url, account_id=account_id, sign_key=key, timeout=TIMEOUT_SEC).request(
        method, path, params=params, payload=payload)
    a.last_used_at = clock.now()
    detail = None
    if not resp.ok:
        if resp.status is None:
            detail = resp.error
        elif isinstance(resp.body, dict):
            detail = f"{resp.body.get('code') or ''} {resp.body.get('message') or ''}".strip()
        else:
            detail = resp.text[:300]
    # 응답 본문(사원·계정 자료)은 기록에 남기지 않는다(개인정보, 02 2.5절)
    write_if_log_later(s, **base, peer_system=a.peer_system, request_id=resp.request_id, http_status=resp.status,
                       agent_result=result_value("성공" if resp.ok else "실패"), agent_detail=detail, body=None,
                       body_is_summary=False)
    return resp
