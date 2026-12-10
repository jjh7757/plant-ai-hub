"""알림 엔진 — MES 01 7.12절(알림), 9.5절 "알림·연동·예약·기록", 6.8절(`nt_rule`·`nt_item`·`nt_mail`·`nt_user_pref`).

02~06은 `from mes.core import nt_put, nt_extractor, nt_crew_unread`로 가져온다. 세션 규약은 `mes/core.py` 머리말과 같다
(키워드 `session=`, 없으면 지금 열린 세션. 커밋하지 않는다).

## 즉시 알림 `nt_put`

```python
from mes.core import nt_put, group_members, crew_leader, user_of_worker

nt_put("WO-DISPATCHED",
       [("U", u) for u in group_members("PRODCTL", plant_seq)] + [("C", crew_seq)],      # ('U', user_seq) | ('C', crew_seq)
       {"plant_seq": plant_seq, "ref_table": "wo_order", "ref_seq": wo_seq, "sec_grade": "사내"},
       {"wo_no": wo_no, "item_name": name},                                             # 규칙의 줄 틀 {wo_no} 자리에 들어간다
       dedup_key=f"WO-DISPATCHED:{wo_seq}", importance=None, merge_key=None)            # → [item_seq]
```

## 일일 알림 `@nt_extractor` (`NT.DAILY`가 부른다)

```python
from mes.core import nt_extractor

@nt_extractor("WD-QUAL-SOON")                       # 규칙코드. 파일은 모듈의 jobs/ 폴더에 둔다(불러와야 등록된다)
def qual_soon(base_date):                           # → [(recipients, target, params, dedup_key, importance, merge_key)]
    return [([("U", u)], {"plant_seq": p, "sec_grade": "사내"}, {"name": n}, f"qual:{w}", None, None) for …]
```

## 작업반 알림 (POP 라우터가 부른다)

`nt_crew_unread(crew_seq)`(머리 띠), `nt_crew_notices(crew_seq)`(GET /api/v1/pop/notices), `nt_crew_ack(item_seq, crew_seq, worker_seq)`
(POST /api/v1/pop/notices/{알림}/ack).

## 규칙의 약속

- 규칙 행이 꺼져 있으면(`use_yn` 0) 아무것도 만들지 않는다. 규칙이 없으면 `LookupError`(담당 문서의 seed가 빠진 것).
- 문구는 규칙의 줄 틀(`{이름}` 자리표시자)에 `params`를 채운다. 비밀 값(이름에 password·pin·secret·token·auth_key 따위가 든 params)은
  메일 본문에만 들어가고 `nt_item.message`·`nt_mail.body_html`에는 "(가림)"으로 남는다(7.15절). 그런 메일은 만드는 즉시 한 번만
  보내고(재시도 없음) 저장하지 않는다.
- 메일은 SMTP를 켠 경우에만 나간다(`nt.smtp_enabled`). 꺼져 있으면 만들어 `기록만`으로 둔다.
"""

from __future__ import annotations

import html
import logging
import re
import smtplib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.db import current_session
from plant_common.db.engine import bind_session
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.mail import Mail

from ..md.models import MdCrew, MdWorker
from ..sy.models import SyUser
from ..sy.services import code, code_name, env, env_bool, grade_level, grade_max, group_members, is_ext_worker, user_can_login
from .models import NtItem, NtMail, NtRule, NtUserPref

log = logging.getLogger("mes.nt")

__all__ = [
    "nt_put", "nt_extractor", "nt_crew_unread", "nt_crew_notices", "nt_crew_ack", "nt_user_list", "nt_unread_count",
    "nt_mark_read", "nt_daily", "DailyResult", "deliver_mails", "compose_daily_mails", "send_test_mail", "set_sender",
    "notify_account_locked", "EXTRACTORS", "secret_param_names", "render_sample", "MASK_TEXT", "READ_HIDE_DAYS",
    "RETRY_MINUTES",
]

MASK_TEXT = "(가림)"
READ_HIDE_DAYS = 30  # 5.23절: 읽은 지 30일이 지난 알림은 목록에서 숨긴다
RETRY_MINUTES = (5, 10, 20)  # 7.12절: 메일 발송 실패 뒤 다시 보내는 간격
INBOX_LINK = "#/s/01-23"
MASKED_LINE = "보안 등급 알림 {n}건 — 시스템에서 확인하세요"
IMPORTANCE_RANK = {"긴급": 0, "높음": 1, "보통": 2}

Recipient = tuple[str, int]
ExtractRow = tuple  # (recipients, target, params, dedup_key, importance, merge_key)

EXTRACTORS: dict[str, Callable[[date], Sequence[ExtractRow]]] = {}


def _sess(session: Session | None) -> Session:
    return session if session is not None else current_session()


