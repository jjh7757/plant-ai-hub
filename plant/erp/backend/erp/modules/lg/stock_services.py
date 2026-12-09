"""물류 조회 화면(재고현황·수불원장조회·Lot재고조회·프로젝트재고조회·창고별프로젝트재고조회)이 같이 쓰는 도우미 (ERP 04 5.6.1~5.6.3·5.6.9절).

이 파일은 `lg_stock`(현재고)·`lg_stock_ledger`(원장)·`lg_lot`과 01 품목·창고, 02 `pj_project`·`pj_unit`을 **읽기만** 한다.
쓰기는 04 `services.record_ledger` 한 곳뿐이다. 수량은 모두 `Decimal`로 더한다(DB의 합계 함수는 실수로 돌려줄 수 있어 쓰지 않는다).

- 프로젝트 데이터 권한(02 8.3절): 권한 없는 프로젝트의 행은 조회 결과에서 뺀다. 프로젝트가 없는 행(공용재고)은 보인다.
- 재고의 축은 (프로젝트, 호기)다. `lg_stock`은 "없는 축 = 0", 원장은 "없는 축 = NULL"이다.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.web.principal import Principal

from ...lookups import fill_help
from ..da.models import DaItem, DaUnit
from ..pd.models import PdWorkorder
from ..pj import services as pj
from ..pj.models import PjProject, PjUnit
from .models import LgLot, LgStock, LgStockLedger

ZERO = Decimal(0)

# 원장의 원천 종류(`src_kind`) → (원천 머리 모델 경로, 번호 칸, 키 칸). 원천 문서번호를 보이고 원천 화면으로 가는 데 쓴다(5.6.2절).
# 02·03·04의 모델은 함수 안에서 불러온다(모듈 사이 순환을 피한다).
SRC_TABLES: dict[str, tuple[str, str, str, str]] = {
    "PUIN": ("pu", "PuIn", "in_no", "in_seq"),
    "PJOUT": ("pj", "PjMatOut", "out_no", "out_seq"),
    "PJRET": ("pj", "PjMatOut", "out_no", "out_seq"),
    "SLINV": ("pj", "SlPjtInvoice", "inv_no", "inv_seq"),
    "PDIN": ("pd", "PdProdIn", "prod_in_no", "prod_in_seq"),
    "LGMOV": ("lg", "LgMove", "move_no", "move_seq"),
    "LGETC": ("lg", "LgEtcInout", "etc_no", "etc_seq"),
    "LGTRF": ("lg", "LgPjtTransfer", "tr_no", "tr_seq"),
    "LGCNT": ("lg", "LgCount", "count_no", "count_seq"),
}

# 원천 종류 → 원천 화면(프로그램ID). 02·03·04 화면 중 아직 없는 것은 프로그램ID만 맞춘다. 기타입출고는 방향으로 나눈다.
SRC_SCREENS: dict[str, str] = {
    "PUIN": "FrmWPUPjtIn",
    "PJOUT": "FrmWPJMatOut",
    "PJRET": "FrmWPJMatRet",
    "SLINV": "FrmWPJInvoice",
    "PDIN": "FrmWPDProdIn",
    "LGMOV": "FrmWLGMove",
    "LGETC": "FrmWLGEtcOut",  # 입고 방향이면 FrmWLGEtcIn
    "LGTRF": "FrmWLGTransfer",
    "LGCNT": "FrmWLGCount",
}


def dec(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v)) if v not in (None, "") else ZERO


# ---------------------------------------------------------------- 권한·표시 칸

def project_visible(s: Session, user: Principal, col):
    """조회에서 권한 없는 프로젝트의 행을 빼는 조건(02 8.3절). 프로젝트가 없는 행(NULL·0)은 보인다. 모든 프로젝트를 볼 수 있으면 `None`."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    return or_(col.is_(None), col == 0, col.in_(sorted(ok) or [-1]))


