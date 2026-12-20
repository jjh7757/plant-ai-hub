"""중계 측정의 작업 폴더를 만든다(설계 AI 33, 7절 3단계).

쌍(질문, 조건)마다 격리 폴더 하나를 `<base>/<run>/<seq>-<id>-<조건>/`에 만든다. 폴더에는 다음만 둔다.
question.txt, context.md, ask.py. (정답·온톨로지 원본·저장소 경로 안내는 두지 않는다. DB 절대경로는 ask.py 안에만 있다.)

    uv run python relay/prepare.py --run r1                  # 88쌍 전부
    uv run python relay/prepare.py --run dry --limit 3       # 앞의 3쌍만
    uv run python relay/prepare.py --make-order              # order.json을 새로 쓴다(시드 20261220)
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

from sqltool import SqlTool  # noqa: E402

DEFAULT_BASE = Path("C:/Users/jjh7757/AppData/Local/Temp/claude/s/227252159786/scratchpad/bizq-run")
ORDER = HERE / "order.json"
QUESTIONS = BIZQ / "questions" / "questions.toml"
RENDERED = BIZQ / "ontology" / "rendered.md"
SEED = 20261220


def load_questions() -> list[dict]:
    """질문 글만 읽는다(id, question). 다른 칸은 쓰지 않는다."""
    with open(QUESTIONS, "rb") as f:
        qs = tomllib.load(f)["question"]
    return [{"id": q["id"], "question": q["question"]} for q in qs]


def make_order() -> dict:
    qs = [q["id"] for q in load_questions()]
    rng = random.Random(SEED)
    first = {qid: rng.choice("AB") for qid in qs}  # 질문마다 A·B 순서를 동전으로
    rng.shuffle(qs)  # 그 다음 질문 순서를 섞는다
    pairs = []
    for qid in qs:
        a, b = first[qid], ("B" if first[qid] == "A" else "A")
        for cond in (a, b):
            pairs.append({"seq": len(pairs) + 1, "id": qid, "cond": cond})
    return {"seed": SEED, "pairs": pairs}


def build_ask_py(db_dir: Path, qid: str) -> str:
    """sqltool.py의 도구 부분 + relay/ask_main.py. 읽기 전용 규칙은 sqltool과 글자까지 같다."""
    src = (BIZQ / "sqltool.py").read_text(encoding="utf-8")
    head = src.split("_default: SqlTool | None = None", 1)[0]
    head = head.replace("HERE = Path(__file__).resolve().parent\n", "")
    head = head.replace("self.db_dir = Path(db_dir or HERE / \"db\")", "self.db_dir = Path(db_dir)")
    main = (HERE / "ask_main.py").read_text(encoding="utf-8")
    consts = f"DB_DIR = Path({json.dumps(db_dir.resolve().as_posix())})\nQID = {json.dumps(qid)}\n\n"
    return head.rstrip() + "\n\n\n" + consts + main


TOOL_TEXT = """# 질의 도구

`question.txt`의 질문에 답하려면 세 시스템(erp, mes, pms)의 데이터를 SQL로 조회합니다. 세 시스템은 한 연결에 붙어 있어서 테이블을 `erp.sy_user`처럼 시스템 이름을 앞에 붙여 부릅니다.

작업 폴더에서 `uv run --no-project python ask.py <명령>`으로 부릅니다.

| 명령 | 하는 일 |
|---|---|
| `tables <시스템>` | 시스템의 테이블과 행 수 |
| `describe <시스템> <테이블>` | 컬럼(이름·형식·NULL 여부), 기본 키, 선언된 외래 키, 행 수 |
| `sample <시스템> <테이블> [행 수]` | 앞의 몇 행(기본 5, 최대 200) |
| `sql "<SQL>"` | 읽기 질의 하나를 실행해 결과를 보여 줍니다 |
| `answer-sql "<SQL>"` | 이 SQL을 답으로 냅니다. 한 번 실행해 오류가 없으면 답으로 기록합니다. 여러 번 내면 마지막 것이 답입니다 |
| `no-answer "<까닭>"` | 가진 자료로 답할 수 없을 때 답 없음으로 냅니다 |

규칙

- 읽기만 됩니다. 쓰기·ATTACH·PRAGMA 값 바꾸기는 거절됩니다. SQLite 문법을 씁니다.
- 한 질의의 결과는 200행까지 보이고, 5초를 넘으면 끊깁니다. 한 번에 한 문장만 실행합니다.
- `sql`은 15번까지, `tables`·`describe`·`sample`은 합쳐 40번까지 부를 수 있습니다. 넘으면 거절됩니다.
- `answer-sql`로 낼 SQL의 결과가 200행에서 잘리면 틀린 답입니다.
"""


def build_context(cond: str) -> str:
    tool = SqlTool(BIZQ / "db")
    try:
        lines = ["# 데이터 목록", "", "| 시스템 | 테이블 | 행 수 |", "|---|---|---|"]
        for s in ("erp", "mes", "pms"):
            for t in tool.list_tables(s)["tables"]:
                lines.append(f"| {s} | {t['table']} | {t['rows']} |")
    finally:
        tool.close()
    base = "\n".join(lines) + "\n\n" + TOOL_TEXT
    if cond == "A":
        return base
    return base + "\n# 참고 자료\n\n" + RENDERED.read_text(encoding="utf-8")


def prepare(run: str, base: Path = DEFAULT_BASE, limit: int | None = None, db_dir: Path | None = None) -> list[Path]:
    order = json.loads(ORDER.read_text(encoding="utf-8"))["pairs"]
    if limit:
        order = order[:limit]
    qtext = {q["id"]: q["question"] for q in load_questions()}
    db_dir = Path(db_dir or BIZQ / "db")
    ctx = {c: build_context(c) for c in "AB"}
    out = []
    for p in order:
        d = base / run / f"{p['seq']:02d}-{p['id']}-{p['cond']}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "question.txt").write_text(qtext[p["id"]] + "\n", encoding="utf-8", newline="\n")
        (d / "context.md").write_text(ctx[p["cond"]], encoding="utf-8", newline="\n")
        (d / "ask.py").write_text(build_ask_py(db_dir, p["id"]), encoding="utf-8", newline="\n")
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
