"""온톨로지 검사(설계 AI 36, 3절). 모델이 낸 최종 SQL을 온톨로지와 맞대어 알림을 만든다. 코드로 하고 모델은 관여하지 않는다.

알림 종류
- seq : 출력 컬럼이 내부 일련번호(`*_seq`)인데 그 개체에 업무 번호(ident)가 있다
- code: 출력 컬럼이 코드 컬럼(mapping.toml `code = true`)인데 SQL에 그 시스템의 코드표가 없다
- def : SQL이 쓰는 테이블에 업무 정의가 걸려 있는데 그 정의의 거르기 조건이 SQL에 없다("이런 정의가 있다"로만 쓴다)
- join: 시스템이 다른 두 테이블을 `*_seq`끼리 잇는다

파서는 sqlglot(sqlite 방언). 별칭을 알 수 없거나 서브쿼리·SELECT *처럼 풀기 어려우면 알리지 않는다(헛알림보다 놓침이 낫다).
알림은 명령조로 쓰지 않는다.
"""
from __future__ import annotations

import re
import sys
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import sqlglot  # noqa: E402
from sqlglot import exp  # noqa: E402

import onto  # noqa: E402

KINDS = ("seq", "code", "def", "join")
MAX_DEF_ALERTS = 4
_CODE_LIT = re.compile(r"'\d{7}'")
SEQ_SUFFIXES = ("_seq", "_order")
CODE_TABLE = {"erp": "erp.sy_minor_code", "mes": "mes.sy_code", "pms": "pms.sy_code"}


def _parse(sql: str):
    try:
        return sqlglot.parse_one(sql, read="sqlite")
    except Exception:
        return None


# ───────────── 온톨로지 색인 ─────────────

@lru_cache(maxsize=1)
def _index() -> dict:
    d = onto.load()
    mp = d["mp"]
    class_by_table, ident_of, key_of, known_cols = {}, {}, {}, {}
    for m in mp["class_map"]:
        t = m["table"]
        class_by_table[t] = onto.bare(m["class"])
        if m.get("ident"):
            ident_of[t] = m["ident"]
        key_of[t] = list(m.get("key", []))
        known_cols.setdefault(t, set()).update(m.get("key", []))
        if m.get("ident"):
            known_cols[t].add(m["ident"])
    code_cols = set()
    for m in mp["data_map"]:
        known_cols.setdefault(m["table"], set()).add(m["column"])
        if m.get("code"):
            code_cols.add((m["table"], m["column"]))
    fk = {}  # (테이블, 컬럼) -> (대상 테이블, 대상 컬럼)
    step = re.compile(r"([a-z]+\.\w+)\((\w+)\)\s*->\s*([a-z]+\.\w+)\((\w+)\)")
    for o in mp["object_map"]:
        for p in o.get("path", []):
            for m in step.finditer(p):
                t1, c1, t2, c2 = m.groups()
                fk.setdefault((t1, c1), (t2, c2))
                known_cols.setdefault(t1, set()).add(c1)
                known_cols.setdefault(t2, set()).add(c2)
    return {"class_by_table": class_by_table, "ident_of": ident_of, "key_of": key_of, "known_cols": known_cols,
            "code_cols": code_cols, "fk": fk, "classes": d["classes"]}


# ───────────── SQL 읽기 ─────────────

@lru_cache(maxsize=1)
def _bare_tables() -> dict[str, str]:
    """시스템을 붙이지 않은 테이블 이름 -> 시스템.테이블(온톨로지가 아는 테이블 가운데 이름이 하나뿐인 것만)."""
    names: dict[str, set[str]] = {}
    for t in _index()["known_cols"]:
        names.setdefault(t.split(".")[1], set()).add(t)
    return {n: next(iter(v)) for n, v in names.items() if len(v) == 1}


def _tname(t: exp.Table) -> str | None:
    if not t.db:
        return _bare_tables().get(t.name.lower())
    return f"{t.db}.{t.name}".lower()


