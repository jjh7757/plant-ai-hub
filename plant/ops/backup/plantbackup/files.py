"""첨부 폴더 복사와 목록(AI 03 5.1절). 읽기 전용 공유에서 읽고 백업 저장소에 쓴다. 해시가 같은 파일은 다시 복사하지 않는다."""

from __future__ import annotations

import shutil
from pathlib import Path

from .config import Config
from .store import list_manifests, write_manifest
from .util import new_run_id, now, sha256_file


def backup_files(cfg: Config, system: str) -> dict:
    t0 = now()
    run_id = new_run_id(system, "첨부", t0)
    src = cfg.attach.get(system)
    base = {"run_id": run_id, "engine": "files", "kind": "첨부", "target": system, "started_at": t0.isoformat()}
    if not src or not Path(src).is_dir():
        return {**base, "ended_at": now().isoformat(), "result": "실패", "files": [], "message": f"{system} 첨부 폴더를 읽을 수 없습니다({src or '설정 없음'})."}
    prev = {}
    ms = list_manifests(cfg, target=system, kind="첨부")
    if ms:
        prev = {f["path"]: f for f in ms[-1].get("files", [])}
    dest_root = cfg.files_dir / system
    files, copied, skipped, size = [], 0, 0, 0
    root = Path(src)
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        digest = sha256_file(p)
        st = p.stat().st_size
        dest = dest_root / rel
        old = prev.get(rel)
        if old and old["sha256"] == digest and dest.exists() and dest.stat().st_size == st:
            skipped += 1
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
            copied += 1
        files.append({"path": rel, "size": st, "sha256": digest})
        size += st
    m = {**base, "ended_at": now().isoformat(), "result": "성공", "files": files, "copied": copied, "skipped": skipped,
         "size_bytes": size, "message": f"파일 {len(files)}개(복사 {copied}, 같은 해시라 건너뜀 {skipped})."}
    return write_manifest(cfg, m)
