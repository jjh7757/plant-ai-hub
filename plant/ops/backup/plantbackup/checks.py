"""엔진이 같이 쓰는 검사: 행 수 대조, 첨부 표본, 허브 감사 사슬·앵커 대조(AI 03 5.3절 ④⑤⑥)."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .config import Config
from .store import list_manifests
from .util import canonical

GENESIS = "0" * 64
HASHED_FIELDS = ("seq", "at", "actor_kind", "actor_id", "on_behalf", "agent_cd", "event", "target", "args_hash",
                 "result", "detail")


# ---------------------------------------------------------------- ④ 행 수


def compare_rows(expected: dict[str, int], actual: dict[str, int], tolerance: float) -> tuple[bool, list[str], dict]:
    """목록의 행 수와 복원본의 행 수를 맞춘다. 로그 적용분·백업 뒤 쓰기 때문에 생기는 작은 차이는 허용 범위로 적고(`max(5행, 비율)`)
    표가 없거나 허용 범위를 넘으면 실패다. 반환: (통과, 문제들, {표: [목록값, 복원값]} 중 다른 것)."""
    problems, diffs = [], {}
    for t, n in expected.items():
        if t not in actual:
            problems.append(f"{t}: 복원본에 표가 없습니다.")
            continue
        m = actual[t]
        if m != n:
            diffs[t] = [n, m]
            if abs(m - n) > max(5, int(n * tolerance)):
                problems.append(f"{t}: 목록 {n}행, 복원 {m}행(허용 범위 밖).")
    for t in actual:
        if t not in expected:
            diffs[t] = [None, actual[t]]  # 백업 뒤에 생긴 표: 알리기만 한다
    return not problems, problems, diffs


# ---------------------------------------------------------------- ⑤ 첨부 표본


@dataclass
class SampleResult:
    ok: bool = True
    checked: int = 0
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def sample_files(cfg: Config, system: str, run_id: str, *, n: int = 20, db_hashes: Iterable[str] | None = None,
                 db_note: str | None = None) -> SampleResult:
    """최근 첨부 목록에서 표본 n개를 골라 백업 사본의 SHA-256을 다시 계산해 목록 값과 맞춘다.
    `db_hashes`(복원본의 첨부 행이 가리키는 파일 해시)가 있으면 그 파일이 사본에 있는지도 본다."""
    r = SampleResult()
    ms = list_manifests(cfg, target=system, kind="첨부")
    if not ms:
        r.notes.append("첨부 목록이 없어 표본 검사를 건너뜁니다.")
        r.checked = -1
        return r
    m = ms[-1]
    files = m.get("files", [])
    rng = random.Random(run_id)
    for f in rng.sample(files, min(n, len(files))):
        p = cfg.files_dir / system / f["path"]
        if not p.exists():
            r.ok = False
            r.problems.append(f"사본에 없음: {f['path']}")
            continue
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        r.checked += 1
        if h != f["sha256"]:
            r.ok = False
            r.problems.append(f"해시 불일치: {f['path']}")
    if db_hashes is not None:
        have = {f["sha256"] for f in files}
        missing = [h for h in db_hashes if h and h not in have]
        total = len(list(db_hashes)) if not isinstance(db_hashes, list) else len(db_hashes)
        if missing:
            msg = f"DB가 가리키는 첨부 {total}건 중 {len(missing)}건이 백업 사본에 없습니다."
            if cfg.attach_link_strict:
                r.ok = False
                r.problems.append(msg)
            else:
                r.notes.append(msg + " (ATTACH_LINK_STRICT=0이라 경고만)")
        else:
            r.notes.append(f"DB가 가리키는 첨부 {total}건이 모두 사본에 있습니다.")
    elif db_note:
        r.notes.append(db_note)
    return r


# ---------------------------------------------------------------- ⑥ 허브 감사 사슬


def _at_text(at: datetime) -> str:
    return at.replace(microsecond=(at.microsecond // 1000) * 1000).isoformat(timespec="milliseconds")


def event_hash(prev_hash: str, row: dict[str, Any]) -> str:
    """허브 `au.compute_hash`와 같은 식: SHA-256(앞 줄 해시 + 정규 JSON(해시 대상 칸))."""
    fields = {k: row.get(k) for k in HASHED_FIELDS}
    at = fields["at"]
    if isinstance(at, datetime):
        fields["at"] = _at_text(at)
    elif isinstance(at, str):  # sqlite는 글로 돌려줄 수 있다: 밀리초까지로 맞춘다
        fields["at"] = _at_text(datetime.fromisoformat(at))
    return hashlib.sha256((prev_hash + canonical(fields)).encode("utf-8")).hexdigest()


@dataclass
class ChainResult:
    ok: bool = True
    checked: int = 0
    last_seq: int = 0
    anchors_checked: int = 0
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def fail(self, msg: str) -> None:
        self.ok = False
        if len(self.problems) < 20:
            self.problems.append(msg)


def verify_chain(rows: Iterable[dict[str, Any]], anchors: list[dict]) -> ChainResult:
    """복원한 허브 DB의 `au_event`(순번 순서)로 사슬을 다시 계산하고, 백업 구역의 앵커 사본과 맞춘다.
    백업보다 새로운 앵커(순번이 복원본의 마지막보다 큼)는 어긋남이 아니라 "백업 이후"로 적는다."""
    res = ChainResult()
    prev, expected = GENESIS, 1
    hashes: dict[int, str] = {}
    for row in rows:
        seq = int(row["seq"])
        if seq != expected:
            res.fail(f"순번 {expected}~{seq - 1}이(가) 없습니다.")
        if row["prev_hash"] != prev:
            res.fail(f"순번 {seq}: 앞 줄 해시가 이어지지 않습니다.")
        if event_hash(row["prev_hash"], row) != row["row_hash"]:
            res.fail(f"순번 {seq}: 줄 해시가 맞지 않습니다(내용이 바뀌었습니다).")
        hashes[seq] = row["row_hash"]
        prev, expected, res.last_seq = row["row_hash"], seq + 1, seq
        res.checked += 1
    newer = 0
    for a in anchors:
        seq = int(a["last_event_seq"])
        if seq > res.last_seq:
            newer += 1
            continue
        res.anchors_checked += 1
        if hashes.get(seq) != a["hash"]:
            res.fail(f"앵커 {a.get('anchor_seq')}: 해시가 복원본의 사건 {seq}과 다릅니다(사슬을 다시 계산했을 수 있습니다).")
        n = a.get("event_count")
        if n is not None and n != sum(1 for s in hashes if s <= seq):
            res.fail(f"앵커 {a.get('anchor_seq')}: 건수 {n}와 복원본의 사건 수가 다릅니다.")
    if newer:
        res.notes.append(f"앵커 {newer}개는 백업 이후의 사건을 가리킵니다(어긋남 아님).")
    if not anchors:
        res.notes.append("보관한 앵커가 없어 사슬 안의 일관성만 검사했습니다.")
    return res


def load_anchor_rows(cfg: Config) -> list[dict]:
    from .anchors import read_all, verify_file
    p = cfg.anchor_path
    bad = verify_file(p)
    if bad:
        raise ValueError("앵커 보관 파일이 바뀌었습니다: " + bad[0])
    return read_all(p)