def item_filter_ids(s: Session, cond: dict):
    """조회조건(품명·품번·품목자산분류·품목)에 맞는 품목 키의 부분 쿼리. 조건이 하나도 없으면 `None`(품목을 좁히지 않는다)."""
    q = select(DaItem.item_seq)
    used = False
    if cond.get("item_seq"):
        q, used = q.where(DaItem.item_seq == int(cond["item_seq"])), True
    if cond.get("item_name"):
        q, used = q.where(DaItem.item_name.contains(str(cond["item_name"]).strip())), True
    if cond.get("item_no"):
        q, used = q.where(DaItem.item_no.contains(str(cond["item_no"]).strip())), True
    if cond.get("asset_seq"):
        q, used = q.where(DaItem.asset_seq == int(cond["asset_seq"])), True
    return q if used else None


def fill_items(s: Session, rows: list[dict]) -> list[dict]:
    """품명·품번·규격·단위(기준단위) 표시 칸. 행에 `item_seq`가 있어야 한다."""
    ids = {r["item_seq"] for r in rows if r.get("item_seq")}
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_(ids or [-1])))}
    units = {u.unit_seq: u for u in s.scalars(select(DaUnit).where(DaUnit.unit_seq.in_({i.base_unit_seq for i in items.values()} - {None} or [-1])))}
    for r in rows:
        it = items.get(r.get("item_seq"))
        u = units.get(it.base_unit_seq) if it else None
        r["item_name"] = it.item_name if it else None
        r["item_no"] = it.item_no if it else None
        r["spec"] = it.spec if it else None
        r["base_unit_nm"] = u.unit_name if u else None
    return rows


def fill_projects(s: Session, rows: list[dict]) -> list[dict]:
    """프로젝트번호·프로젝트명(현재 차수)과 호기번호·호기품명 표시 칸. 행에 `pjt_seq`·`unit_seq`가 있으면 쓴다(0·None은 없음)."""
    pids = {r["pjt_seq"] for r in rows if r.get("pjt_seq")}
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(pids or [-1]), PjProject.is_current == True))}  # noqa: E712
    uids = {r["unit_seq"] for r in rows if r.get("unit_seq")}
    units = {u.unit_seq: u for u in s.scalars(select(PjUnit).where(PjUnit.unit_seq.in_(uids or [-1])))}
    for r in rows:
        p = projects.get(r.get("pjt_seq"))
        u = units.get(r.get("unit_seq"))
        r["pjt_no"] = p.pjt_no if p else None
        r["pjt_name"] = p.pjt_name if p else None
        r["unit_no"] = u.unit_no if u else None
        r["unit_name"] = u.unit_name if u else None
    return rows


def fill_lots(s: Session, rows: list[dict]) -> list[dict]:
    """LotNo·용해번호 표시 칸. 행에 `lot_seq`가 있으면 쓴다(0·None은 Lot 없음)."""
    ids = {r["lot_seq"] for r in rows if r.get("lot_seq")}
    lots = {l.lot_seq: l for l in s.scalars(select(LgLot).where(LgLot.lot_seq.in_(ids or [-1])))}
    for r in rows:
        l = lots.get(r.get("lot_seq"))
        r["lot_no"] = l.lot_no if l else None
        r["heat_no"] = l.heat_no if l else None
    return rows


# ---------------------------------------------------------------- 재고현황 (5.6.1절)

@dataclass
class _Acc:
    """창고 × 품목 한 줄의 누적. 앞 넷은 공용재고(프로젝트 없음), 뒤 넷은 프로젝트재고."""

    c_open: Decimal = ZERO
    c_in: Decimal = ZERO
    c_out: Decimal = ZERO
    c_bal: Decimal = ZERO
    p_open: Decimal = ZERO
    p_in: Decimal = ZERO
    p_out: Decimal = ZERO
    p_bal: Decimal = ZERO


