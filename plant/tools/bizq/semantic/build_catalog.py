"""개념 질의 번역기(조건 C)가 쓸 자료 `semantic/catalog.json`을 만든다(설계 AI 34, 3절).

    uv run python semantic/build_catalog.py          # semantic/catalog.json 을 쓴다

온톨로지 파일(core.ttl, mapping.toml, codes.toml, definitions.toml)은 고치지 않고 읽기만 한다.
번역기와 C 도구는 표준 라이브러리만 쓰는 곳(격리 폴더의 ask.py)에서도 돌아야 하므로, rdflib·tomllib로 읽은 것을
JSON 한 덩어리로 옮겨 둔다. 고정 DB에서 미리 재 두는 것은 세 가지다.

- 정의 SQL의 결과 컬럼(정의를 바탕 클래스의 키와 맞추려고)
- 출처(클래스 대응 한 줄)마다의 행 수(describe-class에 보여 줌)
- 조인 한 칸이 하나로 가는지 여럿으로 가는지(부풀림 막기). 규칙은 아래 `_one`에 적었다.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIZQ = HERE.parent
ONT = BIZQ / "ontology"
OUT = HERE / "catalog.json"
sys.path.insert(0, str(BIZQ))

from sqltool import SqlTool  # noqa: E402

BQ = "https://plant.example/bizq#"
_HOP = re.compile(r"^\s*(\w+\.\w+)\(([^)]*)\)\s*->\s*(\w+\.\w+)\(([^)]*)\)\s*$")
_EQ_ALIAS = re.compile(r"\bt(\d+)\.(\w+)\s*=\s*t(\d+)\.(\w+)")
_EQ_LIT = re.compile(r"\bt(\d+)\.(\w+)\s*=\s*('(?:[^']|'')*'|-?\d+(?:\.\d+)?)")


def local(x: str) -> str:
    x = str(x)
    if x.startswith(BQ):
        return x[len(BQ):]
    return x.split(":", 1)[1] if x.startswith("bq:") else x


def parse_hops(path: list[str] | None) -> list[dict]:
    hops = []
    for h in path or []:
        m = _HOP.match(h)
        if not m:
            raise ValueError(f"길 꼴이 잘못되었습니다: {h}")
        hops.append({"from": m.group(1), "fcols": [c.strip() for c in m.group(2).split(",")],
                     "to": m.group(3), "tcols": [c.strip() for c in m.group(4).split(",")]})
    return hops


def load_ttl() -> tuple[dict, dict, dict]:
    from rdflib import OWL, RDF, RDFS, Graph, Namespace

    ns = Namespace(BQ)
    g = Graph()
    g.parse(ONT / "core.ttl", format="turtle")

    def txt(s, p) -> str:
        v = g.value(s, p)
        return str(v) if v is not None else ""

    classes, data, obj = {}, {}, {}
    for s in g.subjects(RDF.type, OWL.Class):
        classes[local(s)] = {"label": txt(s, RDFS.label), "comment": txt(s, RDFS.comment), "group": txt(s, ns.group)}
    for s in g.subjects(RDF.type, OWL.DatatypeProperty):
        data[local(s)] = {"label": txt(s, RDFS.label), "comment": txt(s, RDFS.comment),
                          "domain": local(g.value(s, RDFS.domain)), "range": str(g.value(s, RDFS.range)).split("#")[-1]}
    for s in g.subjects(RDF.type, OWL.ObjectProperty):
        obj[local(s)] = {"label": txt(s, RDFS.label), "comment": txt(s, RDFS.comment),
                         "domain": local(g.value(s, RDFS.domain)), "range": local(g.value(s, RDFS.range))}
    return classes, data, obj


def load_schema() -> dict[str, dict]:
    out = {}
    for line in (BIZQ / "schema" / "schema.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        out[f"{r['system']}.{r['table']}"] = {"columns": [c["name"] for c in r["columns"]], "pk": r.get("primary_key") or []}
    return out


_IDENT_RE = re.compile(r"'(?:[^']|'')*'|\b([A-Za-z_][A-Za-z0-9_]*)\b")


def qualify(where: str, alias: str, columns: list[str]) -> str:
    """대응의 where(컬럼 이름만 씀)에 별칭을 붙인다. 따옴표 안은 건드리지 않는다. 번역기와 같은 규칙(compile.py에도 같은 함수가 있음)."""
    cols = set(columns)

    def rep(m: re.Match) -> str:
        w = m.group(1)
        if w is not None and w in cols:
            return f"{alias}.{w}"
        return m.group(0)

    return _IDENT_RE.sub(rep, where)


def build() -> dict:
    classes, data, obj = load_ttl()
    schema = load_schema()
    mp = tomllib.loads((ONT / "mapping.toml").read_text(encoding="utf-8"))
    codes = tomllib.loads((ONT / "codes.toml").read_text(encoding="utf-8"))
    defs = tomllib.loads((ONT / "definitions.toml").read_text(encoding="utf-8"))
    man = tomllib.loads((BIZQ / "MANIFEST.toml").read_text(encoding="utf-8"))
    today = man["build"]["demo_today"]
    tool = SqlTool(max_rows=100000, timeout_sec=30)
    gaps: list[str] = []  # 온톨로지의 빈칸·잘못(고치지 않고 적는다)

    # ---------------------------------------------------------------- 출처(클래스 대응 한 줄)
    sources: dict[str, list[dict]] = {}
    for cm in mp["class_map"]:
        cls = local(cm["class"])
        lst = sources.setdefault(cls, [])
        system = cm["table"].split(".", 1)[0]
        n_same = sum(1 for s in lst if s["system"] == system)
        sid = system if n_same == 0 else f"{system}#{n_same + 1}"
        header_on = []
        for on in cm.get("header_on", []) or []:
            a, b = [x.strip() for x in on.split("=")]
            header_on.append([a, b])
        lst.append({"id": sid, "system": system, "table": cm["table"], "key": list(cm["key"]), "ident": cm.get("ident"),
                    "where": cm.get("where"), "header": cm.get("header"), "header_on": header_on})

    # 테이블 정보(키·컬럼·이 테이블을 쓰는 출처의 업무 번호와 조건)
    used_tables: set[str] = set()
    for lst in sources.values():
        for s in lst:
            used_tables.add(s["table"])
            if s["header"]:
                used_tables.add(s["header"])
    for o in mp["object_map"]:
        for h in parse_hops(o.get("path")):
            used_tables.update([h["from"], h["to"]])
    for c in mp["identity"]:
        for h in parse_hops(c["path"]):
            used_tables.update([h["from"], h["to"]])
    for cc in codes["code_column"]:
        used_tables.add(f"{cc['system']}.{cc['table']}")
    for ct in codes["code_table"]:
        used_tables.add(f"{ct['system']}.{ct['table']}")

    tables: dict[str, dict] = {}
    for t in sorted(used_tables):
        keys = [s["key"] for lst in sources.values() for s in lst if s["table"] == t]
        key = keys[0] if keys else list(schema[t]["pk"])
        if keys and any(k != key for k in keys):
            gaps.append(f"{t}: 이 테이블을 쓰는 클래스 대응의 key가 서로 다릅니다 {keys}. 첫 것을 씁니다.")
        tables[t] = {"key": key, "columns": schema[t]["columns"], "pk": schema[t]["pk"]}

    # 행 수
    for cls, lst in sources.items():
        for s in lst:
            w = f" WHERE {qualify(s['where'], 'x', tables[s['table']]['columns'])}" if s["where"] else ""
            r = tool.run_sql(f"SELECT COUNT(*) FROM {s['table']} AS x{w}")
            s["rows"] = r["rows"][0][0] if r["ok"] else None
            if not r["ok"]:
                gaps.append(f"{cls} {s['table']}: 행 수를 셀 수 없습니다: {r['error']}")

    # ---------------------------------------------------------------- 하나·여럿 판정
    uniq_cache: dict[tuple, bool] = {}

    def verified_unique(table: str, cols: list[str], where: str | None) -> bool:
        k = (table, tuple(sorted(cols)), where or "")
        if k not in uniq_cache:
            w = f" WHERE {qualify(where, 'x', tables[table]['columns'])}" if where else ""
            nn = " AND ".join(f"x.{c} IS NOT NULL" for c in cols)
            w = (w + " AND " + nn) if w else (" WHERE " + nn)
            gb = ", ".join(f"x.{c}" for c in cols)
            r = tool.run_sql(f"SELECT 1 FROM {table} AS x{w} GROUP BY {gb} HAVING COUNT(*) > 1 LIMIT 1")
            uniq_cache[k] = bool(r["ok"] and not r["rows"])
        return uniq_cache[k]

    def one(table: str, cols: list[str], where: str | None, lits: list[tuple[str, str]] = ()) -> bool:
        """조인 한 칸의 도착 쪽이 하나인가. cols = 앞 노드와 같다고 묶인 도착 컬럼, lits = 길 조건에서 상수로 묶인 (컬럼, 값).
        1) cols와 상수로 묶인 컬럼이 도착 테이블의 key를 모두 덮으면 하나.
        2) 덮지 못해도 다음 둘 중 하나이고, 고정 DB에서 (도착 출처의 조건 + 상수 조건) 아래 cols 값이 겹치지 않으면 하나.
           a) cols가 그 테이블을 쓰는 클래스의 업무 번호(ident)를 포함한다(업무 번호는 개체를 가리키려고 둔 번호다).
           b) cols가 key의 일부이고 도착 출처에 행 조건(where)이 있다(예: ERP 프로젝트의 key는 pjt_seq·rev인데
              지금 차수 조건 is_current = 1 아래에서는 pjt_seq만으로 한 행이다).
        3) 그 밖은 여럿. (조건 없는 key 일부는 시드에서 우연히 겹치지 않아도 여럿으로 본다.)"""
        cs = set(cols)
        lit_cols = {c for c, _ in lits}
        key = tables[table]["key"]
        if key and set(key) <= cs | lit_cols:
            return True
        idents = {s["ident"] for lst in sources.values() for s in lst if s["table"] == table and s["ident"]}
        if (idents & cs) or (cs and cs < set(key) and where):
            ws = [where] if where else []
            ws += [f"{c} = {v}" for c, v in lits]
            return verified_unique(table, cols, " AND ".join(f"({w})" for w in ws) if ws else None)
        return False

    def pins(where: str | None, n_nodes: int) -> tuple[dict[int, list], list[tuple[int, str, int, str]]]:
        """길 조건에서 '상수와 같음'으로 묶인 (컬럼, 값)(노드별)과 '다른 노드 컬럼과 같음' 짝을 뽑는다."""
        lit: dict[int, list] = {i: [] for i in range(n_nodes)}
        pairs = []
        if not where:
            return lit, pairs
        for conj in re.split(r"\s+AND\s+", where, flags=re.I):
            m = _EQ_ALIAS.search(conj)
            if m and m.group(0).strip() == conj.strip():
                pairs.append((int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)))
                continue
            m = _EQ_LIT.search(conj)
            if m and m.group(0).strip() == conj.strip():
                lit.setdefault(int(m.group(1)), []).append((m.group(2), m.group(3)))
        return lit, pairs

    def path_cards(hops: list[dict], where: str | None, start_where: str | None, end_where: str | None) -> tuple[list[bool], list[bool]]:
        """앞으로 가는 칸마다와 거꾸로 가는 칸마다 하나인지. 노드 i = t{i}."""
        n = len(hops) + 1
        lit, pairs = pins(where, n)
        node_table = [hops[0]["from"]] + [h["to"] for h in hops]
        fwd, rev = [], []
        for i, h in enumerate(hops):
            # 앞으로: 노드 i+1에 들어감. 묶인 컬럼 = 이 칸의 도착 컬럼 + 상수 + 앞 노드(<= i)와 같다고 한 컬럼
            cols = set(h["tcols"])
            for a, ac, b, bc in pairs:
                if a == i + 1 and b <= i:
                    cols.add(ac)
                if b == i + 1 and a <= i:
                    cols.add(bc)
            w = end_where if i + 1 == n - 1 else None
            fwd.append(one(node_table[i + 1], sorted(cols), w, lit.get(i + 1, [])))
            # 거꾸로: 노드 i에 들어감. 묶인 컬럼 = 이 칸의 출발 컬럼 + 상수 + 뒤 노드(>= i+1)와 같다고 한 컬럼
            cols = set(h["fcols"])
            for a, ac, b, bc in pairs:
                if a == i and b >= i + 1:
                    cols.add(ac)
                if b == i and a >= i + 1:
                    cols.add(bc)
            w = start_where if i == 0 else None
            rev.append(one(node_table[i], sorted(cols), w, lit.get(i, [])))
        return fwd, rev

    def find_source(cls: str, table: str) -> dict | None:
        for s in sources.get(cls, []):
            if s["table"] == table:
                return s
        for s in sources.get(cls, []):
            if s["header"] == table:
                return s
        return None

    # ---------------------------------------------------------------- 데이터 속성
    code_of = {(f"{c['system']}.{c['table']}", c["column"]): c for c in codes["code_column"]}
    data_out: dict[str, dict] = {}
    for name, d in data.items():
        data_out[name] = dict(d, maps=[])
    for dm in mp["data_map"]:
        name = local(dm["property"])
        if name not in data_out:
            gaps.append(f"data_map {name}: core.ttl에 없는 데이터 속성입니다.")
            continue
        cls = local(dm["class"])
        src = find_source(cls, dm["table"])
        if src is None:
            gaps.append(f"data_map {name} {dm['table']}.{dm['column']}: {cls}의 출처 테이블(머리 포함)이 아닙니다.")
            continue
        code = None
        if dm.get("code"):
            cc = code_of.get((dm["table"], dm["column"]))
            if cc is None:
                gaps.append(f"data_map {name} {dm['table']}.{dm['column']}: code = true인데 codes.toml에 그 컬럼이 없습니다. 코드 값 그대로 냅니다.")
            else:
                vals = []
                for v in cc["values"]:
                    c_, n_ = [x.strip() for x in v.split("=", 1)]
                    vals.append([c_, n_])
                names = [n_ for _, n_ in vals]
                dup = sorted({x for x in names if names.count(x) > 1})
                if dup:
                    gaps.append(f"codes.toml {dm['table']}.{dm['column']}: 같은 이름이 두 코드에 있습니다 {dup}. 이름으로 거르면 둘 다 고릅니다.")
                code = {"group": cc["group"], "group_name": cc.get("group_name"), "values": vals, "meaning": cc.get("meaning") or []}
        data_out[name]["maps"].append({"class": cls, "source": src["id"], "table": dm["table"], "column": dm["column"],
                                       "type": dm.get("type"), "code": code})
    for cc in codes["code_column"]:
        prop = local(cc.get("property", ""))
        if prop and not any(m["table"] == f"{cc['system']}.{cc['table']}" and m["column"] == cc["column"]
                            for m in data_out.get(prop, {}).get("maps", [])):
            gaps.append(f"codes.toml {cc['system']}.{cc['table']}.{cc['column']}: property {prop}의 data_map에 이 컬럼이 없습니다.")
    for name, d in data_out.items():
        srcs = [(m["class"], m["source"]) for m in d["maps"]]
        dups = sorted({x for x in srcs if srcs.count(x) > 1})
        if dups:
            gaps.append(f"데이터 속성 {name}: 한 출처에 대응이 둘 이상입니다 {dups}. 첫 것을 씁니다.")

    # ---------------------------------------------------------------- 객체 속성
    obj_out: dict[str, dict] = {}
    for name, o in obj.items():
        obj_out[name] = dict(o, maps=[])
    for om in mp["object_map"]:
        name = local(om["property"])
        dom, rng = local(om["domain"]), local(om["range"])
        hops = parse_hops(om.get("path"))
        entry = {"kind": om.get("kind"), "where": om.get("where"), "hops": hops}
        if not hops:
            # 같은 행: 출발 클래스와 도착 클래스가 같은 테이블을 쓴다
            pair = [(a, b) for a in sources[dom] for b in sources[rng] if a["table"] == b["table"]]
            if not pair:
                gaps.append(f"object_map {name}: 같은 행 길인데 두 클래스가 같은 테이블을 쓰지 않습니다.")
                continue
            a, b = pair[0]
            entry.update(same_row=True, from_source=a["id"], to_source=b["id"], fwd_one=[], rev_one=[])
        else:
            fs = find_source(dom, hops[0]["from"])
            ts = None
            for s in sources.get(rng, []):
                if s["table"] == hops[-1]["to"]:
                    ts = s
            if fs is None or ts is None:
                gaps.append(f"object_map {name} {om.get('path')}: 출발·도착이 클래스의 출처 테이블이 아닙니다.")
                continue
            start_where = fs["where"] if fs["table"] == hops[0]["from"] else None
            fwd, rev = path_cards(hops, om.get("where"), start_where, ts["where"])
            entry.update(same_row=False, from_source=fs["id"], from_header=(fs["table"] != hops[0]["from"]),
                         to_source=ts["id"], fwd_one=fwd, rev_one=rev)
        if name not in obj_out:
            gaps.append(f"object_map {name}: core.ttl에 없는 객체 속성입니다.")
            continue
        if obj_out[name]["domain"] != dom or obj_out[name]["range"] != rng:
            gaps.append(f"object_map {name}: domain·range가 core.ttl과 다릅니다.")
        obj_out[name]["maps"].append(entry)

    # ---------------------------------------------------------------- 같은 개체(시스템 사이 업무 번호 길, 같은 시스템의 같은 키)
    links: list[dict] = []
    for c in mp["identity"]:
        cls = local(c["class"])
        hops = parse_hops(c["path"])
        a = next((s for s in sources[cls] if s["table"] == hops[0]["from"]), None)
        b = next((s for s in sources[cls] if s["table"] == hops[-1]["to"]), None)
        if a is None or b is None:
            gaps.append(f"identity {cls} {c['path']}: 양 끝이 클래스의 출처 테이블이 아닙니다.")
            continue
        fwd, rev = path_cards(hops, c.get("where"), a["where"], b["where"])
        links.append({"class": cls, "kind": "identity", "a": a["id"], "b": b["id"], "hops": hops, "where": c.get("where"),
                      "fwd_one": fwd, "rev_one": rev})
    for cls, lst in sources.items():
        for i, a in enumerate(lst):
            for b in lst[i + 1:]:
                if a["system"] == b["system"] and a["key"] == b["key"] and not a["header"] and not b["header"] and a["table"] != b["table"]:
                    hops = [{"from": a["table"], "fcols": a["key"], "to": b["table"], "tcols": b["key"]}]
                    fwd, rev = path_cards(hops, None, a["where"], b["where"])
                    links.append({"class": cls, "kind": "same_key", "a": a["id"], "b": b["id"], "hops": hops, "where": None,
                                  "fwd_one": fwd, "rev_one": rev})
    for cls, lst in sources.items():
        if len(lst) > 1:
            linked = {(l["a"], l["b"]) for l in links if l["class"] == cls} | {(l["b"], l["a"]) for l in links if l["class"] == cls}
            ids = [s["id"] for s in lst]
            # 길 그래프에서 서로 닿지 않는 출처
            reach = {ids[0]}
            changed = True
            while changed:
                changed = False
                for x, y in linked:
                    if x in reach and y not in reach:
                        reach.add(y)
                        changed = True
            lone = [i for i in ids if i not in reach]
            if lone:
                gaps.append(f"클래스 {cls}: 출처 {ids[0]}에서 같은 개체 길로 닿지 않는 출처 {lone}가 있습니다(identity 없음).")

    # ---------------------------------------------------------------- 정의
    defs_out = []
    for d in defs["definition"]:
        sql = d["sql"]
        for p in d.get("params", []) or []:
            if p == "today":
                sql = sql.replace(":today", f"'{today}'")
        m = re.search(r"\bFROM\s+(\w+\.\w+)", sql, flags=re.I)
        table = m.group(1) if m else None
        r = tool.run_sql(f"SELECT * FROM ({sql}) LIMIT 0")
        cols = r["columns"] if r["ok"] else []
        cls = local(d["class"])
        if not r["ok"]:
            gaps.append(f"정의 {d['id']}: SQL이 실행되지 않습니다: {r['error']}")
        if table and not any(s["table"] == table for s in sources.get(cls, [])):
            gaps.append(f"정의 {local(d['id'])}: class는 {cls}인데 SQL의 테이블 {table}은 {cls}의 출처 테이블이 아닙니다"
                        f"(한 행이 {cls} 하나가 아님). 키가 맞는 출처에 '키가 정의 결과 안에 있음'으로 붙입니다.")
        defs_out.append({"id": local(d["id"]), "label": d["label"], "class": cls, "meaning": d["meaning"], "sql": sql,
                         "table": table, "system": table.split(".", 1)[0] if table else None, "columns": cols})

    code_tables = {ct["system"]: {"table": f"{ct['system']}.{ct['table']}", "code": ct["code_column"], "group": ct["group_column"],
                                  "name": ct["name_column"]} for ct in codes["code_table"]}

    # 클래스 순서는 mapping의 class_map 순서
    order = []
    for cm in mp["class_map"]:
        c = local(cm["class"])
        if c not in order:
            order.append(c)
    classes_out = {}
    for c in order:
        classes_out[c] = dict(classes.get(c, {"label": c, "comment": "", "group": ""}), sources=sources[c])
    for c in classes:
        if c not in classes_out:
            gaps.append(f"클래스 {c}: class_map이 없습니다.")
    tool.close()
    return {"version": 1, "today": today, "classes": classes_out, "data": data_out, "objects": obj_out, "links": links,
            "definitions": defs_out, "tables": tables, "code_tables": code_tables, "gaps": gaps}


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cat = build()
    OUT.write_text(json.dumps(cat, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"썼습니다: {OUT}")
    print(f"클래스 {len(cat['classes'])}, 데이터 속성 {len(cat['data'])}, 객체 속성 {len(cat['objects'])}, "
          f"같은 개체 길 {len(cat['links'])}, 정의 {len(cat['definitions'])}")
    for g in cat["gaps"]:
        print("빈칸", g)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