# ================================================================ 문구 틀

_PH = re.compile(r"\{(\w+)\}")
_SECRET = re.compile(r"(password|passwd|pwd|(^|_)pin($|_)|secret|token|auth_?key|api_?key|term_?key|sign_?key|enc_?key|인증키)",
                     re.IGNORECASE)


def secret_param_names(params: dict | None) -> set[str]:
    """비밀 값이 든 params의 이름(비밀번호·PIN·인증키·토큰). 이 값은 저장되는 문구·본문에 들어가지 않는다(7.15절)."""
    return {k for k in (params or {}) if _SECRET.search(str(k))}


def _fill(tpl: str | None, params: dict, mask: set[str] | frozenset = frozenset(), mask_text: str = MASK_TEXT) -> str:
    """`{이름}`을 params 값으로 채운다. 없는 이름은 빈 칸. 속성 접근 같은 서식 문법은 쓰지 않는다."""

    def rep(m: re.Match) -> str:
        k = m.group(1)
        if k in mask:
            return mask_text
        v = params.get(k)
        return "" if v is None else str(v)

    return re.sub(r"[ \t]{2,}", " ", _PH.sub(rep, tpl or "")).strip()


def render_sample(tpl: str | None) -> str:
    """[미리 보기]: 자리표시자를 `‹이름›`으로 바꿔 틀의 모양을 보인다."""
    return _PH.sub(lambda m: f"‹{m.group(1)}›", tpl or "")


def placeholders(tpl: str | None) -> set[str]:
    return set(_PH.findall(tpl or ""))


# ================================================================ 등록

def nt_extractor(rule_cd: str):
    """일일 알림의 대상 추출 처리 등록(9.5절). 함수는 `(기준일) → [(recipients, target, params, dedup_key, importance, merge_key)]`."""

    def deco(fn):
        old = EXTRACTORS.get(rule_cd)
        if old is not None and (old.__module__, old.__qualname__) != (fn.__module__, fn.__qualname__):
            raise ValueError(f"알림 규칙 '{rule_cd}'의 추출 처리가 이미 등록되어 있습니다({old.__module__}).")
        EXTRACTORS[rule_cd] = fn
        return fn

    return deco


# ================================================================ 보내는 쪽 (SMTP)


class SmtpMailer:
    """환경설정(`nt.smtp_*`, `nt.mail_from`)의 SMTP로 보낸다. 본문은 HTML이다."""

    def __init__(self, host: str, port: int, user: str, password: str, sender: str):
        self.host, self.port, self.user, self.password, self.sender = host, port, user, password, sender

    @classmethod
    def from_env(cls, s: Session) -> "SmtpMailer":
        from ..sy.admin_services import env_secret

        host = (env("nt.smtp_host", "", session=s) or "").strip()
        sender = (env("nt.mail_from", "", session=s) or "").strip()
        if not host or not sender:
            raise RuntimeError("SMTP 서버(nt.smtp_host)나 보내는 주소(nt.mail_from)가 비어 있습니다.")
        name, _, port = host.partition(":")
        return cls(name, int(port) if port else 25, (env("nt.smtp_user", "", session=s) or "").strip(),
                   env_secret("nt.smtp_password", session=s) or "", sender)

    def send(self, mail: Mail) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, mail.to, mail.subject
        msg.set_content(mail.body, subtype="html")
        cls = smtplib.SMTP_SSL if self.port == 465 else smtplib.SMTP
        with cls(self.host, self.port, timeout=15) as smtp:
            if cls is smtplib.SMTP:
                smtp.ehlo()
                if smtp.has_extn("starttls"):
                    smtp.starttls()
                    smtp.ehlo()
            if self.user:
                smtp.login(self.user, self.password)
            smtp.send_message(msg)


_sender: Any = None  # `.send(Mail)`을 가진 객체. 시험이 LogMailer를 끼운다


def set_sender(m: Any | None) -> None:
    """메일을 내보내는 객체를 바꾼다(시험: `plant_common.mail.LogMailer()`). None이면 환경설정의 SMTP로 돌아간다."""
    global _sender
    _sender = m


def _get_sender(s: Session):
    return _sender if _sender is not None else SmtpMailer.from_env(s)


# ================================================================ 수신자 풀기

def _worker_of(s: Session, u: SyUser) -> MdWorker | None:
    return s.get(MdWorker, u.worker_seq) if u.worker_seq else None


def _email_of(w: MdWorker | None) -> str | None:
    e = (w.email or "").strip() if w else ""
    return e or None


def _grade_code(s: Session, g: Any) -> str:
    """대상 등급(코드·이름·수준) → 1511 코드. 비었으면 `사내`."""
    cd = grade_max(g, None, session=s) if g not in (None, "") else None
    return cd or code("1511", "사내", session=s)