def stock_status(s: Session, user: Principal, cond: dict, today: date) -> list[dict]:
    """재고현황 행 (5.6.1절). 창고 × 품목으로 모은다.

    - **현재고**: 기준일이 오늘 이후면 `lg_stock`을, 과거면 기준일까지의 원장(`is_stocked = 1`)을 합산한다(규칙).
    - **기초·입고·출고**: 기준일이 속한 달의 1일 전까지가 기초, 1일부터 기준일까지의 입고·출고 합계다(설계서가 기간을 정하지 않아 정했다).
    - **프로젝트재고·공용재고**: 프로젝트 축이 있는 재고와 없는 재고의 현재고. 현재고·기초·입고·출고는 ☐프로젝트 재고 포함이 꺼져 있으면
      공용재고만, 켜져 있으면 둘 다 센다. 프로젝트(`pjt_seq`)를 지정하면 그 프로젝트의 재고만 센다(02의 [현재고] Jump).
    """
    base = cond.get("base_date") or today
    month_start = base.replace(day=1)
    pjt = int(cond["pjt_seq"]) if cond.get("pjt_seq") else None
    include_proj = bool(cond.get("incl_pjt")) or pjt is not None
    item_ids = item_filter_ids(s, cond)

    lq = select(LgStockLedger.wh_seq, LgStockLedger.item_seq, LgStockLedger.pjt_seq, LgStockLedger.io_date, LgStockLedger.io_dir,
                LgStockLedger.qty).where(LgStockLedger.is_stocked == True, LgStockLedger.io_date <= base)  # noqa: E712
    sq = select(LgStock.wh_seq, LgStock.item_seq, LgStock.pjt_seq, LgStock.qty)
    if cond.get("wh_seq"):
        lq, sq = lq.where(LgStockLedger.wh_seq == int(cond["wh_seq"])), sq.where(LgStock.wh_seq == int(cond["wh_seq"]))
    if item_ids is not None:
        lq, sq = lq.where(LgStockLedger.item_seq.in_(item_ids)), sq.where(LgStock.item_seq.in_(item_ids))
    if pjt is not None:
        lq, sq = lq.where(LgStockLedger.pjt_seq == pjt), sq.where(LgStock.pjt_seq == pjt)
    if (vis := project_visible(s, user, LgStockLedger.pjt_seq)) is not None:
        lq = lq.where(vis)
    if (vis := project_visible(s, user, LgStock.pjt_seq)) is not None:
        sq = sq.where(vis)

    acc: dict[tuple[int, int], _Acc] = defaultdict(_Acc)
    for wh, item, p, d, io_dir, qty in s.execute(lq):
        a = acc[(wh, item)]
        q = io_dir * dec(qty)
        proj = bool(p)
        if d < month_start:
            if proj:
                a.p_open += q
            else:
                a.c_open += q
        elif io_dir > 0:
            if proj:
                a.p_in += dec(qty)
            else:
                a.c_in += dec(qty)
        else:
            if proj:
                a.p_out += dec(qty)
            else:
                a.c_out += dec(qty)
        if proj:
            a.p_bal += q
        else:
            a.c_bal += q
    if base >= today:  # 오늘이면 원장이 아니라 현재고 테이블이 기준이다
        for a in acc.values():
            a.c_bal = a.p_bal = ZERO
        for wh, item, p, qty in s.execute(sq):
            a = acc[(wh, item)]
            if p:
                a.p_bal += dec(qty)
            else:
                a.c_bal += dec(qty)

    rows = []
    for (wh, item), a in acc.items():
        open_q = a.c_open + (a.p_open if include_proj else ZERO)
        in_q = a.c_in + (a.p_in if include_proj else ZERO)
        out_q = a.c_out + (a.p_out if include_proj else ZERO)
        bal = a.c_bal + (a.p_bal if include_proj else ZERO)
        if not any((open_q, in_q, out_q, bal, a.p_bal, a.c_bal)):
            continue
        if cond.get("only_stock") and bal == 0:
            continue
        rows.append({"wh_seq": wh, "item_seq": item, "open_qty": open_q, "in_qty": in_q, "out_qty": out_q, "stock_qty": bal,
                     "pjt_qty": a.p_bal, "common_qty": a.c_bal})
    fill_help(s, rows, "wh_seq", "wh")
    fill_items(s, rows)
    rows.sort(key=lambda r: (r.get("wh_cd") or "", r.get("item_no") or ""))
    return rows


