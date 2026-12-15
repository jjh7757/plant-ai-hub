"""판정 기록 한 줄(JSON). 모양은 docs/설계/50-AI/07-자료-유출-방지.md 3절이 계약이다.
제목·본문·찾은 개인정보는 적지 않는다. 파일 이름은 100자까지."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .config import Policy
from .rules import Verdict
from .scan import Findings

SCHEMA = 1
_LINE_BREAKS = {" ": "\\u2028", " ": "\\u2029", "\x85": "\\u0085"}


def mail_id(raw_key: bytes) -> str:
    """같은 메일이면 같은 12자(내용 해시)."""
    return hashlib.sha256(raw_key).hexdigest()[:12]


def account_of(envelope_sender: str | None, policy: Policy) -> str | None:
    """봉투 보낸 사람이 사내 도메인이고 계정 목록에 있을 때만 계정 이름. 아니면 None."""
    if not envelope_sender or "@" not in envelope_sender:
        return None
    local, _, domain = envelope_sender.strip("<> ").rpartition("@")
    local, domain = local.lower(), domain.lower()
    return local if policy.is_internal(domain) and local in policy.accounts else None


def build(*, now: datetime, mail: str, action: str, src: str | None, sender: str | None, domain: str, rcpt_count: int,
          policy: Policy, v: Verdict, f: Findings) -> dict:
    return {
        "dlp": SCHEMA,
        "at": now.isoformat(timespec="seconds"),
        "id": mail,
        "action": action,
        "src": src,
        "sender": sender,
        "sender_known": sender is not None,
        "rcpt_domain": domain,
        "rcpt_count": rcpt_count,
        "partner": policy.partner_name(domain),
        "internal": policy.is_internal(domain),
        "grade": v.grade,
        "rules": list(v.rules),
        "docs": list(v.docs),
        "files": [{"name": x["name"][:policy.limits.name_chars], "bytes": x["bytes"], "type": x["type"]} for x in f.files],
        "bytes": f.bytes,
        "approval": v.approval,
        "approval_near": v.approval_near,
        "subject_len": f.subject_len,
    }


def dumps(rec: dict) -> str:
    """한 줄을 보장한다. ensure_ascii=False 라도 줄바꿈으로 읽히는 U+2028 등은 따로 이스케이프한다."""
    s = json.dumps(rec, ensure_ascii=False, separators=(", ", ": "))
    for ch, esc in _LINE_BREAKS.items():
        s = s.replace(ch, esc)
    return s
