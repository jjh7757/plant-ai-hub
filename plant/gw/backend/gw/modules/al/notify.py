"""결재선 처리가 알림을 부르는 자리 모음 (그룹웨어 02 7.12절).

알림 엔진(`nt_put`)은 다른 에이전트가 만든다. 이 모듈의 처리는 알림이 필요한 곳에서 `_notify(규칙코드, …)` 한 함수만 부른다.
지금은 등록된 훅이 없어 아무것도 하지 않는다. 엔진을 이을 때는 이 함수 몸통을 `nt_put` 호출로 바꾸거나 `NOTIFY_HOOKS`에 처리를 더한다
(견본: `ifm/notify.py`). 훅은 `fn(rule_cd, ctx)`로 불리고 `ctx`는 `{recipients, target, params, dedup_key, session}`이다.

- `recipients`: `[(user_seq, 수신역할 이름)]`. 역할 이름은 01 `1525`(대결자·원결재자·결재관리자·보안감사·본인).
- `target`: `{ref_table, ref_key}` 알림이 가리키는 대상(02 화면의 [자세히 보기]가 쓴다).
- `dedup_key`: 같은 키는 엔진이 하루 한 번만 넣는다(7.4절 4번, 7.6절 `delegate_problem`).

부르는 자리와 규칙 코드:
`AL-DELEGATE-SET`(absence.py), `AL-ABSENCE-END`(daily.py), `AL-DELEGATE-INVALID`(absence.py·org_change.py·daily.py),
`AL-FAV-STALE`(org_change.py), `AL-RULE-CHECK`(suggest.py·org_change.py·daily.py), `AL-REG-CHANGE`(regs.py·daily.py).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

NOTIFY_HOOKS: list[Callable[[str, dict[str, Any]], None]] = []


def _notify(rule_cd: str, recipients: list[tuple[int, str]], target: dict | None, params: dict | None,
            dedup_key: str | None = None, *, session: Any = None) -> None:
    """알림 한 건을 넣을 자리. 수신자가 없으면 아무것도 하지 않는다."""
    if not recipients:
        return
    ctx = {"recipients": list(recipients), "target": target or {}, "params": params or {}, "dedup_key": dedup_key,
           "session": session}
    for hook in NOTIFY_HOOKS:
        hook(rule_cd, ctx)
