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