def _importance_code(s: Session, rule: NtRule, importance: Any) -> str:
    if importance in (None, ""):
        return rule.importance
    v = str(importance).strip()
    if len(v) == 7 and v.isdigit():
        return v
    return code("1523", v, session=s)


def _masked(level: int, external: bool) -> bool:
    """가림: 등급 `통제기술`이거나 수신자가 외부직원이고 등급이 대외비 이상(7.12절)."""
    return level >= 4 or (external and level >= 3)


def _created_src(src: str | None) -> str:
    if src:
        return src[:100]
    c = ctxmod.current()
    if c.actor_kind == "user" and c.user_seq:
        return f"user:{c.user_seq}"
    return (c.actor_label or c.actor_kind or "system")[:100]


def _base_url(s: Session) -> str:
    return (env("sy.base_url", "", session=s) or "").strip()


def _abs(base: str, link: str) -> str:
    if not link or link.lower().startswith(("http://", "https://")) or not base:
        return link or ""
    return base.rstrip("/") + ("" if link.startswith("/") else "/") + link


# ================================================================ 넣기 (7.12절 "넣기")


def nt_put(rule_cd: str, recipients: Sequence[Recipient], target: dict | None, params: dict | None, dedup_key: str,
           importance: Any = None, merge_key: str | None = None, *, base_date: date | None = None,
           src: str | None = None, session: Session | None = None) -> list[int]:
    """알림을 넣는다. 새로 만든 알림의 `item_seq` 목록(중복·꺼진 규칙은 빈 목록).

    `recipients` = `('U', user_seq)`(사용자) 또는 `('C', crew_seq)`(작업반). `target` = `{plant_seq, ref_table, ref_seq, sec_grade}`
    (모두 선택). 키워드 `base_date`·`src`는 일일 처리(`nt_daily`)가 쓴다. 업무 트랜잭션 안에서 부른다(커밋하지 않는다).
    """
    s = _sess(session)
    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    if rule is None:
        raise LookupError(f"알림 규칙 '{rule_cd}'이 없습니다. 담당 문서의 seed(add_nt_rule)를 확인하십시오.")
    if not rule.use_yn:  # 1번
        return []
    if len(dedup_key or "") > 100 or len(merge_key or "") > 100:
        raise Invalid("dedup_key·merge_key는 100자까지입니다.")
    base = base_date or clock.today()
    target = target or {}
    params = dict(params or {})
    secrets = secret_param_names(params)
    stored_line = _fill(rule.line_tpl, params, secrets)[:500]
    stored_title = _fill(rule.title_tpl, params, secrets)[:200]
    link = _fill(rule.link_tpl, {k: v for k, v in params.items() if k not in secrets}, secrets, mask_text="")[:400]
    grade_cd = _grade_code(s, target.get("sec_grade"))
    level = grade_level(grade_cd, session=s)
    imp_cd = _importance_code(s, rule, importance)
    created_src = _created_src(src)
    st = {n: code("1525", n, session=s) for n in ("대기", "건너뜀", "메일없음")}
    made: list[int] = []
    seen: set[Recipient] = set()
    for rec in recipients or ():
        kind, rid = rec[0], int(rec[1])
        if (kind, rid) in seen:
            continue
        seen.add((kind, rid))
        item = NtItem(rule_seq=rule.rule_seq, base_date=base, dedup_key=dedup_key, merge_key=merge_key,
                      plant_seq=target.get("plant_seq"), ref_table=target.get("ref_table"), ref_seq=target.get("ref_seq"),
                      sec_grade=grade_cd, importance=imp_cd, message=stored_line, link_url=link,
                      created_src=created_src)
        user: SyUser | None = None
        worker: MdWorker | None = None
        email: str | None = None
        if kind == "U":  # 2번: 사용자
            user = s.get(SyUser, rid)
            if user is None or user.is_deleted:
                continue
            item.recipient_kind = code("1526", "사용자", session=s)
            item.recipient_user_seq = rid
            dup = select(NtItem.item_seq).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_user_seq == rid,
                                                NtItem.dedup_key == dedup_key, NtItem.base_date == base)
            worker = _worker_of(s, user)
            email = _email_of(worker)
            pref = (s.get(NtUserPref, (rid, rule.rule_seq)) if rule.optout_yn and not rule.mandatory_yn else None)
            if not user_can_login(user, session=s):
                item.mail_status = st["건너뜀"]
            elif rule.mail_yn and pref is not None and not pref.mail_yn:
                item.mail_status = st["건너뜀"]  # 수신자가 끈 규칙
            elif not rule.mail_yn or email is None:
                item.mail_status = st["메일없음"]
            else:
                item.mail_status = st["대기"]
        elif kind == "C":  # 2번: 작업반(사용 중인 작업반만, POP 띠를 쓰는 규칙만). 메일은 없다
            crew = s.get(MdCrew, rid)
            if crew is None or not crew.use_yn or not rule.pop_yn:
                continue
            item.recipient_kind = code("1526", "작업반", session=s)
            item.recipient_crew_seq = rid
            dup = select(NtItem.item_seq).where(NtItem.rule_seq == rule.rule_seq, NtItem.recipient_crew_seq == rid,
                                                NtItem.dedup_key == dedup_key, NtItem.base_date == base)
            item.mail_status = st["메일없음"]
        else:
            raise Invalid(f"수신자 구분은 'U'(사용자)나 'C'(작업반)입니다: {kind!r}")
        if s.scalar(dup) is not None:  # 3번
            continue
        s.add(item)
        s.flush()
        made.append(item.item_seq)
        if item.mail_status == st["대기"] and rule.mail_group == code("1524", "단독", session=s):  # 5번
            _make_single_mail(s, rule, item, user, worker, email, params, secrets, stored_title, level, base)
    if made:
        # 마지막 발송일시: 변경 기록 장치가 매번 남지 않도록 UPDATE 문으로 바꾼다
        s.execute(update(NtRule).where(NtRule.rule_seq == rule.rule_seq).values(last_sent_at=clock.now())
                  .execution_options(synchronize_session=False))
    return made


