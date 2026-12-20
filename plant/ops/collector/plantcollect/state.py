"""지난 상태 파일. 상태가 바뀔 때만 보내려면 지난 단계를 기억해야 한다. 비밀값은 없다(`data/`는 저장소에서 무시된다)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

MAX_PENDING = 500
MAX_DEAD = 100


def _empty() -> dict[str, Any]:
    return {"levels": {}, "latest": {}, "last_run": {}, "pending": [], "dead": [], "mail_cursor": None,
            "mail_acc": {"sent": 0, "deferred": 0, "bounced": 0, "since": None},
            "net_cursor": {}, "net_acc": {}, "rec": {}, "rec_pause": None, "host_prev": {}, "mailprobe": {}, "last_summary": None, "last_status": None}


class State:
    def __init__(self, path: Path, data: dict[str, Any] | None = None):
        self.path = path
        self.data = _empty()
        if data:
            self.data.update(data)

    @classmethod
    def load(cls, path: Path) -> "State":
        if path.exists():
            try:
                return cls(path, json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                # 상태 파일이 깨졌다: 새로 시작한다(지난 단계를 잃어 같은 이상이 한 번 더 알려질 수 있다)
                path.replace(path.with_suffix(".broken"))
        return cls(path)

    def save(self) -> None:
        self.data["pending"] = self.data["pending"][-MAX_PENDING:]
        self.data["dead"] = self.data["dead"][-MAX_DEAD:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # 바로가기
    levels = property(lambda self: self.data["levels"])
    latest = property(lambda self: self.data["latest"])
    last_run = property(lambda self: self.data["last_run"])
    pending = property(lambda self: self.data["pending"])
    dead = property(lambda self: self.data["dead"])