def _own_tables(select: exp.Select) -> dict[str, str]:
    """이 SELECT가 직접 쓰는 테이블의 별칭(또는 이름) -> 시스템.테이블."""
    out = {}
    for t in select.find_all(exp.Table):
        if t.find_ancestor(exp.Select) is not select:
            continue
        n = _tname(t)
        if n:
            out[(t.alias or t.name).lower()] = n
    return out


def _scope(node) -> dict[str, str]:
    chain, cur = [], node.find_ancestor(exp.Select) if not isinstance(node, exp.Select) else node
    while cur is not None:
        chain.append(cur)
        cur = cur.find_ancestor(exp.Select)
    m: dict[str, str] = {}
    for s in reversed(chain):  # 바깥에서 안쪽으로 덮어쓴다
        m.update(_own_tables(s))
    return m


def _resolve(col: exp.Column, scope: dict[str, str]) -> str | None:
    """컬럼이 어느 테이블의 것인지. 별칭이 있으면 그것으로, 없으면 쓰는 테이블이 하나일 때만(또는 알려진 컬럼이 하나뿐일 때)."""
    q = (col.table or "").lower()
    if q:
        return scope.get(q)
    tabs = sorted(set(scope.values()))
    if len(tabs) == 1:
        return tabs[0]
    idx = _index()["known_cols"]
    hit = [t for t in tabs if col.name.lower() in idx.get(t, set())]
    return hit[0] if len(hit) == 1 else None


def _top_select(ast):
    sel = ast
    while isinstance(sel, (exp.Union, exp.Subquery)):
        sel = sel.this if isinstance(sel, exp.Subquery) else sel.left
    return sel if isinstance(sel, exp.Select) else ast.find(exp.Select)


def _outputs(select: exp.Select, columns: list[str] | None, scope: dict[str, str]) -> list[tuple[exp.Column, str | None]]:
    """바로 나오는 출력 컬럼(함수·식으로 감싸지 않은 것)과 그 테이블. `SELECT *`는 컬럼 이름 목록과 테이블이 하나일 때만 푼다."""
    out = []
    for e in select.expressions:
        inner = e.this if isinstance(e, exp.Alias) else e
        if isinstance(inner, exp.Star) or (isinstance(inner, exp.Column) and isinstance(inner.this, exp.Star)):
            tabs = sorted(set(scope.values()))
            if columns and len(tabs) == 1 and not isinstance(inner, exp.Column):
                for c in columns:
                    out.append((exp.column(c), tabs[0]))
            continue
        if isinstance(inner, exp.Column):
            out.append((inner, _resolve(inner, scope)))
    return out


# ───────────── 검사 ─────────────

def _check_seq(outs, all_cols) -> list[dict]:
    idx = _index()
    alerts, seen = [], set()
    for col, tab in outs:
        name = col.name.lower()
        if tab is None or not name.endswith(SEQ_SUFFIXES):
            continue
        ent = None
        if not name.endswith("_seq"):  # 호기 순서(`unit_order`)처럼 그 테이블 안의 순번
            if tab in idx["ident_of"] and name in idx["known_cols"].get(tab, set()) and name not in [k.lower() for k in idx["key_of"].get(tab, [])]:
                ent = tab
        elif name in [k.lower() for k in idx["key_of"].get(tab, [])] and tab in idx["ident_of"]:
            ent = tab  # 그 테이블 자신의 일련번호
        elif (tab, name) in idx["fk"]:
            t2, _c2 = idx["fk"][(tab, name)]  # 다른 개체를 가리키는 일련번호
            if t2 in idx["ident_of"]:
                ent = t2
        if ent is None:
            continue
        ident = idx["ident_of"][ent]
        if ent == tab and (tab, ident.lower()) in all_cols:
            continue  # 업무 번호도 함께 낸다
        if (ent, name, ident) in seen:
            continue
        seen.add((ent, name, ident))
        label = idx["classes"][idx["class_by_table"][ent]]["label"]
        who = f"{col.table}.{col.name}" if col.table else col.name
        alerts.append({"kind": "seq", "text": f"출력 컬럼 {who}는 내부 순번입니다. {label}({ent})에는 사람이 부르는 업무 번호 `{ident}`가 있습니다."})
    return alerts


