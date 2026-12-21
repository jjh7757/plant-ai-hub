"""4차 측정(m4, 설계 docs/설계/50-AI/36-온톨로지를-쓰는-에이전트-설계-다시-재기.md 8절)의 고정.

FROZEN-m4.json 에 파일마다 SHA-256(줄 끝을 \\n 으로 맞춘 값)을 적는다. `--check` 는 지금 파일이 고정한 값과 같은지 본다.
해시 방법은 1차의 freeze.py와 같다. m4 질문·정답·순서 파일은 있을 때만 넣는다(없으면 그 파일이 없다는 것도 고정에 담긴다:
나중에 생기면 `--check`가 "바뀜"으로 알린다. m4를 만든 뒤에는 다시 고정한다).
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

OUT = HERE / "FROZEN-m4.json"
P = "plant/tools/bizq/"

FILES = [
    "docs/설계/50-AI/36-온톨로지를-쓰는-에이전트-설계-다시-재기.md",  # 6절 판정 규칙
    P + "relay4/prompt_a2.md", P + "relay4/prompt_d.md",
    P + "relay4/onto.py", P + "relay4/onto_check.py", P + "relay4/run_m4.py", P + "relay4/collect_m4.py", P + "relay4/check_report.py",
    P + "ontology/core.ttl", P + "ontology/mapping.toml", P + "ontology/codes.toml", P + "ontology/definitions.toml", P + "ontology/rendered.md",
    P + "render.py", P + "sqltool.py", P + "questions/score.py", P + "schema/schema.jsonl", P + "MANIFEST.toml",
    P + "questions/m2/questions.toml", P + "questions/m2/gold.json", P + "questions/make_gold.py",
    P + "questions/m3/questions.toml", P + "questions/m3/gold.json", P + "questions/m3/make_gold_m3.py",
    P + "relay/ask_main.py", P + "relay/prepare.py", P + "relay/prompt.md", P + "relay2/prepare_m2.py",  # ask.py 원본과 context 만드는 함수
    P + "relay3/run_m3.py", P + "relay3/collect_m3.py", P + "relay3/prompt_api.md",  # 불러 쓰는 35번 실행기
    P + "pyproject.toml", P + "uv.lock",
]
OPTIONAL = [  # 있을 때만(8절 5단계, m4 질문을 고정한 뒤)
    P + "questions/m4/questions.toml", P + "questions/m4/gold.json", P + "questions/m4/make_gold_m4.py", P + "relay4/order_m4.json",
]


def current() -> dict:
    manifest = tomllib.loads((HERE / "MANIFEST.toml").read_text(encoding="utf-8"))
    db = {name: manifest["db"][name].get("stable_dump_sha256") for name in ("erp", "mes", "pms")}
    files = [f for f in FILES] + [f for f in OPTIONAL if (ROOT / f).is_file()]
    return {"files": {f: sha(ROOT / f) for f in files}, "db_stable_dump_sha256": db}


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