# ================================================================ 메일 본문


@dataclass
class _Line:
    text: str
    link: str
    imp_name: str
    rule_cd: str
    rule_name: str
    sort_no: int
    item_seqs: list[int] = field(default_factory=list)


def _section_key(ln: _Line) -> tuple:
    return (IMPORTANCE_RANK.get(ln.imp_name, 9), ln.sort_no, ln.rule_cd)


def _mail_html(heading: str, lines: list[_Line], masked_n: int, base: str) -> str:
    """절은 중요도 → 규칙 순서, 줄마다 [바로가기](7.12절). 모든 값은 이스케이프한다."""
    out = [f"<html><body><h3>{html.escape(heading)}</h3>"]
    by: dict[tuple, list[_Line]] = {}
    for ln in sorted(lines, key=_section_key):
        by.setdefault(_section_key(ln), []).append(ln)
    for _, group in by.items():
        out.append(f"<h4>[{html.escape(group[0].imp_name)}] {html.escape(group[0].rule_name)} ({len(group)}건)</h4><ul>")
        for ln in group:
            a = f' <a href="{html.escape(_abs(base, ln.link), quote=True)}">[바로가기]</a>' if ln.link else ""
            out.append(f"<li>{html.escape(ln.text)}{a}</li>")
        out.append("</ul>")
    if masked_n:
        out.append(f'<p>{html.escape(MASKED_LINE.format(n=masked_n))} '
                   f'<a href="{html.escape(_abs(base, INBOX_LINK), quote=True)}">[알림함]</a></p>')
    out.append("</body></html>")
    return "".join(out)


def _line_of(rule: NtRule, item: NtItem, imp_name: str, text: str | None = None) -> _Line:
    return _Line(text if text is not None else item.message, item.link_url, imp_name, rule.rule_cd, rule.rule_name,
                 rule.sort_no, [item.item_seq])


def _make_single_mail(s: Session, rule: NtRule, item: NtItem, user: SyUser | None, worker: MdWorker | None,
                      email: str | None, params: dict, secrets: set[str], stored_title: str, level: int,
                      base: date) -> None:
    """메일 묶음 `단독`: 알림 한 건 = 메일 한 통. 가림 처리 뒤 본문을 저장하고, 비밀 값이 든 메일은 지금 한 번 보낸다."""
    ext = is_ext_worker(worker)
    base_url = _base_url(s)
    imp_name = code_name(item.importance, session=s) or "보통"
    if _masked(level, ext):
        subject = f"[MES] {MASKED_LINE.format(n=1)}"
        body = stored = _mail_html(subject, [], 1, base_url)
        real = None
    else:
        subject = (stored_title or f"[MES] {rule.rule_name}")[:200]
        ln = _line_of(rule, item, imp_name)
        stored = _mail_html(subject, [ln], 0, base_url)
        real = None
        if secrets:
            real_ln = _line_of(rule, item, imp_name, _fill(rule.line_tpl, params))
            real = _mail_html(_fill(rule.title_tpl, params) or subject, [real_ln], 0, base_url)
        body = stored
    mail = NtMail(recipient_user_seq=user.user_seq, to_addr=email, mail_group=rule.mail_group, base_date=base,
                  subject=subject, body_html=body, item_count=1, status=code("1525", "대기", session=s),
                  try_count=0, queued_at=clock.now(), job_run_seq=_run_seq())
    s.add(mail)
    s.flush()
    item.mail_seq = mail.mail_seq
    if real is not None:  # 비밀 값이 든 메일은 본문을 저장할 수 없어 다시 보내지 못한다. 지금 한 번만 보낸다
        _deliver(s, mail, send_body=real, retry=False)


