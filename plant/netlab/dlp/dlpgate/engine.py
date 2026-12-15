"""메일 한 통의 처리: 검사(별도 프로세스) → 도메인별 판정 → 기록 줄과 응답. milter 와 떼어 놓아 Docker 없이 시험한다."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import logline
from .config import Config, ConfigError, ConfigStore, Limits
from .rules import ALLOW, BLOCK, HOLD, Verdict, decide, worst
from .scan import Findings, quick_files, scan_message

APP_DIR = Path(__file__).resolve().parent.parent


@dataclass
class Outcome:
    action: str
    lines: list[str] = field(default_factory=list)       # 판정 기록(JSON 한 줄씩)
    errors: list[str] = field(default_factory=list)      # 오류 줄(사람이 읽는 한 줄)
    reply: str | None = None                             # 차단일 때 SMTP 응답 문구(ASCII, 규칙 코드와 문의처만)
    hold_reason: str | None = None                       # 보류일 때 큐에 적는 까닭(ASCII)


def _failed(raw: bytes, lim: Limits, why: str) -> Findings:
    """검사가 끝나지 못했다(시간·메모리 초과, 프로세스 죽음). 내용을 모르는 메일이므로 보류 대상이다."""
    files = quick_files(raw, lim.name_chars)
    return Findings(files=files, bytes=sum(x["bytes"] for x in files), unscannable=[why])


def run_worker(raw: bytes, conf_dir: Path, lim: Limits) -> tuple[Findings, str | None]:
    """검사 프로세스를 시간·메모리·CPU 상한을 걸어 돌린다. (결과, 오류 설명). 오류가 있어도 결과는 항상 돌려준다."""
    fd, path = tempfile.mkstemp(prefix="dlp-", suffix=".eml")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        cmd = ["sh", "-c", 'ulimit -v "$1"; ulimit -t "$2"; shift 2; exec "$@"', "sh", str(lim.worker_memory_mb * 1024), str(lim.worker_seconds + 5),
               sys.executable, "-B", "-m", "dlpgate.worker", str(conf_dir), path]
        try:
            cp = subprocess.run(cmd, cwd=APP_DIR, capture_output=True, timeout=lim.worker_seconds,
                                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1"})
        except subprocess.TimeoutExpired:
            return _failed(raw, lim, "검사 시간 상한 초과"), f"검사 시간 상한({lim.worker_seconds}초) 초과"
        if cp.returncode != 0:
            return _failed(raw, lim, "검사 프로세스 중단"), f"검사 프로세스가 비정상 종료({cp.returncode})"
        try:
            f = Findings.from_json(cp.stdout.decode("utf-8").strip().splitlines()[-1])
        except Exception:
            return _failed(raw, lim, "검사 결과를 읽지 못함"), "검사 결과를 읽지 못함"
        return f, (f"분석 중 예외 {f.error}" if f.error else None)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def inprocess(cfg: Config):
    """시험용: 별도 프로세스 없이 같은 프로세스에서 검사한다."""
    def run(raw: bytes) -> tuple[Findings, str | None]:
        f = scan_message(raw, cfg.policy, cfg.registry)
        return f, (f"분석 중 예외 {f.error}" if f.error else None)
    return run


def process(raw: bytes, *, cfg: Config, run, src: str | None, envelope_sender: str | None, rcpts: list[str],
            now: datetime | None = None) -> Outcome:
    """`run(raw)` 는 (Findings, 오류 설명)을 돌려주는 함수(run_worker 를 감싼 것 또는 inprocess)."""
    policy = cfg.policy
    now = now or datetime.now(ZoneInfo(policy.timezone))
    findings, error = run(raw)
    sender = logline.account_of(envelope_sender, policy)
    by_domain: dict[str, int] = {}
    for r in rcpts:
        d = r.strip("<> ").rpartition("@")[2].lower() or policy.internal_domains[0]
        by_domain[d] = by_domain.get(d, 0) + 1
    verdicts: dict[str, Verdict] = {d: decide(findings, policy, cfg.approvals, domain=d, sender=sender, now=now) for d in by_domain}
    action = worst([v.action for v in verdicts.values()])
    out = Outcome(action)
    mail = logline.mail_id(raw)
    for d, n in by_domain.items():
        # 한 통이 통째로 막히거나 잡히므로, 도메인 몫이 허용이었어도 기록의 처리는 실제로 일어난 일로 적는다
        out.lines.append(logline.dumps(logline.build(now=now, mail=mail, action=action, src=src, sender=sender, domain=d,
                                                     rcpt_count=n, policy=policy, v=verdicts[d], f=findings)))
    if error:
        out.errors.append(f"DLP 오류 id={mail} {error}")
    rules = sorted({r for v in verdicts.values() if v.action == action for r in v.rules} or set(),
                   key=["통제기술", "주민등록번호", "검사불가", "위장", "대외비"].index)
    codes = ",".join(policy.reply_codes[r] for r in rules) or "POLICY"
    if action == BLOCK:
        out.reply = f"Message blocked by the data loss prevention policy (rule: {codes}). Contact {policy.contact}."
    elif action == HOLD:
        out.hold_reason = f"DLP hold ({codes}); a security officer reviews it"
    return out
