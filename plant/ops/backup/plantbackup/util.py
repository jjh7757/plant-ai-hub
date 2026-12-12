"""공용 작은 함수: 해시, 정규 JSON, 시각, 실행 ID."""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9), "KST")


def now() -> datetime:
    return datetime.now(KST).replace(microsecond=0)


def stamp(t: datetime | None = None) -> str:
    return (t or now()).strftime("%Y%m%dT%H%M%S")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(chunk):
            h.update(b)
    return h.hexdigest()


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def manifest_hash(manifest: dict) -> str:
    """목록 해시: `manifest_hash` 칸을 뺀 정규 JSON의 SHA-256."""
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    return sha256_text(canonical(body))


def new_run_id(target: str, kind: str, t: datetime | None = None) -> str:
    return f"{target}-{kind}-{stamp(t)}-{secrets.token_hex(2)}"[:64]
