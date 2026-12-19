"""알림 엔진의 묶기·본문·보내기·배치 (설계서 01 7.8절, 4.7절). `notify.py`의 `nt_put`이 넣은 알림을 메일로 만든다.

흐름 (4.7절)
- 즉시형: `nt_put` → 알림(화면 즉시) + 메일 `대기`. 메일 묶음이 `단독`이면 `NT.MAIL.SEND`(1분)가 한 통씩 보낸다(`process_singles`).
- 일일·주간형: `NT.DAILY`가 ① 규칙마다 대상 추출 처리를 불러 `nt_put`에 넣고(`run_extractors`) ② 수신자 × 메일 묶음으로 모아
  개인별 한 통을 만들어(`process_group`) ③ 보낸다. 같은 `merge_key`는 한 줄로 합친다.
- 보내기: 공용 `mailer()`. 실패하면 5·10·20분 뒤 다시(`01.nt.mail_retry`번), 끝내 실패면 `실패` + 화면 알림 `SY-MAIL-FAIL`.

메일 본문 (구현에서 정한 것, 12절 표)
- 본문은 `<pre>` HTML이다(`nt_mail.body_html`). 글 틀은 4.10절의 견본과 같다: 머리 한 줄(왼쪽 제목, 오른쪽 `기준 일시`, 전체 69자),
  인사와 한 줄 요약, 규칙별 절(`■ 알림 이름 (중요도)`), 문구(62자에서 줄바꿈, 두 칸 들여쓰기), 오른쪽 맞춘 `(함께: …) [바로가기]` 줄, 꼬리.
  `[바로가기]`만 링크(`<a>`)이고 주소는 `01.site.base_url` + `link_url`이다. 글만 보려면 `mail_text(body_html)`.
- 가림: 통제기술 등급이거나, 수신자가 협력업체이고 대외비 이상이면 프로젝트명·작업명·문구를 넣지 않고
  "보안 등급 프로젝트 알림 n건 — 시스템에서 확인하세요"와 링크 하나만 싣는다(화면 알림은 가리지 않는다).
- 블록 틀(`block_tpl`): `{"blocks":[{"title", "rows": params의 목록 이름, "columns": [[열 이름, 행의 키], …]}]}`(03 seed가 정한 형식).
  `rows`가 가리키는 `params` 값이 목록이면 그 행들, 딕셔너리면 한 행. 이름이 `rows`인데 `params`에 그 이름이 없으면(M1처럼
  알림 하나가 표 한 줄) 알림의 `params` 자체가 한 행이다. 일일 메일은 절의 문구 줄 뒤에, 주간 메일은 알림마다 블록 순서대로 싣는다.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.db.engine import bind_session
from plant_common.errors import Conflict, Invalid
from plant_common.mail import Mail, mailer

from .models import NtItem, NtMail, NtRule, SyJob, SyUser
from .notify import EXTRACTORS, nt_put, render
from .services import config, grade_level, group_members

LINK = "[바로가기]"
WIDTH = 69  # 머리·`(함께: …) [바로가기]` 줄을 오른쪽에 맞추는 글자 수
WRAP = 62  # 문구를 줄바꿈하는 글자 수(들여쓰기 포함)
FOOT_GAP = 20
FOOT_LEFT = "알림 수신 설정: 내 프로필 > 알림 수신"
FOOT_RIGHT = "이 메일은 발신 전용입니다."
RETRY_BASE_MIN = 5  # 5분, 10분, 20분 …
MASK_PATH = "/notifications"  # 가린 메일의 링크(알림 목록)
WEEKDAYS = "월화수목금토일"


# ---------------------------------------------------------------- 작은 도우미


def _cd(s: Session, major: str, name: str) -> str:
    return code(major, name, session=s)


def site_name(s: Session) -> str:
    return str(config("01.site.name", "PMS", session=s))


def base_url(s: Session) -> str:
    return str(config("01.site.base_url", "", session=s) or "").rstrip("/")


def full_url(s: Session, link_url: str | None) -> str:
    link = link_url or ""
    return link if link.startswith("http") else base_url(s) + link


def _params(item: NtItem) -> dict:
    try:
        v = json.loads(item.params or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _wrap(text: str, indent: int, width: int = WRAP) -> list[str]:
    """공백 단위로 `width`자(들여쓰기 포함)까지 채워 줄을 바꾼다. 한 낱말이 더 길면 그대로 둔다."""
    pad = " " * indent
    lines: list[str] = []
    cur = ""
    for w in text.split():
        trial = f"{cur} {w}" if cur else w
        if cur and indent + len(trial) > width:
            lines.append(pad + cur)
            cur = w
        else:
            cur = trial
    lines.append(pad + cur)
    return lines


def _right(text: str) -> str:
    return text.rjust(WIDTH)


def _header(left: str, right: str) -> str:
    return left + " " * max(WIDTH - len(left) - len(right), 1) + right


def _footer() -> str:
    return FOOT_LEFT + " " * FOOT_GAP + FOOT_RIGHT


def to_html(text: str, links: list[str]) -> str:
    """글 본문을 `<pre>` HTML로. 본문의 `[바로가기]`를 차례대로 `links`의 주소로 잇는다."""
    it = iter(links)

    def sub(_m: re.Match) -> str:
        url = next(it, "")
        return f'<a href="{html.escape(url, quote=True)}">{LINK}</a>' if url else LINK

    return "<pre>" + re.sub(re.escape(LINK), sub, html.escape(text, quote=False)) + "</pre>"


def mail_text(body_html: str) -> str:
    """`to_html`의 본문에서 글만 꺼낸다."""
    t = re.sub(r"</?pre>", "", body_html)
    t = re.sub(r"<[^>]+>", "", t)
    return html.unescape(t)


@dataclass
class NtStats:
    put: int = 0  # 대상 추출로 넣은 알림 수
    mails: int = 0  # 만든 메일 수
    sent: int = 0
    failed: int = 0  # 재시도 끝에 실패한 메일
    retry: int = 0  # 이번에 실패해 다시 보낼 메일
    skipped: int = 0  # 메일 상태가 건너뜀·메일없음이 된 알림
    warnings: list[str] = field(default_factory=list)

    def detail(self) -> str:
        t = (f"넣은 알림 {self.put}건, 만든 메일 {self.mails}통(발송 {self.sent}, 실패 {self.failed}, 재시도 {self.retry}), "
             f"건너뜀 {self.skipped}건")
        if self.warnings:
            t += " / 경고: " + " ; ".join(self.warnings)
        return t[:1900]


def parse_detail(text: str | None) -> dict[str, int]:
    """`NtStats.detail()`로 적은 실행 상세에서 건수를 읽는다(01-10 배치 실행 탭). 못 읽으면 0."""
    out = {"put": 0, "mails": 0, "sent": 0, "failed": 0, "retry": 0, "skipped": 0}
    pats = {"put": r"넣은 알림 (\d+)건", "mails": r"만든 메일 (\d+)통", "sent": r"발송 (\d+)", "failed": r"실패 (\d+)",
            "retry": r"재시도 (\d+)", "skipped": r"건너뜀 (\d+)건"}
    for k, p in pats.items():
        m = re.search(p, text or "")
        if m:
            out[k] = int(m.group(1))
    return out


# ---------------------------------------------------------------- 가림 (7.8절)


def is_masked(s: Session, item: NtItem, user: SyUser) -> bool:
    """메일 본문을 가리는가: 알림 등급이 `통제기술`, 또는 수신자가 `협력업체`이고 등급이 `대외비` 이상."""
    lvl = grade_level(item.sec_grade_cd, session=s)
    if lvl >= 4:
        return True
    return lvl >= 3 and user.user_kind_cd == _cd(s, "1005", "협력업체")


def _masked_lines(s: Session, n: int) -> list[str]:
    return [f"보안 등급 프로젝트 알림 {n}건 — 시스템에서 확인하세요", _right(LINK)]


# ---------------------------------------------------------------- 블록 틀


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, list):
        return "; ".join(" ".join(_cell(x) for x in d.values()) if isinstance(d, dict) else _cell(d) for d in v)
    if isinstance(v, dict):
        return " ".join(_cell(x) for x in v.values())
    return str(v)


def block_rows(spec: dict, items: list[NtItem]) -> list[dict]:
    """블록 하나의 표 행. `rows`가 가리키는 값이 목록이면 그 행들, 딕셔너리면 한 행, 이름이 `rows`인데 없으면 알림의 `params` 한 행."""
    key = spec.get("rows")
    rows: list[dict] = []
    for it in items:
        p = _params(it)
        v = p.get(key)
        if isinstance(v, list):
            rows += [r for r in v if isinstance(r, dict)]
        elif isinstance(v, dict):
            rows.append(v)
        elif key == "rows" and "rows" not in p:
            rows.append(p)
    return rows


def render_blocks(block_tpl: str | None, items: list[NtItem], indent: str = "  ") -> list[str]:
    """블록 틀(JSON)로 표 글을 만든다. 틀이 비었거나 읽을 수 없으면 빈 목록."""
    if not block_tpl:
        return []
    try:
        blocks = json.loads(block_tpl).get("blocks") or []
    except (ValueError, AttributeError):
        return []
    out: list[str] = []
    for b in blocks:
        cols = [c for c in (b.get("columns") or []) if isinstance(c, (list, tuple)) and len(c) == 2]
        rows = block_rows(b, items)
        if not cols or not rows:
            continue
        out.append(f"{indent}▸ {b.get('title', '')}")
        out.append(f"{indent}  " + " | ".join(c[0] for c in cols))
        out += [f"{indent}  " + " | ".join(_cell(r.get(c[1])) for c in cols) for r in rows]
    return out


# ---------------------------------------------------------------- 줄 모으기(합치기)


@dataclass
class Line:
    rule: NtRule  # 대표 알림의 규칙(합친 알림 중 중요도가 가장 높은 규칙)
    item: NtItem  # 대표 알림
    tags: list[str]  # 합친 다른 규칙의 이름
    items: list[NtItem]  # 합친 알림 모두(대표 포함)
    masked: bool = False

    @property
    def importance_cd(self) -> str:
        return min(i.importance_cd for i in self.items)


def _rank(rule: NtRule, item: NtItem) -> tuple:
    return (rule.importance_cd, rule.sort_no, rule.rule_seq, item.item_seq)


def make_lines(s: Session, user: SyUser, pairs: list[tuple[NtItem, NtRule]]) -> list[Line]:
    """같은 `merge_key`의 알림을 한 줄로 합친다(7.8절 합치기). 키가 없으면 합치지 않는다."""
    groups: dict[str, list[tuple[NtItem, NtRule]]] = {}
    order: list[list[tuple[NtItem, NtRule]]] = []
    for it, rule in pairs:
        if it.merge_key:
            if it.merge_key not in groups:
                groups[it.merge_key] = []
                order.append(groups[it.merge_key])
            groups[it.merge_key].append((it, rule))
        else:
            order.append([(it, rule)])
    lines = []
    for grp in order:
        grp.sort(key=lambda p: _rank(p[1], p[0]))
        rep_item, rep_rule = grp[0]
        tags: list[str] = []
        for _, r in grp[1:]:
            if r.rule_name != rep_rule.rule_name and r.rule_name not in tags:
                tags.append(r.rule_name)
        lines.append(Line(rep_rule, rep_item, tags, [i for i, _ in grp],
                          masked=any(is_masked(s, i, user) for i, _ in grp)))
    return lines


def _tail(ln: Line) -> str:
    return (f"(함께: {', '.join(ln.tags)}) " if ln.tags else "") + LINK


def _section(s: Session, rule: NtRule, lines: list[Line], links: list[str], *, weekly: bool = False) -> list[str]:
    out = [f"■ {rule.rule_name}" + ("" if weekly else f" ({code_name(rule.importance_cd)})")]
    for ln in lines:
        if ln.item.message:
            out += _wrap(ln.item.message, 2)
            out.append(_right(_tail(ln)))
            links.append(full_url(s, ln.item.link_url))
    if rule.block_tpl:
        out += render_blocks(rule.block_tpl, [i for ln in lines for i in ln.items])
    return out


def _sections(s: Session, lines: list[Line], links: list[str], *, weekly: bool = False) -> list[list[str]]:
    by_rule: dict[int, tuple[NtRule, list[Line]]] = {}
    for ln in lines:
        by_rule.setdefault(ln.rule.rule_seq, (ln.rule, []))[1].append(ln)
    ordered = sorted(by_rule.values(), key=lambda rl: (rl[0].importance_cd, rl[0].sort_no, rl[0].rule_seq))
    return [_section(s, r, ls, links, weekly=weekly) for r, ls in ordered]


def _compose(head: list[str], parts: list[list[str]]) -> str:
    """머리 줄들, 빈 줄, 절들(사이에 빈 줄), 빈 줄, 꼬리."""
    out = [*head, ""]
    for i, p in enumerate(parts):
        if i:
            out.append("")
        out += p
    if parts:
        out.append("")
    out.append(_footer())
    return "\n".join(out)


def _masked_block(s: Session, n: int, links: list[str]) -> list[str]:
    links.append(base_url(s) + MASK_PATH)
    return _masked_lines(s, n)


# ---------------------------------------------------------------- 메일 본문 만들기


def daily_clock(s: Session) -> str:
    """일일 메일 머리의 기준 시각 = `NT.DAILY`의 실행 시각(01-15에서 바꾸면 따라 바뀐다)."""
    job = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).first()
    t = job.run_time if job is not None and job.run_time is not None else config("01.nt.daily_time", None, session=s)
    return t.strftime("%H:%M") if t is not None else "09:00"


def build_daily(s: Session, user: SyUser, lines: list[Line], base: date) -> tuple[str, str, list[str]]:
    """일일 알림 메일: (제목, 글 본문, 링크 목록)."""
    site = site_name(s)
    title = f"[{site}] {base.isoformat()} 오늘의 알림"
    urgent = {_cd(s, "1102", "긴급"), _cd(s, "1102", "높음")}
    n_urgent = sum(1 for ln in lines if ln.importance_cd in urgent)
    greet = (f"{user.user_name}님, 즉시 확인할 알림이 {n_urgent}건 있습니다." if n_urgent
             else f"{user.user_name}님, 오늘의 알림이 {len(lines)}건 있습니다.")
    links: list[str] = []
    parts = _sections(s, [ln for ln in lines if not ln.masked], links)
    masked = [ln for ln in lines if ln.masked]
    if masked:
        parts.append(_masked_block(s, len(masked), links))
    return title, _compose([_header(title, f"기준 {base.isoformat()} {daily_clock(s)}"), greet], parts), links


def week_of(base: date) -> tuple[int, int, date, date]:
    """(연도, 주차, 월요일, 일요일). ISO 주차."""
    iso = base.isocalendar()
    mon = base - timedelta(days=base.weekday())
    return iso.year, iso.week, mon, mon + timedelta(days=6)


def build_weekly(s: Session, user: SyUser, lines: list[Line], base: date) -> tuple[str, str, list[str]]:
    """주간 업무 보고 메일: 머리 `연도 n주차 · 기간`, 인사와 한 줄 요약, 알림마다 블록 틀 순서대로."""
    year, wk, mon, sun = week_of(base)
    period = f"{year}년 {wk}주차 · {mon:%m.%d}~{sun:%m.%d}"
    title = f"[{site_name(s)}] {period} 주간 업무 보고"
    risk = None
    for ln in lines:
        v = (_params(ln.item).get("summary") or {})
        if isinstance(v, dict) and v.get("risk_cnt") is not None:
            risk = v["risk_cnt"]
            break
    summary = f"지연 위험 작업 {risk}건이 있습니다." if risk is not None else f"이번 주 보고 항목이 {len(lines)}건 있습니다."
    links: list[str] = []
    parts = _sections(s, [ln for ln in lines if not ln.masked], links, weekly=True)
    masked = [ln for ln in lines if ln.masked]
    if masked:
        parts.append(_masked_block(s, len(masked), links))
    head = [_header(period, "주간 업무 보고"), f"{user.user_name}님, 이번 주 업무 보고입니다. {summary}"]
    return title, _compose(head, parts), links


def title_values(s: Session, item: NtItem) -> dict:
    """제목 틀에 채울 값: `nt_put`이 줄 틀에 쓴 값(대상 + params)과 같고 `site_name`을 더한다."""
    vals: dict = {"site_name": site_name(s)}
    for k, v in (("pjt_seq", item.pjt_seq), ("ref_table", item.ref_table), ("ref_seq", item.ref_seq), ("task_key", item.task_key)):
        if v is not None:
            vals[k] = v
    vals.update(_params(item))
    return vals


def build_single(s: Session, user: SyUser, item: NtItem, rule: NtRule) -> tuple[str, str, list[str]]:
    """단독 메일: 규칙의 제목 틀이 제목, 본문은 문구와 바로가기."""
    links: list[str] = []
    if is_masked(s, item, user):
        subject = f"[{site_name(s)}] 보안 등급 프로젝트 알림 1건"
        lines = _masked_lines(s, 1)
        links.append(base_url(s) + MASK_PATH)
    else:
        subject = render(rule.title_tpl, title_values(s, item)) or rule.rule_name
        lines = _wrap(item.message, 0) + [_right(LINK)]
        links.append(full_url(s, item.link_url))
        if rule.block_tpl:
            lines += [""] + render_blocks(rule.block_tpl, [item], indent="")
    text = "\n".join([*lines, "", _footer()])
    return subject[:200], text, links


# ---------------------------------------------------------------- 메일 만들기·보내기


def _eligible(s: Session, item: NtItem, user: SyUser | None, stats: NtStats) -> bool:
    """메일을 만들기 직전 확인: 계정이 `사용`이 아니면 `건너뜀`, 이메일이 없으면 `메일없음`(7.8절 넣기 2·4.7절 표)."""
    if user is None or user.is_deleted or user.acct_status_cd != _cd(s, "1006", "사용"):
        item.mail_status_cd = _cd(s, "1104", "건너뜀")
        stats.skipped += 1
        return False
    if not (user.email or "").strip():
        item.mail_status_cd = _cd(s, "1104", "메일없음")
        stats.skipped += 1
        return False
    return True


def _mark_merged_skip(s: Session, item: NtItem) -> None:
    item.mail_status_cd = _cd(s, "1104", "건너뜀")
    p = _params(item)
    p["_skip"] = "합침"
    item.params = json.dumps(p, ensure_ascii=False, default=str)


def skip_if_merged(s: Session, item: NtItem) -> bool:
    """같은 사람·같은 날·같은 `merge_key`의 앞 알림이 `단독` 메일로 이미 나갔으면(또는 나가는 중이면) 이 알림의 메일은
    `건너뜀`(사유 "합침")이다. 건너뛰었으면 True."""
    if not item.merge_key:
        return False
    ok = [_cd(s, "1104", "발송"), _cd(s, "1104", "대기")]
    hit = s.scalars(
        select(NtItem.item_seq).join(NtMail, NtMail.mail_seq == NtItem.mail_seq).where(
            NtItem.recipient_seq == item.recipient_seq, NtItem.merge_key == item.merge_key, NtItem.base_date == item.base_date,
            NtItem.item_seq < item.item_seq, NtMail.mail_group_cd == _cd(s, "1103", "단독"), NtMail.status_cd.in_(ok))).first()
    if hit is None:
        return False
    _mark_merged_skip(s, item)
    return True


def _new_mail(s: Session, user: SyUser, group_cd: str, base: date, subject: str, text: str, links: list[str],
              items: list[NtItem], job_run_seq: int | None) -> NtMail:
    now = clock.now()
    mail = NtMail(recipient_seq=user.user_seq, to_addr=user.email.strip(), mail_group_cd=group_cd, base_date=base,
                  subject=subject[:200], body_html=to_html(text, links), item_count=len(items),
                  status_cd=_cd(s, "1104", "대기"), try_count=0, next_try_at=now, queued_at=now, job_run_seq=job_run_seq)
    s.add(mail)
    s.flush()
    for it in items:
        it.mail_seq = mail.mail_seq  # 메일 상태는 보낼 때까지 `대기`
    s.flush()
    return mail


def _set_items(s: Session, mail: NtMail, status: str, now: datetime | None = None) -> None:
    items = list(s.scalars(select(NtItem).where(NtItem.mail_seq == mail.mail_seq)))
    for it in items:
        it.mail_status_cd = status
    if now is not None:
        for r in s.scalars(select(NtRule).where(NtRule.rule_seq.in_({i.rule_seq for i in items} or [-1]))):
            r.last_sent_at = now


def deliver(s: Session, mail: NtMail, stats: NtStats) -> str:
    """메일 한 통을 보내 본다. 성공 `발송`. 실패하면 5·10·20분 뒤 다시(`01.nt.mail_retry`번까지) 하고, 끝내 실패면 `실패` +
    `SY-MAIL-FAIL`. 결과 상태 이름을 돌려준다(`발송`·`대기`·`실패`)."""
    now = clock.now()
    mail.try_count = int(mail.try_count or 0) + 1
    try:
        mailer().send(Mail(to=mail.to_addr, subject=mail.subject, body=mail.body_html))
    except Exception as e:  # 메일 서버 오류 등
        mail.last_error = f"{type(e).__name__}: {e}"[:480]
        retries = int(config("01.nt.mail_retry", 3, session=s) or 0)
        if mail.try_count <= retries:
            mail.next_try_at = now + timedelta(minutes=RETRY_BASE_MIN * 2 ** (mail.try_count - 1))
            stats.retry += 1
            s.flush()
            return "대기"
        mail.status_cd = _cd(s, "1104", "실패")
        mail.next_try_at = None
        _set_items(s, mail, mail.status_cd)
        stats.failed += 1
        nt_put("SY-MAIL-FAIL", group_members("SYSADMIN", session=s), {"ref_table": "nt_mail", "ref_seq": mail.mail_seq},
               {"to_addr": mail.to_addr, "try_count": mail.try_count, "error": (mail.last_error or "")[:150]},
               dedup_key=f"mail:{mail.mail_seq}", base_date=now.date(), session=s)
        s.flush()
        return "실패"
    mail.status_cd = _cd(s, "1104", "발송")
    mail.sent_at = now
    mail.next_try_at = None
    mail.last_error = None
    _set_items(s, mail, mail.status_cd, now)
    stats.sent += 1
    s.flush()
    return "발송"


def send_due(s: Session, stats: NtStats, now: datetime | None = None) -> None:
    """보낼 때가 된 `대기` 메일(재시도·`재발송`)을 보낸다."""
    t = now or clock.now()
    due = s.scalars(select(NtMail).where(NtMail.status_cd == _cd(s, "1104", "대기"),
                                         (NtMail.next_try_at.is_(None)) | (NtMail.next_try_at <= t)).order_by(NtMail.mail_seq))
    for mail in list(due):
        deliver(s, mail, stats)


def resend(s: Session, mail_seq: int) -> NtMail:
    """`재발송`: 실패한 메일을 `대기`로 되돌린다(시도횟수 0). 다음 `NT.MAIL.SEND`가 보낸다. 실패가 아니면 `Conflict`."""
    mail = s.get(NtMail, mail_seq)
    if mail is None:
        raise Invalid("없는 메일입니다. 다시 조회하십시오.")
    if mail.status_cd != _cd(s, "1104", "실패"):
        raise Conflict("실패한 메일만 다시 보낼 수 있습니다.")
    mail.status_cd = _cd(s, "1104", "대기")
    mail.try_count = 0
    mail.next_try_at = clock.now()
    _set_items(s, mail, mail.status_cd)
    s.flush()
    return mail


def _waiting(s: Session, group_name: str, upto: date | None = None) -> list[tuple[NtItem, NtRule]]:
    q = (select(NtItem, NtRule).join(NtRule, NtRule.rule_seq == NtItem.rule_seq)
         .where(NtItem.mail_status_cd == _cd(s, "1104", "대기"), NtItem.mail_seq.is_(None), NtItem.is_test == False,  # noqa: E712
                NtRule.mail_group_cd == _cd(s, "1103", group_name), NtRule.mail_yn == True)  # noqa: E712
         .order_by(NtItem.item_seq))
    if upto is not None:
        q = q.where(NtItem.base_date <= upto)
    return [(i, r) for i, r in s.execute(q).all()]


def process_singles(s: Session, stats: NtStats, job_run_seq: int | None = None) -> None:
    """`단독` 규칙의 대기 알림을 한 건씩 메일로 만들어 보낸다(`NT.MAIL.SEND`). 앞 알림이 이미 나갔으면 합침 건너뜀."""
    single = _cd(s, "1103", "단독")
    for item, rule in _waiting(s, "단독"):
        user = s.get(SyUser, item.recipient_seq)
        if not _eligible(s, item, user, stats) or skip_if_merged(s, item):
            continue
        subject, text, links = build_single(s, user, item, rule)
        mail = _new_mail(s, user, single, item.base_date, subject, text, links, [item], job_run_seq)
        stats.mails += 1
        deliver(s, mail, stats)


def process_group(s: Session, group_name: str, base: date, stats: NtStats, job_run_seq: int | None = None) -> None:
    """일일 알림 메일·주간 업무 보고 메일: 대기 알림을 수신자별로 모아 한 통씩 만들어 보낸다(`NT.DAILY` ③·④)."""
    weekly = group_name == "주간 업무 보고 메일"
    by_user: dict[int, list[tuple[NtItem, NtRule]]] = {}
    for item, rule in _waiting(s, group_name, upto=base):
        by_user.setdefault(item.recipient_seq, []).append((item, rule))
    for user_seq, pairs in sorted(by_user.items()):
        user = s.get(SyUser, user_seq)
        pairs = [(i, r) for i, r in pairs if _eligible(s, i, user, stats)]
        pairs = [(i, r) for i, r in pairs if not skip_if_merged(s, i)]
        if not pairs:
            continue
        lines = make_lines(s, user, pairs)
        subject, text, links = (build_weekly if weekly else build_daily)(s, user, lines, base)
        mail = _new_mail(s, user, _cd(s, "1103", group_name), base, subject, text, links, [i for i, _ in pairs], job_run_seq)
        stats.mails += 1
        deliver(s, mail, stats)


# ---------------------------------------------------------------- 대상 추출 (NT.DAILY ②)


def find_extractor(rule: NtRule):
    """`@nt_extractor`로 등록된 처리를 찾는다: 규칙의 `extractor` 칸 이름을 먼저, 없으면 규칙코드. 없으면 None."""
    return EXTRACTORS.get(rule.extractor or "") or EXTRACTORS.get(rule.rule_cd)


def run_extractors(s: Session, base: date, *, weekly: bool, stats: NtStats) -> None:
    """일일(그리고 `weekly`면 주간) 규칙마다 대상 추출 처리를 불러 `nt_put`에 넣는다. 한 처리가 실패해도 다른 규칙은 계속하고
    실패는 경고로 남긴다. 등록된 처리가 없는 규칙(아직 만들지 않은 모듈)은 조용히 건너뛴다."""
    timings = [_cd(s, "1101", "일일")] + ([_cd(s, "1101", "주간")] if weekly else [])
    rules = list(s.scalars(select(NtRule).where(NtRule.use_yn == True, NtRule.timing_cd.in_(timings))  # noqa: E712
                           .order_by(NtRule.rule_seq)))
    for rule in rules:
        fn = find_extractor(rule)
        if fn is None:
            continue
        try:
            with s.begin_nested(), bind_session(s):
                made = 0
                for entry in fn(base) or []:
                    recipients, target, params, dedup_key, *rest = entry
                    importance = rest[0] if len(rest) > 0 else None
                    merge_key = rest[1] if len(rest) > 1 else None
                    made += len(nt_put(rule.rule_cd, list(recipients), target, params, dedup_key, importance, merge_key,
                                       base_date=base, src=f"예약:{rule.rule_cd}", session=s))
            stats.put += made
        except Exception as e:  # 한 규칙의 실패가 다른 규칙을 막지 않는다
            stats.warnings.append(f"{rule.rule_cd}: 대상 추출 실패({type(e).__name__}: {str(e)[:120]})")


def weekly_today(s: Session, base: date) -> bool:
    """`01.nt.weekly_day`(월 등)가 기준일의 요일이면 참."""
    name = str(config("01.nt.weekly_day", "월", session=s) or "월").strip()[:1]
    return name in WEEKDAYS and base.isoweekday() == WEEKDAYS.index(name) + 1


def run_daily(s: Session, base: date, job_run_seq: int | None = None) -> NtStats:
    """`NT.DAILY` 한 번: ② 대상 추출 → ③ 묶기 → ④ 발송. `01.nt.weekly_day`면 주간 규칙·주간 업무 보고 메일도.
    같은 기준일에 다시 돌려도 중복 키가 같은 알림을 거르고 아직 `대기`인 알림만 묶는다."""
    stats = NtStats()
    weekly = weekly_today(s, base)
    run_extractors(s, base, weekly=weekly, stats=stats)
    process_group(s, "일일 알림 메일", base, stats, job_run_seq)
    if weekly:
        process_group(s, "주간 업무 보고 메일", base, stats, job_run_seq)
    return stats


def run_mail_send(s: Session, job_run_seq: int | None = None) -> NtStats:
    """`NT.MAIL.SEND` 한 번: 단독 메일 만들기·보내기, 그리고 재시도·`재발송` 대기 메일 보내기."""
    stats = NtStats()
    process_singles(s, stats, job_run_seq)
    send_due(s, stats)
    return stats


# ---------------------------------------------------------------- 미리 보기·시험 발송 (5.9절)

SAMPLES = {
    "pjt_no": "HRS-260202-001", "pjt_name": "청솔복합 2단계 HRSG 제작", "task_name": "2호기 고압 모듈 조립",
    "user_name": "홍길동", "login_id": "100001", "site_name": "PMS", "delay_text": "착수 1일 지연", "days": 21, "n": 3,
    "task_count": 3, "count": 3, "hours": 26, "if_no": "IF-PMS-01", "if_key": "SAMPLE-KEY", "try_count": 3, "error": "연결 오류",
    "to_addr": "user@example.invalid", "reason": "퇴직", "dept_name": "설계1팀", "hold_reason": "프로젝트 없음", "change": "권한그룹",
    "target_label": "SYSADMIN", "actor_name": "관리자", "menu_name": "프로젝트 WBS",
}
_PH = re.compile(r"\{(\w+)\}")


def sample_values(rule: NtRule) -> dict:
    """틀의 자리표시자에 넣을 견본 값. 모르는 이름은 `〈이름〉`으로 보인다."""
    names = set(_PH.findall(" ".join([rule.title_tpl or "", rule.line_tpl or "", rule.link_tpl or ""])))
    return {n: SAMPLES.get(n, f"〈{n}〉") for n in names} | {"pjt_seq": 1, "task_key": "00000000-0000-0000-0000-000000000000"}


def preview(s: Session, rule: NtRule) -> dict:
    """규칙의 틀을 견본 값으로 채운다: `{title, line, link, blocks}`."""
    v = sample_values(rule)
    blocks = []
    try:
        for b in json.loads(rule.block_tpl or "{}").get("blocks") or []:
            blocks.append({"title": b.get("title"), "columns": [c[0] for c in b.get("columns") or []]})
    except ValueError:
        pass
    return {"rule_cd": rule.rule_cd, "title": render(rule.title_tpl, v), "line": render(rule.line_tpl, v),
            "link": full_url(s, render(rule.link_tpl, v)), "blocks": blocks}


def send_test(s: Session, rule: NtRule, user: SyUser) -> NtMail:
    """`시험 발송`: 누른 사람에게만 견본 메일 한 통(알림 기록에 `시험` 표시, 종에는 나타나지 않는다). 이메일이 없으면 `Invalid`.
    보내지 못하면 재시도 없이 메일을 `실패`로 남기고 돌려준다(부르는 쪽이 `status_cd`를 본다)."""
    if not (user.email or "").strip():
        raise Invalid("내 계정에 이메일이 없어 시험 메일을 보낼 수 없습니다.")
    pv = preview(s, rule)
    now = clock.now()
    item = NtItem(rule_seq=rule.rule_seq, recipient_seq=user.user_seq, base_date=now.date(), dedup_key=f"test:{now.isoformat()}:{rule.rule_cd}",
                  pjt_seq=None, sec_grade_cd=_cd(s, "1008", "사내"), importance_cd=rule.importance_cd, message=pv["line"][:500],
                  params=json.dumps({"시험": True}, ensure_ascii=False), link_url=render(rule.link_tpl, sample_values(rule))[:400],
                  screen_yn=False, mail_status_cd=_cd(s, "1104", "대기"), is_test=True, created_src=f"user:{user.user_seq}")
    s.add(item)
    s.flush()
    text = "\n".join([f"(시험 발송) {pv['line']}".strip(), _right(LINK), "", _footer()])
    mail = _new_mail(s, user, rule.mail_group_cd, now.date(), f"[시험] {pv['title'] or rule.rule_name}", text, [pv["link"]], [item], None)
    stats = NtStats()
    state = deliver(s, mail, stats)
    if state != "발송":
        mail.status_cd = _cd(s, "1104", "실패")
        mail.next_try_at = None
        _set_items(s, mail, mail.status_cd)
        s.flush()
    return mail
