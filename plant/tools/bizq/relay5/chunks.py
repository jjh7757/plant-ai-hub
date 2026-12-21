"""업무 온톨로지를 검색 조각으로 자른다(설계 AI 37, 3절).

    uv run python relay5/chunks.py      # relay5/chunks.json 을 쓰고 개수·길이 분포를 알린다

조각은 render.py가 그리는 글(`relay4/onto.py`의 `load()`가 절로 자른 것)에서 나온다. 온톨로지 파일은 읽기만 한다.
- 정의 조각(def): 업무 정의 하나. `onto.get`과 같은 글(코드 이름 덧붙이기 `onto.annotate` 적용).
- 클래스 요약(class_summary): 설명, 대응 테이블, 업무 번호('같은 개체'), 이어지는 길(관계).
- 클래스 속성(class_props): 속성 줄을 15줄씩, 글자 수가 넘치면 더 일찍 끊어 묶는다. 조각마다 클래스 이름과 테이블을 머리에 붙인다.
조각 하나는 LIMIT(1500)자를 넘지 않게 한다. 한 줄·한 정의가 홀로 넘는 경우만 그대로 두고 알린다(자르지 않는다).
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "relay4"))

import onto  # noqa: E402

OUT = HERE / "chunks.json"
LIMIT = 1500
PROP_LINES = 15


def pack(prefix: list[str], body: list[str], limit: int = LIMIT, max_lines: int | None = None) -> list[str]:
    """머리(prefix) + 본문 줄 묶음을 limit자·max_lines줄 안에서 차례로 채운다. 본문이 비면 머리만 한 조각."""
    head = "\n".join(prefix)
    if not body:
        return [head]
    out, cur = [], []
    for ln in body:
        trial = head + "\n" + "\n".join(cur + [ln])
        if cur and (len(trial) > limit or (max_lines and len(cur) >= max_lines)):
            out.append(head + "\n" + "\n".join(cur))
            cur = []
        cur.append(ln)
    if cur:
        out.append(head + "\n" + "\n".join(cur))
    return out


def split_class(sec: str) -> dict:
    """클래스 절을 머리(제목·설명·대응·같은 개체), 속성 줄, 관계 줄로 나눈다."""
    lines = sec.rstrip().split("\n")
    i_prop = next((i for i, x in enumerate(lines) if x.startswith("- 속성:")), None)
    i_rel = next((i for i, x in enumerate(lines) if x.startswith("- 관계:")), None)
    ends = [i for i in (i_prop, i_rel) if i is not None]
    head = lines[: min(ends)] if ends else lines
    props = lines[i_prop + 1: (i_rel if i_rel is not None and i_rel > i_prop else len(lines))] if i_prop is not None else []
    rels = lines[i_rel + 1:] if i_rel is not None else []
    while head and not head[-1].strip():
        head.pop()
    return {"head": head, "props": [x for x in props if x.strip()], "rels": [x for x in rels if x.strip()]}


def build() -> list[dict]:
    d = onto.load()
    out: list[dict] = []
    for did in onto.def_ids():
        out.append({"id": f"def:{did}", "kind": "def", "owner": did, "text": onto.get(did).rstrip() + "\n"})
    for cid in onto.class_ids():
        parts = split_class(d["class_sec"][cid])
        title = parts["head"][0]  # `### 이름 (`Id`)`
        tables = ", ".join(d["class_tables"][cid])
        pieces = pack(parts["head"] + (["- 관계:"] if parts["rels"] else []), parts["rels"])
        for n, text in enumerate(pieces, 1):
            out.append({"id": f"cls:{cid}:sum" + ("" if n == 1 else str(n)), "kind": "class_summary", "owner": cid, "text": text + "\n"})
        if parts["props"]:
            label = title.lstrip("# ").strip()
            prefix = [f"### {label} — 속성", f"테이블: {tables}", "- 속성:"]
            for n, text in enumerate(pack(prefix, parts["props"], max_lines=PROP_LINES), 1):
                out.append({"id": f"cls:{cid}:props{n}", "kind": "class_props", "owner": cid, "text": text + "\n"})
    return out


def stats(chunks: list[dict]) -> str:
    L = [f"조각 {len(chunks)}개"]
    for kind in ("def", "class_summary", "class_props"):
        ls = sorted(len(c["text"]) for c in chunks if c["kind"] == kind)
        if not ls:
            continue
        L.append(f"  {kind}: {len(ls)}개, 글자 수 최소 {ls[0]} / 중앙 {ls[len(ls) // 2]} / 최대 {ls[-1]} / 합 {sum(ls)}")
    over = [(c["id"], len(c["text"])) for c in chunks if len(c["text"]) > LIMIT]
    L.append(f"  {LIMIT}자 넘는 조각 {len(over)}개: " + ", ".join(f"{i}({n})" for i, n in over))
    buckets = Counter(min(len(c["text"]) // 250, 8) * 250 for c in chunks)
    L.append("  분포(250자 단위): " + ", ".join(f"{k}~:{buckets[k]}" for k in sorted(buckets)))
    return "\n".join(L)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    chunks = build()
    ids = [c["id"] for c in chunks]
    assert len(ids) == len(set(ids)), "조각 id가 겹칩니다"
    OUT.write_text(json.dumps({"version": 1, "limit": LIMIT, "prop_lines": PROP_LINES, "chunks": chunks}, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8", newline="\n")
    print(f"썼습니다: {OUT}")
    print(stats(chunks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
