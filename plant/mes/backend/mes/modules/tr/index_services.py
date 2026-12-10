"""계보 색인(`tr_node`·`tr_edge`)을 원본에서 만든다 — MES 06 4.2절, 7.1~7.3절.

색인은 다른 문서의 기록에서 만든 **읽기 전용 색인**이다. 이 파일이 쓰는 곳은 `tr_*` 테이블뿐이고(`TR.INDEX.SYNC`·`RP.DAILY`·06-06 [재색인]만 부른다),
원본 테이블은 읽기만 한다(9.4절의 "읽기" 목록). 원본이 바뀌면 색인을 다시 만들 뿐이다. 모든 만들기는 **멱등**이다: 같은 원본을 다시 반영해도 결과가 같고,
바뀐 것이 없으면 아무것도 쓰지 않는다(그래서 반영 수가 0이다).

## 구성

| 이름 | 하는 일 |
|---|---|
| `Indexer` | 원본 한 행(생산계획·작업지시·출고·식별표·피스·투입·생산 Lot·이음·차지·검사·부적합)을 마디와 간선으로 바꾼다(7.1절 표). `dry=True`면 DB에 쓰지 않고 마디·간선만 모은다(대조는 이것을 쓰지 않고 `origin_services`를 쓴다) |
| `sync_once(s)` | 증분(7.2절). 원천 테이블마다 `updated_at` 워터마크보다 큰 행만 읽어 반영한다 |
| `sync_drain(s)` | 증분을 더 읽을 행이 없을 때까지 되풀이(재색인·시험·reset 뒤 처음 만들기) |
| `reindex(s, scope_kind, scope_key)` | 호기·프로젝트·전체의 마디·간선을 원본에서 다시 만들고 원본에 없는 것을 지운다(7.3절) |
| `daily_check(s, base_date)` | 매일 대조(7.3절): 대상 호기를 원본과 비교해 `tr_diff`를 남기고, 어긋난 호기를 재색인해 해소한다 |

## 정한 것 (설계서가 비워 둔 곳. 06 12절에도 적었다)

- 색인은 원본 **테이블**(`updated_at`)에서 읽고(9.4절 "읽기" 목록), 간선의 값은 원본 처리를 부르지 않고 테이블 칸에서 만든다. 원본 처리(`joint_lineage`·`mt_tag_get` …)는
  추적 결과의 상세(`trace_services`)를 채울 때와 **매일 대조·[원본으로 다시 보기]**(`origin_services`)가 쓴다: 대조는 이 파일의 `Indexer`를 부르지 않고 원본 처리로 관계를
  다시 세워 색인과 견준다(색인 규칙이 틀려도 대조가 같은 틀린 규칙으로 계산해 차이 0이 되지 않게).
- 워터마크 지연(`lag_min`, `source_lag`)은 저장한 값(한 번에 다 못 읽은 원천 = 지금 − 읽은 마지막 `updated_at`, 실패한 원천 = 지금 − 마지막 성공 실행)과 "지금 − 마지막 성공
  실행 시각" 중 큰 것이다. 설계서의 "마지막 실행 − 워터마크"는 변경이 없는 원천에서 계속 커져 알림이 영영 꺼지지 않지만, 이 정의는 실행이 돌 때마다 0으로 돌아오고
  원천이 계속 실패하거나 작업이 멈추면 커진다.
- 증분은 워터마크 − 2분 ~ 워터마크의 행(겹침)과 워터마크 뒤의 새 행을 늘 함께 읽는다(따라잡는 중에도). 워터마크가 지금보다 미래면 지금으로 내려 다시 읽는다.
- 같은 이음·차수·용접사의 패스는 간선 하나다: 원천 행 키 `src_seq`는 그 묶음의 가장 작은 `pass_seq`, `src_sub`는 용접사 스탬프(용접)·식별표 키 글(용접재료).
- PWHT 간선: 이음 → 차지는 `src_table = ht_charge`, `src_seq = charge_seq`, `src_sub = 이음 키 글`(이음의 `pwht_charge_seq`와 국부 장입 행이 같은 간선으로 모인다).
  이음 행이 없는 장입 행은 `src_table = ht_charge_item`(작업지시 → 차지).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from plant_common import clock

from ..ht.models import HtCharge, HtChargeItem
from ..md.models import MdItem, MdProc
from ..mt.models import MtCut, MtIdtag, MtInput, MtIssue, MtPiece, MtProdLot
from ..nc.models import NcNcr, NcNcrTarget
from ..qi.models import QiInsp, QiNdeJoint
from ..sy.services import code, code_name, env_int
from ..wd.models import WdJoint, WdRepair, WdWeld, WdWelder, WdWeldPass, WdWps, WdWpsRev
from ..wo.models import WoPlan, WoWorkorder
from . import origin_services
from .models import TrDiff, TrEdge, TrIndexRun, TrNode, TrSyncState

log = logging.getLogger("mes.tr")

OVERLAP_MIN = 2  # 7.2절 2번: 늦게 커밋된 행을 놓치지 않으려고 워터마크에서 2분을 빼고 겹쳐 읽는다
WAIT_TEXT = "원본 대기"  # 7.2절 4번: 아직 처리하지 못한 위 마디의 상태 글
CUT_CANCEL_REASON = "절단 취소"  # 03 `mt_cut_cancel`이 피스 `scrap_reason` 앞에 붙이는 글(03 cut_services)
CUT_CANCEL_MARK = "[취소]"  # 같은 처리가 절단 `remark` 앞에 붙이는 글
CHUNK = 400  # IN 목록의 한 번 크기(SQLite 변수 한도)


def _chunks(seq: Iterable, n: int = CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def _as_dt(v: date | datetime | None) -> datetime | None:
    if v is None or isinstance(v, datetime):
        return v
    return datetime.combine(v, time(0, 0))


# ================================================================ 마디·간선의 참조

@dataclass(frozen=True)
class NodeRef:
    """마디를 가리키는 손잡이. 쓰기 방식에서는 `seq`가 있고, 대조(`dry`)에서는 `seq`가 없다."""

    kind: str  # 6501 코드값
    key: str
    plant_seq: int
    seq: int | None = None

    @property
    def ident(self) -> tuple[str, str, int]:
        return (self.kind, self.key, self.plant_seq)


class Indexer:
    """원본 행 → 마디·간선. 한 인스턴스는 한 번의 실행(`run_seq`)을 위한 것이다."""

    def __init__(self, s: Session, run_seq: int = 0, *, dry: bool = False):
        self.s = s
        self.run_seq = run_seq
        self.dry = dry
        self.now = clock.now()
        self.stat = {"nodes": 0, "edges": 0, "voids": 0}
        self.touched_nodes: set[int] = set()
        self.touched_edges: set[int] = set()
        self.want_nodes: dict[tuple, dict] = {}
        self.want_edges: dict[tuple, dict] = {}
        self._node_cache: dict[tuple, TrNode] = {}
        self._cur: set[tuple] | None = None
        self._done: set[tuple] = set()
        self._kind = {n: code("6501", n, session=s) for n in ("프로젝트", "호기", "생산계획", "생산Lot", "작업지시", "이음", "피스", "식별표", "자재Lot",
                                                             "용해번호", "용접사", "WPS", "PWHT차지", "검사", "부적합")}
        self._ekind = {n: code("6502", n, session=s) for n in ("소속", "출처", "절단", "투입", "모재", "용접", "용접재료", "적용WPS", "PWHT", "검사",
                                                              "부적합", "보수")}
        self._cls = {"계보": code("6503", "계보", session=s), "기록": code("6503", "기록", session=s)}
        self._grade = code("1511", "사내", session=s)
        self._c: dict[tuple[str, str], str] = {}
        self._items: dict[int, MdItem | None] = {}
        self._procs: dict[int, MdProc | None] = {}
        self._misc: dict[tuple, Any] = {}

    # ---------------------------------------------------------------- 도우미
    def cd(self, major: str, name: str) -> str:
        k = (major, name)
        if k not in self._c:
            self._c[k] = code(major, name, session=self.s)
        return self._c[k]

    def name(self, v: str | None) -> str | None:
        if not v:
            return None
        k = ("name", v)
        if k not in self._c:
            self._c[k] = code_name(v, session=self.s)
        return self._c[k]

    def get(self, model, key):
        """기본키로 한 행(같은 실행 안에서 캐시)."""
        if key is None:
            return None
        k = (model.__name__, key)
        if k not in self._misc:
            self._misc[k] = self.s.get(model, key)
        return self._misc[k]

    def item(self, item_seq: int | None) -> MdItem | None:
        if item_seq is None:
            return None
        if item_seq not in self._items:
            self._items[item_seq] = self.s.get(MdItem, item_seq)
        return self._items[item_seq]

    def proc(self, proc_seq: int | None) -> MdProc | None:
        if proc_seq is None:
            return None
        if proc_seq not in self._procs:
            self._procs[proc_seq] = self.s.get(MdProc, proc_seq)
        return self._procs[proc_seq]

    def lot_key(self, lot_no: str, item_seq: int | None) -> str:
        it = self.item(item_seq)
        return f"{lot_no}@{it.item_no}" if it is not None else lot_no

    # ---------------------------------------------------------------- 마디 쓰기
    def node(self, kind_name: str, key: str, plant_seq: int, *, ref_table: str | None = None, ref_seq: int | None = None,
             item_seq: int | None = None, pjt_no: str | None = None, unit_no: str | None = None, label: str | None = None,
             state: str | None = None, grade: str | None = None, src_updated_at: datetime | None = None, void: bool = False,
             stub: bool = False) -> NodeRef:
        """마디를 넣거나 고친다. `stub`이면 없을 때만 "원본 대기"로 만든다(원천 행이 아직 처리되지 않은 위 마디, 7.2절 4번)."""
        kind = self._kind[kind_name]
        key = str(key)[:60]
        ident = (kind, key, plant_seq)
        label = (label or key)[:200]
        if self.dry:
            cur = self.want_nodes.get(ident)
            if stub:
                if cur is None:
                    self.want_nodes[ident] = {"stub": True, "state": WAIT_TEXT, "void": False, "ref_table": ref_table, "ref_seq": ref_seq}
            else:
                self.want_nodes[ident] = {"stub": False, "state": state, "void": bool(void), "ref_table": ref_table, "ref_seq": ref_seq,
                                          "unit_no": unit_no}
            return NodeRef(kind, key, plant_seq)
        n = self._node_cache.get(ident)
        if n is None:
            n = self.s.scalars(select(TrNode).where(TrNode.node_kind == kind, TrNode.node_key == key, TrNode.plant_seq == plant_seq)).first()
        if n is None:
            n = TrNode(node_kind=kind, node_key=key, plant_seq=plant_seq, ref_table=ref_table, ref_seq=ref_seq, item_seq=item_seq, pjt_no=pjt_no,
                       unit_no=unit_no, label=label, state_text=(WAIT_TEXT if stub else state), sec_grade=grade or self._grade,
                       src_updated_at=src_updated_at, synced_at=self.now, run_seq=self.run_seq, is_void=bool(void) and not stub)
            self.s.add(n)
            self.s.flush()
            self.stat["nodes"] += 1
        elif not stub:
            new = dict(ref_table=ref_table or n.ref_table, ref_seq=ref_seq if ref_seq is not None else n.ref_seq, item_seq=item_seq if item_seq is not None else n.item_seq,
                       pjt_no=pjt_no if pjt_no is not None else n.pjt_no, unit_no=unit_no if unit_no is not None else n.unit_no, label=label,
                       state_text=state, sec_grade=grade or n.sec_grade, src_updated_at=src_updated_at or n.src_updated_at, is_void=bool(void))
            changed = any(getattr(n, k) != v for k, v in new.items() if k != "src_updated_at") or new["src_updated_at"] != n.src_updated_at
            if changed:
                for k, v in new.items():
                    setattr(n, k, v)
                n.synced_at, n.run_seq = self.now, self.run_seq
                self.s.flush()
                self.stat["nodes"] += 1
        self._node_cache[ident] = n
        self.touched_nodes.add(n.node_seq)
        return NodeRef(kind, key, plant_seq, n.node_seq)

    # ---------------------------------------------------------------- 간선 쓰기
    def edge(self, src: NodeRef, dst: NodeRef, kind_name: str, cls_name: str, src_table: str, src_seq: int, sub: str = "-", *,
             rev: int | None = None, qty: Any = None, unit_cd: str | None = None, at: datetime | date | None = None, attr: str | None = None,
             void: bool = False, at_end: datetime | date | None = None) -> tuple:
        kind, cls = self._ekind[kind_name], self._cls[cls_name]
        sub = str(sub)[:10] if sub else "-"
        ident = (src_table, int(src_seq), kind, sub)
        at, at_end = _as_dt(at), _as_dt(at_end)
        if self._cur is not None:
            self._cur.add(ident)
        if self.dry:
            self.want_edges[ident] = {"from": src.ident, "to": dst.ident, "class": cls, "rev": rev, "attr": attr, "void": bool(void)}
            return ident
        e = self.s.scalars(select(TrEdge).where(TrEdge.src_table == src_table, TrEdge.src_seq == src_seq, TrEdge.edge_kind == kind,
                                                TrEdge.src_sub == sub)).first()
        vals = dict(from_node=src.seq, to_node=dst.seq, edge_class=cls, repair_rev=rev, qty=qty, unit_cd=unit_cd, at=at, at_end=at_end, attr=attr,
                    is_void=bool(void))
        if e is None:
            e = TrEdge(edge_kind=kind, src_table=src_table, src_seq=src_seq, src_sub=sub, synced_at=self.now, run_seq=self.run_seq, **vals)
            self.s.add(e)
            self.s.flush()
            self.stat["edges"] += 1
            if void:
                self.stat["voids"] += 1
        else:
            changed = False
            for k, v in vals.items():
                cur = getattr(e, k)
                if k == "qty" and cur is not None and v is not None:
                    same = float(cur) == float(v)
                else:
                    same = cur == v
                if not same:
                    if k == "is_void" and v:
                        self.stat["voids"] += 1
                    setattr(e, k, v)
                    changed = True
            if changed:
                e.synced_at, e.run_seq = self.now, self.run_seq
                self.s.flush()
                self.stat["edges"] += 1
        self.touched_edges.add(e.edge_seq)
        return ident

    def sweep(self, owner: NodeRef, kinds: tuple[str, ...], tables: tuple[str, ...]) -> None:
        """이 처리가 만든 간선 가운데 이번에 다시 만들지 않은 것을 무효로 둔다(원본에서 사라진 패스·보수 등). 쓰기 방식에서만 한다."""
        if self.dry or self._cur is None or owner.seq is None:
            return
        kinds_cd = [self._ekind[k] for k in kinds]
        q = select(TrEdge).where(or_(TrEdge.from_node == owner.seq, TrEdge.to_node == owner.seq), TrEdge.edge_kind.in_(kinds_cd),
                                 TrEdge.src_table.in_(tables), TrEdge.is_void == False)  # noqa: E712
        for e in self.s.scalars(q):
            if (e.src_table, e.src_seq, e.edge_kind, e.src_sub) not in self._cur:
                e.is_void = True
                e.synced_at, e.run_seq = self.now, self.run_seq
                self.stat["edges"] += 1
                self.stat["voids"] += 1
        self.s.flush()

    def _begin(self, kind: str, key) -> bool:
        """같은 실행 안에서 같은 행을 두 번 처리하지 않게 한다."""
        k = (kind, key)
        if k in self._done:
            return False
        self._done.add(k)
        self._cur = set()
        return True

    # ---------------------------------------------------------------- 02 생산계획·작업지시 (7.1절 1·2행)
    def plan_node(self, p: WoPlan, *, stub: bool = False) -> NodeRef:
        it = self.item(p.item_seq)
        label = f"{_unit_tag(p.unit_no)}{it.item_name if it else p.erp_plan_no}"
        return self.node("생산계획", p.erp_plan_no, p.plant_seq, ref_table="wo_plan", ref_seq=p.plan_seq, item_seq=p.item_seq, pjt_no=p.pjt_no,
                         unit_no=p.unit_no, label=label, grade=p.sec_grade, src_updated_at=p.updated_at, stub=stub)

    def plan(self, p: WoPlan) -> None:
        if not self._begin("plan", p.plan_seq):
            return
        pn = self.plan_node(p)
        un = pj = None
        if p.unit_no:
            un = self.node("호기", p.unit_no, p.plant_seq, pjt_no=p.pjt_no, unit_no=p.unit_no, label=p.unit_name or p.unit_no, grade=p.sec_grade)
            self.edge(pn, un, "소속", "계보", "wo_plan", p.plan_seq, "unit")
        if p.pjt_no:
            pj = self.node("프로젝트", p.pjt_no, p.plant_seq, pjt_no=p.pjt_no, label=p.pjt_name or p.pjt_no, grade=p.sec_grade)
            if un is not None:
                first = self.s.scalar(select(func.min(WoPlan.plan_seq)).where(WoPlan.plant_seq == p.plant_seq, WoPlan.unit_no == p.unit_no))
                self.edge(un, pj, "소속", "계보", "wo_plan", first or p.plan_seq, "pjt")
            else:
                self.edge(pn, pj, "소속", "계보", "wo_plan", p.plan_seq, "pjt")

    def wo_node(self, w: WoWorkorder, *, stub: bool = False) -> NodeRef:
        pr = self.proc(w.proc_seq)
        label = f"{w.erp_wo_no} {pr.proc_name}" if pr else w.erp_wo_no
        st = self.name(w.status)
        return self.node("작업지시", w.erp_wo_no, w.plant_seq, ref_table="wo_workorder", ref_seq=w.wo_seq, item_seq=w.item_seq, pjt_no=w.pjt_no,
                         unit_no=w.unit_no, label=label, state=st, grade=w.sec_grade, src_updated_at=w.updated_at, void=(st == "취소"), stub=stub)

    def wo_stub(self, wo_seq: int | None) -> NodeRef | None:
        w = self.get(WoWorkorder, wo_seq)
        return self.wo_node(w, stub=True) if w is not None else None

    def plan_stub(self, plan_seq: int | None) -> NodeRef | None:
        p = self.get(WoPlan, plan_seq)
        return self.plan_node(p, stub=True) if p is not None else None

    def workorder(self, w: WoWorkorder) -> None:
        if not self._begin("wo", w.wo_seq):
            return
        wn = self.wo_node(w)
        pn = self.plan_stub(w.plan_seq)
        if pn is not None:
            self.edge(wn, pn, "소속", "계보", "wo_workorder", w.wo_seq, "plan", void=(self.name(w.status) == "취소"))

    # ---------------------------------------------------------------- 03 자재 (7.1절 3~7행)
    def heat_lot(self, plant_seq: int, heat_no: str | None, lot_no: str, item_seq: int | None) -> tuple[NodeRef | None, NodeRef]:
        """용해번호·자재 Lot 마디. 행이 아니라 값이라 `ref_*`·등급을 두지 않는다(출고 통지·식별표 처리가 같은 마디를 같은 값으로 만든다)."""
        lot = self.node("자재Lot", self.lot_key(lot_no, item_seq), plant_seq, item_seq=item_seq, label=lot_no)
        heat = self.node("용해번호", heat_no, plant_seq, label=heat_no) if heat_no else None
        return heat, lot

    def issue(self, i: MtIssue) -> None:
        if not self._begin("issue", i.issue_seq):
            return
        if not (i.heat_no or "").strip():  # 사내제작품(용해번호 없음)은 만들지 않는다
            return
        heat, lot = self.heat_lot(i.plant_seq, i.heat_no.strip(), i.lot_no, i.item_seq)
        self.edge(heat, lot, "출처", "계보", "mt_issue", i.issue_seq, "-", void=(i.canceled_at is not None), at=i.out_date)

    def tag_node(self, t: MtIdtag, *, stub: bool = False) -> NodeRef:
        it = self.item(t.item_seq)
        st = self.name(t.status)
        label = f"{it.item_name} {it.spec}".strip() if it else t.tag_no
        return self.node("식별표", t.tag_no, t.plant_seq, ref_table="mt_idtag", ref_seq=t.tag_seq, item_seq=t.item_seq, pjt_no=t.pjt_no, unit_no=t.unit_no,
                         label=label, state=st, grade=t.sec_grade, src_updated_at=t.updated_at, void=(st == "무효"), stub=stub)

    def tag_stub(self, tag_seq: int | None) -> NodeRef | None:
        t = self.get(MtIdtag, tag_seq)
        return self.tag_node(t, stub=True) if t is not None else None

    def tag(self, t: MtIdtag) -> None:
        if not self._begin("tag", t.tag_seq):
            return
        void = self.name(t.status) == "무효"
        tn = self.tag_node(t)
        heat, lot = self.heat_lot(t.plant_seq, t.heat_no, t.lot_no, t.item_seq)
        self.edge(lot, tn, "출처", "계보", "mt_idtag", t.tag_seq, "lot", void=void, qty=t.qty, unit_cd=t.unit_cd, at=t.issued_at)
        if self.get(MtIssue, t.issue_seq) is None and heat is not None:  # 출고 통지 행이 없는 식별표는 용해번호 → Lot도 여기서 잇는다
            self.edge(heat, lot, "출처", "계보", "mt_idtag", t.tag_seq, "heat", void=void)

    def piece_canceled(self, p: MtPiece) -> bool:
        """절단 취소로 `폐기`된 피스(만들어진 적 없는 피스, 7.1절 "취소·무효는 무효"). 일반 폐기(실물이 있었던 피스)는 아니다."""
        if (p.scrap_reason or "").startswith(CUT_CANCEL_REASON):
            return True
        cut = self.get(MtCut, p.cut_seq) if p.cut_seq else None
        return cut is not None and (cut.remark or "").startswith(CUT_CANCEL_MARK)

    def piece_node(self, p: MtPiece, *, stub: bool = False) -> NodeRef:
        it = self.item(p.item_seq)
        st = self.name(p.status)
        label = f"{p.piece_no} {p.dims_text}".strip() if p.dims_text else (f"{p.piece_no} {it.item_name}" if it else p.piece_no)
        return self.node("피스", p.piece_no, p.plant_seq, ref_table="mt_piece", ref_seq=p.piece_seq, item_seq=p.item_seq, pjt_no=p.pjt_no,
                         unit_no=p.unit_no, label=label, state=st, src_updated_at=p.updated_at, void=(not stub and self.piece_canceled(p)), stub=stub)

    def piece_stub(self, piece_seq: int | None) -> NodeRef | None:
        p = self.get(MtPiece, piece_seq)
        return self.piece_node(p, stub=True) if p is not None else None

    def piece(self, p: MtPiece) -> None:
        if not self._begin("piece", p.piece_seq):
            return
        pn = self.piece_node(p)
        parent = self.piece_stub(p.parent_piece_seq) if p.parent_piece_seq else None
        origin = parent if parent is not None else self.tag_stub(p.tag_seq)
        if origin is not None:
            cut = self.get(MtCut, p.cut_seq)
            self.edge(origin, pn, "절단", "계보", "mt_piece", p.piece_seq, "-", qty=p.qty, unit_cd=p.unit_cd, at=(cut.cut_at if cut else p.transfer_at),
                      void=self.piece_canceled(p))

    def prod_lot_node(self, lot: MtProdLot, *, stub: bool = False) -> NodeRef:
        plan = self.get(WoPlan, lot.plan_seq)
        st = self.name(lot.status)
        it = self.item(lot.item_seq)
        return self.node("생산Lot", lot.lot_no, lot.plant_seq, ref_table="mt_prod_lot", ref_seq=lot.prod_lot_seq, item_seq=lot.item_seq,
                         pjt_no=plan.pjt_no if plan else None, unit_no=plan.unit_no if plan else None, label=f"{lot.lot_no} {it.item_name}" if it else lot.lot_no,
                         state=st, grade=plan.sec_grade if plan else None, src_updated_at=lot.updated_at, void=(st == "폐기"), stub=stub)

    def prod_lot_stub(self, prod_lot_seq: int | None) -> NodeRef | None:
        lot = self.get(MtProdLot, prod_lot_seq)
        return self.prod_lot_node(lot, stub=True) if lot is not None else None

    def prod_lot(self, lot: MtProdLot) -> None:
        if not self._begin("lot", lot.prod_lot_seq):
            return
        ln = self.prod_lot_node(lot)
        pn = self.plan_stub(lot.plan_seq)
        if pn is not None:
            self.edge(pn, ln, "소속", "계보", "mt_prod_lot", lot.prod_lot_seq, "-", void=(self.name(lot.status) == "폐기"))

    def input(self, inp: MtInput) -> None:
        if not self._begin("input", inp.input_seq):
            return
        if inp.piece_seq:
            src = self.piece_stub(inp.piece_seq)
        elif inp.tag_seq:
            src = self.tag_stub(inp.tag_seq)
        else:
            src = self.prod_lot_stub(inp.prod_lot_seq)
        dst = self.wo_stub(inp.wo_seq)
        if src is None or dst is None:
            return
        self.edge(src, dst, "투입", "계보", "mt_input", inp.input_seq, "-", qty=inp.qty, unit_cd=inp.unit_cd, at=inp.input_at,
                  attr=self.name(inp.input_kind), void=(self.name(inp.status) == "취소"))

    # ---------------------------------------------------------------- 04 이음·용접·보수·PWHT (7.1절 8~11행)
    def joint_node(self, j: WdJoint, *, stub: bool = False) -> NodeRef:
        return self.node("이음", j.joint_no, j.plant_seq, ref_table="wd_joint", ref_seq=j.joint_seq, item_seq=j.item_seq, pjt_no=j.pjt_no, unit_no=j.unit_no,
                         label=j.joint_no, state=self.name(j.status), grade=j.sec_grade, src_updated_at=j.updated_at, void=j.is_void, stub=stub)

    def joint_stub(self, joint_seq: int | None) -> NodeRef | None:
        j = self.get(WdJoint, joint_seq)
        return self.joint_node(j, stub=True) if j is not None else None

    def wps_node(self, wps_rev_seq: int | None, plant_seq: int) -> NodeRef | None:
        rev = self.get(WdWpsRev, wps_rev_seq)
        wps = self.get(WdWps, rev.wps_seq) if rev else None
        if rev is None or wps is None:
            return None
        return self.node("WPS", f"{wps.wps_no}R{rev.rev_no}", plant_seq, label=f"{wps.wps_no} Rev.{rev.rev_no}", state=self.name(rev.status))

    def _base_node(self, j: WdJoint, side: str) -> NodeRef | None:
        kind = self.name(getattr(j, f"base_{side}_kind"))
        seq, no = getattr(j, f"base_{side}_seq"), getattr(j, f"base_{side}_no")
        if not kind or seq is None:
            return None
        if kind == "피스":
            return self.piece_stub(seq) or (self.node("피스", no, j.plant_seq, stub=True) if no else None)
        if kind == "식별표":
            return self.tag_stub(seq) or (self.node("식별표", no, j.plant_seq, stub=True) if no else None)
        return self.prod_lot_stub(seq) or (self.node("생산Lot", no, j.plant_seq, stub=True) if no else None)

    def joint(self, j: WdJoint) -> None:
        if not self._begin("joint", j.joint_seq):
            return
        void = bool(j.is_void)
        jn = self.joint_node(j)
        for side in ("a", "b"):  # 모재
            b = self._base_node(j, side)
            if b is not None:
                self.edge(b, jn, "모재", "계보", "wd_joint", j.joint_seq, side.upper(), attr=side.upper(), void=void, at=j.fitup_at)
        wn = self.wo_stub(j.wo_seq)  # 소속: 이음 → R0 작업지시
        if wn is not None:
            self.edge(jn, wn, "소속", "계보", "wd_joint", j.joint_seq, "wo", void=void)
        wps = self.wps_node(j.wps_rev_seq, j.plant_seq)  # 적용WPS
        if wps is not None:
            self.edge(jn, wps, "적용WPS", "기록", "wd_joint", j.joint_seq, "w0", rev=0, void=void)
        # 용접 패스: 같은 이음·차수·용접사는 간선 하나, 용접재료는 같은 이음·차수·식별표가 하나
        weld_cancel, pass_cancel = self.cd("4522", "취소"), self.cd("4523", "취소")
        groups: dict[tuple, list[WdWeldPass]] = {}
        tag_groups: dict[tuple, list[WdWeldPass]] = {}
        q = (select(WdWeld, WdWeldPass).join(WdWeldPass, WdWeldPass.weld_seq == WdWeld.weld_seq)
             .where(WdWeld.joint_seq == j.joint_seq, WdWeld.status != weld_cancel, WdWeldPass.status != pass_cancel).order_by(WdWeldPass.pass_seq))
        for w, ps in self.s.execute(q):
            groups.setdefault((w.repair_rev, ps.welder_seq, ps.process), []).append(ps)
            if ps.tag_seq:
                tag_groups.setdefault((w.repair_rev, ps.tag_seq), []).append(ps)
        for (rev, welder_seq, process), ps in groups.items():
            wd = self.get(WdWelder, welder_seq)
            if wd is None:
                continue
            first = min(ps, key=lambda x: x.pass_seq)
            sn = self.node("용접사", wd.stamp_no, j.plant_seq, label=wd.stamp_no)
            self.edge(jn, sn, "용접", "기록", "wd_weld_pass", first.pass_seq, wd.stamp_no, rev=rev, attr=self.name(process),
                      at=min(x.start_at for x in ps), at_end=max(x.start_at for x in ps), void=void)
        for (rev, tag_seq), ps in tag_groups.items():
            tn = self.tag_stub(tag_seq)
            if tn is None:
                continue
            first = min(ps, key=lambda x: x.pass_seq)
            self.edge(jn, tn, "용접재료", "기록", "wd_weld_pass", first.pass_seq, str(tag_seq), rev=rev, at=min(x.start_at for x in ps),
                      at_end=max(x.start_at for x in ps), void=void)
        # 보수
        repair_cancel = self.cd("4510", "취소")
        for r in self.s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq).order_by(WdRepair.repair_rev)):
            rv = (r.status == repair_cancel) or void
            rw = self.wo_stub(r.rework_wo_seq)
            if rw is not None:
                self.edge(jn, rw, "보수", "기록", "wd_repair", r.repair_seq, "-", rev=r.repair_rev, at=r.opened_at, void=rv)
            if r.repair_wps_rev_seq and r.repair_wps_rev_seq != j.wps_rev_seq:
                w2 = self.wps_node(r.repair_wps_rev_seq, j.plant_seq)
                if w2 is not None:
                    self.edge(jn, w2, "적용WPS", "기록", "wd_repair", r.repair_seq, "w", rev=r.repair_rev, void=rv)
        # PWHT: 이음의 차지 + 국부 장입 행
        charges = {j.pwht_charge_seq: j.pwht_done_at} if j.pwht_charge_seq else {}
        for it in self.s.scalars(select(HtChargeItem).where(HtChargeItem.joint_seq == j.joint_seq)):
            charges.setdefault(it.charge_seq, it.loaded_at)
        for charge_seq, at in charges.items():
            ch = self.get(HtCharge, charge_seq)
            if ch is None:
                continue
            cn = self.charge_node(ch)
            self.edge(jn, cn, "PWHT", "기록", "ht_charge", charge_seq, str(j.joint_seq), at=at, void=void)
        self.sweep(jn, ("모재", "소속", "적용WPS", "용접", "용접재료", "보수", "PWHT"), ("wd_joint", "wd_weld_pass", "wd_repair", "ht_charge"))

    def charge_node(self, c: HtCharge, *, stub: bool = False) -> NodeRef:
        return self.node("PWHT차지", c.charge_no, c.plant_seq, ref_table="ht_charge", ref_seq=c.charge_seq, label=c.charge_no, state=self.name(c.status),
                         grade=c.sec_grade, src_updated_at=c.updated_at, stub=stub)

    def charge(self, c: HtCharge) -> None:
        if not self._begin("charge", c.charge_seq):
            return
        cn = self.charge_node(c)
        items = list(self.s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == c.charge_seq).order_by(HtChargeItem.line_no)))
        for it in items:
            if it.joint_seq:
                j = self.get(WdJoint, it.joint_seq)
                if j is not None:
                    self.joint(j)
            else:  # 이음 행이 없는 노내전체 장입: 작업지시 → 차지
                wn = self.wo_stub(it.wo_seq)
                if wn is not None:
                    self.edge(wn, cn, "PWHT", "기록", "ht_charge_item", it.ci_seq, "-", at=it.loaded_at)

    # ---------------------------------------------------------------- 05 검사·부적합 (7.1절 12·13행)
    def insp(self, i: QiInsp) -> None:
        if not self._begin("insp", i.insp_seq):
            return
        st = self.name(i.status)
        judge = self.name(i.judge)
        state = judge if (judge and st == "확정") else st
        void = st == "취소"
        n = self.node("검사", i.insp_no, i.plant_seq, ref_table="qi_insp", ref_seq=i.insp_seq, pjt_no=i.pjt_no, unit_no=i.unit_no, label=i.insp_no,
                      state=state, grade=i.sec_grade, src_updated_at=i.updated_at, void=void)
        wn = self.wo_stub(i.wo_seq)
        if wn is not None:
            self.edge(wn, n, "검사", "기록", "qi_insp", i.insp_seq, "wo", rev=i.repair_rev, at=i.insp_date, attr=judge, void=void)
        for r in self.s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq)):
            jn = self.joint_stub(r.joint_seq)
            if jn is None:
                continue
            self.edge(jn, n, "검사", "기록", "qi_nde_joint", i.insp_seq, f"{r.joint_seq}r{r.repair_rev}", rev=r.repair_rev, at=r.shot_at or i.insp_date,
                      attr=self.name(r.judge), void=void)
        self.sweep(n, ("검사",), ("qi_insp", "qi_nde_joint"))

    def ncr(self, n: NcNcr) -> None:
        if not n.ncr_no:  # 초안은 만들지 않는다
            return
        if not self._begin("ncr", n.ncr_seq):
            return
        st = self.name(n.status)
        node = self.node("부적합", n.ncr_no, n.plant_seq, ref_table="nc_ncr", ref_seq=n.ncr_seq, pjt_no=n.pjt_no, unit_no=n.unit_no, label=n.ncr_no,
                         state=st, grade=n.sec_grade, src_updated_at=n.updated_at)
        wn = self.wo_stub(n.wo_seq)
        if wn is not None:
            self.edge(wn, node, "부적합", "기록", "nc_ncr", n.ncr_seq, "wo", at=n.issue_date)
        for t in self.s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq).order_by(NcNcrTarget.serl)):
            tn = self._target_node(t, n.plant_seq)
            if tn is not None:
                self.edge(tn, node, "부적합", "기록", "nc_ncr_target", n.ncr_seq, f"t{t.serl}", rev=t.defect_rev, at=n.issue_date)
        self.sweep(node, ("부적합",), ("nc_ncr", "nc_ncr_target"))

    def _target_node(self, t: NcNcrTarget, plant_seq: int) -> NodeRef | None:
        if t.joint_seq:
            return self.joint_stub(t.joint_seq)
        if t.piece_seq:
            return self.piece_stub(t.piece_seq)
        if t.tag_seq:
            return self.tag_stub(t.tag_seq)
        if t.prod_lot_seq:
            return self.prod_lot_stub(t.prod_lot_seq)
        if t.charge_seq:
            c = self.get(HtCharge, t.charge_seq)
            return self.charge_node(c, stub=True) if c is not None else None
        return None  # 품목 대상은 계보 마디가 아니다


def _unit_tag(unit_no: str | None) -> str:
    """호기번호 끝 두 자리 → "[2호기] "(7.20절 견본 표시). 끝 두 자리가 숫자가 아니면 빈 글."""
    if unit_no and len(unit_no) >= 2 and unit_no[-2:].isdigit() and "-" in unit_no:
        return f"[{int(unit_no[-2:])}호기] "
    return ""


# ================================================================ 원천 대응 (7.1절 표의 "바뀐 행을 찾는 테이블")

@dataclass
class Spec:
    table: str
    owner: str
    model: Any
    key: str
    handle: Callable[[Indexer, Any], None]


def _h_pass(ix: Indexer, p: WdWeldPass) -> None:
    w = ix.get(WdWeld, p.weld_seq)
    j = ix.get(WdJoint, w.joint_seq) if w else None
    if j is not None:
        ix.joint(j)


def _h_repair(ix: Indexer, r: WdRepair) -> None:
    j = ix.get(WdJoint, r.joint_seq)
    if j is not None:
        ix.joint(j)


def _h_item(ix: Indexer, it: HtChargeItem) -> None:
    c = ix.get(HtCharge, it.charge_seq)
    if c is not None:
        ix.charge(c)


def _h_cut(ix: Indexer, c: MtCut) -> None:
    for p in ix.s.scalars(select(MtPiece).where(MtPiece.cut_seq == c.cut_seq)):
        ix.piece(p)


def _h_nde(ix: Indexer, r: QiNdeJoint) -> None:
    i = ix.get(QiInsp, r.insp_seq)
    if i is not None:
        ix.insp(i)


def _h_target(ix: Indexer, t: NcNcrTarget) -> None:
    n = ix.get(NcNcr, t.ncr_seq)
    if n is not None:
        ix.ncr(n)


SPECS: list[Spec] = [
    Spec("wo_plan", "02", WoPlan, "plan_seq", lambda ix, r: ix.plan(r)),
    Spec("wo_workorder", "02", WoWorkorder, "wo_seq", lambda ix, r: ix.workorder(r)),
    Spec("mt_issue", "03", MtIssue, "issue_seq", lambda ix, r: ix.issue(r)),
    Spec("mt_idtag", "03", MtIdtag, "tag_seq", lambda ix, r: ix.tag(r)),
    Spec("mt_piece", "03", MtPiece, "piece_seq", lambda ix, r: ix.piece(r)),
    Spec("mt_cut", "03", MtCut, "cut_seq", _h_cut),
    Spec("mt_prod_lot", "03", MtProdLot, "prod_lot_seq", lambda ix, r: ix.prod_lot(r)),
    Spec("mt_input", "03", MtInput, "input_seq", lambda ix, r: ix.input(r)),
    Spec("wd_joint", "04", WdJoint, "joint_seq", lambda ix, r: ix.joint(r)),
    Spec("wd_weld_pass", "04", WdWeldPass, "pass_seq", _h_pass),
    Spec("wd_repair", "04", WdRepair, "repair_seq", _h_repair),
    Spec("ht_charge", "04", HtCharge, "charge_seq", lambda ix, r: ix.charge(r)),
    Spec("ht_charge_item", "04", HtChargeItem, "ci_seq", _h_item),
    Spec("qi_insp", "05", QiInsp, "insp_seq", lambda ix, r: ix.insp(r)),
    Spec("qi_nde_joint", "05", QiNdeJoint, "insp_seq", _h_nde),
    Spec("nc_ncr", "05", NcNcr, "ncr_seq", lambda ix, r: ix.ncr(r)),
    Spec("nc_ncr_target", "05", NcNcrTarget, "ncr_seq", _h_target),
]
SPEC_BY = {sp.table: sp for sp in SPECS}
EPOCH = datetime(2000, 1, 1)


# ================================================================ 실행 기록

def _new_run(s: Session, kind: str, scope_kind: str, scope_key: str | None, *, run_by: int | None = None, job_run_seq: int | None = None) -> TrIndexRun:
    r = TrIndexRun(run_kind=code("6504", kind, session=s), scope_kind=scope_kind, scope_key=scope_key, started_at=clock.now(), result=code("1519", "성공", session=s),
                   job_run_seq=job_run_seq, run_by=run_by)
    s.add(r)
    s.flush()
    return r


def _finish(s: Session, run: TrIndexRun, ix: Indexer | None, *, warnings: list[str] | None = None, errors: int = 0, found: int = 0, resolved: int = 0,
            keep_empty: bool = False) -> TrIndexRun | None:
    run.ended_at = clock.now()
    if ix is not None:
        run.node_upserts, run.edge_upserts, run.edge_voids = ix.stat["nodes"], ix.stat["edges"], ix.stat["voids"]
    run.diff_found, run.diff_resolved = found, resolved
    msg = "; ".join(warnings or [])
    run.message = msg[:1000] or None
    run.result = code("1519", "실패" if errors and not (ix and (ix.stat["nodes"] or ix.stat["edges"])) else ("경고" if (warnings or errors) else "성공"), session=s)
    empty = not (run.node_upserts or run.edge_upserts or run.edge_voids or found or resolved or msg) and run.run_kind == code("6504", "증분", session=s)
    if empty and not keep_empty:  # 7.2절 6번: 빈 줄을 남기지 않는다
        s.delete(run)
        s.flush()
        return None
    s.flush()
    return run


# ================================================================ 증분 (7.2절)

LAG_NEVER = 100_000  # 한 번도 성공하지 못한 원천의 지연(분)


def source_lag(st: TrSyncState | None, now: datetime) -> int:
    """원천의 워터마크 지연(분, 7.2절 7번·7.19절). 저장한 값(한 번에 다 못 읽었거나 실패한 원천의 지연)과 "마지막 성공 실행 이후 지난 시간" 중 큰 것.
    변경이 없는 원천은 실행이 돌 때마다 `last_run_at`이 오늘로 오므로 0에 가깝고, 원천이 계속 실패하거나 작업이 멈추면 `last_run_at`이 서 있어 커진다."""
    if st is None:
        return 0
    idle = int((now - st.last_run_at).total_seconds() // 60) if st.last_run_at else 0
    return max(int(st.lag_min or 0), idle, 0)


def _mark_failed(s: Session, sp: "Spec", now: datetime) -> int:
    """원천 처리가 예외로 끝났다: 저장점이 되돌아가 `last_run_at`·`lag_min`도 사라졌으므로 마지막 성공 이후의 시간을 지연으로 남긴다."""
    st = s.get(TrSyncState, sp.table)
    if st is None:
        st = TrSyncState(src_table=sp.table, owner_doc=sp.owner, last_updated_at=EPOCH, last_key=0, last_rows=0, lag_min=LAG_NEVER)
        s.add(st)
    else:
        st.lag_min = max(int(st.lag_min or 0), source_lag(st, now), 1)
    s.flush()
    return int(st.lag_min)


def lag_check(s: Session, now: datetime | None = None) -> list[tuple[str, int]]:
    """지금 기준 지연이 있는 원천 `[(표, 분)]`. 증분 작업이 멈춘 경우도 잡는다(`RP.DAILY`가 부른다)."""
    now = now or clock.now()
    out = []
    for sp in SPECS:
        m = source_lag(s.get(TrSyncState, sp.table), now)
        if m:
            out.append((sp.table, m))
    return out


def sync_once(s: Session, *, run_by: int | None = None, job_run_seq: int | None = None, only: Iterable[str] | None = None) -> dict:
    """원천을 7.1절 순서(02 → 03 → 04 → 05)로 한 번씩 돈다. 원천마다 한 저장점(한 트랜잭션)이고 한 원천이 실패해도 다음 원천으로 간다.

    반환: `{run_seq, nodes, edges, voids, rows, truncated(더 읽을 행이 남은 원천 표), warnings[], errors, lag[(표, 분)]}`."""
    batch = env_int("tr.sync_batch_rows", 5000, session=s)
    now = clock.now()
    run = _new_run(s, "증분", "원천", None, run_by=run_by, job_run_seq=job_run_seq)
    ix = Indexer(s, run.run_seq)
    warnings: list[str] = []
    rows_total, errors, truncated, lag = 0, 0, [], []
    wanted = set(only) if only else None
    for sp in SPECS:
        if wanted is not None and sp.table not in wanted:
            continue
        try:
            with s.begin_nested():
                st = s.get(TrSyncState, sp.table)
                col, key = sp.model.updated_at, getattr(sp.model, sp.key)
                if st is not None and st.last_updated_at > now:  # 시계가 뒤로 갔다(시연 기준일을 바꿔 켠 경우): 워터마크가 미래에 남으면 새 행을 영영 못 읽는다
                    st.last_updated_at, st.last_key = now, 0
                rows: list = []
                if st is not None:
                    # 겹침은 늘 둔다(7.2절 2번): 워터마크 − 2분 ~ 워터마크의 행은 (시각, 키) 순서와 상관없이 다시 읽는다. 따라잡는 중에도 늦게 커밋된 행을 놓치지 않는다
                    beyond = or_(col > st.last_updated_at, and_(col == st.last_updated_at, key > st.last_key))
                    rows += list(s.scalars(select(sp.model).where(col >= st.last_updated_at - timedelta(minutes=OVERLAP_MIN), ~beyond)
                                           .order_by(col, key).limit(batch)))
                    q = select(sp.model).where(beyond)
                else:
                    q = select(sp.model)
                new = list(s.scalars(q.order_by(col, key).limit(batch)))  # 워터마크 뒤의 새 행: 이 묶음만큼 워터마크를 옮긴다
                rows += new
                for r in rows:
                    sp.handle(ix, r)
                if st is None:
                    st = TrSyncState(src_table=sp.table, owner_doc=sp.owner, last_updated_at=EPOCH, last_key=0, last_rows=0, lag_min=0)
                    s.add(st)
                if new:
                    last = new[-1]
                    st.last_updated_at, st.last_key = last.updated_at, int(getattr(last, sp.key))
                full = len(new) >= batch
                st.last_rows = len(rows)
                st.last_run_at = now
                st.lag_min = int((now - st.last_updated_at).total_seconds() // 60) if full else 0
                rows_total += len(rows)
                if full:
                    truncated.append(sp.table)
                if st.lag_min:
                    lag.append((sp.table, st.lag_min))
                s.flush()
        except Exception as e:  # noqa: BLE001 — 한 원천의 실패가 다음 원천을 막지 않는다
            errors += 1
            ix._done.clear()
            ix._node_cache.clear()
            ix._misc.clear()
            warnings.append(f"{sp.table}: {type(e).__name__}: {e}"[:200])
            log.warning("TR.INDEX.SYNC %s 실패", sp.table, exc_info=True)
            lag.append((sp.table, _mark_failed(s, sp, now)))
    saved = _finish(s, run, ix, warnings=warnings, errors=errors)
    return {"run_seq": saved.run_seq if saved else None, "nodes": ix.stat["nodes"], "edges": ix.stat["edges"], "voids": ix.stat["voids"],
            "rows": rows_total, "truncated": truncated, "warnings": warnings, "errors": errors, "lag": lag}


def sync_drain(s: Session, *, max_loops: int = 200, **kw) -> dict:
    """더 읽을 행이 없을 때까지 증분을 되풀이한다. 합계를 돌려준다."""
    tot = {"nodes": 0, "edges": 0, "voids": 0, "rows": 0, "warnings": [], "errors": 0, "loops": 0}
    for _ in range(max_loops):
        r = sync_once(s, **kw)
        tot["loops"] += 1
        for k in ("nodes", "edges", "voids", "rows", "errors"):
            tot[k] += r[k]
        tot["warnings"] += r["warnings"]
        if not r["truncated"]:
            break
    return tot


# ================================================================ 범위의 원본 행 (재색인·대조)

def scope_plans(s: Session, scope_kind: str, scope_key: str | None, plant_seq: int | None = None) -> list[WoPlan]:
    q = select(WoPlan)
    if scope_kind == "호기":
        q = q.where(WoPlan.unit_no == scope_key)
    elif scope_kind == "프로젝트":
        q = q.where(WoPlan.pjt_no == scope_key)
    elif scope_kind != "전체":
        raise ValueError(f"재색인 범위를 알 수 없습니다: {scope_kind}")
    if plant_seq is not None:
        q = q.where(WoPlan.plant_seq == plant_seq)
    return list(s.scalars(q.order_by(WoPlan.plan_seq)))


def scope_rows(s: Session, plans: list[WoPlan]) -> dict[str, list]:
    """범위(생산계획들)에 든 원본 행. 표 이름 → 행 목록. 마디·간선을 만들 순서(7.1절)대로 처리하도록 `SPECS` 순으로 꺼낸다."""
    out: dict[str, dict] = {sp.table: {} for sp in SPECS}
    plan_seqs = [p.plan_seq for p in plans]
    units = {(p.plant_seq, p.unit_no) for p in plans if p.unit_no}

    def add(table: str, rows) -> list:
        got = []
        for r in rows:
            k = getattr(r, SPEC_BY[table].key)
            if k not in out[table]:
                out[table][k] = r
                got.append(r)
        return got

    add("wo_plan", plans)
    wos: list[WoWorkorder] = []
    lots: list[MtProdLot] = []
    for ch in _chunks(plan_seqs):
        wos += add("wo_workorder", s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq.in_(ch))))
        lots += add("mt_prod_lot", s.scalars(select(MtProdLot).where(MtProdLot.plan_seq.in_(ch))))
    wo_seqs = [w.wo_seq for w in wos]
    inputs: list[MtInput] = []
    joints: list[WdJoint] = []
    insps: list[QiInsp] = []
    for ch in _chunks(wo_seqs):
        inputs += add("mt_input", s.scalars(select(MtInput).where(MtInput.wo_seq.in_(ch))))
        joints += add("wd_joint", s.scalars(select(WdJoint).where(WdJoint.wo_seq.in_(ch))))
        insps += add("qi_insp", s.scalars(select(QiInsp).where(QiInsp.wo_seq.in_(ch))))
    for plant, unit in units:
        joints += add("wd_joint", s.scalars(select(WdJoint).where(WdJoint.plant_seq == plant, WdJoint.unit_no == unit)))
    for ch in _chunks(plan_seqs):
        insps += add("qi_insp", s.scalars(select(QiInsp).where(QiInsp.plan_seq.in_(ch))))
    # 자재 쪽: 투입·이음 모재가 가리키는 피스·식별표·생산 Lot과 그 위(원 피스 사슬, 식별표, 출고 통지)
    piece_seqs: set[int] = {i.piece_seq for i in inputs if i.piece_seq}
    tag_seqs: set[int] = {i.tag_seq for i in inputs if i.tag_seq}
    lot_seqs: set[int] = {i.prod_lot_seq for i in inputs if i.prod_lot_seq}
    for j in joints:
        for side in ("a", "b"):
            kind, seq = code_name(getattr(j, f"base_{side}_kind"), session=s), getattr(j, f"base_{side}_seq")
            if seq is None:
                continue
            {"피스": piece_seqs, "식별표": tag_seqs, "생산Lot": lot_seqs}.get(kind, set()).add(seq)
    for ps in joints:
        for ps_ in s.scalars(select(WdWeldPass.tag_seq).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq)
                             .where(WdWeld.joint_seq == ps.joint_seq, WdWeldPass.tag_seq.is_not(None))):
            tag_seqs.add(ps_)
    for t in s.scalars(select(MtIdtag).where(or_(*[and_(MtIdtag.plant_seq == pl, MtIdtag.unit_no == un) for pl, un in units]))) if units else []:
        tag_seqs.add(t.tag_seq)
    seen_pieces: set[int] = set()
    frontier = set(piece_seqs)
    while frontier:
        seen_pieces |= frontier
        rows = add("mt_piece", s.scalars(select(MtPiece).where(MtPiece.piece_seq.in_(list(frontier)))))
        frontier = set()
        for p in rows:
            tag_seqs.add(p.tag_seq)
            if p.parent_piece_seq and p.parent_piece_seq not in seen_pieces:
                frontier.add(p.parent_piece_seq)
    # 그 호기의 식별표(그 호기로 투입·이음 모재가 된 식별표, 호기가 적힌 식별표)에서 자른 피스 전부와 호기가 적힌 피스: 쓰지 않은 잔재 피스도 호기의 것이다
    # (03은 절단 때 피스에 `unit_no = 식별표.unit_no`를 넣는다). 빠뜨리면 재색인이 그 피스의 마디·절단 간선을 낡은 것으로 지운다
    cut_seqs: set[int] = set()
    extra: list[MtPiece] = []
    for ch in _chunks(tag_seqs):
        extra += add("mt_piece", s.scalars(select(MtPiece).where(MtPiece.tag_seq.in_(ch))))
    for plant, unit in units:
        extra += add("mt_piece", s.scalars(select(MtPiece).where(MtPiece.plant_seq == plant, MtPiece.unit_no == unit)))
    for p in extra:
        tag_seqs.add(p.tag_seq)
    for p in out["mt_piece"].values():
        if p.cut_seq:
            cut_seqs.add(p.cut_seq)
    for ch in _chunks(cut_seqs):
        add("mt_cut", s.scalars(select(MtCut).where(MtCut.cut_seq.in_(ch))))
    tags = add("mt_idtag", s.scalars(select(MtIdtag).where(MtIdtag.tag_seq.in_(list(tag_seqs))))) if tag_seqs else []
    for t in tags:
        iss = s.get(MtIssue, t.issue_seq)
        if iss is not None:
            add("mt_issue", [iss])
    if lot_seqs:
        add("mt_prod_lot", s.scalars(select(MtProdLot).where(MtProdLot.prod_lot_seq.in_(list(lot_seqs)))))
    # 이음의 패스·보수·차지
    charge_seqs: set[int] = set()
    for ch in _chunks([j.joint_seq for j in joints]):
        for w in s.scalars(select(WdWeld).where(WdWeld.joint_seq.in_(ch))):
            add("wd_weld_pass", s.scalars(select(WdWeldPass).where(WdWeldPass.weld_seq == w.weld_seq)))
        add("wd_repair", s.scalars(select(WdRepair).where(WdRepair.joint_seq.in_(ch))))
        for it in add("ht_charge_item", s.scalars(select(HtChargeItem).where(HtChargeItem.joint_seq.in_(ch)))):
            charge_seqs.add(it.charge_seq)
    charge_seqs |= {j.pwht_charge_seq for j in joints if j.pwht_charge_seq}
    for ch in _chunks(wo_seqs):
        for it in add("ht_charge_item", s.scalars(select(HtChargeItem).where(HtChargeItem.wo_seq.in_(ch)))):
            charge_seqs.add(it.charge_seq)
    if charge_seqs:
        add("ht_charge", s.scalars(select(HtCharge).where(HtCharge.charge_seq.in_(list(charge_seqs)))))
    for i in insps:
        add("qi_nde_joint", s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq)))
    # 부적합: 결함 작업지시가 범위에 있거나 호기번호가 같거나 대상이 범위의 이음인 것
    ncrs: dict[int, NcNcr] = {}
    for ch in _chunks(wo_seqs):
        for n in s.scalars(select(NcNcr).where(NcNcr.wo_seq.in_(ch))):
            ncrs[n.ncr_seq] = n
    for plant, unit in units:
        for n in s.scalars(select(NcNcr).where(NcNcr.plant_seq == plant, NcNcr.unit_no == unit)):
            ncrs[n.ncr_seq] = n
    jseqs = [j.joint_seq for j in joints]
    for ch in _chunks(jseqs):
        for t in s.scalars(select(NcNcrTarget).where(NcNcrTarget.joint_seq.in_(ch))):
            n = s.get(NcNcr, t.ncr_seq)
            if n is not None:
                ncrs[n.ncr_seq] = n
    add("nc_ncr", ncrs.values())
    for n in ncrs.values():
        add("nc_ncr_target", s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)))
    return {t: list(d.values()) for t, d in out.items()}


def _run_rows(ix: Indexer, rows: dict[str, list]) -> None:
    for sp in SPECS:
        for r in rows.get(sp.table, ()):
            sp.handle(ix, r)


def _scope_keys(rows: dict[str, list]) -> dict[str, set[int]]:
    """간선의 원천 키가 될 수 있는 `(표 → 키 집합)`. 간선이 `src_table`을 원천 표와 다르게 적은 곳(`nc_ncr_target`·`qi_nde_joint`는 부모 키)을 맞춘다."""
    keys: dict[str, set[int]] = {}
    for sp in SPECS:
        keys.setdefault(sp.table, set()).update(int(getattr(r, sp.key)) for r in rows.get(sp.table, ()))
    return keys


# ================================================================ 재색인 (7.3절)

def reindex(s: Session, scope_kind: str, scope_key: str | None = None, *, plant_seq: int | None = None, run_kind: str = "재색인",
            run_by: int | None = None, job_run_seq: int | None = None) -> dict:
    """호기·프로젝트·전체를 원본에서 다시 만든다. 이번에 만들지 않은(원본에서 사라진) 간선은 지우고, 마디는 간선이 남아 있으면 무효로 두고 아니면 지운다.

    `전체`는 색인을 모두 비우고 워터마크를 처음으로 돌린 뒤 증분을 끝까지 돈다. 호기·프로젝트는 호기 하나(프로젝트는 호기별)씩 한 저장점으로 한다(5.6절 규칙 ①)."""
    plans: list[WoPlan] = []
    if scope_kind != "전체":
        plans = scope_plans(s, scope_kind, scope_key, plant_seq)
        if not plans:  # 없는 호기·프로젝트를 "성공(마디 0)"로 두지 않는다
            raise ValueError(f"{scope_kind} {scope_key}에 해당하는 생산계획이 없습니다. 번호와 공장을 확인하십시오.")
    run = _new_run(s, run_kind, scope_kind, scope_key, run_by=run_by, job_run_seq=job_run_seq)
    if scope_kind == "전체":
        s.execute(delete(TrEdge))
        s.execute(delete(TrNode))
        s.execute(delete(TrSyncState))
        s.flush()
        s.expire_all()
        tot = sync_drain(s, run_by=run_by)
        run.node_upserts, run.edge_upserts, run.edge_voids = tot["nodes"], tot["edges"], tot["voids"]
        run.ended_at = clock.now()
        run.message = ("; ".join(tot["warnings"]) or None)
        run.result = code("1519", "경고" if tot["warnings"] else "성공", session=s)
        s.flush()
        return {"run_seq": run.run_seq, "units": 0, **{k: tot[k] for k in ("nodes", "edges", "voids")}, "warnings": tot["warnings"]}
    groups: list[list[WoPlan]] = []
    if scope_kind == "프로젝트":  # 호기별로 나눠 한 번에 한 호기씩 저장점(5.6절 규칙 ①)
        by: dict[tuple, list[WoPlan]] = {}
        for p in plans:
            by.setdefault((p.plant_seq, p.unit_no), []).append(p)
        groups = list(by.values())
    elif plans:
        groups = [plans]
    ix = Indexer(s, run.run_seq)
    warnings: list[str] = []
    for g in groups:
        try:
            with s.begin_nested():
                ix.touched_nodes.clear()
                ix.touched_edges.clear()
                ix._done.clear()
                rows = scope_rows(s, g)
                _run_rows(ix, rows)
                _sweep_stale(s, ix, rows, g)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"{g[0].unit_no or g[0].pjt_no}: {type(e).__name__}: {e}"[:200])
            log.warning("재색인 실패", exc_info=True)
    _finish(s, run, ix, warnings=warnings, errors=len(warnings), keep_empty=True)
    return {"run_seq": run.run_seq, "units": len(groups), "nodes": ix.stat["nodes"], "edges": ix.stat["edges"], "voids": ix.stat["voids"], "warnings": warnings}


def _sweep_stale(s: Session, ix: Indexer, rows: dict[str, list], plans: list[WoPlan]) -> None:
    """이번에 만들지 않은 범위의 간선·마디를 정리한다(원본에서 지워졌거나 규칙이 바뀐 것)."""
    keys = _scope_keys(rows)
    stale_edges: list[TrEdge] = []
    for table, seqs in keys.items():
        tbls = {table, *({"nc_ncr_target"} if table == "nc_ncr" else set()), *({"qi_nde_joint"} if table == "qi_insp" else set())}
        for ch in _chunks(seqs):
            for e in s.scalars(select(TrEdge).where(TrEdge.src_table.in_(tbls), TrEdge.src_seq.in_(ch))):
                if e.edge_seq not in ix.touched_edges:
                    stale_edges.append(e)
    # 이음·작업지시·검사·부적합·생산계획 마디에 닿은 간선은 이 범위의 원본이 만든 것이다: 이번에 만들지 않았으면 원천 키와 상관없이 낡은 것이다.
    # 단 **범위 밖 호기의 마디**(한 PWHT 차지에 다른 호기의 이음이 함께 장입돼 건드려진 이음 등)는 그 호기의 원천이 만든 간선(검사·부적합 …)을 가지므로
    # 이 범위가 지울 수 없다: 범위의 호기 마디와 호기가 없는 마디만 본다(7.3절 "다른 호기와 이어진 마디는 … 간선만 다시 만든다")
    own = [code("6501", n, session=s) for n in ("이음", "작업지시", "검사", "부적합", "생산계획")]
    scope_units = {p.unit_no for p in plans if p.unit_no}
    unit_ok = or_(TrNode.unit_no.is_(None), TrNode.unit_no.in_(scope_units)) if scope_units else TrNode.unit_no.is_(None)
    for ch in _chunks(ix.touched_nodes):
        own_seqs = list(s.scalars(select(TrNode.node_seq).where(TrNode.node_seq.in_(ch), TrNode.node_kind.in_(own), unit_ok)))
        for ch2 in _chunks(own_seqs):
            for e in s.scalars(select(TrEdge).where(or_(TrEdge.from_node.in_(ch2), TrEdge.to_node.in_(ch2)))):
                if e.edge_seq not in ix.touched_edges:
                    stale_edges.append(e)
    for e in {e.edge_seq: e for e in stale_edges}.values():
        s.delete(e)
        ix.stat["edges"] += 1
    s.flush()
    units = {p.unit_no for p in plans if p.unit_no}
    if units:
        for n in s.scalars(select(TrNode).where(TrNode.unit_no.in_(units), TrNode.ref_table.is_not(None), TrNode.ref_seq.is_not(None))):
            if n.node_seq in ix.touched_nodes:
                continue
            for e in s.scalars(select(TrEdge).where(or_(TrEdge.from_node == n.node_seq, TrEdge.to_node == n.node_seq))):
                if e.edge_seq not in ix.touched_edges:
                    s.delete(e)
            s.flush()
            left = s.scalar(select(func.count()).select_from(TrEdge).where(or_(TrEdge.from_node == n.node_seq, TrEdge.to_node == n.node_seq)))
            if left:
                n.is_void = True
            else:
                s.delete(n)
            ix.stat["nodes"] += 1
    s.flush()


# ================================================================ 매일 대조 (7.3절)

def changed_units(s: Session, day: date) -> set[tuple[int, str]]:
    """기준일에 원천 행이 바뀐 호기 `(공장, 호기번호)`. 7.1절의 원천 표 전부를 본다(호기 칸이 없는 표는 이음·차지·절단 등을 거쳐 호기를 찾는다)."""
    lo, hi = datetime.combine(day, time(0, 0)), datetime.combine(day + timedelta(days=1), time(0, 0))
    out: set[tuple[int, str]] = set()

    def hit(model, *cols, joins=()):
        q = select(*cols).select_from(model)
        for target, on in joins:
            q = q.join(target, on)
        for pl, un in s.execute(q.where(model.updated_at >= lo, model.updated_at < hi, cols[1].is_not(None)).distinct()):
            out.add((pl, un))

    for model in (WoPlan, WoWorkorder, WdJoint, MtInput, MtIdtag, MtPiece, MtIssue, QiInsp, NcNcr):  # 공장·호기 칸이 있는 원천
        hit(model, model.plant_seq, model.unit_no)
    hit(MtProdLot, WoPlan.plant_seq, WoPlan.unit_no, joins=[(WoPlan, WoPlan.plan_seq == MtProdLot.plan_seq)])
    hit(MtCut, MtPiece.plant_seq, MtPiece.unit_no, joins=[(MtPiece, MtPiece.cut_seq == MtCut.cut_seq)])
    # 아래는 바뀐 행 자체가 아니라 그 표의 변경 시각으로 호기를 찾는다(`hit`의 `model`이 날짜를 정한다)
    hit(WdWeldPass, WdJoint.plant_seq, WdJoint.unit_no, joins=[(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq), (WdJoint, WdJoint.joint_seq == WdWeld.joint_seq)])
    hit(WdRepair, WdJoint.plant_seq, WdJoint.unit_no, joins=[(WdJoint, WdJoint.joint_seq == WdRepair.joint_seq)])
    hit(HtCharge, HtCharge.plant_seq, HtChargeItem.unit_no, joins=[(HtChargeItem, HtChargeItem.charge_seq == HtCharge.charge_seq)])
    hit(HtChargeItem, HtCharge.plant_seq, HtChargeItem.unit_no, joins=[(HtCharge, HtCharge.charge_seq == HtChargeItem.charge_seq)])
    hit(QiNdeJoint, WdJoint.plant_seq, WdJoint.unit_no, joins=[(WdJoint, WdJoint.joint_seq == QiNdeJoint.joint_seq)])  # 검사의 호기 칸이 비어도 이음의 호기로 찾는다
    hit(NcNcrTarget, NcNcr.plant_seq, NcNcr.unit_no, joins=[(NcNcr, NcNcr.ncr_seq == NcNcrTarget.ncr_seq)])
    return out


def _compare(s: Session, plans: list[WoPlan], rows: dict[str, list], run_seq: int) -> list[dict]:
    """범위의 원본 행(앵커)마다 **원본 처리**(`wo_get`·`mt_tag_get`·`joint_lineage`·`insp_get`·`ncr_get` …)로 다시 읽은 관계와 색인을 견주어 차이 목록을 돌려준다
    (저장하지 않는다). `Indexer`를 부르지 않으므로 색인 규칙이 틀려도 차이로 잡힌다(`origin_services` 머리말, 7.3절 2번)."""
    unit = plans[0].unit_no if plans else None
    diffs = origin_services.compare_rows(s, rows)
    for d in diffs:
        d["unit_no"] = unit
    return diffs


def compare_unit(s: Session, plant_seq: int, unit_no: str) -> list[dict]:
    plans = scope_plans(s, "호기", unit_no, plant_seq)
    if not plans:
        return []
    return _compare(s, plans, scope_rows(s, plans), 0)


def daily_check(s: Session, base_date: date, *, job_run_seq: int | None = None, extra_units: Iterable[tuple[int, str]] = ()) -> dict:
    """7.3절 표. 대상 호기 = 기준일에 원천 행이 바뀐 호기 ∪ `extra_units`(데이터북이 `조립중`·`개정중`인 호기). 반환 `{units, found, resolved, reindexed, orphans}`."""
    run = _new_run(s, "매일점검", "전체", None, job_run_seq=job_run_seq)
    open_cd, solved_cd = code("6506", "열림", session=s), code("6506", "해소", session=s)
    targets = sorted(changed_units(s, base_date) | set(extra_units))
    found = resolved = reindexed = 0
    reindex_warnings: list[str] = []
    bad: list[tuple[int, str]] = []
    now = clock.now()
    for plant, unit in targets:
        diffs = compare_unit(s, plant, unit)
        if diffs:
            bad.append((plant, unit))
        for d in diffs:
            dup = s.scalars(select(TrDiff).where(TrDiff.status == open_cd, TrDiff.diff_kind == code("6505", d["diff_kind"], session=s),
                                                 TrDiff.src_table == d["src_table"], TrDiff.src_seq == d["src_seq"], TrDiff.unit_no == unit)).first()
            if dup is None:
                s.add(TrDiff(run_seq=run.run_seq, diff_kind=code("6505", d["diff_kind"], session=s), src_table=d["src_table"], src_seq=d["src_seq"],
                             node_seq=d["node_seq"], edge_seq=d["edge_seq"], unit_no=unit, detail=d["detail"][:500], status=open_cd, found_at=now))
                found += 1
    s.flush()
    # 3: 원본이 지워진 마디(행 삭제는 updated_at으로 잡히지 않는다)
    orphans = _orphans(s)
    for n in orphans:
        d = TrDiff(run_seq=run.run_seq, diff_kind=code("6505", "원본없음", session=s), src_table=n.ref_table, src_seq=n.ref_seq, node_seq=n.node_seq,
                   unit_no=n.unit_no, detail=f"마디 {n.node_key} 색인에 있으나 원본 행({n.ref_table} {n.ref_seq})이 없음"[:500], status=open_cd, found_at=now)
        dup = s.scalars(select(TrDiff).where(TrDiff.status == open_cd, TrDiff.diff_kind == d.diff_kind, TrDiff.src_table == d.src_table,
                                             TrDiff.src_seq == d.src_seq)).first()
        if dup is None:
            s.add(d)
            found += 1
        if n.unit_no and (n.plant_seq, n.unit_no) not in bad:
            bad.append((n.plant_seq, n.unit_no))
    for e, unit, plant in _orphan_edges(s):  # 3의 간선 쪽: 자식 행만 지워져 마디(`ref_seq`)도 부모 변경 시각도 남지 않은 것
        dup = s.scalars(select(TrDiff).where(TrDiff.status == open_cd, TrDiff.diff_kind == code("6505", "원본없음", session=s), TrDiff.src_table == e.src_table,
                                             TrDiff.src_seq == e.src_seq, TrDiff.edge_seq == e.edge_seq)).first()
        if dup is None:
            s.add(TrDiff(run_seq=run.run_seq, diff_kind=code("6505", "원본없음", session=s), src_table=e.src_table, src_seq=e.src_seq, edge_seq=e.edge_seq,
                         unit_no=unit, detail=f"간선 {e.src_table} {e.src_seq}({e.src_sub}) 색인에 있으나 원본 행이 없음"[:500], status=open_cd, found_at=now))
            found += 1
        if unit and plant is not None and (plant, unit) not in bad:
            bad.append((plant, unit))
    s.flush()
    # 4: 어긋난 호기를 재색인하고 같은 비교가 맞으면 차이를 해소한다
    for plant, unit in bad:
        try:
            rr = reindex(s, "호기", unit, plant_seq=plant, run_kind="재색인", job_run_seq=job_run_seq)
        except ValueError as e:  # 생산계획이 사라진 호기: 재색인할 범위가 없다
            reindex_warnings.append(str(e))
            continue
        reindex_warnings += rr["warnings"]
        reindexed += 1
        if (not compare_unit(s, plant, unit) and not [n for n in _orphans(s) if n.unit_no == unit]
                and not [x for x in _orphan_edges(s) if x[1] == unit]):
            for d in s.scalars(select(TrDiff).where(TrDiff.status == open_cd, TrDiff.unit_no == unit)):
                d.status, d.resolved_run_seq = solved_cd, run.run_seq
                resolved += 1
    s.flush()
    left = int(s.scalar(select(func.count()).select_from(TrDiff).where(TrDiff.status == open_cd)) or 0)
    warns = ([f"해소되지 않은 차이 {left}건"] if left else []) + reindex_warnings  # 재색인이 낸 경고를 버리지 않는다
    _finish(s, run, None, found=found, resolved=resolved, keep_empty=True, warnings=warns or None)
    return {"run_seq": run.run_seq, "units": len(targets), "found": found, "resolved": resolved, "reindexed": reindexed, "orphans": len(orphans), "open": left,
            "warnings": reindex_warnings}


def recheck_diffs(s: Session, diffs: list[TrDiff]) -> dict:
    """[차이 다시 확인](5.6절): 고른 열린 차이를 호기별로 원본과 다시 비교해, 더는 어긋나지 않는 것은 `해소`로 둔다. 색인은 고치지 않는다(고치려면 [재색인]).
    반환 `{checked, resolved, still}`."""
    open_cd, solved_cd = code("6506", "열림", session=s), code("6506", "해소", session=s)
    run = _new_run(s, "매일점검", "원천", None)
    by_unit: dict[str | None, list[TrDiff]] = {}
    for d in diffs:
        if d.status == open_cd:
            by_unit.setdefault(d.unit_no, []).append(d)
    orphan_keys = {(n.ref_table, n.ref_seq) for n in _orphans(s)} | {(e.src_table, e.src_seq) for e, _u, _p in _orphan_edges(s)}
    checked = resolved = 0
    for unit, ds in by_unit.items():
        plants = {p for (p,) in s.execute(select(WoPlan.plant_seq).where(WoPlan.unit_no == unit).distinct())} if unit else set()
        now_keys: set[tuple] = set()
        for plant in plants:
            now_keys |= {(x["src_table"], x["src_seq"], x["diff_kind"]) for x in compare_unit(s, plant, unit)}
        for d in ds:
            checked += 1
            kind = code_name(d.diff_kind, session=s)
            still = (d.src_table, d.src_seq, kind) in now_keys or (kind == "원본없음" and (d.src_table, d.src_seq) in orphan_keys)
            if not still:
                d.status, d.resolved_run_seq = solved_cd, run.run_seq
                resolved += 1
    s.flush()
    _finish(s, run, None, found=0, resolved=resolved, keep_empty=True)
    return {"checked": checked, "resolved": resolved, "still": checked - resolved}


def _orphans(s: Session) -> list[TrNode]:
    """원본 행이 사라진 마디(`ref_seq`가 있는데 그 표에 행이 없다)."""
    out: list[TrNode] = []
    for sp in SPECS:
        if sp.table in ("mt_cut", "wd_weld_pass", "wd_repair", "ht_charge_item", "qi_nde_joint", "nc_ncr_target"):
            continue
        pk = getattr(sp.model, sp.key)
        q = select(TrNode).where(TrNode.ref_table == sp.table, TrNode.ref_seq.is_not(None), TrNode.is_void == False,  # noqa: E712
                                 ~TrNode.ref_seq.in_(select(pk)))
        out += list(s.scalars(q))
    return out


def _orphan_edges(s: Session) -> list[tuple[TrEdge, str | None, int | None]]:
    """원천 행이 물리 삭제된 간선 `(간선, 호기, 공장)`. 마디(`ref_seq`)가 없는 원천(패스·보수·장입 행·검사 이음별 결과·부적합 대상·PWHT)의 행이 지워지면
    부모(차지·검사·부적합)의 `updated_at`이 안 바뀔 때 마디 쪽 검사(`_orphans`)가 못 찾는다(7.3절 3번의 간선 쪽). 지금 원천에 있는 행을 기준으로 맞춘다."""
    out: list[tuple[TrEdge, str | None, int | None]] = []
    nodes: dict[int, TrNode | None] = {}

    def unit_of(e: TrEdge) -> tuple[str | None, int | None]:
        for q in (e.from_node, e.to_node):
            if q not in nodes:
                nodes[q] = s.get(TrNode, q)
            n = nodes[q]
            if n is not None and n.unit_no:
                return n.unit_no, n.plant_seq
        n = nodes.get(e.from_node)
        return None, (n.plant_seq if n is not None else None)

    def live(table: str) -> list[TrEdge]:
        return list(s.scalars(select(TrEdge).where(TrEdge.src_table == table, TrEdge.is_void == False)))  # noqa: E712

    def keep(e: TrEdge) -> None:
        u, pl = unit_of(e)
        out.append((e, u, pl))

    def parse(sub: str, sep: str | None) -> tuple[int, ...] | None:
        try:
            if sep is None:  # "t3"
                return (int(sub[1:]),)
            a, b = sub.split(sep)
            return int(a), int(b)
        except ValueError:
            return None  # `src_sub`가 10자로 잘렸다면 판정하지 않는다

    for table, model, keycol in (("ht_charge_item", HtChargeItem, HtChargeItem.ci_seq), ("wd_repair", WdRepair, WdRepair.repair_seq),
                                 ("wd_weld_pass", WdWeldPass, WdWeldPass.pass_seq)):
        es = live(table)
        have: set[int] = set()
        for ch in _chunks({e.src_seq for e in es}):
            have |= set(s.scalars(select(keycol).where(keycol.in_(ch))))
        for e in es:
            if e.src_seq not in have:
                keep(e)
    es = live("nc_ncr_target")
    have2: set[tuple[int, int]] = set()
    for ch in _chunks({e.src_seq for e in es}):
        have2 |= {(a, b) for a, b in s.execute(select(NcNcrTarget.ncr_seq, NcNcrTarget.serl).where(NcNcrTarget.ncr_seq.in_(ch)))}
    for e in es:
        k = parse(e.src_sub, None)
        if k is not None and (e.src_seq, k[0]) not in have2:
            keep(e)
    es = live("qi_nde_joint")
    have3: set[tuple[int, int, int]] = set()
    for ch in _chunks({e.src_seq for e in es}):
        have3 |= {(a, b, c) for a, b, c in s.execute(select(QiNdeJoint.insp_seq, QiNdeJoint.joint_seq, QiNdeJoint.repair_rev).where(QiNdeJoint.insp_seq.in_(ch)))}
    for e in es:
        k = parse(e.src_sub, "r")
        if k is not None and (e.src_seq, k[0], k[1]) not in have3:
            keep(e)
    es = live("ht_charge")  # 이음 → 차지: 이음의 `pwht_charge_seq`가 그 차지이거나 그 차지에 그 이음의 장입 행이 있어야 한다
    for e in es:
        try:
            jseq = int(e.src_sub)
        except ValueError:
            continue
        j = s.get(WdJoint, jseq)
        if j is None:
            continue  # 이음 행이 없으면 마디 쪽 검사가 잡는다
        if j.pwht_charge_seq == e.src_seq:
            continue
        if s.scalar(select(func.count()).select_from(HtChargeItem).where(HtChargeItem.charge_seq == e.src_seq, HtChargeItem.joint_seq == jseq)):
            continue
        keep(e)
    return out


# ================================================================ 지연 알림 (7.2절 7번)

def lag_alert(s: Session, lag: list[tuple[str, int]]) -> int:
    """워터마크 지연이 60분을 넘은 원천마다 `TR-INDEX-LAG`(시스템관리자). 넣은 알림 수."""
    from ..nt.services import nt_put
    from ..sy.services import group_members

    n = 0
    for table, minutes in lag:
        if minutes <= 60:
            continue
        users = group_members("SYSADMIN", session=s)
        if not users:
            continue
        n += len(nt_put("TR-INDEX-LAG", [("U", u) for u in users], None, {"lag_min": minutes, "src_table": table}, f"{table}:{clock.today():%Y%m%d}",
                        session=s))
    return n


def index_as_of(s: Session) -> datetime | None:
    """색인 기준 시각: 마지막 증분을 끝낸 시각(원천 중 가장 늦은 실행 시각, 4.2절·5.1절 머리)."""
    return s.scalar(select(func.max(TrSyncState.last_run_at)))


def behind_sources(s: Session) -> list[str]:
    """워터마크 뒤에 원본이 바뀐 원천(색인이 뒤처진 곳). 지금 읽을 행이 있는 표 이름."""
    out = []
    for sp in SPECS:
        st = s.get(TrSyncState, sp.table)
        top = s.scalar(select(func.max(sp.model.updated_at)))
        if top is None:
            continue
        if st is None or top > st.last_updated_at + timedelta(minutes=0):
            out.append(sp.table)
    return out