def _run_seq() -> int | None:
    try:
        from ..sy.job_services import current_run_seq

        return current_run_seq()
    except Exception:  # noqa: BLE001
        return None


# ================================================================ 일일 메일 묶음 (7.12절 "일일 메일")


def compose_daily_mails(base_date: date, *, session: Session | None = None) -> int:
    """메일 묶음 `일일 알림 메일`의 대기 알림을 수신자마다 한 통으로 묶는다. 만든 메일 수.

    같은 합치기 키(`merge_key`)의 알림은 한 줄로 합친다. 등급 가림은 수신자별로 건다.
    """
    s = _sess(session)
    st = {n: code("1525", n, session=s) for n in ("대기", "건너뜀", "메일없음")}
    daily = code("1524", "일일 알림 메일", session=s)
    pend = list(s.execute(
        select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
        .where(NtItem.mail_status == st["대기"], NtItem.mail_seq.is_(None), NtItem.base_date <= base_date,
               NtRule.mail_group == daily, NtItem.recipient_user_seq.is_not(None))
        .order_by(NtItem.recipient_user_seq, NtItem.created_at, NtItem.item_seq)))
    by_user: dict[int, list[tuple[NtItem, NtRule]]] = {}
    for it, rule in pend:
        by_user.setdefault(it.recipient_user_seq, []).append((it, rule))
    base_url = _base_url(s)
    made = 0
    for user_seq, rows in by_user.items():
        user = s.get(SyUser, user_seq)
        worker = _worker_of(s, user) if user else None
        email = _email_of(worker)
        if user is None or not user_can_login(user, session=s) or email is None:
            for it, _ in rows:
                it.mail_status = st["건너뜀"] if (user is None or not user_can_login(user, session=s)) else st["메일없음"]
            continue
        ext = is_ext_worker(worker)
        lines: list[_Line] = []
        merged: dict[str, _Line] = {}
        masked_n = 0
        for it, rule in rows:
            if _masked(grade_level(it.sec_grade, session=s), ext):
                masked_n += 1
                continue
            imp = code_name(it.importance, session=s) or "보통"
            if it.merge_key and it.merge_key in merged:  # 합치기: 같은 대상은 한 줄로
                ln = merged[it.merge_key]
                if it.message not in ln.text:
                    ln.text = f"{ln.text} / {it.message}"[:1000]
                ln.item_seqs.append(it.item_seq)
                if IMPORTANCE_RANK.get(imp, 9) < IMPORTANCE_RANK.get(ln.imp_name, 9):
                    ln.imp_name = imp
                continue
            ln = _line_of(rule, it, imp)
            lines.append(ln)
            if it.merge_key:
                merged[it.merge_key] = ln
        n = len(rows)
        subject = f"[MES] 일일 알림 {base_date.isoformat()} — {n}건"
        mail = NtMail(recipient_user_seq=user_seq, to_addr=email, mail_group=daily, base_date=base_date, subject=subject,
                      body_html=_mail_html(subject, lines, masked_n, base_url), item_count=n, status=st["대기"],
                      try_count=0, queued_at=clock.now(), job_run_seq=_run_seq())
        s.add(mail)
        s.flush()
        for it, _ in rows:
            it.mail_seq = mail.mail_seq
        made += 1
    s.flush()
    return made


# ================================================================ 보내기 (7.12절 "메일")


def _scrub(s: Session, text: str) -> str:
    """오류 문구에 SMTP 비밀번호가 섞이지 않게 한다."""
    try:
        from ..sy.admin_services import env_secret

        pw = env_secret("nt.smtp_password", session=s)
    except Exception:  # noqa: BLE001
        pw = None
    if pw:
        text = text.replace(pw, MASK_TEXT)
    return text[:500]


def _set_items_status(s: Session, mail: NtMail, status_name: str) -> None:
    cd = code("1525", status_name, session=s)
    for it in s.scalars(select(NtItem).where(NtItem.mail_seq == mail.mail_seq)):
        it.mail_status = cd


