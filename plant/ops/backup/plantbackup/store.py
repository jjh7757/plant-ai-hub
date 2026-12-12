"""백업 저장소의 목록(manifest)과 허브로 보낼 대기열(outbox), 작은 상태 파일."""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from .config import Config
from .util import manifest_hash


def write_manifest(cfg: Config, manifest: dict) -> dict:
    # 같은 초에 받은 백업끼리도 순서가 정해지도록 기록한 순번(나노초)을 남긴다. 시작 시각은 초 단위라 그것만으로는 못 가른다.
    manifest.setdefault("written_ns", time.time_ns())
    manifest["manifest_hash"] = manifest_hash(manifest)
    cfg.manifest_dir.mkdir(parents=True, exist_ok=True)
    (cfg.manifest_dir / f"{manifest['run_id']}.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    return manifest


def read_manifest(path: Path) -> dict:
    m = json.loads(path.read_text(encoding="utf-8"))
    if manifest_hash(m) != m.get("manifest_hash"):
        raise ValueError(f"목록 해시가 맞지 않습니다(목록이 바뀌었습니다): {path.name}")
    return m


def list_manifests(cfg: Config, *, target: str | None = None, kind: str | None = None) -> list[dict]:
    """시작 시각 순서로. 읽지 못하는(깨진) 목록은 건너뛰지 않고 예외를 낸다."""
    out = []
    if cfg.manifest_dir.exists():
        for p in sorted(cfg.manifest_dir.glob("*.json")):
            m = read_manifest(p)
            if (target is None or m.get("target") == target) and (kind is None or m.get("kind") == kind):
                out.append(m)
    out.sort(key=lambda m: (m.get("started_at") or "", m.get("written_ns") or 0, m["run_id"]))
    return out


def load_state(cfg: Config) -> dict:
    return json.loads(cfg.state_path.read_text(encoding="utf-8")) if cfg.state_path.exists() else {}


def save_state(cfg: Config, state: dict) -> None:
    cfg.state_path.parent.mkdir(parents=True, exist_ok=True)
    cfg.state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def enqueue_report(cfg: Config, payload: dict) -> Path:
    """IF-AI-21 본문을 대기열 파일로 둔다(보냄이 실패해도 `plantbackup report`가 다시 보낸다. 실행 ID가 같아 허브가 중복을 건너뛴다)."""
    cfg.outbox_dir.mkdir(parents=True, exist_ok=True)
    p = cfg.outbox_dir / f"{payload['run_id']}.json"
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def move(p: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(p), str(dest_dir / p.name))
