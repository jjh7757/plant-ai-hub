"""조건 E 측정(설계 docs/설계/50-AI/37-업무-질의-하이브리드-RAG.md 8절)의 고정.

FROZEN-m5e.json 에 파일마다 SHA-256(줄 끝을 \\n 으로 맞춘 값)을 적는다. `--check` 는 지금 파일이 고정한 값과 같은지 본다.
해시 방법은 1차의 freeze.py와 같다. 36번 고정 파일 목록(freeze_m4.FILES·OPTIONAL: relay4 실행기·온톨로지 다섯·render.py·질문·정답)을 그대로 이어받고,
37번 설계서, relay5 전체(코드·조각·벡터·설정·정답 조각 대응표·순서)를 더한다. 결과(results/)는 고정하지 않는다.
설정(settings.json)과 벡터는 검색 평가를 마친 뒤에 생기므로 있을 때만 넣는다. 없으면 그 사실을 알리고(고정이 덜 찬 것), 생긴 뒤 `--check`가 "바뀜"으로 알린다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from freeze import ROOT, sha  # noqa: E402
import freeze_m4  # noqa: E402

OUT = HERE / "FROZEN-m5e.json"
P = "plant/tools/bizq/"

FILES = [
    "docs/설계/50-AI/37-업무-질의-하이브리드-RAG.md",  # 4~6절 검색·판정 규칙
    P + "freeze_m5e.py",
    P + "relay5/chunks.py", P + "relay5/retrieve.py", P + "relay5/rule_map.py", P + "relay5/eval_retrieval.py",
    P + "relay5/run_m5e.py", P + "relay5/collect_m5e.py",
    P + "tests/test_m5e.py",
]
OPTIONAL = [  # 만든 뒤에만(3~5단계)
    P + "relay5/chunks.json", P + "relay5/rule_map.json", P + "relay5/order_m5e.json",
    P + "relay5/vectors.json", P + "relay5/vectors.bin", P + "relay5/settings.json",
]


def current() -> dict:
    base = freeze_m4.current()  # relay4·온톨로지·render.py·질문·정답·DB 해시
    files = dict(base["files"])
    for f in FILES + [f for f in OPTIONAL if (ROOT / f).is_file()]:
        files[f] = sha(ROOT / f)
    return {"files": files, "db_stable_dump_sha256": base["db_stable_dump_sha256"]}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="지금 파일이 고정한 값과 같은지 본다")
    args = ap.parse_args()
    now = current()
    if not args.check:
        missing = [f for f in OPTIONAL if f not in now["files"]]
        OUT.write_text(json.dumps(now, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"고정했습니다: 파일 {len(now['files'])}개")
        if missing:
            print("[주의] 아직 없어서 고정에 담지 못한 파일(만든 뒤 다시 고정하십시오): " + ", ".join(missing))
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
