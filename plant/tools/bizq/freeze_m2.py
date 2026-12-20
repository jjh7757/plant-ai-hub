"""2차 측정(m2, 설계 docs/설계/50-AI/34-온톨로지-질의-통로.md 6절)의 고정.

FROZEN-m2.json 에 파일마다 SHA-256(줄 끝을 \\n 으로 맞춘 값)을 적는다. `--check` 는 지금 파일이 고정한 값과 같은지 본다.
해시 방법과 DB 고정값 읽기는 1차의 freeze.py와 같다(그 함수를 불러 쓴다). 1차의 FROZEN.json은 건드리지 않는다.
2단계 실행기(relay2/와, A·B 폴더를 만드는 1차 relay/ 파일)를 더해 다시 고정했다.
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

OUT = HERE / "FROZEN-m2.json"

FILES = [
    "docs/설계/50-AI/34-온톨로지-질의-통로.md",  # 5절 해석 규칙
    "plant/tools/bizq/questions/m2/questions.toml",
    "plant/tools/bizq/questions/m2/gold.json",
    "plant/tools/bizq/questions/m2/make_gold_m2.py",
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
    "plant/tools/bizq/semantic/compile.py",  # 0단계 번역기
    "plant/tools/bizq/semantic/ask_c_main.py",
    "plant/tools/bizq/semantic/build_ask_c.py",
    "plant/tools/bizq/semantic/build_catalog.py",
    "plant/tools/bizq/semantic/catalog.json",
    "plant/tools/bizq/relay/prepare.py",  # 2단계 실행기: A·B 폴더는 1차 함수로 만든다
    "plant/tools/bizq/relay/ask_main.py",
    "plant/tools/bizq/relay/prompt.md",  # A·B 프롬프트
    "plant/tools/bizq/relay2/prepare_m2.py",
    "plant/tools/bizq/relay2/prompt_c.md",  # C 프롬프트
    "plant/tools/bizq/relay2/order_m2.json",
    "plant/tools/bizq/relay2/collect_m2.py",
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