def _check_code(outs, ast_tables: set[str]) -> list[dict]:
    idx = _index()
    alerts, seen = [], set()
    for col, tab in outs:
        if tab is None or (tab, col.name.lower()) not in idx["code_cols"]:
            continue
        system = tab.split(".")[0]
        if CODE_TABLE[system] in ast_tables:
            continue
        who = f"{col.table}.{col.name}" if col.table else col.name
        if who in seen:
            continue
        seen.add(who)
        alerts.append({"kind": "code", "text": f"출력 컬럼 {who}는 코드값(7자리)입니다. SQL에 {CODE_TABLE[system]}가 없어 코드값이 그대로 나옵니다. 이 코드의 이름은 {CODE_TABLE[system]}에 있습니다."})
    return alerts


def _norm_expr(e) -> str:
    c = e.copy()
    for col in c.find_all(exp.Column):
        col.set("table", None)
    return re.sub(r"\s+", "", c.sql(dialect="sqlite")).lower()


def _conjuncts(where_expr) -> list:
    out, stack = [], [where_expr]
    while stack:
        n = stack.pop(0)
        while isinstance(n, exp.Paren):
            n = n.this
        if isinstance(n, exp.And):
            stack[0:0] = [n.left, n.right]
        else:
            out.append(n)
    return out


@lru_cache(maxsize=1)
def _defs_info() -> list[dict]:
    out = []
    for did, df in onto.load()["defs"].items():
        ast = _parse(df["sql"])
        if ast is None:
            continue
        sel = _top_select(ast)
        frm = sel.args.get("from_")
        primary = _tname(frm.this) if frm is not None and isinstance(frm.this, exp.Table) else None
        w = sel.args.get("where")
        conjs = []
        if w is not None:
            for cj in _conjuncts(w.this):
                if cj.find(exp.Placeholder) or cj.find(exp.Parameter):
                    continue  # :today 같은 값은 맞대지 않는다
                if isinstance(cj, exp.Not) and isinstance(cj.this, exp.Is):
                    continue  # `IS NOT NULL`은 비교식이 대신하는 일이 많아 맞대지 않는다
                has_code = bool(_CODE_LIT.search(cj.sql(dialect="sqlite")))
                sub = cj.find(exp.Select) is not None
                flag = (not has_code and not sub and isinstance(cj, exp.EQ) and isinstance(cj.left, exp.Column)
                        and isinstance(cj.right, exp.Literal) and cj.right.name in ("0", "1"))
                conjs.append({"norm": _norm_expr(cj), "text": cj.sql(dialect="sqlite"), "code": has_code, "sub": sub, "flag": flag,
                              "cols": sorted({c.name.lower() for c in cj.find_all(exp.Column)}),
                              "tabs": sorted({t for t in (_tname(x) for x in cj.find_all(exp.Table)) if t})})
        if primary and conjs:
            out.append({"id": did, "label": df["label"], "meaning": df["meaning"], "primary": primary, "conjs": conjs,
                        "default": len(conjs) == 1 and conjs[0]["flag"]})
    return out


def _conj_present(cj: dict, full: str, cols: set[str], tabs: set[str]) -> bool:
    if cj["norm"] in full:
        return True
    if cj["code"]:
        return any(c in cols for c in cj["cols"] if c not in ("is_void",))  # 코드 조건은 이름으로 걸 수 있으니 그 컬럼을 쓰면 본 것으로 친다
    if cj["sub"]:
        return bool(cj["tabs"]) and all(t in tabs for t in cj["tabs"])
    return False


