"""이을 자리: 앞 에이전트들이 "알림 엔진이 생기면 이을 자리"로 남긴 곳을 `nt_put`에 잇는다 (01 7.12절).

- `og.services.set_notifier` — `SY-ACCOUNT-NOMAIL`, `SY-AUTH-REVIEW`, `SY-LEAVER-LINES`
- `ifm.notify.NOTIFY_HOOKS` — `IF-FAILED`, `IF-KEY-EXPIRE`, `SY-AUTH-ADMIN`
- `sy.services.ACCOUNT_LOCKED_LISTENERS` — `SY-ACCOUNT-LOCKED`

`install()`은 앱을 만들 때마다 부른다. 이미 걸려 있으면 다시 걸지 않는다(테스트마다 앱을 새로 만들어도 겹치지 않는다).
알림이 실패해도 부른 업무는 되돌리지 않는다(알림 한 건의 오류가 연동·계정 처리를 막지 않게): 오류는 기록만 하고 삼킨다.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db.engine import current_session, has_current_session

from ..ifm import notify as ifm_notify
from ..ifm.models import IfOutbox
from ..og import services as og
from ..og.models import OgEmp
from ..sy import services as sy_services
from ..sy.models import SyUser
from ..sy.services import code, code_name, env_int, group_members
from .services import ROLE_GROUPS, nt_extractor, nt_put

log = logging.getLogger("gw.nt")


def _group_recipients(s: Session, role: str) -> list[tuple[int, str]]:
    return [(u, role) for u in group_members(ROLE_GROUPS[role], session=s)]


def _safe(fn):
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception:  # 알림이 업무를 막지 않는다
            log.exception("알림 연결 실패 %s", fn.__name__)

    wrapper.__name__ = fn.__name__
    return wrapper


# ---------------------------------------------------------------- 조직(og)


@_safe
def og_notifier(rule_cd: str, *, session: Session, recipients: list[tuple[int, str]], target: dict, params: dict,
                dedup_key: str | None) -> None:
    params = dict(params)
    if rule_cd == "SY-LEAVER-LINES" and "emp_name" not in params:
        e = session.scalars(select(OgEmp).where(OgEmp.emp_no == params.get("emp_no"))).first()
        params["emp_name"] = e.emp_name if e else params.get("emp_no", "")
    with session.begin_nested():
        nt_put(rule_cd, recipients, target, params, dedup_key, session=session)


# ---------------------------------------------------------------- 연동(ifm)


def _session() -> Session | None:
    return current_session() if has_current_session() else None


@_safe
def ifm_hook(rule_cd: str, ctx: dict[str, Any]) -> None:
    s = _session()
    if s is None:
        log.warning("열린 세션이 없어 알림을 넣지 못했습니다: %s", rule_cd)
        return
    if rule_cd == "IF-FAILED":
        roles = [("시스템관리자", "SYSADMIN"), ("결재관리자", "APPRADMIN")]
        want = set(ctx.get("receivers") or ["SYSADMIN"])
        recipients = [(u, role) for role, g in roles if g in want for u in group_members(g, session=s)]
        err = str(ctx.get("error") or "")[:200]
        dedup = f"{ctx.get('outbox_seq')}:{hashlib.sha1(err.encode()).hexdigest()[:6]}"
        params = {"if_no": ctx.get("if_no"), "if_key": ctx.get("if_key"), "error": err or "(없음)",
                  "waiting_later": ctx.get("waiting_later") or 0}
        target = {"ref_table": "if_outbox", "ref_seq": ctx.get("outbox_seq")}
    elif rule_cd == "IF-KEY-EXPIRE":
        recipients = _group_recipients(s, "시스템관리자")
        params = {"account_id": ctx.get("account_id"), "valid_to": ctx.get("valid_to"), "days_left": ctx.get("days_left")}
        dedup, target = f"{ctx.get('account_id')}:{ctx.get('valid_to')}", {"ref_table": "if_account"}
    elif rule_cd == "SY-AUTH-ADMIN":
        recipients = _group_recipients(s, "보안감사")
        by = s.get(SyUser, ctx["by_user"]) if ctx.get("by_user") else None
        params = {"op": ctx.get("op"), "target": ctx.get("account_id"), "detail": f"인증키 끝 4자리 {ctx.get('key_hint') or '-'}",
                  "by_name": by.user_id if by else "시스템", "reason": ctx.get("reason") or ""}
        dedup, target = uuid.uuid4().hex, {"ref_table": "if_account"}  # 사건마다 한 장(중복 거르지 않는다)
    else:
        return
    with s.begin_nested():
        nt_put(rule_cd, recipients, target, params, dedup, session=s)


# ---------------------------------------------------------------- 로그인(sy): 계정 잠김


@_safe
def account_locked(s: Session, u: SyUser) -> None:
    recipients = _group_recipients(s, "시스템관리자") + [(u.user_seq, "본인")]
    e = s.get(OgEmp, u.emp_seq) if u.emp_seq else None
    with s.begin_nested():
        nt_put("SY-ACCOUNT-LOCKED", recipients, {"ref_table": "sy_user", "ref_seq": u.user_seq},
               {"user_id": u.user_id, "name": e.emp_name if e else u.user_id, "locked_at": clock.now(),
                "reason": f"비밀번호를 {u.fail_count}번 틀렸습니다"},
               dedup_key=f"{u.user_seq}:{clock.now().isoformat(timespec='seconds')}:{u.fail_count}", session=s)


# ---------------------------------------------------------------- 일일 규칙의 대상 추출 (01 소유)


@nt_extractor("IF-HOLD-AGED")
def hold_aged_targets(base_date):
    """보류가 `if.hold_aged_hours`(24시간)를 넘은 받은 수신(7.13절 "오래된 보류")."""
    s = current_session()
    hours = env_int("if.hold_aged_hours", 24, session=s)
    cutoff = clock.now() - timedelta(hours=hours)
    out = []
    admins = _group_recipients(s, "시스템관리자")
    for r in s.scalars(select(IfOutbox).where(IfOutbox.direction == code("1515", "받음", session=s),
                                              IfOutbox.state == code("1514", "보류", session=s),
                                              IfOutbox.created_at <= cutoff).order_by(IfOutbox.outbox_seq)):
        waited = int((clock.now() - r.created_at).total_seconds() // 3600)
        out.append((admins, {"ref_table": "if_outbox", "ref_seq": r.outbox_seq},
                    {"if_no": r.if_no, "if_key": r.if_key, "hold_reason": r.hold_reason or "", "hours": waited},
                    str(r.outbox_seq), None, None))
    return out


# ---------------------------------------------------------------- 걸기


def install() -> None:
    """앱을 만들 때 한 번(여러 번 불러도 겹쳐 걸리지 않는다)."""
    if og._NOTIFIER is None:  # 시험이 자기 기록기를 걸어 두었으면 덮어쓰지 않는다
        og.set_notifier(og_notifier)
    if not any(getattr(h, "__name__", "") == "ifm_hook" for h in ifm_notify.NOTIFY_HOOKS):
        ifm_notify.NOTIFY_HOOKS.append(ifm_hook)
    if not any(getattr(h, "__name__", "") == "account_locked" for h in sy_services.ACCOUNT_LOCKED_LISTENERS):
        sy_services.ACCOUNT_LOCKED_LISTENERS.append(account_locked)
