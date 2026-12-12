"""모델 원본 받기(반입 단말 역할, AI 04 5.1절). 시연 서버의 일회성 컨테이너 `model-fetch`(인터넷 망에만 붙는다)에서 돈다.

1. `hub model upstream`: Hugging Face 공식 저장소의 고정 revision(`local_llm_check.py`의 REPO·REVISION)에서 파일 목록·LFS 해시·라이선스를
   받아 `/var/lib/plant/model-intake/upstream.json`에 쓴다(DB를 쓰지 않는다).
2. 원본 파일 중 `/llm/src`에 없는 것만 같은 revision으로 받는다. 받은 파일은 바로 해시(LFS sha256, 그 밖은 git blob sha1)를 대조하고,
   다르면 지우고 실패로 끝낸다. **이미 있는 파일은 건드리지 않는다**(크기가 다르면 실패로 알리기만 한다). 최종 대조는 시드의 `hub model intake`가 한다.
변환한 GGUF는 여기서 받지 않는다. 운영자가 비공개 S3 버킷에 올린 것을 서버 배포 스크립트가 받아 sha256을 대조한다(README "모델").
표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PLANT = Path(__file__).resolve().parents[2]
HUB_BIN = PLANT / "hub" / "backend" / ".venv" / "bin" / "hub"
INTAKE_DIR = Path(os.environ.get("SHOWCASE_INTAKE_DIR", "/var/lib/plant/model-intake"))
SRC = Path(os.environ.get("SHOWCASE_SRC_DIR", "/llm/src"))
HF = "https://huggingface.co"

_spec = importlib.util.spec_from_file_location("local_llm_check", PLANT / "agents" / "ops_morning" / "local_llm_check.py")
LLM = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(LLM)


def say(msg: str) -> None:
    print(msg, flush=True)


def file_hash(path: Path, kind: str) -> str:
    if kind == "git-sha1":
        h = hashlib.sha1(f"blob {path.stat().st_size}\0".encode())
    else:
        h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(name: str, dest: Path) -> None:
    url = f"{HF}/{LLM.REPO}/resolve/{LLM.REVISION}/{urllib.request.quote(name)}"
    tmp = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "plant-showcase-model-fetch/1"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
        while True:
            chunk = r.read(1 << 22)
            if not chunk:
                break
            f.write(chunk)
    tmp.rename(dest)
    say(f"  받음 {name} ({dest.stat().st_size:,} bytes, {time.time() - t0:.0f}초)")


def main() -> int:
    INTAKE_DIR.mkdir(parents=True, exist_ok=True)
    manifest = INTAKE_DIR / "upstream.json"
    say(f"1) hub model upstream {LLM.REPO}@{LLM.REVISION[:12]}")
    p = subprocess.run([str(HUB_BIN), "model", "upstream", "--repo", LLM.REPO, "--revision", LLM.REVISION, "--country", "대한민국",
                        "--out", str(manifest)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    say("  " + (p.stderr.strip().splitlines() or [""])[-1])
    if p.returncode != 0:
        say(p.stdout[-1000:] + p.stderr[-2000:])
        return 1
    files = json.loads(manifest.read_text(encoding="utf-8-sig"))["files"]
    say(f"2) 원본 {len(files)}개 → {SRC}")
    bad = []
    for f in files:
        dest = SRC / f["name"]
        if dest.is_file():
            if dest.stat().st_size != int(f["size"]):
                bad.append(f"{f['name']}: 이미 있는 파일의 크기 {dest.stat().st_size} ≠ 기대 {f['size']}(지우지 않음)")
            continue
        download(f["name"], dest)
        actual = file_hash(dest, f["hash_kind"])
        if actual != f["expected"]:
            dest.unlink()
            bad.append(f"{f['name']}: 받은 파일의 {f['hash_kind']} {actual} ≠ 기대 {f['expected']}(지움)")
    if bad:
        for b in bad:
            say("  ✗ " + b)
        return 1
    say("  원본이 모두 있다(최종 해시 대조는 시드의 hub model intake)")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
