"""개념 질의 번역기(설계 AI 34, 3.2절). 개념 질의(JSON)를 읽기 SQL 한 문장으로 바꾼다. 표준 라이브러리만 쓴다.

    from compile import load_catalog, compile_query
    cat = load_catalog()
    compile_query({"from": "WeldJoint", "definitions": ["ValidWeldJoint"],
                   "group_by": ["jointStatus"], "measures": [{"fn": "count"}]}, cat)
    # -> {"ok": True, "sql": "...", "columns": ["jointStatus", "count"], "source": "mes"}
    # 표현할 수 없으면 -> {"ok": False, "error": "<한국어 까닭>", "reason_code": "..."}

질의 모양(키는 모두 선택, from만 필수)
- from        클래스 이름(`WeldJoint` 또는 `bq:WeldJoint`)
- system      출처. `erp`·`mes`·`pms`, 한 시스템에 출처가 여럿이면 `pms#2`처럼. 클래스의 시스템이 하나뿐이면(정의를 주면 정의의 시스템으로) 생략할 수 있다.
- definitions 업무 정의 이름 목록. 모두 AND. 바탕 클래스의 키가 정의 결과 안에 있음으로 붙인다.
- where       [{"path", "op", "value"}] 모두 AND. op: = != < <= > >= in, not in, like, is null, is not null, between
- group_by    경로 목록
- measures    [{"fn": count|count_distinct|sum|avg|min|max, "path": 경로(count는 생략 가능), "as": 이름}]
- select      경로 목록(measures가 있으면 group_by 안의 것만)
- order_by    [경로나 결과 컬럼 이름, 또는 {"path": ..., "dir": "asc"|"desc"}]
- limit       양의 정수

경로: 마침표로 잇는다. 한 칸은 다음 중 하나다.
- 데이터 속성 이름(`jointStatus`). 코드 속성은 이름으로 나오고, 뒤에 `.code`를 붙이면 코드 값, `.name`은 이름.
- 관계 이름(`jointWorkOrder`). 가는 출처를 고르려면 `jointUnit@pms`.
- 거꾸로 가는 관계 `^unitOfProject`(호기에서 프로젝트로 가는 관계를 프로젝트에서 호기로).
- `@pms` 같은 개체의 다른 출처로 옮김(시스템 사이 업무 번호 길).
- `ident` 그 자리 클래스의 업무 번호. 경로가 클래스에서 끝나면 업무 번호를 낸다.
  where에서 클래스에서 끝나는 경로에 `is null`·`is not null`을 쓰면 "그 관계의 개체가 있음/없음"이다.
지금 출처에 없는 속성·관계는 같은 개체의 다른 출처(업무 번호 길)로 옮겨 찾는다.

번역 규칙
- 관계는 mapping.toml의 조인 길(LEFT JOIN), 길 조건은 ON에 둔다. 클래스 대응의 조건(where)은 바탕에는 WHERE, 조인한 쪽에는 ON에 둔다.
- 하나·여럿은 build_catalog.py가 미리 재 둔 값을 쓴다. 여럿으로 가는 조인이 있으면
  count(경로 없음)는 바탕 키의 count distinct가 되고, 그 조인보다 앞쪽 값의 sum·avg·count(경로)는 거절한다(부풀림).
  measures 없는 select는 바탕 키(와 고른 값이 지나는 여럿 쪽 키)로 GROUP BY해 행이 늘지 않게 한다.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# ---- 묶기 시작 (build_ask_c.py가 이 줄부터 '묶기 끝'까지를 ask.py에 넣는다) ----

QUERY_KEYS = ("from", "system", "definitions", "where", "group_by", "measures", "select", "order_by", "limit")
MEASURE_FNS = ("count", "count_distinct", "sum", "avg", "min", "max")
OPS = ("=", "!=", "<", "<=", ">", ">=", "in", "not in", "like", "is null", "is not null", "between")
REASON_CODES = {
    "bad_json": "JSON으로 읽을 수 없음",
    "bad_shape": "질의 모양이 틀림(키·형식·조합)",
    "bad_op": "쓸 수 없는 비교",
    "unknown_class": "없는 클래스",
    "unknown_property": "온톨로지에 없는 속성·관계 이름",
    "not_on_class": "있는 속성·관계지만 이 클래스의 것이 아님",
    "unknown_source": "없는 시스템·출처",
    "system_required": "출처가 여럿이라 system이 필요함",
    "no_path": "이 출처에서 그 속성·관계로 가는 길이 없음",
    "no_ident": "업무 번호가 없는 클래스에서 경로가 끝남",
    "unknown_value": "코드 속성의 값 이름이 없음",
    "unknown_definition": "없는 업무 정의",
    "definition_mismatch": "정의의 클래스·시스템이 바탕과 맞지 않음",
    "fanout": "여럿으로 가는 조인 때문에 값이 부풀려짐",
}


class QueryError(Exception):
    def __init__(self, code: str, msg: str, depth: int = 0):
        super().__init__(msg)
        self.code = code
        self.msg = msg
        self.depth = depth


def _local(x: str) -> str:
    x = str(x).strip()
    return x.split(":", 1)[1] if x.startswith("bq:") else x


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _lit(v) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, str):
        return "'" + v.replace("'", "''") + "'"
    raise QueryError("bad_shape", f"값 {json.dumps(v, ensure_ascii=False)}은(는) 쓸 수 없습니다. 글자·숫자·참거짓만 씁니다(빈 값은 op 'is null').")


_IDENT_RE = re.compile(r"'(?:[^']|'')*'|\b([A-Za-z_][A-Za-z0-9_]*)\b")


def _qualify(where: str, alias: str, columns) -> str:
    """대응의 where(컬럼 이름만 씀)에 별칭을 붙인다. 따옴표 안은 건드리지 않는다."""
    cols = set(columns)

    def rep(m):
        w = m.group(1)
        if w is not None and w in cols:
            return f"{alias}.{w}"
        return m.group(0)

    return _IDENT_RE.sub(rep, where)


def _conjuncts(where: str | None) -> list[str]:
    if not where:
        return []
    return [c.strip() for c in re.split(r"\s+AND\s+", where, flags=re.I) if c.strip()]


_SEG = re.compile(r"^(\^)?(?:bq:)?([A-Za-z_][A-Za-z0-9_]*)?(?:@([A-Za-z]+(?:#\d+)?))?$")


def _parse_path(path) -> list[tuple[bool, str | None, str | None]]:
    if not isinstance(path, str):
        raise QueryError("bad_shape", f"경로는 글자여야 합니다: {json.dumps(path, ensure_ascii=False)}")
    path = path.strip()
    if path == "":
        return []
    segs = []
    for s in path.split("."):
        m = _SEG.match(s.strip())
        if not m or (m.group(2) is None and m.group(3) is None) or (m.group(1) and m.group(2) is None):
            raise QueryError("bad_shape", f"경로 '{path}'의 칸 '{s}'을(를) 읽을 수 없습니다. 칸은 속성·관계 이름, ^관계, 관계@출처, @출처, ident입니다.")
        segs.append((bool(m.group(1)), m.group(2), m.group(3).lower() if m.group(3) else None))
    return segs


class Catalog:
    """catalog.json을 찾기 쉽게 감싼다."""

    def __init__(self, raw: dict):
        self.raw = raw
        self.classes = raw["classes"]
        self.data = raw["data"]
        self.objects = raw["objects"]
        self.links = raw["links"]
        self.defs = {d["id"]: d for d in raw["definitions"]}
        self.tables = raw["tables"]

    def cls(self, name) -> str:
        if not isinstance(name, str) or not name.strip():
            raise QueryError("bad_shape", "from에 클래스 이름을 적으십시오.")
        n = _local(name)
        if n in self.classes:
            return n
        low = {c.lower(): c for c in self.classes}
        if n.lower() in low:
            return low[n.lower()]
        raise QueryError("unknown_class", f"클래스 '{name}'은(는) 없습니다. classes 명령으로 클래스 목록을 보십시오.")

    def sources(self, cls: str) -> list[dict]:
        return self.classes[cls]["sources"]

    def source(self, cls: str, sid: str) -> dict:
        for s in self.sources(cls):
            if s["id"] == sid:
                return s
        raise KeyError(sid)

    def match_sources(self, cls: str, want: str) -> list[dict]:
        """`pms`는 그 시스템의 출처들(첫 것이 앞), `pms#2`는 그 출처 하나."""
        w = want.lower()
        exact = [s for s in self.sources(cls) if s["id"] == w]
        if exact:  # 'pms'라고 적으면 출처 pms를(pms#2가 아니라) 먼저 본다
            return exact
        return [s for s in self.sources(cls) if s["system"] == w and "#" not in w]

    def data_map(self, prop: str, cls: str, sid: str) -> dict | None:
        for m in self.data.get(prop, {}).get("maps", []):
            if m["class"] == cls and m["source"] == sid:
                return m
        return None

    def fwd_groups(self, prop: str, cls: str, sid: str) -> list[tuple[str, list[dict]]]:
        o = self.objects.get(prop)
        if not o or o["domain"] != cls:
            return []
        groups: dict[str, list[dict]] = {}
        for m in o["maps"]:
            if m["from_source"] == sid:
                groups.setdefault(m["to_source"], []).append(m)
        return list(groups.items())

    def inv_groups(self, prop: str, cls: str, sid: str) -> list[tuple[str, list[dict]]]:
        o = self.objects.get(prop)
        if not o or o["range"] != cls:
            return []
        groups: dict[str, list[dict]] = {}
        for m in o["maps"]:
            if m["to_source"] == sid:
                groups.setdefault(m["from_source"], []).append(m)
        return list(groups.items())

    def link_steps(self, cls: str, sid: str) -> list[tuple[dict, bool, str]]:
        out = []
        for l in self.links:
            if l["class"] != cls:
                continue
            if l["a"] == sid:
                out.append((l, True, l["b"]))
            elif l["b"] == sid:
                out.append((l, False, l["a"]))
        return out

    def reach(self, cls: str, sid: str, depth: int = 2) -> list[tuple[list, str]]:
        """지금 출처에서 같은 개체 길로 닿는 출처들(가까운 순). [(길 단계들, 출처)]"""
        out = [([], sid)]
        seen = {sid}
        frontier = [([], sid)]
        for _ in range(depth):
            nxt = []
            for route, s in frontier:
                for l, fwd, other in self.link_steps(cls, s):
                    if other not in seen:
                        seen.add(other)
                        r = route + [("link", l, fwd, other)]
                        out.append((r, other))
                        nxt.append((r, other))
            frontier = nxt
        return out

    def definition(self, name) -> dict:
        if not isinstance(name, str):
            raise QueryError("bad_shape", "definitions는 정의 이름 목록입니다.")
        n = _local(name)
        if n not in self.defs:
            raise QueryError("unknown_definition", f"업무 정의 '{name}'은(는) 없습니다. describe-class로 클래스의 정의를 보십시오.")
        return self.defs[n]


class _Ent:
    __slots__ = ("id", "cls", "sid", "src", "alias", "header_alias", "fan", "chain", "exists_expr", "label")

    def __init__(self, id_, cls, sid, src, alias, fan, chain, label):
        self.id, self.cls, self.sid, self.src, self.alias = id_, cls, sid, src, alias
        self.header_alias = None
        self.fan = fan
        self.chain = chain + (id_,)
        self.exists_expr = f"{alias}.{src['key'][0]}"
        self.label = label


class _Ref:
    """경로를 푼 결과. kind = value(데이터 속성) | entity(클래스에서 끝남)."""

    def __init__(self, kind, ent, expr=None, code=None, mode=None, prop=None):
        self.kind, self.ent, self.expr, self.code, self.mode, self.prop = kind, ent, expr, code, mode, prop


class _Builder:
    def __init__(self, cat: Catalog, cls: str, src: dict):
        self.cat = cat
        self.joins: list[str] = []
        self.n_alias = 0
        self.ents: list[_Ent] = []
        self.memo: dict = {}
        self.base = self._ent(cls, src["id"], src, "b0", False, (), "바탕")

    def _ent(self, cls, sid, src, alias, fan, chain, label) -> _Ent:
        e = _Ent(len(self.ents), cls, sid, src, alias, fan, chain, label)
        self.ents.append(e)
        return e

    def _alias(self) -> str:
        self.n_alias += 1
        return f"j{self.n_alias}"

    def cols(self, table: str):
        return self.cat.tables[table]["columns"]

    def header(self, ent: _Ent) -> str:
        if ent.header_alias is None:
            src = ent.src
            a = self._alias()
            on = " AND ".join(f"{ent.alias}.{l} = {a}.{r}" for l, r in src["header_on"])
            self.joins.append(f"LEFT JOIN {src['header']} AS {a} ON {on}")
            ent.header_alias = a
        return ent.header_alias

    # -------------------------------------------------------------- 조인 길
    def _join_hops(self, start_alias: str, hops: list[dict], where: str | None, forward: bool, final_where: str | None,
                   final_table: str | None) -> str:
        k = len(hops)
        amap: dict[int, str] = {}
        created: list[list] = []
        if forward:
            amap[0] = start_alias
            for i in range(1, k + 1):
                h = hops[i - 1]
                a = self._alias()
                amap[i] = a
                created.append([i, a, h["to"], [f"{amap[i - 1]}.{fc} = {a}.{tc}" for fc, tc in zip(h["fcols"], h["tcols"])]])
        else:
            amap[k] = start_alias
            for i in range(k - 1, -1, -1):
                h = hops[i]
                a = self._alias()
                amap[i] = a
                created.append([i, a, h["from"], [f"{amap[i + 1]}.{tc} = {a}.{fc}" for fc, tc in zip(h["fcols"], h["tcols"])]])
        pos = {node: idx for idx, (node, *_r) in enumerate(created)}
        for conj in _conjuncts(where):
            refs = [int(x) for x in re.findall(r"\bt(\d+)\.", conj)]
            idxs = [pos[r] for r in refs if r in pos]
            j = max(idxs) if idxs else 0
            created[j][3].append("(" + re.sub(r"\bt(\d+)\.", lambda m: amap[int(m.group(1))] + ".", conj) + ")")
        last = created[-1]
        if final_where:
            fw = "(" + _qualify(final_where, last[1], self.cols(final_table or last[2])) + ")"
            if fw not in last[3]:
                last[3].append(fw)
        for _node, a, t, conds in created:
            self.joins.append(f"LEFT JOIN {t} AS {a} ON " + " AND ".join(conds))
        return last[1]

    def _union_hop(self, start_alias: str, maps: list[dict], forward: bool, final_where: str | None, table: str) -> str:
        a = self._alias()
        parts = []
        for m in maps:
            h = m["hops"][0]
            amap = {0: start_alias, 1: a} if forward else {1: start_alias, 0: a}
            conds = [f"{amap[0]}.{fc} = {amap[1]}.{tc}" for fc, tc in zip(h["fcols"], h["tcols"])]
            for conj in _conjuncts(m.get("where")):
                conds.append("(" + re.sub(r"\bt(\d+)\.", lambda mm: amap[int(mm.group(1))] + ".", conj) + ")")
            parts.append("(" + " AND ".join(conds) + ")")
        on = "(" + " OR ".join(parts) + ")"
        if final_where:
            on += " AND (" + _qualify(final_where, a, self.cols(table)) + ")"
        self.joins.append(f"LEFT JOIN {table} AS {a} ON {on}")
        return a

    def step(self, ent: _Ent, st: tuple) -> _Ent:
        sig = (ent.id, st[0], st[1]["a"] + ">" + st[1]["b"] if st[0] == "link" else st[1], st[-1],
               bool(st[2]) if st[0] == "link" else None)
        if sig in self.memo:
            return self.memo[sig]
        kind = st[0]
        if kind == "link":
            _k, link, fwd, to_sid = st
            to_src = self.cat.source(ent.cls, to_sid)
            alias = self._join_hops(ent.alias, link["hops"], link.get("where"), fwd, to_src["where"], to_src["table"])
            fan = not all(link["fwd_one"] if fwd else link["rev_one"])
            new = self._ent(ent.cls, to_sid, to_src, alias, fan, ent.chain, f"@{to_sid}")
        else:
            _k, name, maps, to_cls, to_sid = st
            to_src = self.cat.source(to_cls, to_sid)
            m0 = maps[0]
            if m0["same_row"]:
                new = self._ent(to_cls, to_sid, to_src, ent.alias, False, ent.chain, name)
                if to_src.get("ident"):
                    new.exists_expr = f"{ent.alias}.{to_src['ident']}"
            elif kind == "rel":
                start = self.header(ent) if m0.get("from_header") else ent.alias
                if len(maps) > 1:
                    if any(len(m["hops"]) != 1 or m.get("from_header") != m0.get("from_header") for m in maps):
                        raise QueryError("no_path", f"관계 {name}의 길이 여럿이라 하나로 묶을 수 없습니다.")
                    alias = self._union_hop(start, maps, True, to_src["where"], to_src["table"])
                    fan = True
                else:
                    alias = self._join_hops(start, m0["hops"], m0.get("where"), True, to_src["where"], to_src["table"])
                    fan = not all(m0["fwd_one"])
                new = self._ent(to_cls, to_sid, to_src, alias, fan, ent.chain, name)
            else:  # inv: 도착 쪽에서 출발 쪽으로
                header_start = bool(m0.get("from_header"))
                fw = None if header_start else to_src["where"]
                ft = None if header_start else to_src["table"]
                if len(maps) > 1:
                    if any(len(m["hops"]) != 1 or bool(m.get("from_header")) != header_start for m in maps):
                        raise QueryError("no_path", f"관계 ^{name}의 길이 여럿이라 하나로 묶을 수 없습니다.")
                    first_table = m0["hops"][0]["from"]
                    alias = self._union_hop(ent.alias, maps, False, fw, first_table)
                    fan = True
                else:
                    alias = self._join_hops(ent.alias, m0["hops"], m0.get("where"), False, fw, ft)
                    fan = not all(m0["rev_one"])
                if header_start:  # 길이 머리 테이블에서 시작하면 머리에서 줄로 한 번 더 간다(여럿)
                    h_alias = alias
                    alias = self._alias()
                    on = [f"{h_alias}.{r} = {alias}.{l}" for l, r in to_src["header_on"]]
                    if to_src["where"]:
                        on.append("(" + _qualify(to_src["where"], alias, self.cols(to_src["table"])) + ")")
                    self.joins.append(f"LEFT JOIN {to_src['table']} AS {alias} ON " + " AND ".join(on))
                    fan = True
                new = self._ent(to_cls, to_sid, to_src, alias, fan, ent.chain, "^" + name)
                if header_start:
                    new.header_alias = h_alias
        self.memo[sig] = new
        return new


class _Compiler:
    def __init__(self, cat: Catalog, q: dict):
        self.cat = cat
        self.q = q

    # -------------------------------------------------------------- 경로 계획(조인을 만들기 전에 길을 고른다)
    def plan(self, cls: str, sid: str, segs: list, i: int, path: str, budget: int = 2) -> tuple[list, tuple]:
        """budget = 아직 쓸 수 있는 '같은 개체 길' 옮김 수(@출처로 적은 것은 세지 않음)."""
        if i == len(segs):
            return [], ("entity",)
        inv, name, at = segs[i]
        if name is None:  # @출처
            cands = [s for s in self.cat.match_sources(cls, at)]
            if not cands:
                raise QueryError("unknown_source", f"경로 '{path}': 클래스 {cls}에 출처 '{at}'이(가) 없습니다. 출처는 "
                                 f"{', '.join(s['id'] for s in self.cat.sources(cls))}입니다.", i)
            for route, s2 in self.cat.reach(cls, sid, depth=3):
                if s2 in [c["id"] for c in cands]:
                    st, term = self.plan(cls, s2, segs, i + 1, path, budget)
                    return route + st, term
            raise QueryError("no_path", f"경로 '{path}': {cls}의 출처 {sid}에서 '{at}'(으)로 가는 같은 개체 길이 없습니다.", i)
        if not inv and name == "ident" and at is None:
            if i != len(segs) - 1:
                raise QueryError("bad_shape", f"경로 '{path}': ident 뒤에는 더 이을 수 없습니다.", i)
            return [], ("entity",)
        in_data = name in self.cat.data
        in_obj = name in self.cat.objects
        if not in_data and not in_obj:
            raise QueryError("unknown_property", f"경로 '{path}': '{name}'은(는) 온톨로지에 없는 속성·관계입니다. describe-class {cls}로 이름을 보십시오.", i)
        if inv and not in_obj:
            raise QueryError("bad_shape", f"경로 '{path}': '^'는 관계 앞에만 붙입니다. '{name}'은(는) 데이터 속성입니다.", i)
        errors: list[QueryError] = []
        for route, s2 in self.cat.reach(cls, sid, depth=budget):
            if in_data and not inv:
                if at is not None:
                    raise QueryError("bad_shape", f"경로 '{path}': 데이터 속성 '{name}'에는 @출처를 붙이지 않습니다. 출처를 바꾸려면 '@{at}.{name}'으로 쓰십시오.", i)
                m = self.cat.data_map(name, cls, s2)
                if m:
                    rest = segs[i + 1:]
                    mode = "value"
                    if m.get("code"):
                        mode = "name"
                        if rest:
                            r_inv, r_name, r_at = rest[0]
                            if len(rest) != 1 or r_inv or r_at or r_name not in ("name", "code"):
                                raise QueryError("bad_shape", f"경로 '{path}': 코드 속성 '{name}' 뒤에는 .name이나 .code만 올 수 있습니다.", i + 1)
                            mode = r_name
                    elif rest:
                        raise QueryError("bad_shape", f"경로 '{path}': 데이터 속성 '{name}' 뒤에는 더 이을 수 없습니다.", i + 1)
                    return route, ("data", name, m, mode)
                continue
            groups = self.cat.inv_groups(name, cls, s2) if inv else self.cat.fwd_groups(name, cls, s2)
            if at is not None and any(g[0] == at for g in groups):
                groups = [g for g in groups if g[0] == at]
            for to_sid, maps in groups:
                to_cls = self.cat.objects[name]["domain"] if inv else self.cat.objects[name]["range"]
                if at is not None:
                    to_src = self.cat.source(to_cls, to_sid)
                    if not (to_sid == at or (to_src["system"] == at and "#" not in at)):
                        continue
                try:
                    st, term = self.plan(to_cls, to_sid, segs, i + 1, path, budget - len(route))
                    return route + [("inv" if inv else "rel", name, maps, to_cls, to_sid)] + st, term
                except QueryError as e:
                    errors.append(e)
        if errors:
            raise max(errors, key=lambda e: e.depth)
        # 맞는 길이 하나도 없음
        if in_data and not inv:
            dom = self.cat.data[name]["domain"]
            if dom != cls and not any(m["class"] == cls for m in self.cat.data[name]["maps"]):
                raise QueryError("not_on_class", f"경로 '{path}': '{name}'은(는) {dom}의 속성이고 {cls}의 속성이 아닙니다. 관계로 {dom}까지 가서 쓰십시오.", i)
            have = sorted({m["source"] for m in self.cat.data[name]["maps"] if m["class"] == cls})
            raise QueryError("no_path", f"경로 '{path}': {cls}의 속성 '{name}'은(는) 출처 {', '.join(have)}에만 있고, 출처 {sid}에서 그리로 가는 같은 개체 길이 없습니다.", i)
        o = self.cat.objects[name]
        if inv:
            if o["range"] != cls:
                raise QueryError("not_on_class", f"경로 '{path}': '^{name}'은(는) {o['range']}에서 {o['domain']}(으)로 거꾸로 가는 관계라 {cls}에서 쓸 수 없습니다.", i)
        else:
            if o["domain"] != cls:
                hint = f" {cls}에서 {o['domain']}(으)로 가려면 '^{name}'(거꾸로)를 쓸 수 있는지 보십시오." if o["range"] == cls else ""
                raise QueryError("not_on_class", f"경로 '{path}': '{name}'은(는) {o['domain']}의 관계이고 {cls}의 관계가 아닙니다.{hint}", i)
        tail = f"(@{at} 출처로)" if at else ""
        raise QueryError("no_path", f"경로 '{path}': {cls}의 출처 {sid}에서 관계 '{('^' if inv else '') + name}'{tail}의 길이 없습니다. describe-class {cls}로 출처별 관계를 보십시오.", i)

    def resolve(self, path) -> _Ref:
        segs = _parse_path(path)
        # 같은 개체 길 옮김이 가장 적은 길을 고른다(0번, 1번, 2번 … 차례로)
        err = None
        for budget in range(0, 4):
            try:
                steps, term = self.plan(self.b.base.cls, self.b.base.sid, segs, 0, path, budget)
                break
            except QueryError as e:
                err = e
        else:
            raise err
        ent = self.b.base
        for st in steps:
            ent = self.b.step(ent, st)
        if term[0] == "entity":
            return _Ref("entity", ent)
        _k, prop, m, mode = term
        if m["table"] == ent.src["table"]:
            expr = f"{ent.alias}.{m['column']}"
        else:
            expr = f"{self.b.header(ent)}.{m['column']}"
        return _Ref("value", ent, expr, m.get("code"), mode, prop)

    # -------------------------------------------------------------- 식
    def out_expr(self, ref: _Ref, path: str) -> str:
        if ref.kind == "entity":
            ident = ref.ent.src.get("ident")
            if not ident:
                raise QueryError("no_ident", f"경로 '{path or '(바탕)'}'은(는) 클래스 {ref.ent.cls}에서 끝나는데 {ref.ent.cls}(출처 {ref.ent.sid})에는 업무 번호가 없습니다. 속성을 골라 쓰십시오.")
            return f"{ref.ent.alias}.{ident}"
        if ref.code and ref.mode == "name":
            whens = " ".join(f"WHEN {_lit(c)} THEN {_lit(n)}" for c, n in ref.code["values"])
            return f"(CASE {ref.expr} {whens} ELSE {ref.expr} END)"
        return ref.expr

    def key_expr(self, ent: _Ent) -> str:
        ks = [f"{ent.alias}.{k}" for k in ent.src["key"]]
        return ks[0] if len(ks) == 1 else " || '|' || ".join(f"COALESCE(CAST({k} AS TEXT), '')" for k in ks)

    def where_cond(self, w) -> str:
        if not isinstance(w, dict) or "path" not in w or "op" not in w:
            raise QueryError("bad_shape", 'where의 각 항목은 {"path": ..., "op": ..., "value": ...} 꼴입니다.')
        extra = set(w) - {"path", "op", "value"}
        if extra:
            raise QueryError("bad_shape", f"where 항목에 모르는 키가 있습니다: {sorted(extra)}")
        op = " ".join(str(w["op"]).lower().split())
        if op == "<>":
            op = "!="
        if op not in OPS:
            raise QueryError("bad_op", f"op '{w['op']}'은(는) 쓸 수 없습니다. 쓸 수 있는 op: {', '.join(OPS)}")
        path = w["path"]
        ref = self.resolve(path)
        if op in ("is null", "is not null"):
            if "value" in w and w["value"] is not None:
                raise QueryError("bad_shape", f"op '{op}'에는 value를 주지 않습니다.")
            if ref.kind == "entity":
                return f"{ref.ent.exists_expr} {op.upper()}"
            return f"{ref.expr} {op.upper()}"
        if "value" not in w:
            raise QueryError("bad_shape", f"op '{op}'에는 value가 필요합니다.")
        v = w["value"]
        if op in ("in", "not in"):
            if not isinstance(v, list) or not v:
                raise QueryError("bad_shape", f"op '{op}'의 value는 값 목록(빈 목록 아님)입니다.")
        elif op == "between":
            if not isinstance(v, list) or len(v) != 2:
                raise QueryError("bad_shape", "op 'between'의 value는 [작은 값, 큰 값] 두 개입니다.")
        elif isinstance(v, (list, dict)) or v is None:
            raise QueryError("bad_shape", f"op '{op}'의 value는 값 하나입니다(빈 값은 'is null').")
        if op == "like" and not isinstance(v, str):
            raise QueryError("bad_shape", "op 'like'의 value는 글자입니다(예: '%보일러%').")
        vals = v if isinstance(v, list) else [v]
        # 코드 이름을 코드 값으로
        if ref.kind == "value" and ref.code and ref.mode == "name" and op in ("=", "!=", "in", "not in"):
            names = {}
            for c, n in ref.code["values"]:
                names.setdefault(n, []).append(c)
            codes_ = {c for c, _ in ref.code["values"]}
            conv = []
            for x in vals:
                if isinstance(x, str) and x in names:
                    conv.extend(names[x])
                elif isinstance(x, str) and x in codes_:
                    conv.append(x)
                else:
                    raise QueryError("unknown_value", f"'{path}'에 값 이름 {json.dumps(x, ensure_ascii=False)}은(는) 없습니다. "
                                     f"쓸 수 있는 이름: {', '.join(n for _, n in ref.code['values'])}")
            lhs = ref.expr
            if op in ("=", "in"):
                return f"{lhs} IN ({', '.join(_lit(c) for c in conv)})"
            return f"{lhs} NOT IN ({', '.join(_lit(c) for c in conv)})"
        lhs = self.out_expr(ref, path)
        if op in ("in", "not in"):
            return f"{lhs} {op.upper()} ({', '.join(_lit(x) for x in vals)})"
        if op == "between":
            return f"{lhs} BETWEEN {_lit(vals[0])} AND {_lit(vals[1])}"
        return f"{lhs} {op.upper()} {_lit(v)}"

    # -------------------------------------------------------------- 전체
    def run(self, include_key: bool = False) -> dict:
        q = self.q
        if not isinstance(q, dict):
            raise QueryError("bad_shape", "질의는 JSON 객체({...})입니다.")
        extra = [k for k in q if k not in QUERY_KEYS]
        if extra:
            raise QueryError("bad_shape", f"모르는 키가 있습니다: {extra}. 쓸 수 있는 키: {', '.join(QUERY_KEYS)}")
        if "from" not in q:
            raise QueryError("bad_shape", "from(바탕 클래스)이 필요합니다.")
        for k in ("definitions", "where", "group_by", "measures", "select", "order_by"):
            if q.get(k) is None:
                continue
            if not isinstance(q[k], list):
                raise QueryError("bad_shape", f"{k}는 목록([...])입니다.")
        cat = self.cat
        cls = cat.cls(q["from"])
        defs = [cat.definition(d) for d in (q.get("definitions") or [])]
        for d in defs:
            if d["class"] != cls:
                raise QueryError("definition_mismatch", f"정의 {d['id']}은(는) 클래스 {d['class']}의 정의라 {cls}에 붙일 수 없습니다. from을 {d['class']}(으)로 하십시오.")

        def def_ok(src: dict, d: dict) -> bool:
            return d["system"] == src["system"] and set(src["key"]) <= set(d["columns"])

        system = q.get("system")
        if system is not None:
            if not isinstance(system, str):
                raise QueryError("bad_shape", "system은 글자입니다(예: \"mes\").")
            cands = cat.match_sources(cls, system.strip())
            if not cands:
                raise QueryError("unknown_source", f"클래스 {cls}에 출처 '{system}'이(가) 없습니다. 출처는 {', '.join(s['id'] for s in cat.sources(cls))}입니다.")
            ok = [s for s in cands if all(def_ok(s, d) for d in defs)]
            if not ok:
                d = next(d for d in defs if not def_ok(cands[0], d))
                raise QueryError("definition_mismatch", f"정의 {d['id']}은(는) 시스템 {d['system']}의 판정이라 출처 {cands[0]['id']}에 붙일 수 없습니다. system을 {d['system']}(으)로 하십시오.")
            src = ok[0]
        else:
            cands = [s for s in cat.sources(cls) if all(def_ok(s, d) for d in defs)]
            if not cands:
                raise QueryError("definition_mismatch", f"정의 {', '.join(d['id'] for d in defs)}을(를) 함께 붙일 수 있는 {cls}의 출처가 없습니다(정의마다 시스템이 다름).")
            systems = sorted({s["system"] for s in cands})
            if len(systems) > 1:
                raise QueryError("system_required", f"클래스 {cls}는 여러 시스템({', '.join(systems)})에 있어 system이 필요합니다. 출처: "
                                 f"{', '.join(s['id'] for s in cat.sources(cls))}")
            src = cands[0]
        self.b = _Builder(cat, cls, src)
        base = self.b.base

        conds = []
        if src["where"]:
            conds.append("(" + _qualify(src["where"], "b0", cat.tables[src["table"]]["columns"]) + ")")
        for d in defs:
            ks = src["key"]
            if len(ks) == 1:
                conds.append(f"b0.{ks[0]} IN (SELECT {ks[0]} FROM ({d['sql']}) AS def_{d['id']})")
            else:
                conds.append(f"({', '.join('b0.' + k for k in ks)}) IN (SELECT {', '.join(ks)} FROM ({d['sql']}) AS def_{d['id']})")
        for w in q.get("where") or []:
            conds.append(self.where_cond(w))

        measures = q.get("measures") or []
        group_by = q.get("group_by") or []
        select = q.get("select") or []
        for g in group_by + select:
            if not isinstance(g, str):
                raise QueryError("bad_shape", "group_by·select의 항목은 경로 글자입니다.")
        if measures and select and any(s not in group_by for s in select):
            raise QueryError("bad_shape", "measures가 있으면 select에는 group_by에 있는 경로만 둘 수 있습니다(결과는 group_by 경로와 measures가 나옵니다).")
        if not measures and group_by and select and any(s not in group_by for s in select):
            raise QueryError("bad_shape", "group_by가 있으면 select에는 group_by에 있는 경로만 둘 수 있습니다.")
        if not measures and not group_by and not select:
            raise QueryError("bad_shape", "select·group_by·measures 중 하나는 있어야 합니다(무엇을 낼지).")

        cols: list[tuple[str, str]] = []  # (이름, 식)
        group_exprs: list[str] = []
        sel_refs: list[_Ref] = []
        if measures or group_by:
            for g in group_by:
                ref = self.resolve(g)
                e = self.out_expr(ref, g)
                group_exprs.append(e)
                cols.append((g, e))
                sel_refs.append(ref)
        else:
            for s in select:
                ref = self.resolve(s)
                cols.append((s, self.out_expr(ref, s)))
                sel_refs.append(ref)

        m_specs = []
        for m in measures:
            if not isinstance(m, dict) or "fn" not in m:
                raise QueryError("bad_shape", 'measures의 각 항목은 {"fn": ..., "path": ..., "as": ...} 꼴입니다.')
            extra = set(m) - {"fn", "path", "as"}
            if extra:
                raise QueryError("bad_shape", f"measures 항목에 모르는 키가 있습니다: {sorted(extra)}")
            fn = str(m["fn"]).lower().strip()
            if fn not in MEASURE_FNS:
                raise QueryError("bad_shape", f"fn '{m['fn']}'은(는) 쓸 수 없습니다. 쓸 수 있는 fn: {', '.join(MEASURE_FNS)}")
            path = m.get("path")
            if fn != "count" and (path is None or path == ""):
                raise QueryError("bad_shape", f"fn '{fn}'에는 path가 필요합니다.")
            name = m.get("as") or (fn if path in (None, "") else f"{fn}({path})")
            if not isinstance(name, str):
                raise QueryError("bad_shape", "as는 글자입니다.")
            ref = self.resolve(path) if path not in (None, "") else None
            m_specs.append((fn, path, name, ref))

        # 부풀림 확인(모든 경로를 푼 뒤에)
        fans = [e for e in self.b.ents if e.fan]
        measure_cols = []
        for fn, path, name, ref in m_specs:
            if ref is None:
                expr = f"COUNT(DISTINCT {self.key_expr(base)})" if fans else "COUNT(*)"
            else:
                if fn in ("sum", "avg", "count"):
                    bad = [f for f in fans if f.id not in ref.ent.chain]
                    if bad:
                        raise QueryError("fanout", f"'{path}'의 {fn}: 여럿으로 가는 관계 '{bad[0].label}'를 조인한 채 그보다 앞쪽 값을 {fn}하면 값이 부풀려집니다. "
                                         "여럿 쪽 클래스를 from으로 두고 묻거나 count(경로 없음)·count_distinct·min·max를 쓰십시오.")
                if fn == "count_distinct":
                    inner = self.key_expr(ref.ent) if ref.kind == "entity" else self.out_expr(ref, path)
                    expr = f"COUNT(DISTINCT {inner})"
                elif fn == "count":
                    inner = ref.ent.exists_expr if ref.kind == "entity" else ref.expr
                    expr = f"COUNT({inner})"
                else:
                    if ref.kind == "entity":
                        raise QueryError("bad_shape", f"'{path}'은(는) 클래스에서 끝나서 {fn}할 수 없습니다. 숫자 속성을 고르십시오.")
                    inner = self.out_expr(ref, path) if fn in ("min", "max") else ref.expr
                    expr = f"{fn.upper()}({inner})"
            measure_cols.append((name, expr))
        names = [c[0] for c in cols] + [c[0] for c in measure_cols]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise QueryError("bad_shape", f"결과 컬럼 이름이 겹칩니다: {dup}. measures에 as로 이름을 주십시오.")

        # GROUP BY
        group_sql = ""
        if measures or group_by:
            if group_exprs:
                group_sql = " GROUP BY " + ", ".join(group_exprs)
        elif fans:
            keys = [f"b0.{k}" for k in src["key"]]
            seen = set()
            for ref in sel_refs:
                for eid in ref.ent.chain:
                    e = self.b.ents[eid]
                    if e.fan and eid not in seen:
                        seen.add(eid)
                        keys += [f"{e.alias}.{k}" for k in e.src["key"]]
            group_sql = " GROUP BY " + ", ".join(keys)

        # ORDER BY
        order_sql = []
        out_names = [c[0] for c in cols] + [c[0] for c in measure_cols]
        for o in q.get("order_by") or []:
            if isinstance(o, str):
                key, desc = o, False
            elif isinstance(o, dict) and ("path" in o or "by" in o) and set(o) <= {"path", "by", "dir"}:
                key = o.get("path", o.get("by"))
                d = str(o.get("dir", "asc")).lower()
                if d not in ("asc", "desc"):
                    raise QueryError("bad_shape", "order_by의 dir은 asc나 desc입니다.")
                desc = d == "desc"
            else:
                raise QueryError("bad_shape", 'order_by의 항목은 경로·결과 컬럼 이름 글자나 {"path": ..., "dir": "desc"}입니다.')
            if key in out_names:
                order_sql.append(_q(key) + (" DESC" if desc else ""))
            elif not measures and not group_by:
                ref = self.resolve(key)
                order_sql.append(self.out_expr(ref, key) + (" DESC" if desc else ""))
            else:
                raise QueryError("bad_shape", f"order_by '{key}'은(는) 결과 컬럼({', '.join(out_names)}) 중 하나여야 합니다.")

        limit = q.get("limit")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise QueryError("bad_shape", "limit은 1 이상의 정수입니다.")

        sel_items = [f"{e} AS {_q(n)}" for n, e in cols + measure_cols]
        if include_key and not measures and not group_by:
            sel_items = [f"b0.{k} AS {_q('_key_' + k)}" for k in src["key"]] + sel_items
        sql = "SELECT " + ", ".join(sel_items) + f" FROM {src['table']} AS b0"
        if self.b.joins:
            sql += " " + " ".join(self.b.joins)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += group_sql
        if order_sql:
            sql += " ORDER BY " + ", ".join(order_sql)
        if limit is not None:
            sql += f" LIMIT {limit}"
        return {"ok": True, "sql": sql, "columns": out_names, "source": src["id"]}


def compile_query(q, cat, include_key: bool = False) -> dict:
    """개념 질의를 SQL로. 표현할 수 없으면 {"ok": False, "error", "reason_code"}. include_key는 시험용(바탕 키를 앞에 붙임)."""
    if not isinstance(cat, Catalog):
        cat = Catalog(cat)
    if isinstance(q, str):
        try:
            q = json.loads(q)
        except json.JSONDecodeError as e:
            return {"ok": False, "error": f"JSON으로 읽을 수 없습니다: {e}", "reason_code": "bad_json"}
    try:
        return _Compiler(cat, q).run(include_key=include_key)
    except QueryError as e:
        return {"ok": False, "error": e.msg, "reason_code": e.code}

# ---- 묶기 끝 ----


def load_catalog(path: Path | None = None) -> Catalog:
    p = Path(path) if path else Path(__file__).resolve().parent / "catalog.json"
    return Catalog(json.loads(p.read_text(encoding="utf-8")))


if __name__ == "__main__":
    import sys

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(compile_query(" ".join(sys.argv[1:]), load_catalog()), ensure_ascii=False, indent=1))
