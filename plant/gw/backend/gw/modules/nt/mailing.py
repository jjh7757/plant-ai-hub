"""알림 메일 (그룹웨어 01 7.12절 "메일"·"일일 메일"·"합치기"·"가림", 7.4절 설정 링크).

- 메일은 먼저 `nt_mail`에 남기고(가림 처리한 본문) 공용 `plant_common.mail`의 메일러에 맡긴다. 1차에는 메일 서버가 없어 메일러는
  기록 메일러(`LogMailer`)다. `nt.smtp_enabled`가 꺼져 있으면 상태는 `기록만`, 켜져 있으면 `발송`이다.
  보내다 실패하면 5·10·20분 뒤 다시 보내고(모두 4번 시도), 그래도 실패면 `실패`와 `SY-MAIL-FAIL`(화면, 시스템관리자).
- 단독 메일: `NT.MAIL.SEND`(`send_pending`)가 알림 한 건을 메일 한 통으로. 일일 알림 메일: `NT.DAILY`(`send_daily`)가 사람마다 한 통으로 묶는다.
- 비밀 값(2단계 인증번호, 비밀번호 설정 링크)은 `send_secret_mail`로 보낸다. 받는 사람에게는 그대로 가고 `nt_mail`에는 가려서 남는다.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, timedelta
from html import escape

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.db.engine import current_session

from ..og.models import OgEmp
from ..sy.models import SyUser
from ..sy.services import code, code_name, env, env_bool, group_members
from . import cards
from .models import NtItem, NtMail, NtRule

log = logging.getLogger("gw.nt")

RETRY_MIN = (5, 10, 20)  # 보내기 실패 뒤 다시 보내는 간격(분). 처음 한 번 + 세 번 = 모두 4번 시도
SECRET_MASKS = {"link": "(설정 링크 — 메일에서만 보입니다)", "code": "(인증번호 — 메일에서만 보입니다)"}
BATCH = 500


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _company(s: Session) -> str:
    return env("sy.company_name", "그룹웨어", session=s) or "그룹웨어"


def _base_url(s: Session) -> str:
    return (env("sy.base_url", "", session=s) or "").rstrip("/")


def _email(s: Session, user_seq: int) -> str | None:
    u = s.get(SyUser, user_seq)
    if u is None or u.emp_seq is None:
        return None
    e = s.get(OgEmp, u.emp_seq)
    return (e.email or "").strip() or None if e is not None else None


# ================================================================ 보내기 한 번 (실패 → 다시 보내기)


def deliver(s: Session, m: NtMail, body: str, *, now: datetime | None = None, retry: bool = True) -> str:
    """메일 한 통을 메일러에 맡기고 상태를 정한다. `body`는 받는 사람에게 가는 본문(`nt_mail.body_html`은 가린 본문)."""
    now = now or clock.now()
    m.try_count = (m.try_count or 0) + 1
    try:
        mail.send(m.to_addr, m.subject, body)
    except Exception as exc:  # 메일러 실패: 다시 보내기
        m.last_error = str(exc)[:500]
        if retry and m.try_count <= len(RETRY_MIN):
            m.status = code("1524", "대기", session=s)
            m.next_try_at = now + timedelta(minutes=RETRY_MIN[m.try_count - 1])
        else:
            m.status = code("1524", "실패", session=s)
            m.next_try_at = None
            _fail_alert(s, m)
    else:
        m.last_error = None
        m.next_try_at = None
        if env_bool("nt.smtp_enabled", False, session=s):
            m.status, m.sent_at = code("1524", "발송", session=s), now
        else:
            m.status = code("1524", "기록만", session=s)
    s.flush()
    _sync_items(s, m)
    return code_name(m.status, session=s) or ""


def _sync_items(s: Session, m: NtMail) -> None:
    for it in s.scalars(select(NtItem).where(NtItem.mail_seq == m.mail_seq)):
        it.mail_status = m.status
        if m.status in (code("1524", "발송", session=s), code("1524", "기록만", session=s)):
            rule = s.get(NtRule, it.rule_seq)
            if rule is not None:
                rule.last_sent_at = m.sent_at or clock.now()


def _fail_alert(s: Session, m: NtMail) -> None:
    from .services import nt_put  # 순환을 피한다

    admins = [(u, "시스템관리자") for u in group_members("SYSADMIN", session=s)]
    nt_put("SY-MAIL-FAIL", admins, {"ref_table": "nt_mail", "ref_seq": m.mail_seq},
           {"to_addr": mail.mask_email(m.to_addr), "subject": m.subject, "error": m.last_error or ""},
           dedup_key=str(m.mail_seq), session=s)


def _new_mail(s: Session, user_seq: int, to: str, group: str, day: date, subject: str, body_html: str, count: int,
              run_seq: int | None) -> NtMail:
    m = NtMail(recipient_user_seq=user_seq, to_addr=to[:100], mail_group=code("1523", group, session=s), base_date=day,
               subject=subject[:200], body_html=body_html, item_count=count, status=code("1524", "대기", session=s),
               try_count=0, queued_at=clock.now(), job_run_seq=run_seq)
    s.add(m)
    s.flush()
    return m


# ================================================================ 비밀 값이 든 메일 (7.4절 설정 링크, 7.3절 인증번호)


def plain_html(text: str) -> str:
    return escape(text).replace("\n", "<br>")


def send_secret_mail(rule_cd: str, user_seq: int | None, to: str, subject: str, body: str, *,
                     secrets: dict[str, str] | None = None, session: Session | None = None) -> int:
    """인증번호·설정 링크 같은 비밀 값이 든 메일을 바로 보낸다(`SY-MFA-CODE`·`SY-ACCOUNT-NEW`·`SY-PW-LINK`, 7.12절).

    받는 사람에게는 `body` 그대로 가고, `nt_mail.body_html`에는 `secrets`({비밀 값: 바꿀 문구})를 바꾼 본문이 남는다.
    알림함에는 넣지 않는다. 만든 `mail_seq`를 돌려준다. 보내기에 실패해도 예외를 던지지 않고 `실패`로 남긴다(다시 보낼 수 없다:
    비밀 값을 기록에 두지 않기 때문이다. 사용자가 다시 요청한다)."""
    s = _s(session)
    rec = body
    for secret, mask in (secrets or {}).items():
        if secret:
            rec = rec.replace(secret, mask)
    m = _new_mail(s, user_seq or 0, to, "단독", clock.today(), subject, plain_html(rec), 0, None)
    deliver(s, m, body, retry=False)  # 다시 보내지 않는다(한 번 시도로 끝)
    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    if rule is not None and m.status != code("1524", "실패", session=s):
        rule.last_sent_at = clock.now()
    return m.mail_seq


# ================================================================ 단독 메일 (NT.MAIL.SEND)


def _item_mail(s: Session, it: NtItem, rule: NtRule, to: str, run_seq: int | None) -> NtMail:
    card = cards.loads(it.card_json)
    grade = code_name(it.sec_grade, session=s)
    company, base = _company(s), _base_url(s)
    if grade == "통제기술":
        subject = f"[{company}] 보안 등급 알림 1건"
        inner = cards.restricted_html(1, cards.absolute(base, "/me/inbox"))
        heading = "보안 등급 알림"
    else:
        subject = card.get("subject") or card.get("title") or rule.rule_name
        inner = cards.card_html(card, cards.absolute(base, it.link_url), lines=cards.masked_lines(card, grade))
        heading = card.get("title") or rule.rule_name
    m = _new_mail(s, it.recipient_user_seq, to, "단독", it.base_date, subject, cards.page_html(company, heading, inner), 1,
                  run_seq)
    it.mail_seq = m.mail_seq
    return m


def send_pending(s: Session, *, run_seq: int | None = None, now: datetime | None = None) -> dict:
    """`NT.MAIL.SEND`: 메일 대기 중인 단독 알림을 메일로 만들어 보내고, 다시 보낼 때가 된 메일을 다시 보낸다.
    `{made, sent, failed, retried}`."""
    now = now or clock.now()
    out = {"made": 0, "sent": 0, "failed": 0, "retried": 0}
    wait = code("1524", "대기", session=s)
    single = code("1523", "단독", session=s)
    q = (select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
         .where(NtItem.mail_status == wait, NtItem.mail_seq.is_(None), NtRule.mail_group == single)
         .order_by(NtItem.item_seq).limit(BATCH))
    for it, rule in list(s.execute(q)):
        to = _email(s, it.recipient_user_seq)
        if not to:
            it.mail_status = code("1524", "메일없음", session=s)
            continue
        m = _item_mail(s, it, rule, to, run_seq)
        out["made"] += 1
        st = deliver(s, m, _real_body(m))
        out["sent"] += st in ("발송", "기록만")
        out["failed"] += st == "실패"
    for m in list(s.scalars(select(NtMail).where(NtMail.status == wait, NtMail.try_count > 0, NtMail.next_try_at.is_not(None),
                                                 NtMail.next_try_at <= now).order_by(NtMail.mail_seq).limit(BATCH))):
        out["retried"] += 1
        st = deliver(s, m, _real_body(m), now=now)
        out["sent"] += st in ("발송", "기록만")
        out["failed"] += st == "실패"
    return out


def _real_body(m: NtMail) -> str:
    """일반 알림 메일은 비밀 값이 없어 기록 본문이 곧 보내는 본문이다."""
    return m.body_html


# ================================================================ 일일 알림 메일 (NT.DAILY)


def send_daily(s: Session, base_date: date | None = None, *, run_seq: int | None = None) -> dict:
    """메일 대기 중인 일일 알림을 사람마다 한 통으로 묶어 보낸다. `{mails, items, sent, failed}`.

    절 = 중요도 → 규칙 순서. 같은 사람에게 `merge_key`가 같은 알림이 여럿이면 한 카드로 합친다. 등급 `통제기술`은 카드 없이
    "보안 등급 알림 n건" 한 줄과 링크 하나만 쓰고, `대외비`는 의견 줄을 뺀다."""
    day = base_date or clock.today()
    out = {"mails": 0, "items": 0, "sent": 0, "failed": 0}
    wait, daily = code("1524", "대기", session=s), code("1523", "일일 알림 메일", session=s)
    rows = list(s.execute(
        select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
        .where(NtItem.mail_status == wait, NtItem.mail_seq.is_(None), NtRule.mail_group == daily, NtItem.base_date <= day)
        .order_by(NtItem.recipient_user_seq, NtItem.item_seq)))
    by_user: dict[int, list[tuple[NtItem, NtRule]]] = defaultdict(list)
    for it, rule in rows:
        by_user[it.recipient_user_seq].append((it, rule))
    secret_grade = code("1508", "통제기술", session=s)
    none = code("1524", "메일없음", session=s)
    company, base = _company(s), _base_url(s)
    for uid, group in by_user.items():
        to = _email(s, uid)
        if not to:
            for it, _ in group:
                it.mail_status = none
            continue
        normal = [(it, r) for it, r in group if it.sec_grade != secret_grade]
        secret = [(it, r) for it, r in group if it.sec_grade == secret_grade]
        parts: list[str] = []
        for (imp, _sort, _cd), (rule, cards_) in _sections(s, normal).items():
            parts.append(f"<h4>[{escape(code_name(imp, session=s) or '')}] {escape(rule.rule_name)}</h4>")
            for card, link in cards_:
                parts.append(cards.card_html(card, cards.absolute(base, link), lines=card["lines"]))
        if secret:
            parts.append(cards.restricted_html(len(secret), cards.absolute(base, "/me/inbox")))
        subject = f"[{company}] 일일 알림 {len(group)}건 ({day.isoformat()})"
        m = _new_mail(s, uid, to, "일일 알림 메일", day, subject,
                      cards.page_html(company, f"일일 알림 {len(group)}건", "".join(parts)), len(group), run_seq)
        for it, _ in group:
            it.mail_seq = m.mail_seq
        s.flush()
        st = deliver(s, m, m.body_html)
        out["mails"] += 1
        out["items"] += len(group)
        out["sent"] += st in ("발송", "기록만")
        out["failed"] += st == "실패"
    return out


def _sections(s: Session, members: list[tuple[NtItem, NtRule]]) -> dict[tuple, tuple[NtRule, list[tuple[dict, str]]]]:
    """한 사람의 알림을 절(중요도 → 규칙 순서)로 나눠 카드로 만든다. `merge_key`가 같은 알림은 규칙이 달라도 한 카드로 합친다:
    가장 앞선 알림의 카드(그 알림의 절)에 다른 알림의 제목 줄과 새 항목 줄을 붙인다."""
    ordered = sorted(members, key=lambda m: (m[0].importance, m[1].sort_no, m[1].rule_cd, m[0].item_seq))
    merged: dict[str, dict] = {}
    out: dict[tuple, tuple[NtRule, list[tuple[dict, str]]]] = {}
    for it, rule in ordered:
        card = cards.loads(it.card_json)
        card["lines"] = cards.masked_lines(card, code_name(it.sec_grade, session=s))
        if it.merge_key and it.merge_key in merged:
            first = merged[it.merge_key]
            have = {(ln["label"], ln["value"]) for ln in first["lines"]}
            first["lines"].append({"label": "함께 온 알림", "value": card.get("title", "")})
            first["lines"] += [ln for ln in card["lines"] if (ln["label"], ln["value"]) not in have]
            continue
        if it.merge_key:
            merged[it.merge_key] = card
        out.setdefault((it.importance, rule.sort_no, rule.rule_cd), (rule, []))[1].append((card, it.link_url))
    return out


# ================================================================ 시험 발송 (01-17 [시험 발송])


def send_test(s: Session, user_seq: int, rule: NtRule, card: dict, subject: str) -> NtMail:
    """누른 사람에게만 견본 한 통을 보낸다(기록 `nt_mail`에 남는다)."""
    to = _email(s, user_seq)
    if not to:
        raise ValueError("받을 이메일이 없는 계정입니다.")
    company, base = _company(s), _base_url(s)
    inner = cards.card_html(card, cards.absolute(base, "/me/inbox"))
    m = _new_mail(s, user_seq, to, "단독", clock.today(), f"[시험] {subject}", cards.page_html(company, card.get("title", ""), inner), 0,
                  None)
    deliver(s, m, m.body_html, retry=False)
    return m
