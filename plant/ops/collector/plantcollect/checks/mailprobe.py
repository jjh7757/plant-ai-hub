"""메일 왕복(기본 15분마다 한 통). 시험 메일을 보내 메일함에 닿는지 본다(AI 25 2.4절).

설정 `PLANTCOLLECT_MAIL_PROBE = smtp=주소:포트,to=받는주소,api=메일함 API 주소`, 보내는 간격 `PLANTCOLLECT_MAIL_PROBE_EVERY_SEC`(기본 900, 최소 60).
수집기의 한 주기를 붙잡지 않도록 보내기와 찾기를 나눈다. 둘은 상태(`state.data["mailprobe"]`)로 이어진다.
1. 보내기: 마지막 보내기로부터 간격이 지났고 기다리는 표식이 없으면, 제목에 고유 표식(`[plantcollect-probe] <임의 값>`)을 넣은 메일 한 통을
   `to`로 보내고 표식과 보낸 시각을 상태에 두고 바로 돌아간다. 보내기 자체가 실패하면(연결·거절) `mail:probe:send` 상(2회 연속)이다.
   이때는 닿는지 알 수 없으므로 `mail:probe`는 판정하지 않는다.
2. 찾기: 이어지는 주기마다 메일함 API(지금은 mailpit만: `GET /api/v1/search`, `DELETE /api/v1/messages`)에서 그 표식을 한 번만 찾는다(시간 제한 5초).
   찾으면 `mail:probe` 정상, 메일을 지우고 표식을 지운다. 못 찾았고 보낸 지 60초가 넘었으면 `mail:probe` 상(2회 연속). 60초 안이면 다음 주기로 미룬다.
3. 수집기가 다시 시작돼도 상태에 남은 표식을 이어서 찾는다. 1시간이 넘은 표식은 판정하지 않고 남은 시험 메일을 지운다.

받는 주소와 메일 내용은 경보·상태에 싣지 않는다. `metrics`에는 걸린 초만 싣는다. 한 주기에 길어야 보내기 10초 또는 찾기 5초다.
"""

from __future__ import annotations

import secrets
import smtplib
import time
from typing import Any
from collections.abc import Callable
from email.message import EmailMessage

import httpx

from ..config import Config, MailProbeSpec
from ..model import SRC_MAIL, CheckResult, no_scheme

WAIT_SEC = 60.0  # 보낸 뒤 이만큼 지나도 못 찾으면 못 닿은 것이다
STALE_SEC = 3600.0  # 이보다 오래된 표식은 판정하지 않고 지운다
SEND_TIMEOUT = 10.0
API_TIMEOUT = 5.0
PREFIX = "[plantcollect-probe] "


def _result(check_id: str, level: str, title: str, ok_title: str, detail: str = "", **kw) -> CheckResult:
    return CheckResult(check_id=check_id, source=SRC_MAIL, category="메일 왕복", level=level, title=title, ok_title=ok_title, detail=detail,
                       asset="mail-probe", **kw)


