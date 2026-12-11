"""메일 보내기(임시 비밀번호, 2단계 인증번호).

1차는 메일 서버가 없다. 기본 구현은 보낸 메일을 기억하고 로그와 파일(`mail_log_path`)에 남긴다.
운영에서 SMTP로 바꿀 때는 `set_mailer()`로 갈아 끼운다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import clock

log = logging.getLogger("plant.mail")


@dataclass
class Mail:
    to: str
    subject: str
    body: str


class Mailer(Protocol):
    def send(self, mail: Mail) -> None: ...


class LogMailer:
    def __init__(self, path: str | None = None):
        self.sent: list[Mail] = []
        self.path = Path(path) if path else None

    def send(self, mail: Mail) -> None:
        self.sent.append(mail)
        line = f"[{clock.now().isoformat()}] to={mail.to} subject={mail.subject}\n{mail.body}\n"
        log.info("메일(보내지 않고 기록): %s", line)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")


_mailer: Mailer = LogMailer()


def set_mailer(m: Mailer) -> None:
    global _mailer
    _mailer = m


def mailer() -> Mailer:
    return _mailer


def send(to: str, subject: str, body: str) -> None:
    _mailer.send(Mail(to, subject, body))


def mask_email(addr: str | None) -> str | None:
    if not addr or "@" not in addr:
        return addr
    name, _, domain = addr.partition("@")
    return (name[:2] + "***@" + domain) if len(name) > 2 else ("***@" + domain)


class SmtpMailer:
    """사내 메일 중계(`plant/ops/`, 03 6.2절)로 보낸다. 인증 없이 사내 대역에서만 받는 중계를 전제로 한다.
    보낸 사실은 로그에 받는 사람·제목만 남긴다(본문에는 인증번호·링크가 있을 수 있다)."""

    def __init__(self, host: str, port: int = 25, sender: str = "no-reply@plant.local", *, starttls: bool = False,
                 timeout: float = 10.0):
        self.host, self.port, self.sender, self.starttls, self.timeout = host, port, sender, starttls, timeout

    def send(self, mail: Mail) -> None:
        import smtplib
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, mail.to, mail.subject
        msg.set_content(mail.body)
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as s:
            if self.starttls:
                s.starttls()
            s.send_message(msg)
        log.info("메일 보냄(중계 %s:%s): to=%s subject=%s", self.host, self.port, mask_email(mail.to), mail.subject)


def mailer_from_env(prefix: str, log_path: str | None = None) -> Mailer:
    """`{PREFIX}_SMTP_HOST`가 있으면 중계로 보내는 `SmtpMailer`, 없으면 `LogMailer(log_path)`(개발·시연 기본).
    다른 칸: `{PREFIX}_SMTP_PORT`(기본 25), `{PREFIX}_SMTP_FROM`, `{PREFIX}_SMTP_STARTTLS`(1이면 사용)."""
    import os

    host = os.environ.get(f"{prefix}_SMTP_HOST", "").strip()
    if not host:
        return LogMailer(log_path)
    return SmtpMailer(host, int(os.environ.get(f"{prefix}_SMTP_PORT") or 25),
                      os.environ.get(f"{prefix}_SMTP_FROM") or f"no-reply-{prefix.lower()}@plant.local",
                      starttls=os.environ.get(f"{prefix}_SMTP_STARTTLS") == "1")