def _deliver(s: Session, mail: NtMail, *, send_body: str | None = None, retry: bool = True, notify: bool = True) -> str:
    """메일 한 통을 보낸다. 결과 이름(발송·기록만·실패·대기(다시 보냄 예약)).

    SMTP가 꺼져 있으면 `기록만`. 실패하면 5·10·20분 뒤 다시 보내고(`retry`), 그래도 실패면 `실패`와 `SY-MAIL-FAIL`.
    """
    now = clock.now()
    if not env_bool("nt.smtp_enabled", False, session=s):
        mail.status = code("1525", "기록만", session=s)
        _set_items_status(s, mail, "기록만")
        return "기록만"
    try:
        _get_sender(s).send(Mail(mail.to_addr, mail.subject, send_body if send_body is not None else mail.body_html))
    except Exception as ex:  # noqa: BLE001  보내기 오류는 모두 재시도 대상
        mail.try_count = int(mail.try_count or 0) + 1
        mail.last_error = _scrub(s, f"{type(ex).__name__}: {ex}")
        if retry and mail.try_count <= len(RETRY_MINUTES):
            mail.next_try_at = now + timedelta(minutes=RETRY_MINUTES[mail.try_count - 1])
            return "대기"
        mail.status = code("1525", "실패", session=s)
        mail.next_try_at = None
        _set_items_status(s, mail, "실패")
        if notify:
            _notify_mail_fail(s, mail)
        return "실패"
    mail.status = code("1525", "발송", session=s)
    mail.sent_at = now
    mail.next_try_at = None
    mail.last_error = None
    _set_items_status(s, mail, "발송")
    return "발송"


def _notify_mail_fail(s: Session, mail: NtMail) -> None:
    try:
        with s.begin_nested():
            nt_put("SY-MAIL-FAIL", [("U", u) for u in group_members("SYSADMIN", session=s)], {},
                   {"to_addr": mail.to_addr, "subject": mail.subject, "error": mail.last_error or ""},
                   f"SY-MAIL-FAIL:{mail.mail_seq}", session=s)
    except Exception:  # noqa: BLE001
        log.warning("SY-MAIL-FAIL 알림을 넣지 못했습니다(메일 %s)", mail.mail_seq, exc_info=True)


def deliver_mails(*, now: datetime | None = None, limit: int = 200, session: Session | None = None) -> dict:
    """`NT.MAIL.SEND`: 보낼 때가 된 대기 메일을 보낸다(SMTP가 꺼져 있으면 `기록만`). 건수를 돌려준다."""
    s = _sess(session)
    now = now or clock.now()
    due = list(s.scalars(select(NtMail).where(NtMail.status == code("1525", "대기", session=s),
                                              (NtMail.next_try_at.is_(None)) | (NtMail.next_try_at <= now))
                         .order_by(NtMail.mail_seq).limit(limit)))
    out = {"발송": 0, "기록만": 0, "실패": 0, "대기": 0}
    for m in due:
        out[_deliver(s, m)] += 1
    s.flush()
    return out


def send_test_mail(rule: NtRule, user_seq: int, *, session: Session | None = None) -> str:
    """[시험 발송](01-24): 누른 사람에게만 견본 한 통. 메일 기록(`nt_mail`)에 남는다. 결과 문구."""
    s = _sess(session)
    user = s.get(SyUser, user_seq)
    email = _email_of(_worker_of(s, user)) if user else None
    if email is None:
        raise Invalid("내 작업자 정보에 이메일이 없어 시험 메일을 보낼 수 없습니다.")
    base_url = _base_url(s)
    imp = code_name(rule.importance, session=s) or "보통"
    ln = _Line(render_sample(rule.line_tpl), rule.link_tpl and render_sample(rule.link_tpl), imp, rule.rule_cd,
               rule.rule_name, rule.sort_no)
    subject = f"[MES] (시험) {render_sample(rule.title_tpl) or rule.rule_name}"[:200]
    mail = NtMail(recipient_user_seq=user_seq, to_addr=email, mail_group=rule.mail_group, base_date=clock.today(),
                  subject=subject, body_html=_mail_html(subject, [ln], 0, base_url), item_count=0,
                  status=code("1525", "대기", session=s), try_count=0, queued_at=clock.now())
    s.add(mail)
    s.flush()
    res = _deliver(s, mail, retry=False, notify=False)
    if res == "실패":
        raise Conflict(f"시험 메일을 보내지 못했습니다: {mail.last_error}")
    return {"발송": f"{email}로 시험 메일을 보냈습니다.",
            "기록만": f"메일 발송(nt.smtp_enabled)이 꺼져 있어 보내지 않고 기록만 남겼습니다({email})."}[res]


# ================================================================ 일일 처리 (7.12절 "일일 메일", 4.8절 7번)


@dataclass
class DailyResult:
    items: int = 0
    rules_run: int = 0
    mails: int = 0
    sent: dict = field(default_factory=dict)
    errors: int = 0
    warnings: int = 0
    details: list[str] = field(default_factory=list)


