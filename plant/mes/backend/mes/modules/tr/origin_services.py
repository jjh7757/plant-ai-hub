"""원본 처리로 계보를 다시 읽어 색인과 견준다 — MES 06 7.3절 2번, 5.1절 규칙 ③.

매일 대조(`index_services._compare`)와 [원본으로 다시 보기](`trace_services.verify_node`)는 **색인을 만든 코드(`Indexer`)를 부르지 않는다.**
`Indexer`가 틀린 규칙으로 마디·간선을 만들었을 때 같은 규칙으로 "원본"을 계산하면 차이가 0이 되기 때문이다. 이 파일은 7.1절 표의 "마디·간선을 만드는 처리"
(02 `wo_get`·`wo_plan_get`, 03 `mt_tag_get`·`mt_piece_get`·`mt_lineage_input`, 04 `joint_lineage`·`joint_get`·`charge_view`·`pwht_joints`, 05 `insp_get`·`ncr_get`)가
주는 값으로 **관계**(종류, 상류 마디, 하류 마디, 차수, 속성, 무효)를 다시 세우고, 색인의 간선을 같은 모양으로 바꿔 비교한다. 원본 처리가 주지 않는 것은
원천 테이블을 직접 읽는다(`mt_issue` 출고 통지·`mt_prod_lot`·`wd_repair`의 보수 WPS·`mt_cut`의 취소 표시).

## 비교 단위: 앵커

간선마다 "그 간선을 소유하는 원천 행"이 있다. 그 행을 앵커로 삼아, 앵커가 소유하는 간선만 비교한다(한 앵커의 간선은 한 번만 비교한다).

| 앵커(원천 표) | 마디 | 소유하는 간선(색인 쪽 조회) |
|---|---|---|
| `wo_plan` | 생산계획 | 소속(생산계획 → 호기·프로젝트), 호기 → 프로젝트(여러 계획이 공유 — 있어야 하는 것만 본다) |
| `wo_workorder` | 작업지시 | 소속(작업지시 → 생산계획), 투입(→ 작업지시) |
| `mt_issue` | — | 용해번호 → 자재 Lot(공유 — 있어야 하는 것만 본다) |
| `mt_idtag` | 식별표 | 출처(자재 Lot → 식별표) |
| `mt_piece` | 피스 | 절단(→ 피스) |
| `mt_prod_lot` | 생산 Lot | 소속(생산계획 → 생산 Lot) |
| `wd_joint` | 이음 | 모재(→ 이음), 소속·적용WPS·용접·용접재료·보수(이음 →) |
| `ht_charge` | PWHT 차지 | PWHT(→ 차지) — 한 차지에 여러 호기의 이음이 함께 실려도 차지가 소유한다 |
| `qi_insp` | 검사 | 검사(→ 검사) |
| `nc_ncr` | 부적합 | 부적합(→ 부적합) |

색인에 더 있는 간선(유효인데 원본에 없음)은 앵커가 소유하는 것만 본다. 공유 간선은 "원본에 있어야 하는데 색인에 없거나 무효"만 본다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ht.charge_services import charge_get, charge_view, pwht_joints
from ..md.models import MdItem
from ..mt.models import MtCut, MtIdtag, MtIssue, MtPiece, MtProdLot
from ..mt.services import mt_lineage_input, mt_piece_get, mt_tag_get
from ..nc.services import ncr_get
from ..qi.services import insp_get
from ..sy.services import code, code_name
from ..wd.models import WdRepair, WdWps, WdWpsRev
from ..wd.services import joint_get, joint_lineage
from ..wo.models import WoPlan, WoWorkorder
from ..wo.services import wo_get, wo_plan_get
from .models import TrEdge, TrNode

CUT_CANCEL_REASON = "절단 취소"  # 03 `mt_cut_cancel`이 피스 `scrap_reason` 앞에 붙이는 글
CUT_CANCEL_MARK = "[취소]"  # 같은 처리가 절단 `remark` 앞에 붙이는 글

ANCHOR_TABLES = ("wo_plan", "wo_workorder", "mt_issue", "mt_idtag", "mt_piece", "mt_prod_lot", "wd_joint", "ht_charge", "qi_insp", "nc_ncr")
ANCHOR_KEY = {"wo_plan": "plan_seq", "wo_workorder": "wo_seq", "mt_issue": "issue_seq", "mt_idtag": "tag_seq", "mt_piece": "piece_seq",
              "mt_prod_lot": "prod_lot_seq", "wd_joint": "joint_seq", "ht_charge": "charge_seq", "qi_insp": "insp_seq", "nc_ncr": "ncr_seq"}
# 색인 쪽에서 앵커 마디가 소유하는 간선: (방향, 간선 종류 이름들)
OWNED = {
    "wo_plan": [("from", ("소속",), ("호기", "프로젝트"))],  # 생산계획 → 생산 Lot의 소속은 생산 Lot이 소유한다
    "wo_workorder": [("from", ("소속",), ("생산계획",)), ("to", ("투입",), None)],
    "mt_idtag": [("to", ("출처",), None)],
    "mt_piece": [("to", ("절단",), None)],
    "mt_prod_lot": [("to", ("소속",), None)],
    "wd_joint": [("from", ("소속",), ("작업지시",)), ("from", ("적용WPS", "용접", "용접재료", "보수"), None), ("to", ("모재",), None)],
    "ht_charge": [("to", ("PWHT",), None)],
    "qi_insp": [("to", ("검사",), None)],
    "nc_ncr": [("to", ("부적합",), None)],
}

Ident = tuple[str, str]  # (마디 종류 이름, 마디 키)
RelKey = tuple[str, Ident, Ident, int | None]  # (간선 종류 이름, 상류, 하류, 차수)


@dataclass
class RelVal:
    void: bool = True  # 같은 키의 간선이 여럿이면 하나라도 유효해야 유효
    attrs: set[str] = field(default_factory=set)
    partial: bool = False  # 공유 간선: 원본에 있어야 하는 것만 본다
    edges: list[TrEdge] = field(default_factory=list)


@dataclass
class Origin:
    table: str
    seq: int
    plant: int | None = None
    node: Ident | None = None  # 앵커 마디(없으면 None)
    state: str | None = None
    void: bool = False
    check_state: bool = True
    skip: bool = False  # 만들지 않는 행(초안 부적합·사내제작품 출고 등)
    missing: bool = False  # 원본 행이 없다
    rels: dict[RelKey, RelVal] = field(default_factory=dict)

    def add(self, kind: str, frm: Ident | None, to: Ident | None, *, rev: int | None = None, attr: str | None = None, void: bool = False,
            partial: bool = False) -> None:
        if frm is None or to is None:
            return
        k: RelKey = (kind, frm, to, rev)
        v = self.rels.setdefault(k, RelVal(partial=partial))
        v.void = v.void and bool(void)
        v.attrs.add(attr or "")


def _k(v: Any) -> str:
    return str(v)[:60]


class Ctx:
    """한 번의 비교가 쓰는 캐시."""

    def __init__(self, s: Session):
        self.s = s
        self._joint: dict[int, dict | None] = {}
        self._piece: dict[int, dict | None] = {}
        self._tag: dict[int, dict | None] = {}
        self._kind_name: dict[str, str] = {}
        self._node: dict[tuple[str, str, int | None], TrNode | None] = {}
        self._nodes_by_seq: dict[int, TrNode | None] = {}
        self._cd: dict[tuple[str, str], str] = {}
        self._name: dict[str, str | None] = {}

    def cd(self, major: str, name: str) -> str:
        if (major, name) not in self._cd:
            self._cd[(major, name)] = code(major, name, session=self.s)
        return self._cd[(major, name)]

    def nm(self, v: str | None) -> str | None:
        if not v:
            return None
        if v not in self._name:
            self._name[v] = code_name(v, session=self.s)
        return self._name[v]

    def kind_name(self, cd: str) -> str:
        if cd not in self._kind_name:
            self._kind_name[cd] = code_name(cd, session=self.s) or cd
        return self._kind_name[cd]

    def joint(self, seq: int | None) -> dict | None:
        if seq is None:
            return None
        if seq not in self._joint:
            self._joint[seq] = joint_get(seq, session=self.s)
        return self._joint[seq]

    def piece(self, seq: int | None) -> dict | None:
        if seq is None:
            return None
        if seq not in self._piece:
            self._piece[seq] = mt_piece_get(seq, session=self.s)
        return self._piece[seq]

    def tag(self, seq: int | None) -> dict | None:
        if seq is None:
            return None
        if seq not in self._tag:
            self._tag[seq] = mt_tag_get(seq, session=self.s)
        return self._tag[seq]

    def node(self, kind: str, key: str, plant: int | None) -> TrNode | None:
        k = (kind, key, plant)
        if k not in self._node:
            q = select(TrNode).where(TrNode.node_kind == self.cd("6501", kind), TrNode.node_key == key)
            if plant is not None:
                q = q.where(TrNode.plant_seq == plant)
            self._node[k] = self.s.scalars(q.order_by(TrNode.node_seq)).first()
        return self._node[k]

    def node_by_seq(self, seq: int) -> TrNode | None:
        if seq not in self._nodes_by_seq:
            self._nodes_by_seq[seq] = self.s.get(TrNode, seq)
        return self._nodes_by_seq[seq]

    def ident(self, seq: int) -> Ident:
        n = self.node_by_seq(seq)
        return (self.kind_name(n.node_kind), n.node_key) if n else ("?", str(seq))


# ================================================================ 원본 처리로 관계 세우기

def origin_of(c: Ctx, table: str, seq: int) -> Origin:
    fn = {"wo_plan": _o_plan, "wo_workorder": _o_wo, "mt_issue": _o_issue, "mt_idtag": _o_tag, "mt_piece": _o_piece, "mt_prod_lot": _o_prod_lot,
          "wd_joint": _o_joint, "ht_charge": _o_charge, "qi_insp": _o_insp, "nc_ncr": _o_ncr}[table]
    return fn(c, seq)


def _lot_key(c: Ctx, lot_no: str, item_no: str | None) -> str:
    return _k(f"{lot_no}@{item_no}" if item_no else lot_no)


def _o_plan(c: Ctx, seq: int) -> Origin:
    p = wo_plan_get(seq, session=c.s)
    o = Origin("wo_plan", seq)
    if p is None:
        o.missing = True
        return o
    o.plant, o.node, o.check_state = p["plant_seq"], ("생산계획", _k(p["erp_plan_no"])), False
    me = o.node
    if p["unit_no"]:
        unit = ("호기", _k(p["unit_no"]))
        o.add("소속", me, unit)
        if p["pjt_no"]:
            o.add("소속", unit, ("프로젝트", _k(p["pjt_no"])), partial=True)
    elif p["pjt_no"]:
        o.add("소속", me, ("프로젝트", _k(p["pjt_no"])))
    return o


def _o_wo(c: Ctx, seq: int) -> Origin:
    w = wo_get(seq, session=c.s)
    o = Origin("wo_workorder", seq)
    if w is None:
        o.missing = True
        return o
    st = w["status_name"]
    o.plant, o.node, o.state, o.void = w["plant_seq"], ("작업지시", _k(w["erp_wo_no"])), st, st == "취소"
    if w.get("erp_plan_no"):
        o.add("소속", o.node, ("생산계획", _k(w["erp_plan_no"])), void=o.void)
    for r in mt_lineage_input(seq, session=c.s):
        if r["piece_no"]:
            src: Ident | None = ("피스", _k(r["piece_no"]))
        elif r["tag_no"]:
            src = ("식별표", _k(r["tag_no"]))
        elif r["prod_lot_no"]:
            src = ("생산Lot", _k(r["prod_lot_no"]))
        else:
            src = None
        o.add("투입", src, o.node, attr=r["input_kind_name"], void=(r["status_name"] == "취소"))
    return o


def _o_issue(c: Ctx, seq: int) -> Origin:
    i = c.s.get(MtIssue, seq)  # 출고 통지는 03이 주는 조회가 없다(`mt_tag_get`의 issue는 식별표가 있을 때만): 테이블을 읽는다
    o = Origin("mt_issue", seq)
    if i is None:
        o.missing = True
        return o
    o.plant = i.plant_seq
    if not (i.heat_no or "").strip():  # 사내제작품(용해번호 없음)은 만들지 않는다
        o.skip = True
        return o
    it = c.s.get(MdItem, i.item_seq)
    o.add("출처", ("용해번호", _k(i.heat_no.strip())), ("자재Lot", _lot_key(c, i.lot_no, it.item_no if it else None)), void=i.canceled_at is not None,
          partial=True)
    return o


def _o_tag(c: Ctx, seq: int) -> Origin:
    t = mt_tag_get(seq, session=c.s)
    o = Origin("mt_idtag", seq)
    if t is None:
        o.missing = True
        return o
    st = t["status_name"]
    o.plant, o.node, o.state, o.void = t["plant_seq"], ("식별표", _k(t["tag_no"])), st, st == "무효"
    lot = ("자재Lot", _lot_key(c, t["lot_no"], t.get("item_no")))
    o.add("출처", lot, o.node, void=o.void)
    if t.get("issue") is None and t.get("heat_no"):  # 출고 통지 행이 없는 식별표는 용해번호 → Lot도 식별표가 잇는다
        o.add("출처", ("용해번호", _k(t["heat_no"])), lot, void=o.void, partial=True)
    return o


def _o_piece(c: Ctx, seq: int) -> Origin:
    p = c.piece(seq)
    o = Origin("mt_piece", seq)
    if p is None:
        o.missing = True
        return o
    st = p["status_name"]
    cut = c.s.get(MtCut, p["cut_seq"]) if p.get("cut_seq") else None
    canceled = (st == "폐기" and (p.get("scrap_reason") or "").startswith(CUT_CANCEL_REASON)) or (cut is not None and (cut.remark or "").startswith(CUT_CANCEL_MARK))
    o.plant, o.node, o.state, o.void = p["plant_seq"], ("피스", _k(p["piece_no"])), st, bool(canceled)
    chain = p.get("parent_chain") or []
    src: Ident | None = ("피스", _k(chain[0])) if chain else (("식별표", _k(p["tag_no"])) if p.get("tag_no") else None)
    o.add("절단", src, o.node, void=o.void)
    return o


def _o_prod_lot(c: Ctx, seq: int) -> Origin:
    lot = c.s.get(MtProdLot, seq)  # 03은 계획의 기본 Lot만 주는 `prod_lot_of`가 있고 Lot 키로 읽는 조회가 없다: 테이블을 읽는다
    o = Origin("mt_prod_lot", seq)
    if lot is None:
        o.missing = True
        return o
    st = c.nm(lot.status)
    plan = wo_plan_get(lot.plan_seq, session=c.s)
    o.plant, o.node, o.state, o.void = lot.plant_seq, ("생산Lot", _k(lot.lot_no)), st, st == "폐기"
    if plan is not None:
        o.add("소속", ("생산계획", _k(plan["erp_plan_no"])), o.node, void=o.void)
    return o


def _wps_ident(c: Ctx, wps_rev_seq: int | None) -> Ident | None:
    rev = c.s.get(WdWpsRev, wps_rev_seq) if wps_rev_seq else None
    wps = c.s.get(WdWps, rev.wps_seq) if rev else None
    return ("WPS", _k(f"{wps.wps_no}R{rev.rev_no}")) if rev and wps else None


def _o_joint(c: Ctx, seq: int) -> Origin:
    jg = c.joint(seq)
    lin = joint_lineage(seq, session=c.s)
    o = Origin("wd_joint", seq)
    if jg is None or lin is None:
        o.missing = True
        return o
    void = bool(jg["is_void"])
    me: Ident = ("이음", _k(jg["joint_no"]))
    o.plant, o.node, o.state, o.void = jg["plant_seq"], me, jg["status_name"], void
    for b in lin["base"]:  # 모재 A·B
        if b["kind"] == "피스":
            p = c.piece(b["seq"])
            key = p["piece_no"] if p else b["no"]
        elif b["kind"] == "식별표":
            t = c.tag(b["seq"])
            key = t["tag_no"] if t else b["no"]
        else:
            key = b.get("lot_no") or b["no"]
        if key:
            o.add("모재", (b["kind"], _k(key)), me, attr=b["side"], void=void)
    erp_wo = lin["joint"].get("erp_wo_no")
    if erp_wo:
        o.add("소속", me, ("작업지시", _k(erp_wo)), void=void)
    o.add("적용WPS", me, _wps_ident(c, jg.get("wps_rev_seq")), rev=0, void=void)
    for rv in lin["revs"]:  # 용접·용접재료: 같은 차수·용접사·프로세스(재료는 식별표)는 하나
        for ps in rv["passes"]:
            if ps["stamp"]:
                o.add("용접", me, ("용접사", _k(ps["stamp"])), rev=rv["repair_rev"], attr=ps["process"], void=void)
            if (ps.get("tag") or {}).get("tag_no"):
                o.add("용접재료", me, ("식별표", _k(ps["tag"]["tag_no"])), rev=rv["repair_rev"], void=void)
    for r in lin["repairs"]:  # 보수
        rv = (r["status_name"] == "취소") or void
        if r.get("rework_wo_no"):
            o.add("보수", me, ("작업지시", _k(r["rework_wo_no"])), rev=r["repair_rev"], void=rv)
        row = c.s.get(WdRepair, r["repair_seq"])  # 보수 WPS는 `repair_row`가 주지 않는다: 테이블을 읽는다
        if row is not None and row.repair_wps_rev_seq and row.repair_wps_rev_seq != jg.get("wps_rev_seq"):
            o.add("적용WPS", me, _wps_ident(c, row.repair_wps_rev_seq), rev=r["repair_rev"], void=rv)
    return o


def _o_charge(c: Ctx, seq: int) -> Origin:
    ch = charge_get(seq, session=c.s)
    o = Origin("ht_charge", seq)
    if ch is None:
        o.missing = True
        return o
    view = charge_view(ch, session=c.s)
    me: Ident = ("PWHT차지", _k(ch.charge_no))
    o.plant, o.node, o.state = ch.plant_seq, me, view["status_name"]
    for pj in pwht_joints(seq, session=c.s):  # 이 차지로 PWHT가 반영된 이음
        jg = c.joint(pj["joint_seq"])
        o.add("PWHT", ("이음", _k(pj["joint_no"])), me, void=bool(jg and jg["is_void"]))
    for it in view["items"]:  # 장입 목록: 국부(이음) 또는 노내전체(작업지시)
        if it["joint_seq"]:
            jg = c.joint(it["joint_seq"])
            if jg is not None:
                o.add("PWHT", ("이음", _k(jg["joint_no"])), me, void=bool(jg["is_void"]))
        elif it["erp_wo_no"]:
            o.add("PWHT", ("작업지시", _k(it["erp_wo_no"])), me)
    return o


def _o_insp(c: Ctx, seq: int) -> Origin:
    d = insp_get(seq, session=c.s)
    o = Origin("qi_insp", seq)
    if d is None:
        o.missing = True
        return o
    st, judge = d["status_name"], d["judge_name"]
    void = st == "취소"
    me: Ident = ("검사", _k(d["insp_no"]))
    o.plant, o.node, o.void = d["plant_seq"], me, void
    o.state = judge if (judge and st == "확정") else st
    if d.get("wo_no"):
        o.add("검사", ("작업지시", _k(d["wo_no"])), me, rev=d["repair_rev"], attr=judge, void=void)
    for r in d["nde_joints"]:  # 이음별 결과
        jg = c.joint(r["joint_seq"])
        if jg is not None:
            o.add("검사", ("이음", _k(jg["joint_no"])), me, rev=r["repair_rev"], attr=r.get("judge_name"), void=void)
    return o


def _o_ncr(c: Ctx, seq: int) -> Origin:
    d = ncr_get(seq, session=c.s)
    o = Origin("nc_ncr", seq)
    if d is None:
        o.missing = True
        return o
    if not d.get("ncr_no"):  # 초안은 만들지 않는다
        o.skip = True
        return o
    me: Ident = ("부적합", _k(d["ncr_no"]))
    o.plant, o.node, o.state = d["plant_seq"], me, d["status_name"]
    if d.get("wo_no"):
        o.add("부적합", ("작업지시", _k(d["wo_no"])), me)
    for t in d["targets"]:
        src: Ident | None = None
        if t.get("joint_seq"):
            jg = c.joint(t["joint_seq"])
            src = ("이음", _k(jg["joint_no"])) if jg else None
        elif t.get("piece_seq"):
            p = c.piece(t["piece_seq"])
            src = ("피스", _k(p["piece_no"])) if p else None
        elif t.get("tag_seq"):
            tg = c.tag(t["tag_seq"])
            src = ("식별표", _k(tg["tag_no"])) if tg else None
        elif t.get("prod_lot_seq"):
            lot = c.s.get(MtProdLot, t["prod_lot_seq"])
            src = ("생산Lot", _k(lot.lot_no)) if lot else None
        elif t.get("charge_seq"):
            ch = charge_get(t["charge_seq"], session=c.s)
            src = ("PWHT차지", _k(ch.charge_no)) if ch else None
        o.add("부적합", src, me, rev=t.get("defect_rev"), void=False)
    return o


# ================================================================ 색인 쪽 간선을 같은 모양으로

def _fold(c: Ctx, edges: list[TrEdge]) -> dict[RelKey, RelVal]:
    out: dict[RelKey, RelVal] = {}
    ekind = lambda cd: c.kind_name(cd)  # noqa: E731
    for e in edges:
        k: RelKey = (ekind(e.edge_kind), c.ident(e.from_node), c.ident(e.to_node), e.repair_rev)
        v = out.setdefault(k, RelVal(partial=False))
        v.void = v.void and bool(e.is_void)
        v.attrs.add(e.attr or "")
        v.edges.append(e)
    return out


def _owned_edges(c: Ctx, o: Origin, node: TrNode) -> list[TrEdge]:
    got: list[TrEdge] = []
    for direction, kinds, others in OWNED.get(o.table, []):
        cds = [c.cd("6502", k) for k in kinds]
        col = TrEdge.from_node if direction == "from" else TrEdge.to_node
        for e in c.s.scalars(select(TrEdge).where(col == node.node_seq, TrEdge.edge_kind.in_(cds)).order_by(TrEdge.edge_seq)):
            other = e.to_node if direction == "from" else e.from_node
            if others is None or c.ident(other)[0] in others:
                got.append(e)
    return got


def _loose(c: Ctx, k: RelKey) -> RelVal | None:
    """공유 간선: 같은 종류·같은 두 마디 사이의 색인 간선(차수가 같은 것)."""
    kind, frm, to, rev = k
    fs = list(c.s.scalars(select(TrNode.node_seq).where(TrNode.node_kind == c.cd("6501", frm[0]), TrNode.node_key == frm[1])))
    ts = list(c.s.scalars(select(TrNode.node_seq).where(TrNode.node_kind == c.cd("6501", to[0]), TrNode.node_key == to[1])))
    if not fs or not ts:
        return None
    es = list(c.s.scalars(select(TrEdge).where(TrEdge.from_node.in_(fs), TrEdge.to_node.in_(ts), TrEdge.edge_kind == c.cd("6502", kind))))
    es = [e for e in es if e.repair_rev == rev]
    return _fold(c, es).get((kind, frm, to, rev)) if es else None


# ================================================================ 비교

def compare_origin(c: Ctx, o: Origin) -> list[dict]:
    """앵커 하나의 원본(`origin_of`)과 색인을 견준다. 차이 목록: `{diff_kind, src_table, src_seq, edge_seq, node_seq, detail}`(`tr_diff` 한 줄 꼴, 호기는 부르는 쪽이 채움)."""
    diffs: list[dict] = []

    def add(kind: str, detail: str, *, field: str, source: Any = None, index: Any = None, edge: TrEdge | None = None, node: TrNode | None = None) -> None:
        diffs.append({"diff_kind": kind, "src_table": o.table, "src_seq": o.seq, "edge_seq": edge.edge_seq if edge else None,
                      "node_seq": node.node_seq if node else None, "detail": detail, "field": field, "source": source, "index": index})

    if o.missing or o.skip:
        return diffs
    node = c.node(o.node[0], o.node[1], o.plant) if o.node else None
    if o.node is not None and node is None:
        add("색인없음", f"마디 {o.node[1]} 원본에 있으나 색인에 없음", field="마디", source=o.node[1], index="없음")
        return diffs
    if node is not None and o.check_state:
        if node.state_text == "원본 대기":
            add("값다름", f"마디 {o.node[1]}: 원본 대기로 남아 있음(원본 상태 {o.state})", field="상태", source=o.state, index=node.state_text, node=node)
        elif (node.state_text or None) != (o.state or None):
            add("값다름", f"마디 {o.node[1]}: 상태 원본 {o.state} → 색인 {node.state_text}", field="상태", source=o.state, index=node.state_text, node=node)
        if bool(node.is_void) != bool(o.void):
            add("값다름", f"마디 {o.node[1]}: 무효 원본 {int(bool(o.void))} → 색인 {int(bool(node.is_void))}", field="무효", source=bool(o.void),
                index=bool(node.is_void), node=node)
    have = _fold(c, _owned_edges(c, o, node)) if node is not None else {}
    for k, want in o.rels.items():
        got = _loose(c, k) if want.partial else have.get(k)
        label = f"{k[0]} {k[1][1]} → {k[2][1]}"
        if got is None:
            add("색인없음", f"간선 {label} 원본에 있으나 색인에 없음", field="간선", source=label, index="없음")
            continue
        problems = []
        if got.void != want.void:
            problems.append(f"무효 원본 {int(want.void)} → 색인 {int(got.void)}")
        if not want.partial and got.attrs != want.attrs:
            problems.append(f"속성 원본 {sorted(want.attrs)} → 색인 {sorted(got.attrs)}")
        if problems:
            add("값다름", f"간선 {label}: " + ", ".join(problems), field="간선", source=f"{label} 무효={want.void} 속성={sorted(want.attrs)}",
                index=f"무효={got.void} 속성={sorted(got.attrs)}", edge=got.edges[0] if got.edges else None)
    for k, got in have.items():
        if k not in o.rels and not got.void:
            label = f"{k[0]} {k[1][1]} → {k[2][1]}"
            add("원본없음", f"간선 {label} 색인에 있으나 원본에 없음", field="간선", source="없음", index=label, edge=got.edges[0] if got.edges else None)
    return diffs


def compare_rows(s: Session, rows: dict[str, list]) -> list[dict]:
    """범위의 원본 행(앵커)마다 원본 처리로 읽은 관계와 색인을 견준다."""
    c = Ctx(s)
    out: list[dict] = []
    for table in ANCHOR_TABLES:
        key = ANCHOR_KEY[table]
        for r in rows.get(table, ()):
            out += compare_origin(c, origin_of(c, table, int(getattr(r, key))))
    return out


def compare_node(s: Session, n: TrNode) -> tuple[Origin, list[dict]] | None:
    """색인 마디 하나의 원본 행을 원본 처리로 읽어 견준다. 앵커가 아닌 표의 마디면 None."""
    if n.ref_table not in ANCHOR_KEY or n.ref_seq is None:
        return None
    c = Ctx(s)
    o = origin_of(c, n.ref_table, int(n.ref_seq))
    return o, compare_origin(c, o)
