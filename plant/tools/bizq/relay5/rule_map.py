"""정답 조각 대응표: 질문의 `rule`(R01…R81)을 온톨로지 항목과 조각으로 바꾼다(설계 AI 37, 5절).

    uv run python relay5/rule_map.py     # relay5/rule_map.json 을 쓴다

- R01~R20: `definitions.toml`의 정의 순서. 정답 조각 = 그 정의 조각(`def:<id>`).
- R21~: 35번 근거 발췌(`rules/`)를 만든 순서와 같다. `mapping.toml`의 `[[identity]]`(20개) 다음에 업무 번호(`ident`)가 있는
  `[[class_map]]`의 (source, lines)를 처음 나온 순서로 합쳐 21번부터 번호를 매긴다. 그 근거가 속한 클래스가 정답 클래스이고,
  정답 조각은 그 클래스의 요약·속성 조각 모두 가운데 아무거나(하나만 붙어도 정답을 붙인 것).
같은 (source, lines)가 다시 나오면 처음 번호의 것이다(첫 클래스를 따른다).
"""
from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
ONT = BIZQ / "ontology"
OUT = HERE / "rule_map.json"
FIRST_CLASS_RULE = 21


def bare(x: str) -> str:
    return x.split(":", 1)[1] if x.startswith("bq:") else x


def derive(ont: Path = ONT) -> dict[str, dict]:
    """rule -> {"kind": "def"|"class", "owner": id, "evidence": ["source:lines", ...]}."""
    defs = tomllib.loads((ont / "definitions.toml").read_text(encoding="utf-8"))["definition"]
    mp = tomllib.loads((ont / "mapping.toml").read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for n, d in enumerate(defs, 1):
        ev = [f"{d['source']}:{d['lines']}"] + [f"{a['source']}:{a['lines']}" for a in d.get("also", [])]
        out[f"R{n:02d}"] = {"kind": "def", "owner": bare(d["id"]), "evidence": ev}
    seen: dict[tuple[str, str], str] = {}
    order: list[tuple[str, str]] = []
    for src in mp.get("identity", []):
        k = (src["source"], str(src["lines"]))
        if k not in seen:
            seen[k] = bare(src["class"])
            order.append(k)
    for cm in mp["class_map"]:
        if cm.get("ident"):
            k = (cm["source"], str(cm["lines"]))
            if k not in seen:
                seen[k] = bare(cm["class"])
                order.append(k)
    for n, k in enumerate(order, FIRST_CLASS_RULE):
        out[f"R{n:02d}"] = {"kind": "class", "owner": seen[k], "evidence": [f"{k[0]}:{k[1]}"]}
    return out


def with_chunks(rules: dict[str, dict], chunks: list[dict]) -> dict[str, dict]:
    """정답 조각 id를 붙인다(정의면 그 정의 조각, 클래스면 그 클래스의 요약·속성 조각 모두)."""
    res = {}
    for r, v in rules.items():
        ids = [c["id"] for c in chunks if c["owner"] == v["owner"] and (c["kind"] == "def") == (v["kind"] == "def")]
        res[r] = {**v, "chunk_ids": ids}
    return res


def load(path: Path = OUT) -> dict[str, dict]:
    return json.loads(path.read_text(encoding="utf-8"))["rules"]


def parse_index(text: str) -> dict[str, set[str]]:
    """35번 근거 발췌 `rules/index.md`의 `- R21: source:lines` 줄을 rule -> {source:lines}로."""
    out: dict[str, set[str]] = {}
    for ln in text.splitlines():
        if ln.startswith("- R") and ": " in ln:
            r, _, loc = ln[2:].partition(": ")
            out.setdefault(r.strip(), set()).add(loc.strip())
    return out


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(HERE))
    import retrieve
    rules = with_chunks(derive(), retrieve.load_chunks())
    missing = [r for r, v in rules.items() if not v["chunk_ids"]]
    if missing:
        print(f"정답 조각이 없는 rule: {missing}")
        return 1
    OUT.write_text(json.dumps({"version": 1, "rules": rules}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    n_def = sum(1 for v in rules.values() if v["kind"] == "def")
    print(f"썼습니다: {OUT} (rule {len(rules)}개: 정의 {n_def}, 클래스 {len(rules) - n_def})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
