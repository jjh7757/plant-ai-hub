"""도구가 읽고 쓰는 폴더. 모두 `plant/tools/kb/` 안이다(build가 이 밖을 열면 시험이 실패한다)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES_DIR = ROOT / "sources"
PAGES_TOML = SOURCES_DIR / "pages.toml"
LOCK_FILE = SOURCES_DIR / "sources.lock"
MAP_FILE = SOURCES_DIR / "kb-map.toml"   # 기록 요소 ↔ 우리 기록 종류 짝 표(사람이 쓴다)
CACHE_DIR = ROOT / ".cache"
PACK_DIR = ROOT / "kb-pack"
EVAL_DIR = ROOT / "eval"
LICENSE_NAME = "_LICENSE"  # 캐시 안에서 원본마다 이용 조건 파일을 두는 이름
