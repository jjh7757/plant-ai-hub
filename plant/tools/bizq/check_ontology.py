"""온톨로지 확인(설계 AI 33, 1단계).

    uv run python check_ontology.py

세 가지를 확인합니다.
1. 근거: core.ttl·mapping.toml·codes.toml·definitions.toml의 모든 근거(source, lines, checked, also)에 대해
   파일이 있고, 줄 끝을 \\n으로 맞춘 SHA-256이 checked와 같고, lines가 파일 안에 있는지 봅니다. 다르면 오류입니다.
2. 스키마: 대응한 테이블·컬럼이 원본 스키마(schema/schema.jsonl)에 있는지 봅니다. 없으면 오류입니다.
   클래스의 where, 정의의 sql이 고정 DB에서 실행되는지도 봅니다.
3. 조인 길: 객체 속성의 길과 같은 개체 길마다 고정 DB에서 실제로 이어지는 행이 있는지 셉니다. 0행이면 경고입니다.

그 밖의 경고: 모든 값이 NULL인 데이터 속성 컬럼, 코드 묶음 밖의 값, codes.toml의 값 목록과 코드표가 다른 것.
오류가 있으면 종료 코드 1입니다. 경고만 있으면 0입니다.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ONT = HERE / "ontology"
sys.path.insert(0, str(HERE))

from sqltool import SqlTool  # noqa: E402

BQ = "https://plant.example/bizq#"
CODE_TABLES = {"erp": ("sy_minor_code", "minor_cd", "major_cd", "minor_name"),
               "mes": ("sy_code", "code_cd", "major_cd", "code_name"),
               "pms": ("sy_code", "code_cd", "major_cd", "code_name")}


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.info: list[str] = []

    def err(self, m: str) -> None:
        self.errors.append(m)

    def warn(self, m: str) -> None:
        self.warnings.append(m)


def norm_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load_schema() -> dict[str, dict]:
    out = {}
    for line in (HERE / "schema" / "schema.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out[f"{r['system']}.{r['table']}"] = {"columns": {c["name"] for c in r["columns"]}, "rows": r["rows"]}
    return out


# ---------------------------------------------------------------- 1. 근거
def evidence_items(rep: Report) -> list[tuple[str, dict]]:
    """(어디, {source, lines, checked}) 목록."""
    items: list[tuple[str, dict]] = []

    def take(where: str, d: dict) -> None:
        items.append((where, {k: d.get(k) for k in ("source", "lines", "checked")}))
        for i, a in enumerate(d.get("also") or []):
            items.append((f"{where} also[{i}]", a))

    for fname, keys in (("mapping.toml", ("class_map", "data_map", "object_map", "identity")), ("codes.toml", ("code_table", "code_column")),
                        ("definitions.toml", ("definition",))):
        doc = tomllib.loads((ONT / fname).read_text(encoding="utf-8"))
        for k in keys:
            for i, d in enumerate(doc.get(k, [])):
                label = d.get("property") or d.get("class") or d.get("id") or f"{d.get('system')}.{d.get('table')}.{d.get('column', '')}"
                take(f"{fname} {k}[{i}] {label}", d)
    # core.ttl: rdflib로 읽은 주석
    from rdflib import Graph, Namespace

    ns = Namespace(BQ)
    g = Graph()
    g.parse(ONT / "core.ttl", format="turtle")
    for s in set(g.subjects(ns.source, None)):
        d = {"source": str(g.value(s, ns.source)), "lines": str(g.value(s, ns.lines)), "checked": str(g.value(s, ns.checked))}
        items.append((f"core.ttl {s.n3(g.namespace_manager)}", d))
    return items


def check_evidence(rep: Report) -> int:
    cache: dict[str, tuple[str, int] | None] = {}
    items = evidence_items(rep)
    for where, d in items:
        src, lines, checked = d.get("source"), d.get("lines"), d.get("checked")
        if not src or not lines or not checked:
            rep.err(f"[근거] {where}: source·lines·checked가 비었습니다.")
            continue
        if src not in cache:
            p = ROOT / src
            cache[src] = (norm_sha(p), len(p.read_bytes().replace(b"\r\n", b"\n").split(b"\n"))) if p.is_file() else None
        got = cache[src]
        if got is None:
            rep.err(f"[근거] {where}: 파일이 없습니다: {src}")
            continue
        h, n = got
        if h != checked:
            rep.err(f"[근거] {where}: {src}의 해시가 바뀌었습니다(지금 {h}). 근거 줄을 다시 확인하고 checked를 고치십시오.")
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", str(lines))
        if not m:
            rep.err(f"[근거] {where}: lines 꼴이 잘못되었습니다: {lines}")
        else:
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            if not (1 <= a <= b <= n):
                rep.err(f"[근거] {where}: lines {lines}가 파일({n}줄) 밖입니다.")
    return len(items)


# ---------------------------------------------------------------- 2·3. 스키마와 조인 길
_HOP = re.compile(r"^\s*(\w+\.\w+)\(([^)]*)\)\s*->\s*(\w+\.\w+)\(([^)]*)\)\s*$")


def parse_path(path: list[str]) -> list[tuple[str, list[str], str, list[str]]]:
    hops = []
    for h in path:
        m = _HOP.match(h)
        if not m:
            raise ValueError(f"길 꼴이 잘못되었습니다: {h}")
        hops.append((m.group(1), [c.strip() for c in m.group(2).split(",")], m.group(3), [c.strip() for c in m.group(4).split(",")]))
    return hops


def path_sql(hops, where: str | None) -> tuple[str, str]:
    """(이어지는 행 수 질의, 출발 행 수 질의)."""
    frm = [f"{hops[0][0]} AS t0"]
    for i, (a, ac, b, bc) in enumerate(hops):
        on = " AND ".join(f"t{i}.{x} = t{i + 1}.{y}" for x, y in zip(ac, bc))
        frm.append(f"JOIN {b} AS t{i + 1} ON {on}")
    w = f" WHERE {where}" if where else ""
    base_where = ""
    if where and not re.search(r"\bt[1-9]\.", where):
        base_where = f" WHERE {where}"
    return f"SELECT COUNT(*) FROM {' '.join(frm)}{w}", f"SELECT COUNT(*) FROM {hops[0][0]} AS t0{base_where}"


def check_cols(rep: Report, schema: dict, table: str, cols, where: str) -> bool:
    if table not in schema:
        rep.err(f"[스키마] {where}: 테이블 {table}이(가) 없습니다.")
        return False
    ok = True
    for c in cols:
        if c and c not in schema[table]["columns"]:
            rep.err(f"[스키마] {where}: 컬럼 {table}.{c}이(가) 없습니다.")
            ok = False
    return ok


def count(tool: SqlTool, rep: Report, sql: str, where: str) -> int | None:
    r = tool.run_sql(sql)
    if not r["ok"]:
        rep.err(f"[질의] {where}: {r['error']} — {sql}")
        return None
    return int(r["rows"][0][0])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    rep = Report()
    schema = load_schema()
    tool = SqlTool()
    man = tomllib.loads((HERE / "MANIFEST.toml").read_text(encoding="utf-8"))
    today = man["build"]["demo_today"]

    # Turtle 파싱
    from rdflib import OWL, RDF, Graph, Namespace

    ns = Namespace(BQ)
    g = Graph()
    g.parse(ONT / "core.ttl", format="turtle")
    ttl_classes = {str(s) for s in g.subjects(RDF.type, OWL.Class)}
    ttl_data = {str(s) for s in g.subjects(RDF.type, OWL.DatatypeProperty)}
    ttl_obj = {str(s) for s in g.subjects(RDF.type, OWL.ObjectProperty)}
    print(f"core.ttl: 트리플 {len(g)}, 클래스 {len(ttl_classes)}, 데이터 속성 {len(ttl_data)}, 객체 속성 {len(ttl_obj)}")

    def iri(x: str) -> str:
        return BQ + x.split(":", 1)[1] if x.startswith("bq:") else x

    n_ev = check_evidence(rep)
    print(f"근거 항목 {n_ev}개 확인")

    mp = tomllib.loads((ONT / "mapping.toml").read_text(encoding="utf-8"))
    codes = tomllib.loads((ONT / "codes.toml").read_text(encoding="utf-8"))
    defs = tomllib.loads((ONT / "definitions.toml").read_text(encoding="utf-8"))

    # 클래스 대응
    class_tables: dict[str, set[str]] = {}
    for i, c in enumerate(mp.get("class_map", [])):
        w = f"class_map {c['class']} {c['table']}"
        if iri(c["class"]) not in ttl_classes:
            rep.err(f"[대응] {w}: core.ttl에 없는 클래스입니다.")
        tabs = class_tables.setdefault(c["class"], set())
        tabs.add(c["table"])
        cols = list(c.get("key", [])) + ([c["ident"]] if c.get("ident") else [])
        check_cols(rep, schema, c["table"], cols, w)
        if c.get("header"):
            tabs.add(c["header"])
            for on in c.get("header_on", []):
                a, b = [x.strip() for x in on.split("=")]
                check_cols(rep, schema, c["table"], [a], w)
                check_cols(rep, schema, c["header"], [b], w)
        sql = f"SELECT COUNT(*) FROM {c['table']}" + (f" WHERE {c['where']}" if c.get("where") else "")
        n = count(tool, rep, sql, w)
        if n == 0:
            rep.warn(f"[행] {w}: 고정 DB에 이 클래스의 행이 0입니다.")
    for cl in ttl_classes:
        if not any(iri(k) == cl for k in class_tables):
            rep.err(f"[대응] core.ttl의 클래스 {cl}에 class_map이 없습니다.")

    # 데이터 속성 대응
    seen_data = set()
    null_cols = []
    for d in mp.get("data_map", []):
        w = f"data_map {d['property']} {d['table']}.{d['column']}"
        seen_data.add(iri(d["property"]))
        if iri(d["property"]) not in ttl_data:
            rep.err(f"[대응] {w}: core.ttl에 없는 데이터 속성입니다.")
        if d["table"] not in class_tables.get(d["class"], set()):
            rep.err(f"[대응] {w}: {d['class']}의 대응 테이블(머리 포함)이 아닙니다.")
        if check_cols(rep, schema, d["table"], [d["column"]], w):
            n = count(tool, rep, f"SELECT COUNT({d['column']}) FROM {d['table']}", w)
            if n == 0 and schema[d["table"]]["rows"] > 0:
                null_cols.append(f"{d['table']}.{d['column']}")
    for dp in ttl_data - seen_data:
        rep.err(f"[대응] core.ttl의 데이터 속성 {dp}에 data_map이 없습니다.")
    for c in null_cols:
        rep.warn(f"[값] 데이터 속성 컬럼 {c}의 값이 모두 NULL입니다(행은 있음).")

    # 객체 속성 길
    seen_obj = set()
    zero_paths = []
    n_paths = 0
    for o in mp.get("object_map", []):
        w = f"object_map {o['property']} {' / '.join(o.get('path', [])) or '(같은 행)'}"
        seen_obj.add(iri(o["property"]))
        if iri(o["property"]) not in ttl_obj:
            rep.err(f"[대응] {w}: core.ttl에 없는 객체 속성입니다.")
        hops = parse_path(o.get("path", []))
        n_paths += 1
        if not hops:
            # 같은 행: 출발 클래스와 도착 클래스가 같은 테이블을 쓰고, 도착 클래스의 업무 번호 칸이 찬 행을 셉니다
            dom = [c for c in mp["class_map"] if c["class"] == o["domain"]]
            rng = [c for c in mp["class_map"] if c["class"] == o["range"]]
            pairs = [(a, b) for a in dom for b in rng if a["table"] == b["table"]]
            if not pairs:
                rep.err(f"[길] {w}: 같은 행 길인데 두 클래스가 같은 테이블을 쓰지 않습니다.")
                continue
            a, b = pairs[0]
            n = count(tool, rep, f"SELECT COUNT(*) FROM {a['table']} WHERE {b['ident']} IS NOT NULL", w)
            o["_n"] = n
            if n == 0:
                zero_paths.append(w)
            continue
        okp = True
        for i, (a, ac, b, bc) in enumerate(hops):
            if i and a != hops[i - 1][2]:
                rep.err(f"[길] {w}: {i}번째 칸의 출발 {a}이(가) 앞 칸의 도착 {hops[i - 1][2]}과 다릅니다.")
                okp = False
            okp &= check_cols(rep, schema, a, ac, w) & check_cols(rep, schema, b, bc, w)
        dom_tabs = class_tables.get(o["domain"], set())
        rng_tabs = class_tables.get(o["range"], set())
        if hops[0][0] not in dom_tabs:
            rep.err(f"[길] {w}: 출발 {hops[0][0]}이(가) {o['domain']}의 대응 테이블이 아닙니다.")
        if hops[-1][2] not in rng_tabs:
            rep.err(f"[길] {w}: 도착 {hops[-1][2]}이(가) {o['range']}의 대응 테이블이 아닙니다.")
        if not okp:
            continue
        q, q0 = path_sql(hops, o.get("where"))
        n = count(tool, rep, q, w)
        n0 = count(tool, rep, q0, w)
        o["_n"], o["_n0"] = n, n0
        if n == 0:
            zero_paths.append(w)
    for op in ttl_obj - seen_obj:
        rep.err(f"[대응] core.ttl의 객체 속성 {op}에 object_map이 없습니다.")

    zero_ident = []
    for c in mp.get("identity", []):
        hops = parse_path(c["path"])
        w = f"identity {c['class']} {' / '.join(c['path'])}"
        for a, ac, b, bc in hops:
            check_cols(rep, schema, a, ac, w)
            check_cols(rep, schema, b, bc, w)
        q, q0 = path_sql(hops, c.get("where"))
        n = count(tool, rep, q, w)
        c["_n"], c["_n0"] = n, count(tool, rep, q0, w)
        if n == 0:
            zero_ident.append(w)
    for w in zero_paths + zero_ident:
        rep.warn(f"[길 0행] {w}: 고정 DB에서 이어지는 행이 없습니다.")

    # 코드
    for c in codes.get("code_column", []):
        s, t, col, grp = c["system"], c["table"], c["column"], c["group"]
        w = f"code_column {s}.{t}.{col} ({grp})"
        if not check_cols(rep, schema, f"{s}.{t}", [col], w):
            continue
        ct, kc, gc, nc = CODE_TABLES[s]
        r = tool.run_sql(f"SELECT {kc}, {nc} FROM {s}.{ct} WHERE {gc} = '{grp}' ORDER BY {kc}")
        if not r["ok"] or not r["rows"]:
            rep.err(f"[코드] {w}: 코드표 {s}.{ct}에 묶음 {grp}이(가) 없습니다.")
            continue
        now = [f"{a} = {b}" for a, b in r["rows"]]
        if now != c.get("values"):
            rep.warn(f"[코드] {w}: codes.toml의 값 목록이 코드표와 다릅니다.")
        r2 = tool.run_sql(f"SELECT DISTINCT {col} FROM {s}.{t} WHERE {col} IS NOT NULL")
        valid = {a for a, _ in r["rows"]}
        stray = [v for (v,) in r2["rows"] if v not in valid]
        if stray:
            rep.warn(f"[코드] {w}: 묶음 밖의 값 {stray[:5]}")
    for c in codes.get("code_table", []):
        check_cols(rep, schema, f"{c['system']}.{c['table']}", [c["code_column"], c["group_column"], c["name_column"]], f"code_table {c['system']}")

    # 정의
    def_counts = []
    for d in defs.get("definition", []):
        w = f"definition {d['id']}"
        if iri(d["class"]) not in ttl_classes:
            rep.err(f"[정의] {w}: core.ttl에 없는 클래스 {d['class']}")
        sql = d["sql"]
        for p_ in d.get("params", []):
            if p_ == "today":
                sql = sql.replace(":today", f"'{today}'")
        n = count(tool, rep, f"SELECT COUNT(*) FROM ({sql})", w)
        def_counts.append((d["id"], d["label"], n))
        if n == 0:
            rep.warn(f"[정의 0행] {w}: 고정 DB에서 이 정의에 드는 행이 없습니다.")

    # 요약
    print(f"mapping.toml: 클래스 대응 {len(mp.get('class_map', []))}, 데이터 속성 대응 {len(mp.get('data_map', []))}, "
          f"객체 속성 길 {n_paths}, 같은 개체 길 {len(mp.get('identity', []))}")
    print(f"codes.toml: 코드표 {len(codes.get('code_table', []))}, 코드 컬럼 {len(codes.get('code_column', []))}")
    print(f"definitions.toml: 정의 {len(defs.get('definition', []))}")
    print("정의별 행 수(고정 DB, :today =", today + "):")
    for i, lab, n in def_counts:
        print(f"  {i} {lab}: {n}")
    for w in rep.warnings:
        print("경고", w)
    for e in rep.errors:
        print("오류", e)
    print(f"결과: 오류 {len(rep.errors)}, 경고 {len(rep.warnings)}")
    tool.close()
    return 1 if rep.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