# ---------------------------------------------------------------- 수불원장조회 (5.6.2절)

def source_info(s: Session, rows: list[dict]) -> None:
    """원장 행(`src_kind`, `src_seq`, `src_serl`, `io_dir`)에 원천문서번호(`src_no`)와 원천 화면(`src_program`)·키(`src_key`)를 채운다."""
    import importlib

    by_kind: dict[str, set[int]] = defaultdict(set)
    for r in rows:
        if r.get("src_kind") in SRC_TABLES and r.get("src_seq"):
            by_kind[r["src_kind"]].add(r["src_seq"])
    nos: dict[tuple[str, int], str] = {}
    for kind, seqs in by_kind.items():
        mod, model, no_col, key_col = SRC_TABLES[kind]
        cls = getattr(importlib.import_module(f"erp.modules.{mod}.models"), model)
        for seq, no in s.execute(select(getattr(cls, key_col), getattr(cls, no_col)).where(getattr(cls, key_col).in_(seqs))):
            nos[(kind, seq)] = no
    for r in rows:
        kind = r.get("src_kind")
        r["src_no"] = nos.get((kind, r.get("src_seq"))) or (f"{kind}-{r.get('src_seq')}-{r.get('src_serl')}" if kind else None)
        prog = SRC_SCREENS.get(kind)
        if kind == "LGETC" and r.get("io_dir") == 1:
            prog = "FrmWLGEtcIn"
        r["src_program"] = prog
        r["src_key"] = {SRC_TABLES[kind][3]: r["src_seq"]} if prog and kind in SRC_TABLES else None


