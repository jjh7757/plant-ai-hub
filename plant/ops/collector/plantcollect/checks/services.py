"""서비스 `/health`와 메일 중계 SMTP 응답. 응답 없음 2회 연속이면 상(AI 02 4.4절)."""

from __future__ import annotations

import smtplib
import time
from collections.abc import Callable

import httpx

from ..config import LABELS, Config
from ..model import SRC_SERVER, CheckResult, no_scheme

TIMEOUT = 5.0


def smtp_probe(host: str, port: int) -> tuple[bool, str]:
    """EHLO 응답을 본다(메일은 보내지 않는다)."""
    try:
        with smtplib.SMTP(host, port, timeout=TIMEOUT) as s:
            code, _ = s.ehlo()
        return code == 250, f"EHLO 응답 {code}"
    except (OSError, smtplib.SMTPException) as e:
        return False, f"{type(e).__name__}: {e}"[:200]


def check_services(cfg: Config, *, transport: httpx.BaseTransport | None = None,
                   probe: Callable[[str, int], tuple[bool, str]] = smtp_probe) -> list[CheckResult]:
    out: list[CheckResult] = []
    with httpx.Client(transport=transport, timeout=TIMEOUT) as c:
        for name, url in cfg.services:
            label = LABELS.get(name, name)
            t0 = time.perf_counter()
            try:
                r = c.get(url)
                ms = int((time.perf_counter() - t0) * 1000)
                ok, why = r.status_code == 200, f"HTTP {r.status_code}"
            except httpx.HTTPError as e:
                ms, ok, why = int((time.perf_counter() - t0) * 1000), False, f"{type(e).__name__}"
            out.append(CheckResult(
                check_id=f"svc:{name}", source=SRC_SERVER, category="서비스", asset=name,
                level="정상" if ok else "상", failed=not ok, fail_threshold=2,
                title=f"{label} 응답 없음(2회 연속)", ok_title=f"{label} 응답",
                detail=f"{no_scheme(url)} → {why}", metrics={"ok": ok, "elapsed_ms": ms}))
    if cfg.mail_smtp:
        host, _, port = cfg.mail_smtp.partition(":")
        ok, why = probe(host, int(port or 25))
        out.append(CheckResult(
            check_id="svc:mail-relay", source=SRC_SERVER, category="서비스", asset="mail-relay",
            level="정상" if ok else "상", failed=not ok, fail_threshold=2,
            title="메일 중계 SMTP 응답 없음(2회 연속)", ok_title="메일 중계 SMTP 응답",
            detail=f"{cfg.mail_smtp} → {why}", metrics={"ok": ok}))
    return out
