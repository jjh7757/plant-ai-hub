"""04가 알림을 부르는 자리 (그룹웨어 04 7.11절). 견본은 `al/notify.py`.

**알림이 실패해도 부른 업무는 되돌리지 않는다**: 엔진 호출은 세이브포인트 안에서 하고 오류는 기록만 하고 삼킨다.
`NOTIFY_HOOKS`는 시험이 부른 자리를 모으는 용도다(`fn(rule_cd, ctx)`, ctx = `{recipients, target, params, dedup_key}`).

이번 묶음이 보내는 규칙: `EX-DRAFT-EXPIRED`·`EX-DRAFT-CANCELED`·`EX-OPEN-DENIED`·`EX-OPEN-BURST`·`EX-MAP-MISMATCH`.
(`EX-SUBMIT-REJECTED`·`EX-CONFIRM-FAIL`·`EX-CONFIRM-CANCEL`·`EX-DAILY-CHECK`는 뒤 묶음이 이 `notify`로 보낸다.)
링크 틀에 토큰을 넣지 않는다. 알림·메일의 값에도 토큰이 없다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from ..nt.services import nt_put
from ..sy.services import group_members

log = logging.getLogger("gw.ex.notify")

NOTIFY_HOOKS: list[Callable[[str, dict[str, Any]], None]] = []


def notify(s: Session, rule_cd: str, recipients: list[tuple[int, str]], target: dict | None, params: dict, dedup_key: str | None,
           *, sec_grade: str | None = None) -> None:
    """알림 한 건. `recipients` = `[(user_seq, 수신역할 이름)]`. 수신자가 없으면 아무것도 하지 않는다."""
    if not recipients:
        return
    for hook in NOTIFY_HOOKS:
        hook(rule_cd, {"recipients": list(recipients), "target": target or {}, "params": params, "dedup_key": dedup_key})
    tgt = dict(target or {})
    if sec_grade:
        tgt["sec_grade"] = sec_grade
    try:
        with s.begin_nested():
            nt_put(rule_cd, list(recipients), tgt, params, dedup_key, session=s)
    except Exception:  # 알림 한 건의 오류가 부른 업무를 막지 않는다
        log.exception("알림 넣기 실패 %s", rule_cd)


def audit_users(s: Session) -> list[int]:
    """보안감사 그룹의 계정(수신 역할 `보안감사`)."""
    return group_members("AUDIT", session=s)


def admin_users(s: Session, group_cd: str) -> list[int]:
    return group_members(group_cd, session=s)