def ledger_rows(s: Session, user: Principal, cond: dict) -> list[dict]:
    """수불원장 행(5.6.2절). 기간·창고·품명·품번·LotNo·프로젝트·호기·입출고종류로 좁힌다.

    잔량은 같은 재고 축(사업단위·창고·품목·Lot·프로젝트·호기)의 누적이다. 기간 앞의 수불을 기초로 깔고 입출고일·원장 키 순서로 더한다.
    입출고종류로 좁히는 것은 잔량을 다 센 뒤에 한다(종류를 빼도 잔량이 달라지지 않게). 재고관리를 하지 않는 행(`is_stocked = 0`)은 잔량이 없다.
    """
    d_from, d_to = cond["io_date_from"], cond["io_date_to"]
    item_ids = item_filter_ids(s, cond)
    base = select(LgStockLedger)
    if item_ids is not None:
        base = base.where(LgStockLedger.item_seq.in_(item_ids))
    if cond.get("wh_seq"):
        base = base.where(LgStockLedger.wh_seq == int(cond["wh_seq"]))
    if cond.get("pjt_seq"):
        base = base.where(LgStockLedger.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("unit_seq"):
        base = base.where(LgStockLedger.unit_seq == int(cond["unit_seq"]))
    if cond.get("lot_no") or cond.get("heat_no"):
        lots = select(LgLot.lot_seq)
        if cond.get("lot_no"):
            lots = lots.where(LgLot.lot_no.contains(str(cond["lot_no"]).strip()))
        if cond.get("heat_no"):
            lots = lots.where(LgLot.heat_no.contains(str(cond["heat_no"]).strip()))
        base = base.where(LgStockLedger.lot_seq.in_(lots))
    if (vis := project_visible(s, user, LgStockLedger.pjt_seq)) is not None:
        base = base.where(vis)

    def axis(r) -> tuple:
        return (r.biz_unit_seq, r.wh_seq, r.item_seq, r.lot_seq or 0, r.pjt_seq or 0, r.unit_seq or 0)

    bal: dict[tuple, Decimal] = defaultdict(lambda: ZERO)
    for r in s.scalars(base.where(LgStockLedger.io_date < d_from, LgStockLedger.is_stocked == True)):  # noqa: E712
        bal[axis(r)] += r.io_dir * dec(r.qty)
    q = base.where(LgStockLedger.io_date >= d_from, LgStockLedger.io_date <= d_to).order_by(LgStockLedger.io_date, LgStockLedger.ledger_seq)
    out = []
    for r in s.scalars(q):
        left = None
        if r.is_stocked:
            bal[axis(r)] += r.io_dir * dec(r.qty)
            left = bal[axis(r)]
        out.append({
            "ledger_seq": r.ledger_seq, "io_date": r.io_date, "io_kind": r.io_kind, "io_dir": r.io_dir, "wh_seq": r.wh_seq, "item_seq": r.item_seq,
            "lot_seq": r.lot_seq, "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "src_kind": r.src_kind, "src_seq": r.src_seq,
            "src_serl": r.src_serl, "in_qty": dec(r.qty) if r.io_dir > 0 else None, "out_qty": dec(r.qty) if r.io_dir < 0 else None,
            "balance": left, "unit_price": r.unit_price, "amount": r.amount, "is_valued": bool(r.is_valued), "wo_seq": r.wo_seq,
            "cust_seq": r.cust_seq, "dept_seq": r.dept_seq})
    if cond.get("io_kind"):
        out = [r for r in out if r["io_kind"] == cond["io_kind"]]
    return out


def decorate_ledger(s: Session, rows: list[dict]) -> list[dict]:
    fill_help(s, rows, "wh_seq", "wh")
    fill_help(s, rows, "cust_seq", "cust")
    fill_help(s, rows, "dept_seq", "dept")
    fill_projects(s, rows)
    fill_lots(s, rows)
    source_info(s, rows)
    wos = {w.wo_seq: w.wo_no for w in s.scalars(select(PdWorkorder).where(PdWorkorder.wo_seq.in_({r["wo_seq"] for r in rows if r.get("wo_seq")} or [-1])))}
    for r in rows:
        r["wo_no"] = wos.get(r.get("wo_seq"))
    return rows


# ---------------------------------------------------------------- Lot재고조회 (5.6.3절)

def lot_stock_rows(s: Session, user: Principal, cond: dict) -> list[dict]:
    """Lot재고 행(5.6.3절): `lg_stock`에서 Lot이 있고 현재고가 0이 아닌 줄. ☐보류 Lot 포함이 꺼져 있으면 보류 Lot은 뺀다."""
    q = select(LgStock, LgLot).join(LgLot, LgLot.lot_seq == LgStock.lot_seq).where(LgStock.lot_seq != 0, LgStock.qty != 0)
    item_ids = item_filter_ids(s, cond)
    if item_ids is not None:
        q = q.where(LgStock.item_seq.in_(item_ids))
    if cond.get("wh_seq"):
        q = q.where(LgStock.wh_seq == int(cond["wh_seq"]))
    if cond.get("pjt_seq"):
        q = q.where(LgStock.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("lot_no"):
        q = q.where(LgLot.lot_no.contains(str(cond["lot_no"]).strip()))
    if cond.get("heat_no"):
        q = q.where(LgLot.heat_no.contains(str(cond["heat_no"]).strip()))
    if not cond.get("incl_hold"):
        q = q.where(LgLot.is_hold == False)  # noqa: E712
    if (vis := project_visible(s, user, LgStock.pjt_seq)) is not None:
        q = q.where(vis)
    rows = [{"wh_seq": st.wh_seq, "item_seq": st.item_seq, "lot_seq": lot.lot_seq, "pjt_seq": st.pjt_seq or None, "unit_seq": st.unit_seq or None,
             "lot_no": lot.lot_no, "heat_no": lot.heat_no, "mill_cert_no": lot.mill_cert_no, "maker_name": lot.maker_name,
             "cust_seq": lot.cust_seq, "first_in_date": lot.first_in_date, "valid_date": lot.valid_date, "stock_qty": dec(st.qty),
             "is_hold": bool(lot.is_hold)} for st, lot in s.execute(q)]
    fill_help(s, rows, "wh_seq", "wh")
    fill_help(s, rows, "cust_seq", "cust")
    fill_items(s, rows)
    fill_projects(s, rows)
    rows.sort(key=lambda r: (r.get("item_no") or "", r.get("lot_no") or "", r.get("wh_cd") or ""))
    return rows


# ---------------------------------------------------------------- 프로젝트재고조회·창고별프로젝트재고조회 (5.6.9절)

TRANSFER_IN, TRANSFER_OUT = "6020013", "6020012"  # 대체입고·대체출고(6.6절 표). 입고·출고수량과 따로 센다


@dataclass
class _PjAcc:
    in_qty: Decimal = ZERO
    out_qty: Decimal = ZERO
    tr_in: Decimal = ZERO
    tr_out: Decimal = ZERO
    keys: dict = field(default_factory=dict)


def project_stock_rows(s: Session, user: Principal, cond: dict, *, by_wh: bool) -> list[dict]:
    """프로젝트 재고 행(5.6.9절): 프로젝트 축이 있는 원장 행(`is_stocked = 1`)을 (프로젝트, 호기, 품목)으로 모은다.

    `by_wh`면 창고와 Lot까지 나눈다(창고별프로젝트재고조회). 입고수량·출고수량은 대체를 뺀 수량이고 대체입고·대체출고를 따로 센다.
    현재고 = 입고 + 대체입고 − 출고 − 대체출고. 금액 열은 두지 않는다(프로젝트 재고금액은 06이 맡는다).
    """
    item_ids = item_filter_ids(s, cond)
    q = select(LgStockLedger).where(LgStockLedger.is_stocked == True, LgStockLedger.pjt_seq.is_not(None), LgStockLedger.pjt_seq != 0)  # noqa: E712
    if cond.get("pjt_seq"):
        q = q.where(LgStockLedger.pjt_seq == int(cond["pjt_seq"]))
    if cond.get("unit_seq"):
        q = q.where(LgStockLedger.unit_seq == int(cond["unit_seq"]))
    if cond.get("wh_seq"):
        q = q.where(LgStockLedger.wh_seq == int(cond["wh_seq"]))
    if item_ids is not None:
        q = q.where(LgStockLedger.item_seq.in_(item_ids))
    if (vis := project_visible(s, user, LgStockLedger.pjt_seq)) is not None:
        q = q.where(vis)
    acc: dict[tuple, _PjAcc] = defaultdict(_PjAcc)
    for r in s.scalars(q):
        key = (r.pjt_seq, r.unit_seq or 0, r.item_seq) + ((r.wh_seq, r.lot_seq or 0) if by_wh else ())
        a = acc[key]
        qty = dec(r.qty)
        if r.io_kind == TRANSFER_IN:
            a.tr_in += qty
        elif r.io_kind == TRANSFER_OUT:
            a.tr_out += qty
        elif r.io_dir > 0:
            a.in_qty += qty
        else:
            a.out_qty += qty
    rows = []
    for key, a in acc.items():
        stock = a.in_qty + a.tr_in - a.out_qty - a.tr_out
        if not any((a.in_qty, a.out_qty, a.tr_in, a.tr_out, stock)):
            continue
        row = {"pjt_seq": key[0], "unit_seq": key[1] or None, "item_seq": key[2], "in_qty": a.in_qty, "out_qty": a.out_qty,
               "tr_in_qty": a.tr_in, "tr_out_qty": a.tr_out, "stock_qty": stock}
        if by_wh:
            row["wh_seq"], row["lot_seq"] = key[3], key[4] or None
        rows.append(row)
    fill_projects(s, rows)
    fill_items(s, rows)
    if by_wh:
        fill_help(s, rows, "wh_seq", "wh")
        fill_lots(s, rows)
    rows.sort(key=lambda r: (r.get("pjt_no") or "", r.get("unit_no") or "", r.get("item_no") or "", r.get("wh_cd") or "", r.get("lot_no") or ""))
    return rows
