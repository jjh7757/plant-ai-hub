"""연동 모듈이 알림을 부르는 자리 모음 (01 4.8·7.12절).

알림 엔진(`nt_put`)이 아직 없다. 연동 처리에서 알림이 필요한 곳은 모두 `_notify(규칙코드, …)` 한 함수만 부른다.
지금은 등록된 훅이 없어 아무것도 하지 않는다. 알림 엔진이 생기면 이 함수 몸통을 `nt_put` 호출로 바꾸거나
`NOTIFY_HOOKS`에 처리를 더한다. 부르는 자리 목록은 구현 보고서에 있다.

규칙 코드와 수신자(설계서):
- `IF-FAILED`: 시스템관리자(`SYSADMIN`). IF-GW-03 건이면 결재관리자(`APPRADMIN`)도 (7.13절 송신 순서, 5.21절 취소).
- `IF-KEY-EXPIRE`: 시스템관리자. 유효종료일이 `if.key_expire_warn_days` 안인 계정(7.14절).
- `SY-AUTH-ADMIN`: 보안감사(`AUDIT`). 인증키 조작(7.14절 "조작 통제").
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

NOTIFY_HOOKS: list[Callable[[str, dict[str, Any]], None]] = []


def _notify(rule_cd: str, **ctx: Any) -> None:
    for hook in NOTIFY_HOOKS:
        hook(rule_cd, ctx)
