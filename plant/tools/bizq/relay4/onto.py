"""조건 D의 온톨로지 조회(설계 AI 36, 3절). 목차, concept_search, concept_get, 코드 이름 덧붙이기.

온톨로지 파일은 읽기만 한다. 조각은 render.py가 rendered.md를 그리는 코드(`render.render()`)의 결과에서
클래스 하나(또는 업무 정의 하나)의 절을 그대로 잘라 낸 것이다. 거기에 그 클래스에 걸린 업무 정의를 붙이고,
코드값(7자리) 옆에 codes.toml의 이름을 덧붙인다.
"""
from __future__ import annotations

import re
import sys
import tomllib
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
sys.path.insert(0, str(BIZQ))

import render  # noqa: E402

ONT = BIZQ / "ontology"
MAX_RESULTS = 5
_CODE_Q = re.compile(r"'(\d{7})'")
_SQL_KEYWORDS = {"where", "join", "on", "left", "right", "inner", "outer", "cross", "group", "order", "having", "limit", "union",
                 "and", "or", "not", "set", "select", "from", "using", "natural"}


def bare(x: str) -> str:
    return x.split(":", 1)[1] if x.startswith("bq:") else x


@lru_cache(maxsize=1)
def load() -> dict:
    classes, _data, _obj = render.load_ttl()
    mp = tomllib.loads((ONT / "mapping.toml").read_text(encoding="utf-8"))
    codes = tomllib.loads((ONT / "codes.toml").read_text(encoding="utf-8"))
    defs = tomllib.loads((ONT / "definitions.toml").read_text(encoding="utf-8"))
    text = render.render()
    # 절 자르기: "## 업무 정의" 아래의 ### 는 정의, 그 위의 ### 는 클래스
    class_sec: dict[str, str] = {}
    def_sec: dict[str, str] = {}
    cur_h2, cur_id, cur_lines = "", None, []

    def flush():
        if cur_id is None:
            return
        body = "\n".join(cur_lines).rstrip() + "\n"
        (def_sec if cur_h2 == "업무 정의" else class_sec)[cur_id] = body

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            cur_h2, cur_id, cur_lines = line[3:].strip(), None, []
        elif line.startswith("### "):
            flush()
            m = re.search(r"\(`([^`]+)`", line)
            cur_id, cur_lines = (m.group(1) if m else None), [line]
        elif cur_id is not None:
            cur_lines.append(line)
    flush()
    # 코드 값: (시스템, 테이블, 컬럼) -> {코드: 이름}, 컬럼 이름별 항목 목록
    col_entries: list[dict] = []
    for c in codes.get("code_column", []):
        vals = {}
        for v in c.get("values", []):
            k, _, n = v.partition(" = ")
            vals[k.strip()] = n.strip()
        col_entries.append({"system": c["system"], "table": c["table"], "column": c["column"], "values": vals})
    class_tables: dict[str, list[str]] = {}
    for m in mp["class_map"]:
        class_tables.setdefault(bare(m["class"]), []).append(m["table"])
    return {"classes": classes, "mp": mp, "defs": {bare(d["id"]): d for d in defs.get("definition", [])},
            "class_sec": class_sec, "def_sec": def_sec, "col_entries": col_entries, "class_tables": class_tables}


# ───────────── 코드 이름 ─────────────

def code_name(column: str, code: str, system: str | None = None) -> str | None:
    """컬럼 이름과 코드값으로 이름을 찾는다. 시스템을 알면 그 시스템의 항목만 본다(묶음 번호는 시스템마다 뜻이 다르다).
    같은 컬럼에서 이름이 하나로 정해지지 않으면 None."""
    ents = [e for e in load()["col_entries"] if e["column"] == column and code in e["values"]]
    if system:
        ents = [e for e in ents if e["system"] == system]
    names = {e["values"][code] for e in ents}
    return names.pop() if len(names) == 1 else None


def _alias_systems(sql: str) -> dict[str, str]:
    """`FROM 시스템.테이블 별칭` 에서 별칭 -> 시스템."""
    out = {}
    for m in re.finditer(r"\b(?:from|join)\s+(erp|mes|pms)\.(\w+)(?:\s+(?:as\s+)?(\w+))?", sql, re.I):
        alias = m.group(3)
        if alias and alias.lower() not in _SQL_KEYWORDS:
            out[alias] = m.group(1).lower()
        out.setdefault(m.group(2), m.group(1).lower())
    return out


_CMP = re.compile(r"(\b\w+)\.(\w+)\s*(?:=|<>|!=|(?:NOT\s+)?IN\s*\()\s*((?:'\d{7}'(?:\s*,\s*)?)+)", re.I)


def find_codes(text: str) -> list[tuple[str, str, str | None]]:
    """글 안의 `별칭.컬럼 = '코드'`·`IN ('코드', ...)` 에서 (컬럼, 코드, 이름 또는 None)을 순서대로 모은다."""
    systems = _alias_systems(text)
    out = []
    for m in _CMP.finditer(text):
        alias, col = m.group(1), m.group(2)
        system = systems.get(alias)
        for code in _CODE_Q.findall(m.group(3)):
            out.append((f"{alias}.{col}", code, code_name(col, code, system)))
    return out


