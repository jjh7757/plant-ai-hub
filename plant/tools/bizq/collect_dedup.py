"""36·37번 본 측정을 겹친 실행 id 없이 채점한다(36번 16절, 37번 12절).

본 측정 순서에는 1부(m3)와 2부(m4)가 같은 질문 번호(G01~G16, H01~H08)를 쓴다.
`run_m4.load_all_questions`가 번호를 열쇠로 한 사전이라 m4 질문 글이 m3를 덮어써,
1부 자리의 실행도 m4 질문으로 돌았고 같은 폴더(`G01-A2-1` 등)에 나중 것이 덮어썼다.
폴더마다 남은 것은 m4 질문으로 끝까지 돈 실행 하나다(질문 글과 기록 수를 모두 확인했다).

그래서 채점은
- 순서 파일에서 같은 실행 id는 처음 것 하나만 남기고,
- 1부(m3)는 비운다(본 측정에서 m3 질문으로 돈 실행은 없다).
고정한 채점기(`relay4/collect_m4.py`, `relay5/collect_m5e.py`)는 고치지 않고 함수만 부른다.

사용:
  uv run --no-sync python collect_dedup.py m4     # 36번(A2 대 D) → results/m4/report.json
  uv run --no-sync python collect_dedup.py m5e    # 37번(A2 대 E) → results/m5e/report.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "relay4"))
sys.path.insert(0, str(HERE / "relay5"))

import run_m4  # noqa: E402

NOTE = ("본 측정 순서의 1부(m3)와 2부(m4)가 같은 질문 번호를 써서, 1부 자리의 실행도 m4 질문으로 돌았고 같은 폴더에 덮어썼다. "
        "같은 실행 id는 하나로 세고 1부는 비웠다(collect_dedup.py).")


def dedup_order(src: Path, dst: Path) -> int:
    o = json.loads(src.read_text(encoding="utf-8"))
    seen, keep = set(), []
    for r in o["runs"]:
        if r["run_id"] in seen:
            continue
        seen.add(r["run_id"])
        keep.append(r)
    o["runs"] = keep
    o["dedup_note"] = NOTE
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(o, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return len(keep)


def parts_without_m3() -> dict[int, list[str]]:
    p = run_m4.part_ids()
    return {1: [], 2: p[2], 3: p[3]}


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    which = argv[0] if argv else "m4"
    if which == "m4":
        import collect_m4 as col
        results = HERE / "results" / "m4"
        src = run_m4.ORDER
    elif which == "m5e":
        import collect_m5e as col
        import run_m5e
        results = HERE / "results" / "m5e"
        src = run_m5e.ORDER
    else:
        print("m4 또는 m5e")
        return 2
    order = results / "order_dedup.json"
    n = dedup_order(src, order)
    rep = col.collect(results, order_path=order, parts=parts_without_m3())
    rep["dedup_note"] = NOTE
    (results / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"[알림] {NOTE}")
    print(f"고유 실행 {n}개로 채점")
    print(col.summary(rep))
    print(f"결과: {results / 'report.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