def nt_daily(base_date: date, *, session: Session | None = None) -> DailyResult:
    """`NT.DAILY`: 등록된 대상 추출 처리(`@nt_extractor`)를 돌려 알림을 넣고, 일일 알림 메일을 수신자마다 한 통으로 묶어 보낸다.

    추출 처리 하나가 실패해도 다른 규칙은 돈다(실패는 오류 수와 상세에 남는다). 꺼진 규칙은 건너뛴다.
    """
    from . import extractors  # noqa: F401  01의 추출 처리 등록

    s = _sess(session)
    res = DailyResult()
    rules = {r.rule_cd: r for r in s.scalars(select(NtRule))}
    for rule_cd in sorted(EXTRACTORS, key=lambda c: ((rules[c].sort_no, c) if c in rules else (10**9, c))):
        rule = rules.get(rule_cd)
        if rule is None:
            res.warnings += 1
            res.details.append(f"{rule_cd}: 규칙 행이 없어 건너뜀")
            continue
        if not rule.use_yn:
            continue
        try:
            with s.begin_nested(), bind_session(s):  # 추출 처리는 `current_session()`을 쓴다
                for row in EXTRACTORS[rule_cd](base_date) or ():
                    recipients, target, params, dedup, imp, mkey = (tuple(row) + (None,) * 6)[:6]
                    res.items += len(nt_put(rule_cd, recipients, target, params, dedup, imp, mkey, base_date=base_date,
                                            src=f"NT.DAILY:{rule_cd}", session=s))
            res.rules_run += 1
        except Exception as ex:  # noqa: BLE001
            res.errors += 1
            res.details.append(f"{rule_cd}: {type(ex).__name__}: {ex}")
            log.warning("일일 알림 추출 실패 %s", rule_cd, exc_info=True)
    res.mails = compose_daily_mails(base_date, session=s)
    res.sent = deliver_mails(session=s)
    return res


# ================================================================ 사용자 알림 (01-23 알림함)


def _visible(s: Session, user_seq: int) -> list[tuple[NtItem, NtRule]]:
    """알림함에 보이는 알림: 화면 알림이고 수신 설정이 끄지 않았고 읽은 지 30일이 안 된 것. 최근 것이 먼저."""
    cutoff = clock.now() - timedelta(days=READ_HIDE_DAYS)
    rows = list(s.execute(
        select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
        .where(NtItem.recipient_user_seq == user_seq, NtRule.screen_yn == True,  # noqa: E712
               (NtItem.read_at.is_(None)) | (NtItem.read_at >= cutoff))
        .order_by(NtItem.created_at.desc(), NtItem.item_seq.desc())))
    prefs = {p.rule_seq: p for p in s.scalars(select(NtUserPref).where(NtUserPref.user_seq == user_seq))}
    out = []
    for it, rule in rows:
        p = prefs.get(rule.rule_seq)
        if p is not None and rule.optout_yn and not rule.mandatory_yn and not p.screen_yn:
            continue
        out.append((it, rule))
    return out


def nt_user_list(user_seq: int, *, only_unread: bool = False, importance: str | None = None, rule_name: str | None = None,
                 session: Session | None = None) -> list[dict]:
    """01-23의 목록. `importance`는 1523 코드, `rule_name`은 알림 이름에 든 글자."""
    s = _sess(session)
    out = []
    for it, rule in _visible(s, user_seq):
        if only_unread and it.read_at is not None:
            continue
        if importance and it.importance != importance:
            continue
        if rule_name and rule_name.strip() not in rule.rule_name:
            continue
        out.append({"item_seq": it.item_seq, "rule_cd": rule.rule_cd, "rule_name": rule.rule_name,
                    "importance": it.importance, "message": it.message, "link_url": it.link_url,
                    "created_at": it.created_at, "read_at": it.read_at, "is_read": it.read_at is not None,
                    "merge_key": it.merge_key})
    return out


def nt_unread_count(user_seq: int, *, session: Session | None = None) -> int:
    """종 아이콘의 안 읽은 수. 같은 합치기 키는 하나로 센다(5.23절)."""
    s = _sess(session)
    keys = {("m", it.merge_key) if it.merge_key else ("i", it.item_seq) for it, _ in _visible(s, user_seq)
            if it.read_at is None}
    return len(keys)


