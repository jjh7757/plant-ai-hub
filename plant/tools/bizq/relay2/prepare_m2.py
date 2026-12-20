"""2차 측정(m2, 설계 AI 34)의 중계 작업 폴더를 만든다(설계 6절 2단계).

쌍(질문, 조건)마다 격리 폴더 하나를 `<base>/<run>/<seq 세 자리>-<id>-<조건>/`에 만든다. 폴더에는 question.txt,
context.md, ask.py 셋만 둔다. A·B는 1차(relay/prepare.py)와 글자까지 같은 context.md·ask.py를 쓰고,
C는 온톨로지 도구(semantic/build_ask_c.py)를 쓴다. 질문 글은 m2 질문 파일에서 id·question만 읽는다.

    uv run python relay2/prepare_m2.py --make-order            # order_m2.json을 새로 쓴다(시드 20261221)
    uv run python relay2/prepare_m2.py --run m2 [--limit N] [--base 경로]
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.append(str(BIZQ / "relay"))
sys.path.append(str(BIZQ / "semantic"))

import prepare as m1  # noqa: E402  (relay/prepare.py)
from build_ask_c import TOOL_TEXT_C, build_ask_c_py  # noqa: E402

DEFAULT_BASE = m1.DEFAULT_BASE
ORDER = HERE / "order_m2.json"
QUESTIONS = BIZQ / "questions" / "m2" / "questions.toml"
SEED = 20261221
CONDS = "ABC"


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    """질문 글만 읽는다(id, question). 다른 칸은 쓰지 않는다."""
    with open(path, "rb") as f:
        qs = tomllib.load(f)["question"]
    return [{"id": q["id"], "question": q["question"]} for q in qs]


def make_order(qids: list[str] | None = None) -> dict:
    qs = list(qids) if qids is not None else [q["id"] for q in load_questions()]
    rng = random.Random(SEED)
    perm = {}
    for qid in qs:  # 질문마다 세 조건의 순서를 섞는다
        c = list(CONDS)
        rng.shuffle(c)
        perm[qid] = c
    rng.shuffle(qs)  # 그다음 질문 순서를 섞는다
    pairs = []
    for qid in qs:
        for cond in perm[qid]:
            pairs.append({"seq": len(pairs) + 1, "id": qid, "cond": cond})
    return {"seed": SEED, "pairs": pairs}


def build_context_c() -> str:
    return TOOL_TEXT_C  # 테이블 목록·온톨로지 원문은 넣지 않는다


def prepare(run: str, base: Path = DEFAULT_BASE, limit: int | None = None, db_dir: Path | None = None,
            order_path: Path = ORDER, questions_path: Path = QUESTIONS) -> list[Path]:
    order = json.loads(order_path.read_text(encoding="utf-8"))["pairs"]
    if limit:
        order = order[:limit]
    qtext = {q["id"]: q["question"] for q in load_questions(questions_path)}
    db_dir = Path(db_dir or BIZQ / "db")
    ctx = {"A": m1.build_context("A"), "B": m1.build_context("B"), "C": build_context_c()}
    out = []
    for p in order:
        d = base / run / f"{p['seq']:03d}-{p['id']}-{p['cond']}"
        d.mkdir(parents=True, exist_ok=True)
        ask = build_ask_c_py(db_dir, p["id"]) if p["cond"] == "C" else m1.build_ask_py(db_dir, p["id"])
        (d / "question.txt").write_text(qtext[p["id"]] + "\n", encoding="utf-8", newline="\n")
        (d / "context.md").write_text(ctx[p["cond"]], encoding="utf-8", newline="\n")
        (d / "ask.py").write_text(ask, encoding="utf-8", newline="\n")
        out.append(d)
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--run")
    ap.add_argument("--base", type=Path, default=DEFAULT_BASE)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--make-order", action="store_true")
    args = ap.parse_args()
    if args.make_order:
        ORDER.write_text(json.dumps(make_order(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"썼습니다: {ORDER}")
        return 0
    if not args.run:
        ap.error("--run 이 필요합니다")
    dirs = prepare(args.run, args.base, args.limit)
    print(f"작업 폴더 {len(dirs)}개를 만들었습니다: {args.base / args.run}")
    for d in dirs:
        print(" ", d.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
