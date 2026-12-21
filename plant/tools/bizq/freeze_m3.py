"""3차 측정(m3, 설계 docs/설계/50-AI/35-온톨로지-겨냥-질문-반복-측정.md 8절)의 고정.

FROZEN-m3.json 에 파일마다 SHA-256(줄 끝을 \\n 으로 맞춘 값)을 적는다. `--check` 는 지금 파일이 고정한 값과 같은지 본다.
해시 방법과 DB 고정값 읽기는 1차의 freeze.py와 같다(그 함수를 불러 쓴다). 앞선 FROZEN.json·FROZEN-m2.json은 건드리지 않는다.
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from freeze import ROOT, sha  # noqa: E402

OUT = HERE / "FROZEN-m3.json"

FILES = [
    "docs/설계/50-AI/35-온톨로지-겨냥-질문-반복-측정.md",  # 6절 판정 규칙
    "plant/tools/bizq/questions/m3/questions.toml",
    "plant/tools/bizq/questions/m3/gold.json",
    "plant/tools/bizq/questions/m3/make_gold_m3.py",
    "plant/tools/bizq/questions/m2/questions.toml",  # 1부 질문
    "plant/tools/bizq/questions/m2/gold.json",
    "plant/tools/bizq/questions/make_gold.py",
    "plant/tools/bizq/questions/score.py",
    "plant/tools/bizq/sqltool.py",
    "plant/tools/bizq/schema/schema.jsonl",
    "plant/tools/bizq/ontology/rendered.md",
    "plant/tools/bizq/ontology/core.ttl",
    "plant/tools/bizq/ontology/mapping.toml",
    "plant/tools/bizq/ontology/codes.toml",
    "plant/tools/bizq/ontology/definitions.toml",
    "plant/tools/bizq/MANIFEST.toml",
    "plant/tools/bizq/relay/prompt.md",  # 34번 프롬프트(API 프롬프트의 원본)
    "plant/tools/bizq/relay/prepare.py",  # context.md·ask.py 원문을 만드는 함수
    "plant/tools/bizq/relay/ask_main.py",  # ask.py 원본(도구 동작·조회 상한·기록 형식)
    "plant/tools/bizq/relay2/prepare_m2.py",  # 질문 글 읽기
    "plant/tools/bizq/relay3/prompt_api.md",  # API용 프롬프트
    "plant/tools/bizq/relay3/run_m3.py",  # 실행기
    "plant/tools/bizq/relay3/collect_m3.py",  # 채점·판정
    "plant/tools/bizq/relay3/order_m3.json",  # 실행 순서
]


def current() -> dict:
    manifest = tomllib.loads((HERE / "MANIFEST.toml").read_text(encoding="utf-8"))
    db = {name: manifest["db"][name].get("stable_dump_sha256") for name in ("erp", "mes", "pms")}
    return {"files": {f: sha(ROOT / f) for f in FILES}, "db_stable_dump_sha256": db}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="지금 파일이 고정한 값과 같은지 본다")
    args = ap.parse_args()
    now = current()
    if not args.check:
        OUT.write_text(json.dumps(now, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"고정했습니다: 파일 {len(now['files'])}개")
        return 0
    frozen = json.loads(OUT.read_text(encoding="utf-8"))
    bad = [f for f, h in frozen["files"].items() if now["files"].get(f) != h]
    bad += [f for f in now["files"] if f not in frozen["files"]]
    if frozen["db_stable_dump_sha256"] != now["db_stable_dump_sha256"]:
        bad.append("MANIFEST db stable_dump_sha256")
    for f in bad:
        print(f"바뀜: {f}")
    print("고정과 같습니다" if not bad else f"고정과 다릅니다: {len(bad)}곳")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
