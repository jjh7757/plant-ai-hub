"""공용 작은 함수: 해시, 정규 JSON, 시각, 실행 ID."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9), "KST")


def now() -> datetime:
    """한국 표준시. 시연에서는 `PLANTBACKUP_DEMO_TODAY`(다섯 시스템·허브의 `*_DEMO_TODAY`와 같은 날)로 날짜만 옮긴다.
    시각은 실제대로 흐른다(공용 `clock.set_today`와 같은 규칙). 보고의 시각을 허브의 "지금"과 맞추려는 것이다."""
    t = datetime.now(KST)
    d = os.environ.get("PLANTBACKUP_DEMO_TODAY", "").strip()
    if "@" in d:  # `시연날짜@실제기준일`: 옮기는 폭이 고정이라 다시 띄워도 같은 날짜가 나오고 실제 하루마다 하루씩 넘어간다
        from plant_common import clock

        t += clock.demo_offset(d, t.date())
    elif d:
        t += timedelta(days=(date.fromisoformat(d) - t.date()).days)
    return t.replace(microsecond=0)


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
