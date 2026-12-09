"""결재선·양식 처리가 알림을 부르는 자리 모음 (그룹웨어 02 7.12절).

이 모듈의 처리는 알림이 필요한 곳에서 `_notify(규칙코드, …)` 한 함수만 부른다. `_notify`는 알림 엔진 `nt_put`(01 7.12절)에 넣는다.
**알림이 실패해도 부른 업무는 되돌리지 않는다**: 엔진 호출은 세이브포인트 안에서 하고 오류는 기록만 하고 삼킨다(`nt/hooks.py`와 같은 방식).
`NOTIFY_HOOKS`는 시험이 부른 자리를 모으는 용도로 남겨 두었다. 훅은 `fn(rule_cd, ctx)`로 불리고 `ctx`는
`{recipients, target, params, dedup_key, session}`이다(훅이 실패하면 그대로 오류가 난다 — 시험용이라서다).

- `recipients`: `[(user_seq, 수신역할 이름)]`. 역할 이름은 01 `1525`(대결자·원결재자·결재관리자·보안감사·본인).
- `target`: `{ref_table, ref_key}` 알림이 가리키는 대상. 엔진의 `ref_seq`는 정수라 숫자 키만 옮긴다.
- `dedup_key`: 같은 키는 엔진이 (수신자, 기준일)마다 한 번만 넣는다(7.4절 4번, 7.6절 `delegate_problem`).
- `params`: 처리가 넘긴 날것이고 카드의 자리표시자는 `nt_params.shape`가 채운다.

부르는 자리와 규칙 코드:
`AL-DELEGATE-SET`(absence.py), `AL-ABSENCE-END`(daily.py), `AL-DELEGATE-INVALID`(absence.py·org_change.py·daily.py),
`AL-FAV-STALE`(org_change.py), `AL-RULE-CHECK`(suggest.py·org_change.py·daily.py), `AL-REG-CHANGE`(regs.py·daily.py),
`FM-SEAL-CHANGE`(org_change.py, fm/seal.py), `FM-FORM-CHANGE`·`FM-SEAL-USE`(fm).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger("gw.al.notify")

NOTIFY_HOOKS: list[Callable[[str, dict[str, Any]], None]] = []


def _ref_seq(target: dict) -> int | None:
    v = target.get("ref_seq", target.get("ref_key"))
    try:
        return int(v) if v is not None and str(v).lstrip("-").isdigit() else None
    except (TypeError, ValueError):
        return None


def _put(rule_cd: str, recipients: list[tuple[int, str]], target: dict, params: dict, dedup_key: str | None, session: Any) -> None:
    from plant_common.db.engine import current_session, has_current_session

    from ..nt.services import nt_put
    from .nt_params import shape

    s = session if session is not None else (current_session() if has_current_session() else None)
    if s is None:
        log.warning("열린 세션이 없어 알림을 넣지 못했습니다: %s", rule_cd)
        return
    nt_target = {"ref_table": target.get("ref_table"), "ref_seq": _ref_seq(target)}
    if target.get("sec_grade"):
        nt_target["sec_grade"] = target["sec_grade"]
    with s.begin_nested():
        nt_put(rule_cd, recipients, nt_target, shape(s, rule_cd, params), dedup_key, session=s)


def _notify(rule_cd: str, recipients: list[tuple[int, str]], target: dict | None, params: dict | None,
            dedup_key: str | None = None, *, session: Any = None) -> None:
    """알림 한 건을 넣는다. 수신자가 없으면 아무것도 하지 않는다."""
    if not recipients:
        return
    ctx = {"recipients": list(recipients), "target": target or {}, "params": params or {}, "dedup_key": dedup_key,
           "session": session}
    for hook in NOTIFY_HOOKS:
        hook(rule_cd, ctx)
    try:
        _put(rule_cd, list(recipients), target or {}, params or {}, dedup_key, session)
    except Exception:  # 알림 한 건의 오류가 부른 업무를 막지 않는다
        log.exception("알림 넣기 실패 %s", rule_cd)
