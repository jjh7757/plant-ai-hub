"""정추적·역추적·계보도·영향 범위·[원본으로 다시 보기] — MES 06 7.4~7.6절. 계보 색인(`tr_node`·`tr_edge`)을 읽기만 한다.

`services.py`의 `trace_forward`·`trace_backward` 서명을 이 파일의 `forward`·`backward`로 잇는다. 반환 모양은 `services.py` docstring이 원본이다.
이 파일이 더한 것(정함): 결과의 `warnings`(색인이 비었거나 뒤처졌을 때, 깊이 제한에 걸렸을 때), 노드의 `path_text`(경로 글),
`trace_graph`(06-03의 그래프 자료), `verify_node`(06-01·06-02 [원본으로 다시 보기]).

## 방향
간선의 `from_node`가 아래(재료 쪽), `to_node`가 위(제품 쪽)다. 정추적은 계보 간선을 `from → to`(위로), 역추적은 `to → from`(아래로) 따라간다.

## 행 거르기 (8.3절, 7.16절)
공장 데이터 권한(`opts["plant_seq"]`, 키 하나 또는 list)으로만 거른다. 등급으로는 거르지 않는다(결과에는 번호·상태뿐). 성적서 묶음 키는 번호일 뿐이고
파일은 01 `attach_get`이 등급으로 막는다.

## 원본 처리
색인에 없는 상세는 원본 처리로 채운다: 03 `mt_tag_get`·`mt_piece_get`(성적서·대조·남은 수량), 04 `joint_lineage`(패스의 WPQ·실적번호), 05 `ncr_get`·`open_ncr`(부적합),
06 `book_of_unit`. `verify_node`([원본으로 다시 보기])는 색인을 만든 코드가 아니라 `origin_services`(원본 처리로 관계를 다시 세움)로 견준다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Forbidden

from ..book.services import book_of_unit
from ..md.models import MdInspItem
from ..mt.services import mt_piece_get, mt_tag_get
from ..nc.models import NcNcr
from ..nc.services import ncr_get, open_ncr
from ..qi.models import QiInsp, QiNde
from ..qi.services import insp_get
from ..sy.services import code, code_name, env_int
from ..wd.models import WdJoint, WdWeld, WdWeldPass, WdWelder
from ..wd.services import joint_lineage
from ..ht.models import HtCharge
from . import index_services as ix
from . import origin_services
from .models import TrDiff, TrEdge, TrIndexRun, TrNode
from .services import BACKWARD_KINDS, FORWARD_KINDS, TrReject, _s

STALE_MIN = 15  # 5.1절 규칙 ⑤: 색인 기준 시각이 이보다 오래되면 경고
MAX_GRAPH_NODES = 500  # 5.3절 규칙 ①
REMAIN_PIECE = ("사용가능", "보류", "이기대기")  # 7.4절 6번
REMAIN_TAG_END = ("사용완료", "무효")
PRODUCT_KINDS = {"작업지시", "이음", "생산계획", "생산Lot", "호기", "프로젝트", "검사", "부적합"}  # opts의 호기·프로젝트 거르기가 닿는 마디


# ================================================================ 공통

def _plants(opts: dict) -> set[int] | None:
    v = opts.get("plant_seq")
    if v is None or v == "":
        return None
    if isinstance(v, (list, tuple, set)):
        return {int(x) for x in v}
    return {int(v)}


def _d(v: Any) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    return date.fromisoformat(str(v)[:10])


def _opts(opts: dict | None, s: Session, *, forward: bool) -> dict:
    o = dict(opts or {})
    if forward:
        o.setdefault("include_remain", True)
        md = o.get("max_depth")
        o["max_depth"] = env_int("tr.max_depth", 12, session=s) if md in (None, "") else int(md)
        if o["max_depth"] <= 0:
            raise TrReject("bad_opts", "max_depth는 1 이상이어야 합니다.")
        f, t = _d(o.get("from")), _d(o.get("to"))
        if f and t and f > t:
            raise TrReject("bad_opts", "기간의 시작이 끝보다 뒤입니다.")
        o["from"], o["to"] = f, t
    else:
        o.setdefault("sub_lots", True)
        o.setdefault("all_repairs", True)
    o.setdefault("include_void", False)
    return o


class _G:
    """한 번의 추적이 쓰는 도우미: 코드 이름·마디 캐시·원천 행 캐시."""

    def __init__(self, s: Session, plants: set[int] | None, include_void: bool):
        self.s, self.plants, self.include_void = s, plants, include_void
        self.kind_name = {code("6501", n, session=s): n for n in ("프로젝트", "호기", "생산계획", "생산Lot", "작업지시", "이음", "피스", "식별표", "자재Lot",
                                                                 "용해번호", "용접사", "WPS", "PWHT차지", "검사", "부적합")}
        self.kind_cd = {v: k for k, v in self.kind_name.items()}
        self.ekind_name = {code("6502", n, session=s): n for n in ("소속", "출처", "절단", "투입", "모재", "용접", "용접재료", "적용WPS", "PWHT", "검사", "부적합", "보수")}
        self.ekind_cd = {v: k for k, v in self.ekind_name.items()}
        self.gebo, self.girok = code("6503", "계보", session=s), code("6503", "기록", session=s)
        self.cls_name = {self.gebo: "계보", self.girok: "기록"}
        self.nodes: dict[int, TrNode] = {}
        self.truncated = False  # `_bfs`가 `max_depth`에서 멈췄고 더 갈 곳이 남았다(5.3절 규칙 ①, 7.4절 4번)

    def load(self, seqs) -> None:
        need = [x for x in set(seqs) if x not in self.nodes]
        for ch in ix._chunks(need):
            for n in self.s.scalars(select(TrNode).where(TrNode.node_seq.in_(ch))):
                self.nodes[n.node_seq] = n

    def node(self, seq: int) -> TrNode | None:
        self.load([seq])
        return self.nodes.get(seq)

    def allowed(self, n: TrNode | None) -> bool:
        if n is None:
            return False
        if self.plants is not None and n.plant_seq not in self.plants:
            return False
        return self.include_void or not n.is_void

    def edges_from(self, seqs: list[int], cls: str | None, kinds: list[str] | None = None) -> list[TrEdge]:
        return self._edges(TrEdge.from_node, seqs, cls, kinds)

    def edges_to(self, seqs: list[int], cls: str | None, kinds: list[str] | None = None) -> list[TrEdge]:
        return self._edges(TrEdge.to_node, seqs, cls, kinds)

    def _edges(self, col, seqs: list[int], cls: str | None, kinds: list[str] | None) -> list[TrEdge]:
        out: list[TrEdge] = []
        for ch in ix._chunks(seqs):
            q = select(TrEdge).where(col.in_(ch))
            if cls:
                q = q.where(TrEdge.edge_class == cls)
            if kinds:
                q = q.where(TrEdge.edge_kind.in_([self.ekind_cd[k] for k in kinds]))
            if not self.include_void:
                q = q.where(TrEdge.is_void == False)  # noqa: E712
            out += list(self.s.scalars(q.order_by(TrEdge.edge_seq)))
        return out

    def find(self, kind: str, key: str | None = None, *, like: str | None = None) -> list[TrNode]:
        q = select(TrNode).where(TrNode.node_kind == self.kind_cd[kind])
        if key is not None:
            q = q.where(TrNode.node_key == str(key))
        if like is not None:
            q = q.where(TrNode.node_key.like(like, escape="\\"))  # `_like`가 `\`로 이스케이프한 `_`·`%`·`\`를 글자 그대로 본다
        if self.plants is not None:
            q = q.where(TrNode.plant_seq.in_(self.plants))
        if not self.include_void:
            q = q.where(TrNode.is_void == False)  # noqa: E712
        rows = list(self.s.scalars(q.order_by(TrNode.node_seq)))
        for n in rows:
            self.nodes[n.node_seq] = n
        return rows

    def nrow(self, n: TrNode, *, depth: int = 0, path: list[int] | None = None) -> dict:
        return {"node_seq": n.node_seq, "kind": self.kind_name.get(n.node_kind), "kind_cd": n.node_kind, "key": n.node_key, "label": n.label,
                "state": n.state_text, "pjt_no": n.pjt_no, "unit_no": n.unit_no, "depth": depth, "path": list(path or [n.node_seq]),
                "plant_seq": n.plant_seq, "is_void": bool(n.is_void), "ref_table": n.ref_table, "ref_seq": n.ref_seq, "item_seq": n.item_seq,
                "sec_grade": n.sec_grade}  # 등급은 출력 등급 계산에만 쓴다(6.2절)

    def erow(self, e: TrEdge) -> dict:
        return {"edge_seq": e.edge_seq, "kind": self.ekind_name.get(e.edge_kind), "kind_cd": e.edge_kind, "class": self.cls_name.get(e.edge_class),
                "class_cd": e.edge_class, "from": e.from_node, "to": e.to_node, "repair_rev": e.repair_rev, "attr": e.attr, "at": e.at,
                "is_void": bool(e.is_void)}


def _bfs(g: _G, seeds: dict[int, list[int]], *, up: bool, max_depth: int, pjt_no: str | None = None, unit_no: str | None = None,
         stop_kinds: set[str] = frozenset(), expand_ok=None) -> tuple[dict[int, dict], list[TrEdge]]:
    """계보 간선을 넓이 우선으로 따라간다. `seeds` = {node_seq: path}. 위로(`up`) = from → to, 아래로 = to → from. 이미 본 마디는 다시 넣지 않는다(순환 방지).

    반환 `(마디 행 {node_seq: row}, 지나간 간선)`. 마디 행의 `depth`는 시작에서의 간선 수, `path`는 시작에서 그 마디까지의 node_seq 목록."""
    seen: dict[int, dict] = {}
    g.load(seeds)
    for seq, path in seeds.items():
        n = g.nodes.get(seq)
        if n is not None:
            seen[seq] = g.nrow(n, depth=0, path=path)
    edges: dict[int, TrEdge] = {}
    frontier = [q for q in seeds if q in seen]
    depth = 0
    while frontier and depth < max_depth:
        depth += 1
        found = g.edges_from(frontier, g.gebo) if up else g.edges_to(frontier, g.gebo)
        nxt: list[int] = []
        g.load([(e.to_node if up else e.from_node) for e in found])
        for e in found:
            src, dst = (e.from_node, e.to_node) if up else (e.to_node, e.from_node)
            n = g.nodes.get(dst)
            if not g.allowed(n):
                continue
            if g.kind_name.get(n.node_kind) in PRODUCT_KINDS:  # 호기·프로젝트로 거르는 것은 제품 쪽 마디뿐이다(자재 마디는 여러 호기로 흘러간다)
                if unit_no and n.unit_no and n.unit_no != unit_no:
                    continue
                if pjt_no and n.pjt_no and n.pjt_no != pjt_no:
                    continue
            edges[e.edge_seq] = e
            if dst in seen:
                continue
            seen[dst] = g.nrow(n, depth=depth, path=seen[src]["path"] + [dst])
            if g.kind_name.get(n.node_kind) in stop_kinds or (expand_ok is not None and not expand_ok(n)):
                continue
            nxt.append(dst)
        frontier = nxt
    if frontier and depth >= max_depth:  # 깊이 제한에서 멈췄다: 더 갈 간선이 남았는지 한 번 더 본다
        more = g.edges_from(frontier, g.gebo) if up else g.edges_to(frontier, g.gebo)
        g.load([(e.to_node if up else e.from_node) for e in more])
        if any(g.allowed(g.nodes.get(e.to_node if up else e.from_node)) and (e.to_node if up else e.from_node) not in seen for e in more):
            g.truncated = True
    return seen, list(edges.values())


def _freshness(s: Session) -> tuple[datetime | None, list[str]]:
    as_of = ix.index_as_of(s)
    warns: list[str] = []
    if as_of is None:
        warns.append("계보 색인이 비어 있습니다. 06-06 [재색인]으로 만드십시오.")
    else:
        age = (clock.now() - as_of).total_seconds() / 60
        if age > STALE_MIN:
            warns.append(f"색인 기준 시각이 {int(age)}분 전입니다({as_of:%Y-%m-%d %H:%M}). 그 뒤의 원본 변경은 아직 반영되지 않았을 수 있습니다.")
        behind = ix.behind_sources(s)
        if behind:
            warns.append("원본이 색인보다 앞섭니다: " + ", ".join(behind))
    return as_of, warns


def _open_ncr_count(s: Session, g: _G, unit_no: str, plant_seq: int | None, warns: list[str]) -> int:
    """호기의 미결 부적합 수(05 `open_ncr`). 05 `open_ncr`의 범위 키는 하나뿐이라 공장을 넘기지 못한다: 같은 호기번호가 다른 공장에 있으면 합산되므로
    돌려받은 부적합 중 이 공장의 것만 센다."""
    rows = open_ncr({"unit_no": unit_no}, session=s)
    seqs = [r["ncr_seq"] for r in rows if r.get("ncr_seq") is not None]
    if plant_seq is None or not rows or len(seqs) != len(rows):
        return len(rows)
    return len(set(s.scalars(select(NcNcr.ncr_seq).where(NcNcr.ncr_seq.in_(seqs), NcNcr.plant_seq == plant_seq))))


def _wps_text(key: str) -> str:
    wps, _, rev = key.rpartition("R")
    return f"{wps} Rev.{rev}" if wps else key


def _path_text(g: _G, path: list[int]) -> str:
    return " → ".join(g.nodes[q].node_key if q in g.nodes else str(q) for q in path)


# ================================================================ 정추적 (7.4절)

def forward(start: dict, opts: dict | None = None, *, session: Session | None = None) -> dict:
    s = _s(session)
    start = dict(start or {})
    kind, key = start.get("kind"), start.get("key")
    if kind not in FORWARD_KINDS:
        raise TrReject("bad_kind", f"정추적의 시작 종류가 아닙니다: {kind}")
    if key is None or str(key).strip() == "":
        raise TrReject("missing_key", "시작 값(key)이 비어 있습니다.")
    o = _opts(opts, s, forward=True)
    g = _G(s, _plants(o), bool(o["include_void"]))
    as_of, warns = _freshness(s)
    key = str(key).strip()
    seeds: dict[int, list[int]] = {}  # 계보를 따라가기 시작할 마디
    start_nodes: list[TrNode] = []
    record_edges: list[TrEdge] = []

    if kind in ("용해번호", "자재Lot", "식별표", "피스", "생산Lot"):
        found = {"용해번호": lambda: g.find("용해번호", key), "자재Lot": lambda: g.find("자재Lot", like=f"{_like(key)}@%") + g.find("자재Lot", key),
                 "식별표": lambda: g.find("식별표", key), "피스": lambda: g.find("피스", key), "생산Lot": lambda: g.find("생산Lot", key)}[kind]()
        start_nodes = list({n.node_seq: n for n in found}.values())
        seeds = {n.node_seq: [n.node_seq] for n in start_nodes}
    elif kind == "용접재료":  # 그 Lot·제조 Lot의 식별표에서 용접재료 간선을 거꾸로 따라 이음을 찾는다
        roots = g.find("자재Lot", like=f"{_like(key)}@%") + g.find("자재Lot", key) + g.find("용해번호", key) + g.find("식별표", key)
        start_nodes = list({n.node_seq: n for n in roots}.values())
        tag_seqs: set[int] = set()
        for n in start_nodes:
            if g.kind_name[n.node_kind] == "식별표":
                tag_seqs.add(n.node_seq)
        frontier = [n.node_seq for n in start_nodes if g.kind_name[n.node_kind] != "식별표"]
        for _ in range(3):  # 용해번호 → Lot → 식별표
            es = g.edges_from(frontier, g.gebo, ["출처"])
            g.load([e.to_node for e in es])
            frontier = []
            for e in es:
                n = g.nodes.get(e.to_node)
                if not g.allowed(n):
                    continue
                if g.kind_name[n.node_kind] == "식별표":
                    tag_seqs.add(n.node_seq)
                elif g.kind_name[n.node_kind] == "자재Lot":
                    frontier.append(n.node_seq)
        g.load(tag_seqs)
        start_nodes = [g.nodes[q] for q in sorted(tag_seqs) if q in g.nodes]  # 시작 마디는 용접재료 식별표
        record_edges = g.edges_to(sorted(tag_seqs), g.girok, ["용접재료"])
        seeds = _record_seeds(g, record_edges, o, start_nodes)
    else:  # 용접사·WPS·PWHT차지: 기록 간선을 거꾸로 따라 이음(차지는 작업지시도)을 찾는다
        if kind == "용접사":
            wk = _stamp_of(s, key)
            start_nodes = g.find("용접사", wk) if wk else []
            kinds_ = ["용접"]
        elif kind == "WPS":
            rev = start.get("rev")
            start_nodes = g.find("WPS", f"{key}R{rev}") if rev not in (None, "") else g.find("WPS", like=f"{_like(key)}R%")
            kinds_ = ["적용WPS"]
        else:
            start_nodes = g.find("PWHT차지", key)
            kinds_ = ["PWHT"]
        record_edges = g.edges_to([n.node_seq for n in start_nodes], g.girok, kinds_)
        if kind == "용접사" and start.get("process"):
            record_edges = [e for e in record_edges if e.attr == start["process"]]
        seeds = _record_seeds(g, record_edges, o, start_nodes)

    nodes, edges = _bfs(g, seeds, up=True, max_depth=o["max_depth"], pjt_no=o.get("pjt_no"), unit_no=o.get("unit_no"))
    if g.truncated:
        warns.append(f"깊이 제한({o['max_depth']}, 환경설정 tr.max_depth)에 걸려 더 위(상위 품목·호기·프로젝트)가 있을 수 있습니다. 깊이를 늘려 다시 조회하십시오.")
    if kind in ("용접사", "WPS", "PWHT차지", "용접재료"):  # 기록 쪽 시작은 시작 마디를 깊이 0, 찾은 이음·작업지시를 깊이 1로 둔다
        starts = {n.node_seq for n in start_nodes}
        head = {}
        for e in record_edges:
            if e.from_node in seeds:
                head.setdefault(e.from_node, e.to_node)
        for n in start_nodes:
            nodes.setdefault(n.node_seq, g.nrow(n, depth=0, path=[n.node_seq]))
        for seq, row in nodes.items():
            if seq not in starts and head.get(row["path"][0]) is not None:
                row["depth"] += 1
                row["path"] = [head[row["path"][0]]] + row["path"]
        have = {e.edge_seq for e in edges}
        edges = edges + [e for e in record_edges if e.from_node in nodes and e.to_node in nodes and e.edge_seq not in have]
    g.load([q for r in nodes.values() for q in r["path"]])
    for row in nodes.values():
        row["path_text"] = _path_text(g, row["path"])
    ordered = sorted(nodes.values(), key=lambda r: (r["depth"], r["kind_cd"], r["key"]))
    joint_rows = _joint_rows(s, g, [r for r in ordered if r["kind"] == "이음"], warns)
    units = _unit_rows(s, g, ordered, joint_rows, warns)
    remains = _remains(s, g, ordered) if o["include_remain"] else []
    return {"as_of": as_of, "start_nodes": [n.node_seq for n in start_nodes], "nodes": ordered, "edges": [g.erow(e) for e in edges], "joints": joint_rows,
            "units": units, "remains": remains, "warnings": warns}


def _like(key: str) -> str:
    return key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _stamp_of(s: Session, key: str) -> str | None:
    """용접사 시작 값: `worker_seq`(int 또는 숫자 글) 또는 스탬프."""
    k = str(key).strip()
    w = s.scalars(select(WdWelder).where(WdWelder.stamp_no == k)).first()
    if w is None and k.isdigit():
        w = s.scalars(select(WdWelder).where(WdWelder.worker_seq == int(k))).first()
    return w.stamp_no if w else None


def _record_seeds(g: _G, record_edges: list[TrEdge], o: dict, start_nodes: list[TrNode]) -> dict[int, list[int]]:
    """기록 쪽 시작이 찾은 이음·작업지시. `from`·`to`(간선 일시)와 호기·프로젝트로 시작 마디부터 거른다(7.4절 opts)."""
    f, t = o.get("from"), o.get("to")
    lo = datetime.combine(f, time(0, 0)) if f else None
    hi = datetime.combine(t + timedelta(days=1), time(0, 0)) if t else None
    seeds: dict[int, list[int]] = {}
    g.load([e.from_node for e in record_edges])
    for e in record_edges:
        if lo or hi:
            if e.at is None:
                continue
            end = e.at_end or e.at  # 묶은 간선(같은 이음·차수·용접사의 패스)은 첫 패스 시작 ~ 마지막 패스 시작이다
            if (lo and end < lo) or (hi and e.at >= hi):
                continue
            inside = (lo is None or e.at >= lo) and (hi is None or e.at < hi) or (lo is None or end >= lo) and (hi is None or end < hi)
            if not inside and not _pass_in_period(g, e, lo, hi):  # 첫·마지막 패스가 모두 기간 밖이면 가운데 패스가 기간에 걸리는지 원본으로 본다
                continue
        n = g.nodes.get(e.from_node)
        if not g.allowed(n):
            continue
        if o.get("unit_no") and n.unit_no and n.unit_no != o["unit_no"]:
            continue
        if o.get("pjt_no") and n.pjt_no and n.pjt_no != o["pjt_no"]:
            continue
        seeds[n.node_seq] = [n.node_seq]
    return seeds


def _pass_in_period(g: _G, e: TrEdge, lo: datetime | None, hi: datetime | None) -> bool:
    """묶은 용접·용접재료 간선의 패스 중 하나라도 기간에 시작했는가(원본 패스를 본다)."""
    if g.ekind_name.get(e.edge_kind) not in ("용접", "용접재료"):
        return False
    j = g.node(e.from_node)
    if j is None or j.ref_seq is None:
        return False
    q = (select(func.count()).select_from(WdWeldPass).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq)
         .where(WdWeld.joint_seq == j.ref_seq, WdWeld.repair_rev == (e.repair_rev or 0), WdWeldPass.status != code("4523", "취소", session=g.s)))
    if g.ekind_name.get(e.edge_kind) == "용접":
        w = g.node(e.to_node)
        q = q.join(WdWelder, WdWelder.welder_seq == WdWeldPass.welder_seq).where(WdWelder.stamp_no == (w.node_key if w else ""))
    else:
        q = q.where(WdWeldPass.tag_seq == (int(e.src_sub) if str(e.src_sub).isdigit() else -1))
    if lo:
        q = q.where(WdWeldPass.start_at >= lo)
    if hi:
        q = q.where(WdWeldPass.start_at < hi)
    return bool(g.s.scalar(q))


def _joint_rows(s: Session, g: _G, rows: list[dict], warns: list[str]) -> list[dict]:
    """닿은 이음마다 기록 간선(용접사·WPS·최근 검사·열린 부적합)을 붙인다(7.4절 5번)."""
    if not rows:
        return []
    seqs = [r["node_seq"] for r in rows]
    by_joint: dict[int, list[TrEdge]] = defaultdict(list)
    es = g.edges_from(seqs, g.girok)
    g.load([e.to_node for e in es])
    for e in es:
        by_joint[e.from_node].append(e)
    jrev = {j.joint_seq: j.repair_rev for j in s.scalars(select(WdJoint).where(WdJoint.joint_seq.in_([r["ref_seq"] for r in rows if r["ref_seq"]])))}
    out = []
    for r in rows:
        stamps, wps_list, insps, ncrs = [], [], [], []
        for e in by_joint.get(r["node_seq"], []):
            n = g.nodes.get(e.to_node)
            if n is None:
                continue
            k = g.ekind_name.get(e.edge_kind)
            if k == "용접" and n.node_key not in stamps:
                stamps.append(n.node_key)
            elif k == "적용WPS":
                wps_list.append((e.repair_rev or 0, _wps_text(n.node_key)))
            elif k == "검사":
                insps.append((e.at or datetime.min, e.edge_seq, n.node_key))
            elif k == "부적합" and not n.is_void and n.state_text != "종결":
                ncrs.append(n.node_key)
        out.append({"joint_no": r["key"], "state": r["state"], "repair_rev": jrev.get(r["ref_seq"], 0), "welders": stamps, "wps": min(wps_list)[1] if wps_list else None,
                    "last_insp_no": max(insps)[2] if insps else None, "open_ncr_no": sorted(ncrs)[0] if ncrs else None, "node_seq": r["node_seq"],
                    "unit_no": r["unit_no"], "pjt_no": r["pjt_no"]})
    return out


def _unit_rows(s: Session, g: _G, nodes: list[dict], joints: list[dict], warns: list[str]) -> list[dict]:
    units: dict[tuple[int, str], dict] = {}
    for r in nodes:
        if r["kind"] == "호기":
            units[(r["plant_seq"], r["key"])] = {"unit_no": r["key"], "unit_name": r["label"], "item_cnt": 0, "joint_cnt": 0, "open_ncr": 0, "book": None,
                                                 "pjt_no": r["pjt_no"], "plant_seq": r["plant_seq"], "node_seq": r["node_seq"], "joint_states": {}}
    for r in nodes:
        u = units.get((r["plant_seq"], r["unit_no"])) if r["unit_no"] else None
        if u is None:
            continue
        if r["kind"] == "생산계획":
            u["item_cnt"] += 1
    for j in joints:
        u = next((x for x in units.values() if x["unit_no"] == j["unit_no"]), None)
        if u is not None:
            u["joint_cnt"] += 1
            u["joint_states"][j["state"]] = u["joint_states"].get(j["state"], 0) + 1
    for u in units.values():
        u["open_ncr"] = _open_ncr_count(s, g, u["unit_no"], u["plant_seq"], warns)
        u["book"] = book_of_unit(u["unit_no"], u["plant_seq"], session=s)
    return sorted(units.values(), key=lambda u: u["unit_no"])


def _remains(s: Session, g: _G, nodes: list[dict]) -> list[dict]:
    """닿은 식별표·피스 중 남은 것. 남은 수량·위치는 원본 처리에서 읽는다(7.4절 6번)."""
    out = []
    for r in nodes:
        if r["kind"] == "식별표":
            t = mt_tag_get(r["ref_seq"], session=s) if r["ref_seq"] else None
            if t and float(t["remain_qty"] or 0) > 0 and t["status_name"] not in REMAIN_TAG_END:
                iss = t.get("issue") or {}
                out.append({"kind": "식별표", "key": t["tag_no"], "remain_qty": t["remain_qty"], "unit": t["unit_cd"], "location": t.get("location"),
                            "state": t["status_name"], "node_seq": r["node_seq"], "issue_no": iss.get("erp_out_no"), "issue_line": iss.get("erp_out_serl")})
        elif r["kind"] == "피스":
            p = mt_piece_get(r["ref_seq"], session=s) if r["ref_seq"] else None
            if p and p["status_name"] in REMAIN_PIECE:
                t = mt_tag_get(p["tag_seq"], session=s) or {}
                iss = t.get("issue") or {}
                out.append({"kind": "피스", "key": p["piece_no"], "remain_qty": p["qty"], "unit": p["unit_cd"], "location": p.get("location"),
                            "state": p["status_name"], "node_seq": r["node_seq"], "issue_no": iss.get("erp_out_no"), "issue_line": iss.get("erp_out_serl")})
    return out


# ================================================================ 역추적 (7.5절)

def backward(target: dict, opts: dict | None = None, *, session: Session | None = None) -> dict:
    s = _s(session)
    target = dict(target or {})
    kind, key = target.get("kind"), target.get("key")
    if kind not in BACKWARD_KINDS:
        raise TrReject("bad_kind", f"역추적의 대상 종류가 아닙니다: {kind}")
    if key is None or str(key).strip() == "":
        raise TrReject("missing_key", "대상 값(key)이 비어 있습니다.")
    o = _opts(opts, s, forward=False)
    g = _G(s, _plants(o), bool(o["include_void"]))
    as_of, warns = _freshness(s)
    key = str(key).strip()
    tnode: TrNode | None = None
    starts: list[TrNode] = []
    if kind == "호기":
        starts = [n for n in g.find("생산계획") if n.unit_no == key]
        found = g.find("호기", key)
        tnode = found[0] if found else (starts[0] if starts else None)
    elif kind == "생산계획":
        starts = g.find("생산계획", key)
        tnode = starts[0] if starts else None
    elif kind == "생산Lot":
        found = g.find("생산Lot", key)
        tnode = found[0] if found else None
        if tnode is not None:
            es = g.edges_to([tnode.node_seq], g.gebo, ["소속"])
            g.load([e.from_node for e in es])
            starts = [g.nodes[e.from_node] for e in es if g.allowed(g.nodes.get(e.from_node))]
    else:
        starts = g.find("이음", key)
        tnode = starts[0] if starts else None
    empty = {"as_of": as_of, "target": g.nrow(tnode) if tnode else None, "materials": [], "welds": [], "inspections": [], "ncrs": [], "pwht": [],
             "sub_lots": [], "nodes": [], "edges": [], "warnings": warns}
    if tnode is None or not starts:
        return empty
    seeds = {n.node_seq: [n.node_seq] for n in starts}
    if kind == "생산Lot":
        seeds[tnode.node_seq] = [tnode.node_seq]
    # sub_lots가 거짓이면 투입된 생산 Lot에서 더 내려가지 않는다(그 Lot은 투입 자재로만 나온다)
    nodes, edges = _bfs(g, seeds, up=False, max_depth=50, expand_ok=None if o["sub_lots"] else (lambda n: g.kind_name.get(n.node_kind) != "생산Lot"))
    if g.truncated:
        warns.append("깊이 제한(50)에 걸려 더 아래(자재)가 있을 수 있습니다.")
    row_of_kind = defaultdict(list)
    for r in nodes.values():
        row_of_kind[r["kind"]].append(r)
    joints = row_of_kind["이음"]
    wos = row_of_kind["작업지시"]
    # 지나간 이음·작업지시의 기록 간선
    owners = [r["node_seq"] for r in joints + wos]
    rec_edges = g.edges_from(owners, g.girok)
    g.load([e.to_node for e in rec_edges])
    jrev = {j.joint_seq: j.repair_rev for j in s.scalars(select(WdJoint).where(WdJoint.joint_seq.in_([r["ref_seq"] for r in joints if r["ref_seq"]])))}
    cur_rev = {r["node_seq"]: jrev.get(r["ref_seq"], 0) for r in joints}
    keep: list[TrEdge] = []
    for e in rec_edges:
        n = g.nodes.get(e.to_node)
        if not g.allowed(n):
            continue
        if not o["all_repairs"] and e.repair_rev is not None and e.from_node in cur_rev and e.repair_rev != cur_rev[e.from_node]:
            continue
        keep.append(e)
    all_nodes = dict(nodes)
    for e in keep:
        n = g.nodes[e.to_node]
        if n.node_seq not in all_nodes:
            all_nodes[n.node_seq] = g.nrow(n, depth=nodes[e.from_node]["depth"] + 1, path=nodes[e.from_node]["path"] + [n.node_seq])
    all_edges = list({e.edge_seq: e for e in edges + keep}.values())
    g.load(all_nodes)
    for r in all_nodes.values():
        r["path_text"] = _path_text(g, r["path"])
    plan_of = _plan_of(g, nodes)
    materials = _materials(s, g, edges, nodes, plan_of)
    welds = _welds(s, g, joints, o["all_repairs"], cur_rev)
    inspections = _inspections(s, g, keep, nodes)
    ncrs = _ncrs(s, g, keep)
    pwht = _pwht(s, g, keep, nodes)
    sub_lots = _sub_lots(g, edges, nodes) if o["sub_lots"] else []
    return {"as_of": as_of, "target": g.nrow(tnode), "materials": materials, "welds": welds, "inspections": inspections, "ncrs": ncrs, "pwht": pwht,
            "sub_lots": sub_lots, "nodes": sorted(all_nodes.values(), key=lambda r: (r["depth"], r["kind_cd"], r["key"])), "edges": [g.erow(e) for e in all_edges],
            "warnings": warns}


def _plan_of(g: _G, nodes: dict[int, dict]) -> dict[int, str]:
    """작업지시·이음·생산 Lot 마디 → 그 생산계획번호(소속 간선을 위로 한두 칸). 시작이 이음이면 역추적이 위로 가지 않으므로 따로 읽는다."""
    out: dict[int, str] = {}
    wo_of: dict[int, int] = {}  # 이음 → 작업지시
    owners = [q for q, r in nodes.items() if r["kind"] in ("작업지시", "이음", "생산Lot")]
    up = g.edges_from(owners, g.gebo, ["소속"])
    g.load([e.to_node for e in up])
    wos = set()
    for e in up:
        a, b = g.nodes.get(e.from_node), g.nodes.get(e.to_node)
        if a is None or b is None:
            continue
        if g.kind_name[b.node_kind] == "생산계획":
            out[a.node_seq] = b.node_key
        elif g.kind_name[b.node_kind] == "작업지시":
            wo_of[a.node_seq] = b.node_seq
            wos.add(b.node_seq)
    need = [w for w in wos if w not in out]
    if need:
        for e in g.edges_from(need, g.gebo, ["소속"]):
            b = g.node(e.to_node)
            if b is not None and g.kind_name[b.node_kind] == "생산계획":
                out[e.from_node] = b.node_key
    for q in owners:  # 생산 Lot은 그 Lot을 만든 생산계획(생산계획 → 생산 Lot)
        if nodes[q]["kind"] == "생산Lot":
            for e in g.edges_to([q], g.gebo, ["소속"]):
                a = g.node(e.from_node)
                if a is not None:
                    out[q] = a.node_key
    for j, w in wo_of.items():
        if w in out:
            out[j] = out[w]
    return out


def _materials(s: Session, g: _G, edges: list[TrEdge], nodes: dict[int, dict], plan_of: dict[int, str]) -> list[dict]:
    out = []
    cache: dict[tuple, dict | None] = {}

    def piece(seq):
        return cache.setdefault(("p", seq), mt_piece_get(seq, session=s) if seq else None)

    def tag(seq):
        return cache.setdefault(("t", seq), mt_tag_get(seq, session=s) if seq else None)

    for e in edges:
        k = g.ekind_name.get(e.edge_kind)
        if k not in ("투입", "모재"):
            continue
        src, dst = g.nodes.get(e.from_node), g.nodes.get(e.to_node)
        if src is None or dst is None:
            continue
        sk = g.kind_name[src.node_kind]
        role = "투입" if k == "투입" else (e.attr or "A")
        row = {"plan_no": plan_of.get(dst.node_seq), "role": role, "piece_no": None, "tag_no": None, "item_no": None, "item_name": None, "lot_no": None,
               "heat_no": None, "cert_no": None, "cert_bundle": None, "match_result": None, "issue_no": None, "issue_line": None, "prod_lot_no": None,
               "joint_no": dst.node_key if g.kind_name[dst.node_kind] == "이음" else None, "wo_no": dst.node_key if g.kind_name[dst.node_kind] == "작업지시" else None,
               "input_at": e.at, "node_seq": src.node_seq, "state": src.state_text}
        if sk == "피스":
            p = piece(src.ref_seq)
            t = tag(p["tag_seq"]) if p else None
            row.update(piece_no=src.node_key)
            _fill_tag(row, p, t)
        elif sk == "식별표":
            t = tag(src.ref_seq)
            _fill_tag(row, None, t)
            row["tag_no"] = src.node_key
        elif sk == "생산Lot":
            row.update(prod_lot_no=src.node_key, lot_no=src.node_key)
        out.append(row)
    return sorted(out, key=lambda r: (r["plan_no"] or "", r["joint_no"] or r["wo_no"] or "", r["role"], r["piece_no"] or r["tag_no"] or ""))


def _fill_tag(row: dict, p: dict | None, t: dict | None) -> None:
    src = t or {}
    iss = src.get("issue") or {}
    row.update(tag_no=src.get("tag_no") or row.get("tag_no"), item_no=(p or src).get("item_no"), item_name=(p or src).get("item_name"),
               lot_no=(p or src).get("lot_no"), heat_no=(p or src).get("heat_no"), cert_no=src.get("mill_cert_no") or (p or {}).get("mill_cert_no"),
               cert_bundle=iss.get("attach_group_seq"), match_result=(src.get("verify") or {}).get("result_name"), issue_no=iss.get("erp_out_no"),
               issue_line=iss.get("erp_out_serl"))


def _welds(s: Session, g: _G, joints: list[dict], all_repairs: bool, cur_rev: dict[int, int]) -> list[dict]:
    out = []
    qual: dict[int, tuple[str | None, Any]] = {}  # 패스 저장 때의 용접사 자격 상태·만료일(5.2절 [용접]). `joint_lineage`가 주지 않아 패스 행의 두 칸을 읽는다
    for jr in sorted(joints, key=lambda r: r["key"]):
        if not jr["ref_seq"]:
            continue
        lin = joint_lineage(jr["ref_seq"], session=s)
        if lin is None:
            continue
        for rev in lin["revs"]:
            if not all_repairs and rev["repair_rev"] != cur_rev.get(jr["node_seq"], 0):
                continue
            if any(p["pass_seq"] not in qual for p in rev["passes"]):
                for ps in s.scalars(select(WdWeldPass).where(WdWeldPass.pass_seq.in_([p["pass_seq"] for p in rev["passes"]]))):
                    qual[ps.pass_seq] = (code_name(ps.qual_state_at_save, session=s), ps.qual_expire_at_save)
            for p in rev["passes"]:
                tag = p.get("tag") or {}
                qs, qe = qual.get(p["pass_seq"], (None, None))
                out.append({"joint_no": jr["key"], "repair_rev": rev["repair_rev"], "pass_no": p["pass_no"], "layer": p.get("layer_kind_name"),
                            "welder_stamp": p["stamp"], "worker_seq": p["worker_seq"], "process": p["process"], "wps_no": p["wps_no"], "wps_rev": p["wps_rev"],
                            "pqr_no": p.get("pqr_no"), "tag_no": tag.get("tag_no"), "lot_no": tag.get("lot_no"), "mfr_lot": tag.get("heat_no"), "at": p["at"],
                            "end_at": p.get("end_at"), "result_no": p.get("result_no"), "wpq_no": p.get("wpq_no"), "qual_state": qs, "qual_expire": qe,
                            "status": p.get("status_name")})
    return out


def _inspections(s: Session, g: _G, rec: list[TrEdge], nodes: dict[int, dict]) -> list[dict]:
    out, seen = [], set()
    insp_nodes = {e.to_node for e in rec if g.ekind_name.get(e.edge_kind) == "검사"}
    methods: dict[int, str | None] = {}
    for q in insp_nodes:
        n = g.nodes[q]
        i = s.get(QiInsp, n.ref_seq) if n.ref_seq else None
        nde = s.get(QiNde, n.ref_seq) if n.ref_seq else None
        item = s.get(MdInspItem, nde.insp_item_seq) if nde else None
        methods[q] = item.insp_item_cd if item else (code_name(i.insp_form, session=s) if i else None)
    detail: dict[int, dict] = {}  # 검사주체·검사자·시점·입회확인 번호는 05 `insp_get`이 준다(5.2절 [검사·부적합])
    for q in insp_nodes:
        d = insp_get(g.nodes[q].ref_seq, session=s) if g.nodes[q].ref_seq else None
        if d:
            linked = d.get("linked", [])
            wit = next((x["insp_no"] for x in linked if x.get("relation") == "입회확인"), None) or (d["insp_no"] if any(x.get("relation") == "자체검사" for x in linked) else None)
            detail[q] = {"stage_name": d.get("stage_name"), "insp_party_name": d.get("insp_party_name"), "inspector_name": d.get("inspector_name"),
                         "witness_no": wit}
    for e in rec:
        if g.ekind_name.get(e.edge_kind) != "검사":
            continue
        n, owner = g.nodes[e.to_node], nodes.get(e.from_node)
        if owner is None:
            continue
        k = (owner["key"], n.node_key, e.repair_rev)
        if k in seen:
            continue
        seen.add(k)
        d = detail.get(n.node_seq) or {}
        out.append({"joint_no": owner["key"] if owner["kind"] == "이음" else None, "wo_no": owner["key"] if owner["kind"] == "작업지시" else None,
                    "insp_no": n.node_key, "method": methods.get(n.node_seq), "repair_rev": e.repair_rev, "judge": e.attr or n.state_text, "state": n.state_text,
                    "at": e.at, "stage": d.get("stage_name"), "party": d.get("insp_party_name"), "inspector": d.get("inspector_name"),
                    "witness_no": d.get("witness_no")})
    return sorted(out, key=lambda r: (r["joint_no"] or r["wo_no"] or "", r["repair_rev"] or 0, r["insp_no"]))


def _ncrs(s: Session, g: _G, rec: list[TrEdge]) -> list[dict]:
    out, seen = [], set()
    for e in rec:
        if g.ekind_name.get(e.edge_kind) != "부적합":
            continue
        n = g.nodes[e.to_node]
        if n.node_seq in seen:
            continue
        seen.add(n.node_seq)
        d = ncr_get(n.ref_seq, session=s) if n.ref_seq else None
        out.append({"ncr_no": n.node_key, "status": d["status"] if d else None, "status_name": (d["status_name"] if d else n.state_text),
                    "disp_kind_name": d["disp_kind_name"] if d else None, "target_text": d["target_text"] if d else None,
                    "open": (n.state_text != "종결"), "detail_step_name": d["detail_step_name"] if d else None})
    return sorted(out, key=lambda r: r["ncr_no"])


def _pwht(s: Session, g: _G, rec: list[TrEdge], nodes: dict[int, dict] | None = None) -> list[dict]:
    out, seen = [], {}
    for e in rec:
        if g.ekind_name.get(e.edge_kind) != "PWHT":
            continue
        n = g.nodes[e.to_node]
        owner = (nodes or {}).get(e.from_node)
        if n.node_seq in seen:
            if owner is not None and owner["key"] not in seen[n.node_seq]["joint_nos"]:
                seen[n.node_seq]["joint_nos"].append(owner["key"])
            continue
        c = s.get(HtCharge, n.ref_seq) if n.ref_seq else None
        row = {"charge_no": n.node_key, "judge": code_name(c.judge, session=s) if c and c.judge else None,
               "judge_date": c.judged_at.date() if c and c.judged_at else None, "state": n.state_text,
               "ht_kind": code_name(c.ht_kind, session=s) if c and c.ht_kind else None,
               "furnace": c.furnace_gauge_no if c else None, "recorder": c.recorder_gauge_no if c else None,
               "chart_bundle": c.chart_attach_group_seq if c else None, "joint_nos": [owner["key"]] if owner is not None else []}
        seen[n.node_seq] = row
        out.append(row)
    return sorted(out, key=lambda r: r["charge_no"])


def _sub_lots(g: _G, edges: list[TrEdge], nodes: dict[int, dict]) -> list[dict]:
    plan_of_lot = {}
    for e in edges:
        a, b = g.nodes.get(e.from_node), g.nodes.get(e.to_node)
        if a is not None and b is not None and g.ekind_name.get(e.edge_kind) == "소속" and g.kind_name[b.node_kind] == "생산Lot":
            plan_of_lot[b.node_seq] = a
    out = []
    for r in nodes.values():
        if r["kind"] == "생산Lot":
            pl = plan_of_lot.get(r["node_seq"])
            out.append({"lot_no": r["key"], "plan_no": pl.node_key if pl else None, "item_name": (pl.label if pl else r["label"]), "status": r["state"],
                        "node_seq": r["node_seq"]})
    return sorted(out, key=lambda r: r["lot_no"])


# ================================================================ 계보도 (06-03, 5.3절)

def graph(kind: str, key: str, *, direction: str = "둘 다", depth: int = 3, show_records: bool = True, plants: set[int] | list[int] | None = None,
          include_void: bool = False, session: Session | None = None) -> dict:
    """중심 마디에서 위(제품 쪽)·아래(재료 쪽)로 `depth` 깊이까지의 마디·간선. 한 번에 500개까지(넘으면 `truncated`)."""
    s = _s(session)
    if direction not in ("위로", "아래로", "둘 다"):
        raise TrReject("bad_opts", "방향은 위로·아래로·둘 다 중 하나입니다.")
    if not key or not str(key).strip():
        raise TrReject("missing_key", "중심 마디의 값이 비어 있습니다.")
    g = _G(s, set(plants) if plants is not None else None, include_void)
    if kind not in g.kind_cd:
        raise TrReject("bad_kind", f"계보 마디 종류가 아닙니다: {kind}")
    maxd = env_int("tr.max_depth", 12, session=s)
    depth = max(1, min(int(depth or 3), maxd))
    as_of, warns = _freshness(s)
    centers = g.find(kind, str(key).strip())
    if not centers:
        return {"as_of": as_of, "center": None, "nodes": [], "edges": [], "truncated": False, "warnings": warns}
    c = centers[0]
    seeds = {c.node_seq: [c.node_seq]}
    nodes: dict[int, dict] = {c.node_seq: dict(g.nrow(c), depth=0, side="중심")}
    edges: dict[int, TrEdge] = {}
    record_kinds = ("용접사", "WPS", "PWHT차지", "검사", "부적합")
    if kind in record_kinds:  # 기록 마디가 중심이면 기록 간선을 거꾸로 따라 닿는 이음·작업지시·대상에서 위로 간다
        es = g.edges_to([c.node_seq], g.girok)
        g.load([e.from_node for e in es])
        for e in es:
            n = g.nodes.get(e.from_node)
            if g.allowed(n):
                edges[e.edge_seq] = e
                nodes.setdefault(n.node_seq, dict(g.nrow(n, depth=1, path=[c.node_seq, n.node_seq]), side="기록"))
        start_up = {q: [c.node_seq, q] for q in nodes if q != c.node_seq}
        if direction in ("위로", "둘 다"):
            up_nodes, up_edges = _bfs(g, start_up, up=True, max_depth=depth)
            for q, r in up_nodes.items():
                nodes.setdefault(q, dict(r, side="위"))
            for e in up_edges:
                edges[e.edge_seq] = e
    else:
        if direction in ("위로", "둘 다"):
            up_nodes, up_edges = _bfs(g, seeds, up=True, max_depth=depth)
            for q, r in up_nodes.items():
                if q != c.node_seq:
                    nodes.setdefault(q, dict(r, side="위"))
            for e in up_edges:
                edges[e.edge_seq] = e
        if direction in ("아래로", "둘 다"):
            dn_nodes, dn_edges = _bfs(g, seeds, up=False, max_depth=depth)
            for q, r in dn_nodes.items():
                if q != c.node_seq:
                    nodes.setdefault(q, dict(r, depth=-r["depth"], side="아래"))
            for e in dn_edges:
                edges[e.edge_seq] = e
    if show_records:
        owners = [q for q, r in nodes.items() if r["kind"] in ("이음", "작업지시")]
        rec = g.edges_from(owners, g.girok)
        g.load([e.to_node for e in rec])
        for e in rec:
            n = g.nodes.get(e.to_node)
            if not g.allowed(n):
                continue
            edges[e.edge_seq] = e
            nodes.setdefault(n.node_seq, dict(g.nrow(n, depth=nodes[e.from_node]["depth"] + (1 if nodes[e.from_node]["depth"] >= 0 else -1),
                                                    path=nodes[e.from_node]["path"] + [n.node_seq]), side="기록"))
    truncated = len(nodes) > MAX_GRAPH_NODES
    if truncated:
        keep = sorted(nodes.values(), key=lambda r: (abs(r["depth"]), r["kind_cd"], r["key"]))[:MAX_GRAPH_NODES]
        nodes = {r["node_seq"]: r for r in keep}
        edges = {k: e for k, e in edges.items() if e.from_node in nodes and e.to_node in nodes}
    for r in nodes.values():
        r.pop("path", None)
    return {"as_of": as_of, "center": c.node_seq, "nodes": sorted(nodes.values(), key=lambda r: (r["depth"], r["kind_cd"], r["key"])),
            "edges": [g.erow(e) for e in edges.values()], "truncated": truncated,
            "message": (f"마디가 {MAX_GRAPH_NODES}개를 넘어 줄였습니다. 깊이를 줄이십시오." if truncated else None), "warnings": warns}


# ================================================================ [원본으로 다시 보기] (5.1절 규칙 ③)

def verify_node(node_seq: int, *, record: bool = True, plants: set[int] | list[int] | None = None, session: Session | None = None) -> dict:
    """마디 하나를 원본 행으로 다시 읽어 색인과 견준다. 다른 칸을 `diffs`로 돌려주고 `record`면 `tr_diff`에 한 줄(열림)씩 넣는다(같은 차이가 열려 있으면 더하지 않는다).

    반환 `{node_seq, key, ok, source(원본 요약), diffs: [{field, source, index}], note}`. 행이 없는 값 마디(용해번호·용접사·WPS 등)는 `ok` 참과 `note`.
    `plants`를 주면 그 공장의 마디만 읽는다(8.3절. 그 밖의 공장은 `Forbidden`)."""
    s = _s(session)
    n = s.get(TrNode, node_seq)
    if n is None:
        raise TrReject("missing_key", "색인에 없는 마디입니다.")
    if plants is not None and n.plant_seq not in set(plants):
        raise Forbidden("이 공장을 볼 수 있는 데이터 권한이 없습니다.")
    base = {"node_seq": n.node_seq, "key": n.node_key, "ok": True, "diffs": [], "note": None, "source": None}
    if n.ref_table not in origin_services.ANCHOR_KEY or n.ref_seq is None:
        base["note"] = "원본 행이 없는 값 마디입니다."
        return base
    # 색인을 만든 코드(`Indexer`)가 아니라 원본 처리(`wo_get`·`mt_tag_get`·`joint_lineage`·`insp_get`·`ncr_get` …)로 다시 읽는다(5.1절 규칙 ③, 7.3절 2번)
    o, found = origin_services.compare_node(s, n)
    diffs: list[dict] = []
    if o.missing:
        diffs.append({"field": "원본", "source": "행 없음", "index": f"{n.ref_table} {n.ref_seq}", "kind": "원본없음"})
    elif o.skip:
        diffs.append({"field": "마디", "source": "만들지 않음", "index": n.node_key, "kind": "원본없음"})
    else:
        base["source"] = {"table": n.ref_table, "seq": n.ref_seq, "state": o.state, "is_void": bool(o.void)}
        for d in found:
            diffs.append({"field": d["field"], "source": d["source"], "index": d["index"], "kind": d["diff_kind"]})
    base["diffs"], base["ok"] = diffs, not diffs
    if diffs and record:
        _record_diffs(s, n, diffs)
    return base


def _record_diffs(s: Session, n: TrNode, diffs: list[dict]) -> None:
    open_cd = code("6506", "열림", session=s)
    for d in diffs:
        kind_cd = code("6505", d["kind"], session=s)
        detail = f"{d['field']}: 원본 {d['source']} → 색인 {d['index']}"[:500]
        dup = s.scalars(select(TrDiff).where(TrDiff.status == open_cd, TrDiff.diff_kind == kind_cd, TrDiff.src_table == (n.ref_table or "tr_node"),
                                             TrDiff.src_seq == (n.ref_seq or 0), TrDiff.detail == detail)).first()
        if dup is None:
            run = s.scalar(select(func.max(TrIndexRun.run_seq))) or 0
            s.add(TrDiff(run_seq=run, diff_kind=kind_cd, src_table=n.ref_table or "tr_node", src_seq=n.ref_seq or 0, node_seq=n.node_seq, unit_no=n.unit_no,
                         detail=detail, status=open_cd, found_at=clock.now()))
    s.flush()