def send(spec: MailProbeSpec, subject: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = "plantcollect-probe@" + spec.to.partition("@")[2]
    msg["To"] = spec.to
    msg.set_content("수집기의 메일 왕복 점검용 메일입니다. 자동으로 지워집니다.")
    with smtplib.SMTP(spec.smtp_host, spec.smtp_port, timeout=SEND_TIMEOUT) as s:
        s.send_message(msg)


def find(c: httpx.Client, spec: MailProbeSpec, token: str) -> list[str]:
    """메일함에서 이 표식의 제목을 가진 메일 번호들. API가 틀린 꼴을 주면 오류."""
    r = c.get(f"{spec.api}/api/v1/search", params={"query": f'subject:"{token}"', "limit": "5"})
    r.raise_for_status()
    return [str(m["ID"]) for m in r.json().get("messages") or [] if token in str(m.get("Subject", ""))]


def delete(c: httpx.Client, spec: MailProbeSpec, ids: list[str]) -> None:
    r = c.request("DELETE", f"{spec.api}/api/v1/messages", json={"IDs": ids})
    r.raise_for_status()


def check_mailprobe(cfg: Config, st: dict[str, Any], *, transport: httpx.BaseTransport | None = None,
                    sender: Callable[[MailProbeSpec, str], None] = send, wall: Callable[[], float] = time.time,
                    token: str | None = None) -> list[CheckResult]:
    """`st`는 상태 파일의 `mailprobe` 칸(`token`·`sent_at`·`last_sent`). 이 함수가 바꾼다. 판정할 것이 없으면 빈 목록."""
    spec = cfg.mail_probe
    if spec is None:
        return []
    now = wall()
    out: list[CheckResult] = []
    if st.get("token"):
        age = now - float(st.get("sent_at", 0))
        if age > STALE_SEC:  # 오래된 표식: 판정하지 않고 남은 시험 메일만 지운다
            _cleanup(spec, st["token"], transport)
            st.pop("token", None)
            st.pop("sent_at", None)
        else:
            out += _look(spec, st, age, transport)
    if not st.get("token") and now - float(st.get("last_sent", 0)) >= cfg.mail_probe_every_sec:
        out += _send(spec, st, now, sender, token or secrets.token_hex(6))
    return out


def _cleanup(spec: MailProbeSpec, tok: str, transport: httpx.BaseTransport | None) -> None:
    try:
        with httpx.Client(transport=transport, timeout=API_TIMEOUT) as c:
            ids = find(c, spec, tok)
            if ids:
                delete(c, spec, ids)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        pass


def _send(spec: MailProbeSpec, st: dict[str, Any], now: float, sender, tok: str) -> list[CheckResult]:
    sent = _result("mail:probe:send", "정상", "메일 왕복 시험 메일 보내기 실패(2회 연속)", "메일 왕복 시험 메일 보내기")
    st["last_sent"] = now  # 실패해도 간격은 지킨다(메일함이 멈춘 때 시험 메일을 쏟아 내지 않는다)
    try:
        sender(spec, PREFIX + tok)
    except (OSError, smtplib.SMTPException) as e:
        sent.level, sent.failed, sent.fail_threshold = "상", True, 2
        sent.detail = f"{spec.smtp_host}:{spec.smtp_port}로 보내지 못했습니다: {type(e).__name__}"
        return [sent]
    st["token"], st["sent_at"] = tok, now
    sent.detail = f"{spec.smtp_host}:{spec.smtp_port}로 보냈습니다"
    return [sent]


def _look(spec: MailProbeSpec, st: dict[str, Any], age: float, transport: httpx.BaseTransport | None) -> list[CheckResult]:
    """기다리는 시험 메일을 한 번 찾는다."""
    tok = st["token"]
    why = ""
    ids: list[str] = []
    try:
        with httpx.Client(transport=transport, timeout=API_TIMEOUT) as c:
            ids = find(c, spec, tok)
            if ids:
                try:
                    delete(c, spec, ids)
                except httpx.HTTPError:
                    pass  # 지우지 못해도 왕복은 된 것이다. 표식이 달라 다음 시험과 섞이지 않는다
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
        why = f"메일함 API 응답 실패({type(e).__name__})"
    if ids:
        st.pop("token", None)
        st.pop("sent_at", None)
        took = round(age, 1)
        return [_result("mail:probe", "정상", "", "메일 왕복", f"{no_scheme(spec.api)}에 {took}초 만에 닿았습니다", metrics={"seconds": took})]
    if age <= WAIT_SEC:
        return []  # 아직 기다리는 중이다. 다음 주기에 다시 찾는다
    st.pop("token", None)
    st.pop("sent_at", None)
    return [_result("mail:probe", "상", "메일 왕복 실패: 시험 메일이 메일함에 닿지 않음(2회 연속)", "메일 왕복",
                    f"{no_scheme(spec.api)}: {why or f'{int(WAIT_SEC)}초 안에 메일함에서 찾지 못했습니다'}", failed=True, fail_threshold=2)]
