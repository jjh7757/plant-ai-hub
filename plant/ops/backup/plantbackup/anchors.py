"""감사 앵커 수거(IF-AI-23)와 추가 전용 보관 파일(AI 02 4.3절, 01 6.2절).

백업 구역은 허브가 쓸 수 없는 곳에 앵커 사본을 쌓는다. 한 줄이 한 앵커이고 파일은 열어서 덧붙이기만 한다
(`open(..., "a")`). 줄마다 `line_hash = SHA-256(앞 줄의 line_hash + 정규 JSON)`을 두어, 파일을 고치거나 지우면
`verify_file`이 드러낸다. 같은 앵커 순번은 한 번만 쌓이고, 다시 가져와 해시가 다르면 어긋남이다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from plant_common.integration.client import IfClient

from .config import Config
from .hubclient import ANCHOR_PATH, load_client
from .util import canonical, sha256_text

GENESIS = "0" * 64


class AnchorMismatch(Exception):
    """이미 보관한 앵커와 같은 순번인데 해시가 다르다(허브 쪽 사슬이 바뀌었을 수 있다)."""


def read_all(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def verify_file(path: Path) -> list[str]:
    """보관 파일의 줄 해시 사슬과 순번 순서를 검사한다. 문제 목록(빈 목록이면 정상)."""
    problems, prev, last_seq = [], GENESIS, 0
    for i, row in enumerate(read_all(path), start=1):
        body = {k: v for k, v in row.items() if k != "line_hash"}
        if sha256_text(prev + canonical(body)) != row.get("line_hash"):
            problems.append(f"{i}번째 줄의 해시가 맞지 않습니다(보관 파일이 바뀌었습니다).")
        if body.get("anchor_seq", 0) <= last_seq:
            problems.append(f"{i}번째 줄의 앵커 순번이 앞 줄보다 크지 않습니다.")
        prev, last_seq = row.get("line_hash", ""), body.get("anchor_seq", 0)
    return problems


def append(path: Path, incoming: list[dict]) -> tuple[int, list[str]]:
    """새 앵커만 덧붙인다. 반환: (덧붙인 수, 어긋남 목록). 이미 있는 순번은 건너뛰되 해시가 다르면 어긋남이다."""
    rows = read_all(path)
    have = {r["anchor_seq"]: r for r in rows}
    prev = rows[-1]["line_hash"] if rows else GENESIS
    last = rows[-1]["anchor_seq"] if rows else 0
    conflicts, added = [], 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for a in sorted(incoming, key=lambda x: x["anchor_seq"]):
            seq = a["anchor_seq"]
            if seq in have:
                old = have[seq]
                if old["hash"] != a["hash"] or old["last_event_seq"] != a["last_event_seq"]:
                    conflicts.append(f"앵커 {seq}: 보관한 해시와 허브가 준 해시가 다릅니다.")
                continue
            if seq <= last:
                conflicts.append(f"앵커 {seq}: 이미 더 큰 순번({last})까지 쌓았는데 빠진 순번이 뒤늦게 왔습니다.")
                continue
            body = {"anchor_seq": seq, "last_event_seq": a["last_event_seq"], "hash": a["hash"],
                    "event_count": a.get("event_count"), "anchored_at": a.get("anchored_at")}
            body["line_hash"] = sha256_text(prev + canonical(body))
            f.write(json.dumps(body, ensure_ascii=False, sort_keys=True) + "\n")
            prev, last = body["line_hash"], seq
            added += 1
    return added, conflicts


@dataclass
class FetchResult:
    fetched: int = 0
    added: int = 0
    conflicts: list[str] = field(default_factory=list)
    error: str | None = None
    problems: list[str] = field(default_factory=list)  # 보관 파일 자체의 문제


def fetch(cfg: Config, client: IfClient | None = None, *, from_start: bool = False) -> FetchResult:
    """IF-AI-23로 `after_seq` 이후 앵커를 모두(쪽 단위) 가져와 쌓는다. `from_start`면 처음부터 받아 보관본과 대조한다."""
    res = FetchResult()
    res.problems = verify_file(cfg.anchor_path)
    client = client or load_client(cfg)
    rows = read_all(cfg.anchor_path)
    after = 0 if from_start else (rows[-1]["anchor_seq"] if rows else 0)
    while True:
        r = client.request("GET", ANCHOR_PATH, params={"after_seq": after})
        if not r.ok:
            res.error = f"HTTP {r.status}" if r.status else (r.error or "연결 오류")
            return res
        data = r.body if isinstance(r.body, dict) else {}
        # 응답은 자료 본문 그대로(연동 계약 6절 예외)이거나 `data`에 싸여 있을 수 있다
        data = data.get("data", data) if "anchors" not in data else data
        got = data.get("anchors") or []
        res.fetched += len(got)
        added, conf = append(cfg.anchor_path, got)
        res.added += added
        res.conflicts += conf
        if not data.get("has_more") or not got:
            return res
        after = max(a["anchor_seq"] for a in got)


def report_list(cfg: Config) -> list[dict]:
    """IF-AI-21 `kind=앵커` 보고에 싣는 목록. 허브는 가장 최근 보고 하나만 사본으로 쓰므로 매번 전체를 싣는다."""
    return [{"anchor_seq": r["anchor_seq"], "last_event_seq": r["last_event_seq"], "hash": r["hash"]}
            for r in read_all(cfg.anchor_path)]
