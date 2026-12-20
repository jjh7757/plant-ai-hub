"""측정 전에 질문·정답·채점 규칙·온톨로지·DB를 고정한다(설계 docs/설계/50-AI/33-업무-질의와-온톨로지.md 5절).

FROZEN.json 에 파일마다 SHA-256(줄 끝을 \\n 으로 맞춘 값)을 적는다. `--check` 는 지금 파일이 고정한 값과 같은지 본다.
측정 중에 이 파일들이 바뀌면 측정을 멈추고 새로 고정한다(고친 판으로 다시 재려면 새 질문을 쓴다, 설계 8절).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = HERE / "FROZEN.json"

FILES = [
    "docs/설계/50-AI/33-업무-질의와-온톨로지.md",  # 6절 해석 규칙
    "plant/tools/bizq/questions/questions.toml",
    "plant/tools/bizq/questions/gold.json",
    "plant/tools/bizq/questions/score.py",
    "plant/tools/bizq/questions/make_gold.py",
    "plant/tools/bizq/sqltool.py",
    "plant/tools/bizq/schema/schema.jsonl",
    "plant/tools/bizq/ontology/rendered.md",
    "plant/tools/bizq/ontology/core.ttl",
    "plant/tools/bizq/ontology/mapping.toml",
    "plant/tools/bizq/ontology/codes.toml",
    "plant/tools/bizq/ontology/definitions.toml",
    "plant/tools/bizq/MANIFEST.toml",
    "plant/tools/bizq/relay/prepare.py",  # 3단계 실행기
    "plant/tools/bizq/relay/ask_main.py",  # ask.py 원본(읽기 전용 도구 부분은 sqltool.py)
    "plant/tools/bizq/relay/prompt.md",
    "plant/tools/bizq/relay/order.json",
    "plant/tools/bizq/relay/collect.py",
]


def sha(path: Path) -> str:
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def current() -> dict:
    manifest = tomllib.loads((HERE / "MANIFEST.toml").read_text(encoding="utf-8"))
    db = {name: manifest["db"][name].get("stable_dump_sha256") for name in ("erp", "mes", "pms")}
    return {
        "files": {f: sha(ROOT / f) for f in FILES},
        "db_stable_dump_sha256": db,
    }


def main() -> int:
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
    if frozen["db_stable_dump_sha256"] != now["db_stable_dump_sha256"]:
        bad.append("MANIFEST db stable_dump_sha256")
    for f in bad:
        print(f"바뀜: {f}")
    print("고정과 같습니다" if not bad else f"고정과 다릅니다: {len(bad)}곳")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