def annotate(text: str) -> str:
    """조각 안의 코드값에 이름을 붙인다. ```sql 블록의 SQL은 바꾸지 않고 블록 바로 아래에 `코드:` 줄을 덧붙이고,
    그 밖의 글은 `'4504006'(=불합격)`처럼 값 옆에 붙인다. 이름을 못 찾으면 그대로 둔다."""
    out, in_sql, buf = [], False, []
    for line in text.split("\n"):
        if line.startswith("```sql"):
            in_sql, buf = True, []
            out.append(line)
        elif in_sql and line.startswith("```"):
            in_sql = False
            out.append(line)
            found = [(c, k, n) for c, k, n in find_codes("\n".join(buf)) if n]
            if found:
                seen, parts = set(), []
                for c, k, n in found:
                    if (c, k) not in seen:
                        seen.add((c, k))
                        parts.append(f"{c} {k} = {n}")
                out.append("코드: " + "; ".join(parts) + "\n")
        elif in_sql:
            buf.append(line)
            out.append(line)
        else:
            systems = _alias_systems(line)

            def sub(m, line=line, systems=systems):
                return m.group(0)

            # 비 SQL 글: `별칭.컬럼 = '코드'` 꼴의 값 옆에 이름을 붙인다
            def repl(m, systems=systems):
                alias, col = m.group(1), m.group(2)
                s = m.group(0)
                for code in _CODE_Q.findall(m.group(3)):
                    n = code_name(col, code, systems.get(alias))
                    if n:
                        s = s.replace(f"'{code}'", f"'{code}'(={n})", 1)
                return s

            out.append(_CMP.sub(repl, line))
    return "\n".join(out)


# ───────────── 조각·목차·검색 ─────────────

def _first_sentence(s: str, cap: int = 70) -> str:
    s = " ".join(s.split())
    m = re.search(r"[.。](?:\s|$)", s)
    if m:
        s = s[: m.end()].strip()
    return s if len(s) <= cap else s[: cap - 1].rstrip() + "…"


def class_ids() -> list[str]:
    return list(load()["class_tables"])


def def_ids() -> list[str]:
    return list(load()["defs"])


def build_index() -> str:
    """프롬프트에 넣는 목차: 클래스 61개, 업무 정의 20개의 id·한글 이름·한 줄 설명."""
    d = load()
    L = ["# 온톨로지 목차", "",
         "업무 개념(클래스)과 업무 정의의 id입니다. `concept_get`에 id를 주면 대응 테이블·컬럼·길·정의를 보여 줍니다.", "", "## 개념(클래스)"]
    for cid in class_ids():
        c = d["classes"][cid]
        L.append(f"- {cid}: {c['label']} — {_first_sentence(c['comment'])}")
    L += ["", "## 업무 정의"]
    for did, df in d["defs"].items():
        L.append(f"- {did}: {df['label']} — {_first_sentence(df['meaning'])}")
    return "\n".join(L) + "\n"


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def _entries() -> list[dict]:
    d = load()
    out = []
    for cid in class_ids():
        c = d["classes"][cid]
        out.append({"id": cid, "kind": "클래스", "label": c["label"], "desc": _first_sentence(c["comment"]),
                    "comment": c["comment"], "tables": d["class_tables"][cid]})
    for did, df in d["defs"].items():
        tabs = sorted(set(re.findall(r"\b(?:from|join)\s+((?:erp|mes|pms)\.\w+)", df["sql"], re.I)))
        out.append({"id": did, "kind": "정의", "label": df["label"], "desc": _first_sentence(df["meaning"]),
                    "comment": df["meaning"], "tables": tabs})
    return out


def _score(e: dict, text: str) -> int:
    toks = [t for t in re.split(r"[\s,;/]+", text.strip().lower()) if t]
    whole = _norm(text)
    label, eid = _norm(e["label"]), e["id"].lower()
    tabs = [t.lower() for t in e["tables"]] + [t.split(".")[-1].lower() for t in e["tables"]]
    s = 0
    if whole and (whole in label or whole == eid):
        s += 5
    for t in toks:
        if t == eid:
            s += 6
        elif t in eid:
            s += 3
        if t in _norm(e["label"]):
            s += 3
        if any(t == x for x in tabs):
            s += 4
        elif any(t in x for x in tabs):
            s += 2
        if t in _norm(e["comment"]):
            s += 1
    return s


def search(text: str) -> list[dict]:
    """낱말 부분 일치(한글 이름, 영문 id, 테이블 이름) 점수순 최대 5개. 점수가 같으면 id 순서. 결정적이다."""
    scored = [(_score(e, text), e) for e in _entries()]
    scored = [(s, e) for s, e in scored if s > 0]
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [e for _, e in scored[:MAX_RESULTS]]


def render_search(text: str) -> str:
    res = search(text)
    if not res:
        return f"'{text}'와 맞는 개념이 없습니다."
    return "\n".join(f"- {e['id']} ({e['kind']}) {e['label']} — {e['desc']} [테이블 {', '.join(e['tables'])}]" for e in res)


def resolve(cid: str) -> tuple[str, str] | None:
    """id(`bq:` 접두 허용, 대소문자 무시) -> ("class"|"def", 정확한 id)."""
    key = bare(cid.strip()).lower()
    for x in class_ids():
        if x.lower() == key:
            return "class", x
    for x in def_ids():
        if x.lower() == key:
            return "def", x
    return None


def get(cid: str) -> str | None:
    """클래스 하나(또는 정의 하나)의 조각. 없는 id면 None."""
    r = resolve(cid)
    if r is None:
        return None
    d = load()
    kind, x = r
    if kind == "class":
        parts = [d["class_sec"][x].rstrip() + "\n"]
        attached = [did for did, df in d["defs"].items() if bare(df["class"]) == x]
        if attached:
            parts.append("#### 이 클래스에 걸린 업무 정의\n")
            parts += [d["def_sec"][did].replace("### ", "##### ", 1).rstrip() + "\n" for did in attached]
        return annotate("\n".join(parts))
    return annotate(d["def_sec"][x].rstrip() + "\n")
