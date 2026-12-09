"""알림 엔진 (그룹웨어 01 4.8절, 7.12절, 9.1절 "알림" 표).

02~04가 부르는 처리(`gw.core`가 다시 내보낸다):

```python
from gw.core import nt_put, nt_close, nt_extractor, nt_remind_check

# 03: 결재 차례가 오면(업무 트랜잭션 안에서)
nt_put("AP-REQUEST", [(user_seq, "결재자")], {"ref_table": "ap_doc", "ref_seq": doc_seq, "sec_grade": "대외비"},
       {"drafter_name": "황지민", "doc_title": "…", "doc_id": "GW20270115-000003"},
       dedup_key=f"{doc_id}:{line_seq}", merge_key=f"DOC:{doc_id}")
nt_close("AP-REQUEST", f"{doc_id}:{line_seq}", user_seq)   # 승인·반려하면 그 사람의 결재요청을 닫는다(리마인더도 멈춘다)

@nt_extractor("AP-HOLD-AGED")          # 일일 규칙: NT.DAILY가 기준일로 부른다
def hold_aged(base_date):
    return [(recipients, target, params, dedup_key, importance, merge_key), ...]   # importance·merge_key는 생략 가능

@nt_remind_check("AP-REQUEST")         # 리마인더: NT.REMIND가 아직 열려 있는지 묻는다
def ap_remind_check(item):              # item = NtItem
    return {"open": True, "days_waiting": 3}
```

세션 규약은 `gw/core.py` 머리 주석을 따른다: 키워드 `session=`, 없으면 `current_session()`, 커밋하지 않는다.
규칙 행은 담당 문서가 seed에서 `gw.modules.nt.seed.s200_rules.add_nt_rule`로 더한다.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db.engine import current_session

from ..og.models import OgEmp
from ..sy.models import SyUser
from ..sy.services import _grade_code, code, code_name, env, env_bool, env_int, group_members, user_can_login
from . import cards
from .models import NtItem, NtRule, NtRuleRole, NtUserPref

log = logging.getLogger("gw.nt")

# 역할(1525) 이름 → 그 역할을 맡은 권한그룹(수신자를 그룹에서 찾는 역할만)
ROLE_GROUPS = {"결재관리자": "APPRADMIN", "시스템관리자": "SYSADMIN", "보안감사": "AUDIT"}
ESCALATE_DEFAULT = "결재관리자"


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 등록부 (`@nt_extractor`, `@nt_remind_check`)

EXTRACTORS: dict[str, Callable[[date], list[tuple]]] = {}  # 규칙코드 또는 처리 이름 → 처리
REMIND_CHECKS: dict[str, Callable[[Any], Any]] = {}


def _register(registry: dict, rule_cd: str, fn: Callable, what: str) -> Callable:
    for key in (rule_cd, fn.__name__):
        old = registry.get(key)
        if old is not None and (old.__module__, old.__qualname__) != (fn.__module__, fn.__qualname__):
            raise ValueError(f"{what} '{key}'이(가) 이미 등록되어 있습니다({old.__module__}).")
        registry[key] = fn
    return fn


def nt_extractor(rule_cd: str):
    """일일 규칙의 대상 추출 처리를 등록한다(9.1절). 입력은 기준일, 출력은
    `[(recipients, target, params, dedup_key, importance, merge_key)]`(뒤의 둘은 생략 가능). `NT.DAILY`가 부른다."""

    def deco(fn):
        return _register(EXTRACTORS, rule_cd, fn, "대상 추출 처리")

    return deco


def nt_remind_check(rule_cd: str):
    """리마인더 규칙의 확인 처리를 등록한다(9.1절). 입력은 `NtItem`, 출력은 `{open, days_waiting}`. `NT.REMIND`가 부른다."""

    def deco(fn):
        return _register(REMIND_CHECKS, rule_cd, fn, "리마인더 확인 처리")

    return deco


# ================================================================ 영업일 (7.12절 "리마인더" 5번: 토·일을 뺀 날. 공휴일은 2차)


def is_business_day(d: date) -> bool:
    return d.weekday() < 5


def add_business_days(d: date, n: int) -> date:
    """`d`에서 영업일 `n`일 뒤(`n`이 0이면 `d` 그대로)."""
    out = d
    while n > 0:
        out += timedelta(days=1)
        if is_business_day(out):
            n -= 1
    return out


def business_days_between(start: date, end: date) -> int:
    """`start` 다음 날부터 `end`까지의 영업일 수(`end` ≤ `start`이면 0)."""
    n, d = 0, start
    while d < end:
        d += timedelta(days=1)
        n += is_business_day(d)
    return n


# ================================================================ 규칙·수신 설정 읽기


def get_rule(s: Session, rule_cd: str) -> NtRule:
    r = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    if r is None:
        raise LookupError(f"알림 규칙 '{rule_cd}'이(가) 없습니다. 담당 문서의 seed에서 add_nt_rule로 먼저 넣으십시오.")
    return r


def role_code(s: Session, role: str) -> str:
    """수신 역할 → 1525 코드. 이름이나 코드 어느 쪽이든 받는다."""
    role = str(role).strip()
    if len(role) == 7 and role.isdigit():
        return role
    return code("1525", role, session=s)


def allowed_role_codes(rule: NtRule) -> set[str]:
    return {x.strip() for x in (rule.allowed_roles or "").split(",") if x.strip()}


def email_of(s: Session, user: SyUser) -> str | None:
    if user.emp_seq is None:
        return None
    e = s.get(OgEmp, user.emp_seq)
    return (e.email or "").strip() or None if e is not None else None


def deliverable(s: Session, user: SyUser | None) -> bool:
    """알림을 받을 수 있는 계정인가(7.12절 넣기 3). 로그인 가능한 계정이다. 다만 `잠김`은 잠겼다는 알림(`SY-ACCOUNT-LOCKED`)을
    본인이 메일로 받아야 하므로 받을 수 있다(`영구중지`·`휴면`·`can_login` 0·재직이 아닌 사원은 받지 못한다)."""
    if user is None:
        return False
    if user_can_login(s, user):
        return True
    if user.can_login and code_name(user.user_status, session=s) == "잠김":
        if user.emp_seq is None:
            return True
        e = s.get(OgEmp, user.emp_seq)
        return e is not None and not e.erp_deleted and code_name(e.work_status, session=s) == "재직"
    return False


def channels(s: Session, rule: NtRule, role_cd: str, user_seq: int, roles: dict[str, NtRuleRole]) -> tuple[bool, bool, bool]:
    """(화면, 메일, 수신자가 메일을 껐나). 규칙 전체 × 구성표 × 사람의 수신 설정(7.12절 넣기 3).
    구성표에 행이 없는 역할은 받지 않는다. 필수 규칙은 끌 수 없고, `수신자가 끌 수 있음`이 꺼진 규칙도 끌 수 없다."""
    row = roles.get(role_cd)
    if row is None:
        return False, False, False
    screen = bool(rule.screen_yn and row.screen_yn)
    mail = bool(rule.mail_yn and row.mail_yn)
    muted = False
    if not rule.mandatory_yn and rule.optout_yn:
        pref = s.get(NtUserPref, (user_seq, rule.rule_seq))
        if pref is not None:
            screen = screen and bool(pref.screen_yn)
            muted = mail and not pref.mail_yn
            mail = mail and bool(pref.mail_yn)
    return screen, mail, muted


def _roles_of(s: Session, rule: NtRule) -> dict[str, NtRuleRole]:
    return {r.role_cd: r for r in s.scalars(select(NtRuleRole).where(NtRuleRole.rule_seq == rule.rule_seq))}


def _created_src(src: str | None) -> str:
    if src:
        return src[:100]
    ctx = ctxmod.current()
    if ctx.actor_label:
        return str(ctx.actor_label)[:100]
    return f"user:{ctx.user_seq}" if ctx.user_seq is not None else "시스템"


def builtin_values(s: Session) -> dict[str, Any]:
    return {"company": env("sy.company_name", "그룹웨어", session=s) or "그룹웨어",
            "base_url": (env("sy.base_url", "", session=s) or "").rstrip("/")}


# ================================================================ 넣기 (7.12절)


def nt_put(rule_cd: str, recipients: Iterable[tuple[int, str]], target: dict | None, params: dict | None,
           dedup_key: str | None, importance: str | None = None, merge_key: str | None = None, *,
           base_date: date | None = None, src: str | None = None, session: Session | None = None) -> list[int]:
    """알림을 넣는다. 만든 `item_seq` 목록을 돌려준다(건너뛴 사람은 목록에 없다).

    - `recipients` = `[(user_seq, 역할)]`. 역할은 1525의 이름(`결재자`)이나 코드. 같은 사람이 두 역할로 오면 앞의 것 하나만 남긴다.
      역할이 규칙의 `allowed_roles`에 없으면 `ValueError`(부른 문서의 실수).
    - `target` = `{ref_table, ref_seq, sec_grade}`(모두 선택. 등급은 이름·코드·수준, 없으면 `사내`). 메일을 가리는 기준이다.
    - `params` = 카드 틀의 자리표시자 값. 틀이 쓰는 이름이 없으면 `ValueError`, 값이 `None`이면 빈칸.
    - `dedup_key` = (규칙, 수신자, 중복 키, 기준일, 회차 0)이 이미 있으면 넣지 않는다. `None`이면 중복을 거르지 않는다.
    - `importance` = 이 호출의 중요도(이름·코드). 없으면 규칙 값. `merge_key` = 일일 메일에서 한 카드로 합칠 키(`DOC:GW…`).
    - `base_date`(기본 오늘), `src`(넣은 곳. 기본은 지금 처리의 이름)는 `NT.DAILY` 같은 배치가 쓴다.
    - 업무 트랜잭션 안에서 부른다. 커밋하지 않는다(업무가 되돌려지면 알림도 생기지 않는다).
    """
    s = _s(session)
    rule = get_rule(s, rule_cd)
    if not rule.use_yn:
        return []
    target = dict(target or {})
    day = base_date or clock.today()
    key = str(dedup_key)[:100] if dedup_key is not None else uuid.uuid4().hex
    allowed = allowed_role_codes(rule)
    people: list[tuple[int, str]] = []
    seen: set[int] = set()
    for uid, role in recipients:
        rc = role_code(s, role)
        if rc not in allowed:
            raise ValueError(f"알림 규칙 {rule_cd}은(는) 수신 역할 '{code_name(rc, session=s)}'을(를) 쓸 수 없습니다.")
        if uid in seen:
            continue
        seen.add(uid)
        people.append((uid, rc))
    if not people:
        return []
    values = {**builtin_values(s), **(params or {})}
    card = cards.build_card(rule, values)  # 자리표시자 오류는 여기서(행을 만들기 전에) 난다
    link = cards.render(rule.link_tpl, values, rule_cd)[:400]
    grade = _grade_code(target.get("sec_grade"), s) or code("1508", "사내", session=s)
    imp = _importance(s, rule, importance)
    roles = _roles_of(s, rule)
    wait, skip, none = (code("1524", n, session=s) for n in ("대기", "건너뜀", "메일없음"))
    made: list[int] = []
    for uid, rc in people:
        user = s.get(SyUser, uid)
        if user is None:
            continue
        screen, mail, muted = channels(s, rule, rc, uid, roles)
        if not (screen or mail):
            continue  # 둘 다 꺼지면 넣지 않는다
        if s.scalars(select(NtItem.item_seq).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == uid,
                                                   NtItem.dedup_key == key, NtItem.base_date == day,
                                                   NtItem.remind_round == 0)).first() is not None:
            continue
        ok = deliverable(s, user)
        if not ok:
            screen, status = False, skip  # 받을 수 없는 계정: 건너뜀만 기록한다
        elif muted:
            status = skip
        elif not mail or not email_of(s, user):
            status = none
        else:
            status = wait
        item = NtItem(
            rule_seq=rule.rule_seq, recipient_user_seq=uid, role_cd=rc, base_date=day, dedup_key=key, merge_key=merge_key,
            ref_table=target.get("ref_table"), ref_seq=target.get("ref_seq"), sec_grade=grade, importance=imp,
            card_json=cards.dumps(card, screen=screen), link_url=link, mail_status=status, remind_round=0,
            next_remind_on=_first_remind_on(s, rule, day), created_src=_created_src(src))
        s.add(item)
        s.flush()
        if ok:
            made.append(item.item_seq)
    return made


def _importance(s: Session, rule: NtRule, given: str | None) -> str:
    if not given:
        return rule.importance
    return given if (len(str(given)) == 7 and str(given).isdigit()) else code("1522", str(given), session=s)


def _first_remind_on(s: Session, rule: NtRule, day: date) -> date | None:
    if not rule.remind_yn:
        return None
    n = rule.remind_first_days if rule.remind_first_days is not None else env_int("nt.remind_biz_days", 2, session=s)
    return add_business_days(day, n)


# ================================================================ 닫기 (7.12절 리마인더 6번)


def nt_close(rule_cd: str, dedup_key: str, user_seq: int | None = None, *, session: Session | None = None) -> int:
    """그 규칙·중복 키의 알림을 닫는다(`user_seq`를 주면 그 사람의 것만). 리마인더 알림도 함께 닫아 다시 알리지 않는다.
    닫은 첫 알림(회차 0)의 건수를 돌려준다. 이미 닫힌 것은 세지 않는다."""
    s = _s(session)
    rule = get_rule(s, rule_cd)
    q = select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.dedup_key == str(dedup_key)[:100],
                             NtItem.closed_at.is_(None))
    if user_seq is not None:
        q = q.where(NtItem.recipient_user_seq == user_seq)
    now = clock.now()
    n = 0
    for it in s.scalars(q):
        it.closed_at = now
        it.next_remind_on = None
        n += it.remind_round == 0
    s.flush()
    return n


# ================================================================ 리마인더 (NT.REMIND, 7.12절)


def _checker(rule: NtRule) -> Callable[[Any], Any] | None:
    return REMIND_CHECKS.get(rule.rule_cd) or (REMIND_CHECKS.get(rule.remind_checker) if rule.remind_checker else None)


def _check_result(res: Any) -> tuple[bool, int | None]:
    if isinstance(res, dict):
        return bool(res.get("open")), res.get("days_waiting")
    return bool(getattr(res, "open", False)), getattr(res, "days_waiting", None)


def run_remind(s: Session, today: date | None = None, *, src: str = "NT.REMIND") -> dict:
    """리마인더(7.12절). `{checked, reminded, closed, limited, errors[]}`."""
    today = today or clock.today()
    out = {"checked": 0, "reminded": 0, "closed": 0, "limited": 0, "errors": []}
    due = list(s.execute(
        select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
        .where(NtRule.remind_yn.is_(True), NtRule.use_yn.is_(True), NtItem.remind_round == 0, NtItem.closed_at.is_(None),
               NtItem.next_remind_on.is_not(None), NtItem.next_remind_on <= today)
        .order_by(NtItem.item_seq)))
    for item, rule in due:
        out["checked"] += 1
        checker = _checker(rule)
        if checker is None:
            out["errors"].append(f"{rule.rule_cd}: 리마인더 확인 처리가 등록되어 있지 않습니다.")
            continue
        try:
            with s.begin_nested():
                _remind_one(s, item, rule, checker, today, src, out)
        except Exception as exc:  # 한 건의 실패가 다른 건을 막지 않는다
            log.exception("리마인더 실패 item=%s", item.item_seq)
            out["errors"].append(f"{rule.rule_cd} #{item.item_seq}: {exc}")
    return out


def _remind_one(s: Session, item: NtItem, rule: NtRule, checker, today: date, src: str, out: dict) -> None:
    is_open, days = _check_result(checker(item))
    if not is_open:
        now = clock.now()
        for it in s.scalars(select(NtItem).where(NtItem.rule_seq == item.rule_seq, NtItem.dedup_key == item.dedup_key,
                                                 NtItem.recipient_user_seq == item.recipient_user_seq,
                                                 NtItem.closed_at.is_(None))):
            it.closed_at = now
            it.next_remind_on = None
        out["closed"] += 1
        return
    sent = s.scalar(select(func.count()).select_from(NtItem).where(NtItem.remind_parent_seq == item.item_seq)) or 0
    maximum = rule.remind_max if rule.remind_max is not None else env_int("nt.remind_max", 3, session=s)
    interval = (rule.remind_interval_days if rule.remind_interval_days is not None
                else env_int("nt.remind_interval_biz_days", 1, session=s))
    first = rule.remind_first_days if rule.remind_first_days is not None else env_int("nt.remind_biz_days", 2, session=s)
    if sent >= maximum:  # 4번: 다 썼으면 결재관리자에게 한 번 알리고 이 알림의 리마인더를 끝낸다
        item.next_remind_on = None
        _remind_limit(s, item, rule, sent, today, src)
        out["limited"] += 1
        return
    if sent == 0 and days is not None and days < first:  # 아직 기준 영업일이 안 됐다: 내일 다시 본다
        item.next_remind_on = add_business_days(today, 1)
        return
    n = sent + 1
    roles = _roles_of(s, rule)
    user = s.get(SyUser, item.recipient_user_seq)
    screen, mail, muted = channels(s, rule, item.role_cd, item.recipient_user_seq, roles)
    if user is None or not deliverable(s, user) or not (screen or mail):
        item.next_remind_on = None  # 받을 수 없게 됐다: 리마인더를 끝낸다
        return
    status = (code("1524", "건너뜀", session=s) if muted else
              code("1524", "대기" if mail and email_of(s, user) else "메일없음", session=s))
    card = cards.with_remind_line(cards.loads(item.card_json), n, days)
    card.pop("screen", None)
    s.add(NtItem(rule_seq=item.rule_seq, recipient_user_seq=item.recipient_user_seq, role_cd=item.role_cd, base_date=today,
                 dedup_key=item.dedup_key, merge_key=item.merge_key, ref_table=item.ref_table, ref_seq=item.ref_seq,
                 sec_grade=item.sec_grade, importance=item.importance, card_json=cards.dumps(card, screen=screen),
                 link_url=item.link_url, mail_status=status, remind_round=n, remind_parent_seq=item.item_seq,
                 next_remind_on=None, created_src=src[:100]))
    item.next_remind_on = add_business_days(today, interval)
    s.flush()
    out["reminded"] += 1


def _remind_limit(s: Session, item: NtItem, rule: NtRule, sent: int, today: date, src: str) -> None:
    """`SY-REMIND-LIMIT`을 `remind_escalate_role`(기본 결재관리자)에게 한 번 넣는다."""
    role = code_name(rule.remind_escalate_role, session=s) if rule.remind_escalate_role else ESCALATE_DEFAULT
    group = ROLE_GROUPS.get(role or "", ROLE_GROUPS[ESCALATE_DEFAULT])
    recipients = [(u, "결재관리자") for u in group_members(group, session=s)]
    waiter = s.get(SyUser, item.recipient_user_seq)
    card = cards.loads(item.card_json)
    nt_put("SY-REMIND-LIMIT", recipients, {"ref_table": "nt_item", "ref_seq": item.item_seq, "sec_grade": item.sec_grade},
           {"orig_title": card.get("title", ""), "orig_head": card.get("head", ""),
            "recipient_name": waiter.user_id if waiter else "", "remind_count": sent},
           dedup_key=str(item.item_seq), base_date=today, src=src, session=s)


# ================================================================ 일일 알림의 대상 추출 (NT.DAILY 앞 단계)


def run_extractors(s: Session, base_date: date | None = None, *, src: str = "NT.DAILY") -> dict:
    """일일 규칙의 `@nt_extractor`를 부르고 알림을 넣는다. `{rules, put, errors[]}`."""
    day = base_date or clock.today()
    out = {"rules": 0, "put": 0, "errors": []}
    rules = list(s.scalars(select(NtRule).where(NtRule.use_yn.is_(True), NtRule.timing == code("1521", "일일", session=s))
                           .order_by(NtRule.sort_no, NtRule.rule_cd)))
    for rule in rules:
        fn = EXTRACTORS.get(rule.rule_cd) or (EXTRACTORS.get(rule.extractor) if rule.extractor else None)
        if fn is None:
            continue
        out["rules"] += 1
        try:
            with s.begin_nested():
                n = 0
                for row in fn(day) or []:
                    rec, tgt, par, dedup = row[0], row[1], row[2], row[3]
                    imp = row[4] if len(row) > 4 else None
                    mk = row[5] if len(row) > 5 else None
                    n += len(nt_put(rule.rule_cd, rec, tgt, par, dedup, imp, mk, base_date=day, src=src, session=s))
                out["put"] += n
        except Exception as exc:
            log.exception("대상 추출 실패 %s", rule.rule_cd)
            out["errors"].append(f"{rule.rule_cd}: {exc}")
    return out
