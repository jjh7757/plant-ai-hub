"""브리핑(bf): 저장 뒤 처리 — 가명 토큰 되돌리기, 메일, 감사 `브리핑발송` (AI 01 4.2절 ⑪, 02 3.1절 ⑥).

- 저장된 본문(`bf_briefing.body`)은 가명 토큰(P001·C001) **그대로** 둔다. 사람에게 보일 때(메일·화면)만 되돌린다.
- 되돌리기는 **그 브리핑의 실행 범위**(`run:{agent}:{run_id}`)의 대응표만 쓴다(`tl.route.reveal`). 다른 실행의 토큰은 되돌리지 않는다.
  대응표는 24시간 뒤 지워지므로(`AU.BODY.PURGE`) 24시간이 지나면 토큰이 그대로 남는다(H03 "근거 항목(24시간 안)").
- P 토큰의 원값은 사번이다. 허브 사원 사전에 있으면 `서동민(120015)`처럼 성명을 붙여 보인다.
- 받는 사람: IT-OPS 그룹의 사용 중인 사원 계정(관리자 `hubadmin` 제외)의 메일. 보내기는 공용 `plant_common.mail`이다
  (`HUB_SMTP_HOST`가 있으면 사내 메일 중계, 없으면 `mail.log`에 기록만 한다).
- 메일이 실패해도 브리핑 저장은 되돌리지 않는다. 결과는 `send_result`(발송·기록만·일부실패·실패·수신자없음)와 감사 기록에 남는다.
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock, mail

from ..au import services as au
from ..sy.models import SyEmp, SyGroup, SyGroupMember, SyUser
from ..sy.services import IT_OPS, ST_ACTIVE, status_name, user_email
from ..tl.route import TOKEN_RE, reveal
from .models import BfBriefing

SEND_OK, SEND_LOG, SEND_PARTIAL, SEND_FAIL, SEND_NONE = "발송", "기록만", "일부실패", "실패", "수신자없음"
DEFAULT_SUBJECT = "[IT 운영 아침 점검]"


def scope_of(b: BfBriefing) -> str:
    return f"run:{b.agent_cd}:{b.run_id}"


def reveal_text(s: Session, scope: str, text: str, *, cache: dict[str, str] | None = None) -> tuple[str, int]:
    """글 안의 가명 토큰을 그 범위의 원값으로 되돌린다. (되돌린 글, 되돌린 토큰 수). 못 되돌리면 토큰을 그대로 둔다."""
    cache = cache if cache is not None else {}
    n = 0

    def one(m: re.Match) -> str:
        nonlocal n
        tok = m.group(0)
        if tok not in cache:
            raw = reveal(s, scope, tok)
            if raw is not None and tok.startswith("P"):
                emp = s.get(SyEmp, raw)
                if emp is not None and emp.emp_name:
                    raw = f"{emp.emp_name}({raw})"
            cache[tok] = raw if raw is not None else tok
        if cache[tok] != tok:
            n += 1
        return cache[tok]

    return TOKEN_RE.sub(one, text), n


def reveal_sections(s: Session, scope: str, sections: Any) -> tuple[Any, int]:
    cache: dict[str, str] = {}
    total = 0

    def walk(v: Any) -> Any:
        nonlocal total
        if isinstance(v, str):
            out, n = reveal_text(s, scope, v, cache=cache)
            total += n
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v

    return walk(sections), total


def render_text(sections: list[dict]) -> str:
    """구역 목록 → 메일 본문(평문). 구역 모양: `{title, lines[], table?{columns[], rows[][]}, model?}`."""
    out: list[str] = []
    for i, sec in enumerate(sections):
        if not isinstance(sec, dict):
            continue
        title = str(sec.get("title") or "")
        if i == 0:
            out.append(title)
        else:
            out.append(("■ " + title) if title else "■")
        for ln in sec.get("lines") or []:
            out.append(str(ln))
        t = sec.get("table")
        if isinstance(t, dict):
            cols = [str(c) for c in t.get("columns") or []]
            if cols:
                out.append(" | ".join(cols))
            for row in t.get("rows") or []:
                out.append(" | ".join(str(c) for c in row))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def subject_of(sections: list[dict], brief_date) -> str:
    first = sections[0] if sections and isinstance(sections[0], dict) else {}
    t = str(first.get("title") or "").strip().replace("\n", " ")
    return (t or f"{DEFAULT_SUBJECT} {brief_date}")[:200]


def recipients(s: Session) -> list[tuple[str, str]]:
    """IT-OPS 그룹의 사용 중인 사원 계정 → [(사번, 메일)]. 메일이 없는 사람은 뺀다."""
    q = (select(SyUser).join(SyGroupMember, SyGroupMember.user_seq == SyUser.user_seq)
         .join(SyGroup, SyGroup.group_seq == SyGroupMember.group_seq)
         .where(SyGroup.group_cd == IT_OPS, SyUser.emp_no.is_not(None)).order_by(SyUser.user_seq))
    out = []
    for u in s.scalars(q):
        addr = user_email(s, u)
        if status_name(u) == ST_ACTIVE and addr and (u.emp_no, addr) not in out:
            out.append((u.emp_no, addr))
    return out


def deliver(database, briefing_seq: int) -> dict:
    """저장된 브리핑을 되돌려 IT-OPS에게 메일로 보내고 결과를 남긴다(`send_result`, 감사 `브리핑발송`)."""
    with database.session() as s:
        b = s.get(BfBriefing, briefing_seq)
        sections = json.loads(b.body)
        shown, n_revealed = reveal_sections(s, scope_of(b), sections)
        subject = subject_of(shown, clock.to_real(b.brief_date))  # 제목이 없을 때의 날짜도 실제 날짜로(본문은 에이전트가 실제 날짜로 쓴다)
        body = render_text(shown)
        to = recipients(s)
        agent_cd, run_id = b.agent_cd, b.run_id
    smtp = isinstance(mail.mailer(), mail.SmtpMailer)
    sent = failed = 0
    errors: list[str] = []
    for emp_no, addr in to:
        try:
            mail.send(addr, subject, body)
            sent += 1
        except Exception as e:  # noqa: BLE001  한 사람의 실패가 나머지를 막지 않는다
            failed += 1
            errors.append(f"{emp_no}: {type(e).__name__}"[:80])
    result = (SEND_NONE if not to else SEND_FAIL if sent == 0 else SEND_PARTIAL if failed else SEND_OK if smtp else SEND_LOG)
    with database.session() as s:
        b = s.get(BfBriefing, briefing_seq)
        b.recipients = json.dumps([emp for emp, _ in to], ensure_ascii=False)
        b.send_result = result
    # 본문과 메일 주소는 감사 세부에 넣지 않는다(건수·사번만)
    au.record("브리핑발송", actor_kind=au.HUB, actor_id="bf", agent_cd=agent_cd, target=f"briefing:{briefing_seq}",
              result=result, detail={"run_id": run_id, "recipients": [emp for emp, _ in to], "sent": sent, "failed": failed,
                                     "revealed_tokens": n_revealed, "relay": "smtp" if smtp else "log", "errors": errors[:5]})
    return {"send_result": result, "recipients": len(to), "sent": sent, "failed": failed}