def nt_mark_read(user_seq: int, item_seqs: Sequence[int] | None = None, *, session: Session | None = None) -> int:
    """읽음 처리. `item_seqs`가 None이면 [모두 읽음]. 자기 알림만 바뀐다. 같은 합치기 키의 안 읽은 알림도 함께 읽는다
    (같은 키를 하나로 세므로 한 줄을 읽으면 그 묶음이 사라져야 한다). 바뀐 건수."""
    s = _sess(session)
    now = clock.now()
    u = s.get(SyUser, user_seq)
    wseq = u.worker_seq if u else None
    vis = [(it, r) for it, r in _visible(s, user_seq) if it.read_at is None]
    if item_seqs is not None:
        want = {int(x) for x in item_seqs}
        picked = [it for it, _ in vis if it.item_seq in want]
        keys = {it.merge_key for it in picked if it.merge_key}
        picked += [it for it, _ in vis if it.merge_key in keys and it not in picked]
    else:
        picked = [it for it, _ in vis]
    for it in picked:
        it.read_at, it.read_by_worker_seq = now, wseq
    s.flush()
    return len(picked)


# ================================================================ 작업반 알림 (POP 머리 띠)


def _crew_rows(s: Session, crew_seq: int):
    return (select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
            .where(NtItem.recipient_crew_seq == crew_seq, NtRule.pop_yn == True))  # noqa: E712


def _crew_dict(it: NtItem, rule: NtRule, s: Session) -> dict:
    return {"item_seq": it.item_seq, "rule_cd": rule.rule_cd, "text": it.message,
            "importance": code_name(it.importance, session=s), "importance_cd": it.importance,
            "created_at": it.created_at}


def nt_crew_unread(crew_seq: int, *, session: Session | None = None) -> dict:
    """작업반의 안 읽은 알림: `{unread_cnt, latest: {item_seq, rule_cd, text, importance, created_at} | None}`(9.5절).
    `importance`는 이름(긴급·높음·보통), 코드는 `importance_cd`."""
    s = _sess(session)
    base = _crew_rows(s, crew_seq).where(NtItem.read_at.is_(None))
    cnt = s.scalar(select(func.count()).select_from(base.subquery())) or 0
    row = s.execute(base.order_by(NtItem.created_at.desc(), NtItem.item_seq.desc()).limit(1)).first()
    return {"unread_cnt": int(cnt), "latest": _crew_dict(row[0], row[1], s) if row else None}


def nt_crew_notices(crew_seq: int, *, limit: int = 50, read_days: int = 1, session: Session | None = None) -> list[dict]:
    """`GET /api/v1/pop/notices`: 안 읽은 알림과 최근 `read_days`일 안에 읽은 알림(최근 것이 먼저)."""
    s = _sess(session)
    cutoff = clock.now() - timedelta(days=read_days)
    q = _crew_rows(s, crew_seq).where((NtItem.read_at.is_(None)) | (NtItem.read_at >= cutoff))
    out = []
    for it, rule in s.execute(q.order_by(NtItem.created_at.desc(), NtItem.item_seq.desc()).limit(limit)):
        d = _crew_dict(it, rule, s)
        d.update({"rule_name": rule.rule_name, "link_url": it.link_url, "read_at": it.read_at,
                  "read_by_worker_seq": it.read_by_worker_seq})
        out.append(d)
    return out


def nt_crew_ack(item_seq: int, crew_seq: int, worker_seq: int, *, session: Session | None = None) -> dict:
    """`POST /api/v1/pop/notices/{알림}/ack`: 로그인한 작업자가 띠에서 [확인]하면 작업반 전체에서 읽음이 된다(7.12절).
    단말 작업반의 알림이 아니면 없는 알림으로 본다. 이미 읽은 알림은 처음 읽은 사람을 그대로 둔다."""
    s = _sess(session)
    it = s.get(NtItem, item_seq)
    if it is None or it.recipient_crew_seq != crew_seq:
        raise NotFound("없는 알림입니다.")
    already = it.read_at is not None
    if not already:
        it.read_at, it.read_by_worker_seq = clock.now(), worker_seq
        s.flush()
    return {"item_seq": it.item_seq, "read_at": it.read_at, "read_by_worker_seq": it.read_by_worker_seq,
            "already": already, "unread_cnt": nt_crew_unread(crew_seq, session=s)["unread_cnt"]}


# ================================================================ 다른 화면이 부르는 자리

def notify_account_locked(s: Session, u: SyUser) -> None:
    """`SY-ACCOUNT-LOCKED`(7.3절 3번): 관리 화면 계정이 잠기면 `SYSADMIN`에 알린다. 로그인 실패 처리를 깨뜨리지 않는다."""
    try:
        with s.begin_nested():
            nt_put("SY-ACCOUNT-LOCKED", [("U", x) for x in group_members("SYSADMIN", session=s)], {},
                   {"user_id": u.user_id, "fail_count": u.fail_count}, f"SY-ACCOUNT-LOCKED:{u.user_seq}:{clock.now().isoformat()}",
                   session=s)
    except Exception:  # noqa: BLE001
        log.warning("SY-ACCOUNT-LOCKED 알림을 넣지 못했습니다(%s)", u.user_id, exc_info=True)