def _check_def(ast, tabs: set[str], cols: set[str]) -> list[dict]:
    full = _norm_expr(ast)
    alerts, reported = [], set()
    # 기본 거르기(유효 행 같은 한 줄 조건) 정의를 먼저 본다. 같은 조건을 다른 정의가 또 알리지 않는다.
    for d in sorted(_defs_info(), key=lambda x: not x["default"]):
        if d["primary"] not in tabs:
            continue
        present = [_conj_present(c, full, cols, tabs) for c in d["conjs"]]
        key = [i for i, c in enumerate(d["conjs"]) if not c["flag"]]
        if d["default"]:
            watch = list(range(len(d["conjs"])))
        elif key:
            if not any(present[i] for i in key):
                continue  # 그 정의를 쓰려는 질의로 보이지 않는다
            watch = key  # 정의의 본 조건(코드·서브쿼리)만 본다. 유효 행 조건은 기본 정의가 알린다
        else:
            if not any(present):
                continue
            watch = list(range(len(d["conjs"])))
        missing = [d["conjs"][i] for i in watch if not present[i] and d["conjs"][i]["norm"] not in reported]
        if not missing:
            continue
        reported.update(c["norm"] for c in missing)
        cond = " AND ".join(c["text"] for c in missing)
        cond = cond if len(cond) <= 160 else cond[:159] + "…"
        first = re.split(r"(?<=[.。])\s", " ".join(d["meaning"].split()), maxsplit=1)[0]
        alerts.append({"kind": "def", "id": d["id"], "text": f"이런 정의가 있다: {d['label']}({d['id']}) — 조건 {cond}. {first}"})
        if len(alerts) >= MAX_DEF_ALERTS:
            break
    return alerts


def _check_join(ast) -> list[dict]:
    alerts, seen = [], set()
    for eq in ast.find_all(exp.EQ):
        l, r = eq.left, eq.right
        if not (isinstance(l, exp.Column) and isinstance(r, exp.Column)):
            continue
        if not (l.name.lower().endswith("_seq") and r.name.lower().endswith("_seq")):
            continue
        sc = _scope(eq)
        tl, tr = sc.get((l.table or "").lower()), sc.get((r.table or "").lower())
        if not tl or not tr or tl.split(".")[0] == tr.split(".")[0]:
            continue
        key = tuple(sorted([f"{tl}.{l.name.lower()}", f"{tr}.{r.name.lower()}"]))
        if key in seen:
            continue
        seen.add(key)
        alerts.append({"kind": "join", "text": f"{tl}.{l.name}와 {tr}.{r.name}를 잇고 있습니다. 시스템이 다르면 *_seq는 서로 다른 번호라서, 시스템을 넘을 때는 업무 번호로 이어야 같은 개체가 됩니다."})
    return alerts


def check(sql: str, columns: list[str] | None = None) -> list[dict]:
    """알림 목록 [{"kind": seq|code|def|join, "text": 한국어 문장}]. 풀 수 없는 SQL이면 빈 목록."""
    ast = _parse(sql)
    if ast is None:
        return []
    try:
        sel = _top_select(ast)
        if sel is None:
            return []
        tabs = {t for t in (_tname(x) for x in ast.find_all(exp.Table)) if t}
        cols = {c.name.lower() for c in ast.find_all(exp.Column)}
        scope = _scope(sel)
        outs = _outputs(sel, columns, scope)
        all_cols = set()
        for c in ast.find_all(exp.Column):
            t = _resolve(c, _scope(c))
            if t:
                all_cols.add((t, c.name.lower()))
        alerts = _check_seq(outs, all_cols) + _check_code(outs, tabs) + _check_def(ast, tabs, cols) + _check_join(ast)
    except Exception:  # 풀지 못하면 알리지 않는다
        return []
    return alerts


NONE_TEXT = "온톨로지 검사: 걸린 것 없음"


def format_alerts(alerts: list[dict]) -> str:
    if not alerts:
        return NONE_TEXT
    return "온톨로지 검사:\n" + "\n".join(f"- {a['text']}" for a in alerts)
