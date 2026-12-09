"""프로젝트 자재출고(S36~S40) 처리 도우미 (ERP 02 5.7절, 4.4·6.9·7.10절, 9절).

| 처리 | 설계서 | 함수 |
|---|---|---|
| 출고요청 행 진행상태·출고수량 | 4.4절 출고요청 행 | `progress_code`, `refresh_req_rows`, `done_of_req` |
| 현재고(프로젝트·호기 축) | S36·S37·S39 | `stock_qty` |
| 출고대상조회의 입고 행(구매입고·생산입고) | S36 | `target_rows`, `req_qty_of_in`, `out_qty_of_in` |
| 다음 문서로 넘기는 `init` | S36·S37·S38 Jump, 04 작업지시조회 [자재출고요청] | `init_req_from_in`, `init_out_from_in`, `init_out_from_req`, `wo_item_rows` |
| 출고·마감 검사 | S39 규칙 8 | `assert_open_dates` |
| 04 수불 마감 점검에 주는 값 | 04 7.10절 | `unissued_out_requests` |

이 모듈의 테이블(`pj_mat_out*`)은 화면과 이 파일만 고친다. 다른 모듈의 테이블(`pu_in_row`, `pd_prod_in_row`, `lg_stock`, `pd_workorder`)은 읽기만 한다.
수불은 04 `lg.services.record_ledger`·`cancel_ledger`로만 쓴다(`FrmWPJMatOut`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.web.principal import Principal

from ..da.models import DaItem, DaItemClass
from ..lg.models import LgLot, LgStock
from ...lookups import fill_help
from ..pd.models import PdProdIn, PdProdInRow, PdWorkorder
from ..pu.models import PuIn, PuInRow
from . import services as pj
from .models import PjBom, PjMatOut, PjMatOutReq, PjMatOutReqRow, PjMatOutRow, PjProject, PjUnit

FROM_OUTREQ = "PJREQ"  # 출고요청 행(`pj_mat_out_req_row`)
FROM_PUIN = "PUIN"  # 구매입고 행(`pu_in_row`). 04 수불 원장의 원천 종류와 같다
FROM_PDIN = "PDIN"  # 생산입고 행(`pd_prod_in_row`)
FROM_BOM = "PJBOM"
FROM_DELIV = "PJDELV"  # 납품품목 행(매출대상외출고, S20 2차)
OUT_KIND_NAMES = ("프로젝트출고", "매출대상외출고", "사급출고")  # 프로젝트반품은 S42(2차)
REQ_KIND_OUT = "출고요청"


def _d(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


# ---------------------------------------------------------------- 출고요청 진행 (4.4절)

def progress_code(s: Session, done, req) -> str:
    """진행상태(1019): 출고수량 0 → 미진행, 요청수량에 이르면 완료, 그 사이 진행중."""
    d, r = _d(done), _d(req)
    return code("1019", "미진행" if d <= 0 else "완료" if d >= r else "진행중", session=s)


def done_of_req(s: Session, req_seq: int, serl: int) -> Decimal:
    """그 출고요청 행에서 넘어온 출고 행(`from_kind = 'PJREQ'`)의 수량 합(출고 행의 단위 그대로)."""
    return _d(s.scalar(select(func.coalesce(func.sum(PjMatOutRow.qty), 0)).where(
        PjMatOutRow.from_kind == FROM_OUTREQ, PjMatOutRow.from_seq == req_seq, PjMatOutRow.from_serl == serl)))


def refresh_req_rows(s: Session, keys: set[tuple[int, int]]) -> None:
    """출고 저장·삭제와 같은 트랜잭션에서 출고요청 행의 출고수량(`done_qty`)과 진행상태를 다시 센다."""
    s.flush()
    for req_seq, serl in sorted(keys):
        r = s.get(PjMatOutReqRow, (req_seq, serl))
        if r is None:
            continue
        r.done_qty = done_of_req(s, req_seq, serl)
        r.progress_cd = progress_code(s, r.done_qty, r.req_qty)
    s.flush()


# ---------------------------------------------------------------- 현재고

def stock_qty(s: Session, *, item_seq: int, pjt_seq: int | None, unit_seq: int | None = None, wh_seq: int | None = None,
              biz_unit_seq: int | None = None, lot_seq: int | None = None) -> Decimal:
    """04 현재고(`lg_stock`)에서 그 (프로젝트, 호기) 축의 수량(Lot은 합친다). 프로젝트가 없으면 공용재고(축 0)다."""
    q = select(func.coalesce(func.sum(LgStock.qty), 0)).where(
        LgStock.item_seq == item_seq, LgStock.pjt_seq == (pjt_seq or 0), LgStock.unit_seq == (unit_seq or 0))
    if wh_seq:
        q = q.where(LgStock.wh_seq == wh_seq)
    if biz_unit_seq:
        q = q.where(LgStock.biz_unit_seq == biz_unit_seq)
    if lot_seq:
        q = q.where(LgStock.lot_seq == lot_seq)
    return _d(s.scalar(q))


# ---------------------------------------------------------------- 마감 (S39 규칙 8, 7.10절)

def assert_open_dates(s: Session, biz_unit_seq: int, dates: Sequence[date], item_seqs: Sequence[int]) -> None:
    """출고일(과 고치기 전 출고일)의 달이 수불마감·프로젝트마감이면 막는다. 수불마감은 품목의 마감구분(자재·제상품)으로 본다."""
    from ..lg.services import is_ledger_closed, item_close_kind

    for d in {x for x in dates if x}:
        ym = d.strftime("%Y%m")
        if pj.is_period_closed(s, biz_unit_seq, d):
            raise Conflict(f"{d.strftime('%Y-%m')}은 프로젝트마감된 달입니다. 그 달 날짜로는 입력·수정·삭제할 수 없습니다.")
        for k in {item_close_kind(s, i) for i in item_seqs if i} or {None}:
            if is_ledger_closed(s, biz_unit_seq=biz_unit_seq, ym=ym, close_kind=k):
                raise Conflict(f"{d.strftime('%Y-%m')}은 수불마감된 달입니다. 그 달 날짜로는 출고를 입력·수정·삭제할 수 없습니다.")


# ---------------------------------------------------------------- 출고요청에서 넘어온 출고 (S39 규칙 3)

def check_req_origin(s: Session, row: dict, i: int, errs, *, is_new: bool) -> None:
    """출고요청 행에서 넘어온 새 행은 미진행·진행중인 요청만(중단된 요청은 안 된다). 프로젝트·품목은 요청 행과 같아야 한다."""
    req = s.get(PjMatOutReqRow, (row.get("from_seq"), row.get("from_serl"))) if row.get("from_seq") and row.get("from_serl") else None
    if req is None:
        errs.add("items", i, "from_serl", "원천 출고요청 행이 없습니다.")
        return
    if is_new and (req.is_stopped or code_name(req.progress_cd) == "완료"):
        errs.add("items", i, "from_serl", "출고요청진행상태가 미진행·진행중인 요청 행만 출고할 수 있습니다(중단·완료 요청은 안 됩니다).")
    if row.get("item_seq") and req.item_seq != row["item_seq"] or (row.get("pjt_seq") and req.pjt_seq != row["pjt_seq"]):
        errs.add("items", i, "item_seq", "출고요청 행의 프로젝트·자재와 다릅니다.")


# ---------------------------------------------------------------- 출고대상조회 (S36)

def _in_sum_req(s: Session, kind: str, seq: int, serl: int) -> Decimal:
    """그 입고 행에서 직접 요청한 수량(중단된 요청은 이미 나간 수량만)."""
    total = Decimal(0)
    for r in s.scalars(select(PjMatOutReqRow).where(PjMatOutReqRow.from_kind == kind, PjMatOutReqRow.from_seq == seq,
                                                    PjMatOutReqRow.from_serl == serl)):
        total += _d(r.done_qty) if r.is_stopped else _d(r.req_qty)
    return total


def req_qty_of_in(s: Session, kind: str, seq: int, serl: int) -> Decimal:
    return _in_sum_req(s, kind, seq, serl)


def out_qty_of_in(s: Session, kind: str, seq: int, serl: int) -> Decimal:
    """그 입고 행의 출고수량: 입고 행에서 바로 출고한 행 + 그 입고 행에서 요청한 출고요청 행에서 넘어온 출고 행."""
    direct = _d(s.scalar(select(func.coalesce(func.sum(PjMatOutRow.qty), 0)).where(
        PjMatOutRow.from_kind == kind, PjMatOutRow.from_seq == seq, PjMatOutRow.from_serl == serl)))
    via = Decimal(0)
    for r in s.scalars(select(PjMatOutReqRow).where(PjMatOutReqRow.from_kind == kind, PjMatOutReqRow.from_seq == seq,
                                                    PjMatOutReqRow.from_serl == serl)):
        via += done_of_req(s, r.req_seq, r.serl)
    return direct + via


def _state(s: Session, part, whole) -> str:
    p, w = _d(part), _d(whole)
    return code("1019", "미진행" if p <= 0 else "완료" if p >= w else "진행중", session=s)


def target_rows(s: Session, user: Principal, cond: dict) -> list[dict]:
    """프로젝트가 지정된 입고 행(구매입고 + 생산입고)과 출고요청·출고·재고 수량. 권한 없는 프로젝트의 행은 뺀다(8.3절)."""
    allowed = pj.accessible_pjt_seqs(s, user)
    kind = cond.get("in_kind")
    out: list[dict] = []
    if kind in (None, "", "구매입고"):
        q = select(PuIn, PuInRow).join(PuInRow, PuInRow.in_seq == PuIn.in_seq).where(PuInRow.pjt_seq.is_not(None))
        for hdr, row in s.execute(q):
            out.append({"kind": FROM_PUIN, "in_kind_nm": "구매입고", "src_seq": row.in_seq, "src_serl": row.serl, "in_date": hdr.in_date,
                        "biz_unit_seq": hdr.biz_unit_seq, "emp": hdr.emp_seq, "dept": hdr.dept_seq, "pjt_seq": row.pjt_seq,
                        "unit_seq": row.unit_seq, "item_seq": row.item_seq, "wh_seq": row.wh_seq, "lot_seq": row.lot_seq,
                        "in_qty": _d(row.in_qty), "qty_unit_seq": row.unit_code})
    if kind in (None, "", "생산입고"):
        q = select(PdProdIn, PdProdInRow).join(PdProdInRow, PdProdInRow.prod_in_seq == PdProdIn.prod_in_seq).where(
            PdProdInRow.pjt_seq.is_not(None))
        for hdr, row in s.execute(q):
            it = s.get(DaItem, row.item_seq)
            out.append({"kind": FROM_PDIN, "in_kind_nm": "생산입고", "src_seq": row.prod_in_seq, "src_serl": row.serl, "in_date": hdr.in_date,
                        "biz_unit_seq": row.biz_unit_seq or hdr.biz_unit_seq, "emp": hdr.in_emp_seq, "dept": hdr.in_dept_seq,
                        "pjt_seq": row.pjt_seq, "unit_seq": row.unit_seq, "item_seq": row.item_seq, "wh_seq": row.wh_seq,
                        "lot_seq": row.lot_seq, "in_qty": _d(row.in_qty), "qty_unit_seq": it.base_unit_seq if it else None})
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in out} or [-1])))}
    projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.is_current == True,  # noqa: E712
                                                                     PjProject.pjt_seq.in_({r["pjt_seq"] for r in out} or [-1])))}
    units = {u.unit_seq: u for u in s.scalars(select(PjUnit).where(PjUnit.unit_seq.in_({r["unit_seq"] for r in out if r["unit_seq"]} or [-1])))}
    classes = {c.class_seq: c.class_name for c in s.scalars(select(DaItemClass))}
    lots = {lot.lot_seq: lot.lot_no for lot in s.scalars(select(LgLot).where(LgLot.lot_seq.in_({r["lot_seq"] for r in out if r["lot_seq"]} or [-1])))}
    rows: list[dict] = []
    for r in sorted(out, key=lambda x: (x["in_date"], x["src_seq"], x["src_serl"]), reverse=True):
        p, it = projects.get(r["pjt_seq"]), items.get(r["item_seq"])
        if p is None or it is None or (allowed is not None and r["pjt_seq"] not in allowed):
            continue
        if cond.get("biz_unit_seq") and r["biz_unit_seq"] != int(cond["biz_unit_seq"]):
            continue
        if cond.get("in_date_from") and r["in_date"] < cond["in_date_from"] or cond.get("in_date_to") and r["in_date"] > cond["in_date_to"]:
            continue
        if cond.get("in_emp_seq") and r["emp"] != int(cond["in_emp_seq"]) or cond.get("in_dept_seq") and r["dept"] != int(cond["in_dept_seq"]):
            continue
        if cond.get("class_s_seq") and it.class_s_seq != int(cond["class_s_seq"]):
            continue
        if cond.get("asset_seq") and it.asset_seq != int(cond["asset_seq"]):
            continue
        if cond.get("item_name") and cond["item_name"].strip() not in it.item_name:
            continue
        if cond.get("type_seq") and p.type_seq != int(cond["type_seq"]):
            continue
        if cond.get("pjt_seq") and r["pjt_seq"] != int(cond["pjt_seq"]):
            continue
        if cond.get("pjt_no") and not p.pjt_no.startswith(cond["pjt_no"].strip().replace("%", "")):
            continue
        u = units.get(r["unit_seq"])
        req = req_qty_of_in(s, r["kind"], r["src_seq"], r["src_serl"])
        done = out_qty_of_in(s, r["kind"], r["src_seq"], r["src_serl"])
        rows.append({
            "in_date": r["in_date"], "in_kind": r["in_kind_nm"], "pjt_seq": r["pjt_seq"], "pjt_no": p.pjt_no, "pjt_name": p.pjt_name,
            "unit_seq": r["unit_seq"], "unit_no": u.unit_no if u else None, "class_nm": classes.get(it.class_s_seq),
            "item_seq": r["item_seq"], "item_nm": it.item_name, "item_no": it.item_no, "spec": it.spec,
            "lot_seq": r["lot_seq"], "lot_no": lots.get(r["lot_seq"]), "wh_seq": r["wh_seq"], "in_qty": r["in_qty"],
            "req_qty": req, "out_qty": done,
            "stock_qty": stock_qty(s, item_seq=r["item_seq"], pjt_seq=r["pjt_seq"], unit_seq=r["unit_seq"], wh_seq=r["wh_seq"],
                                   biz_unit_seq=r["biz_unit_seq"], lot_seq=r["lot_seq"]),
            "req_progress_cd": _state(s, req, r["in_qty"]), "out_progress_cd": _state(s, done, r["in_qty"]),
            "src_kind": r["kind"], "src_seq": r["src_seq"], "src_serl": r["src_serl"], "biz_unit_seq": r["biz_unit_seq"],
            "qty_unit_seq": r["qty_unit_seq"]})
    fill_help(s, rows, "wh_seq", "wh")
    return rows


def _in_row(s: Session, kind: str, seq: int, serl: int):
    if kind == FROM_PUIN:
        hdr, row = s.get(PuIn, seq), s.get(PuInRow, (seq, serl))
        return (row, hdr.biz_unit_seq, row.unit_code) if row is not None and hdr is not None else (None, None, None)
    if kind == FROM_PDIN:
        hdr, row = s.get(PdProdIn, seq), s.get(PdProdInRow, (seq, serl))
        if row is None or hdr is None:
            return None, None, None
        it = s.get(DaItem, row.item_seq)
        return row, row.biz_unit_seq or hdr.biz_unit_seq, (it.base_unit_seq if it else None)
    return None, None, None


# ---------------------------------------------------------------- 다음 문서로 넘기는 init

def _user_head(user: Principal, biz_unit_seq, **extra) -> dict:
    return {"biz_unit_seq": biz_unit_seq or user.biz_unit_seq, "emp_seq": user.emp_seq, "dept_seq": user.dept_seq, **extra}


def _in_items(s: Session, user: Principal, rows: list[dict], *, for_out: bool) -> tuple[list[dict], int | None]:
    items: list[dict] = []
    biz = None
    for r in rows:
        kind, seq, serl = r.get("src_kind"), r.get("src_seq"), r.get("src_serl")
        if not (kind and seq and serl):
            continue
        row, biz_unit, unit = _in_row(s, kind, int(seq), int(serl))
        if row is None:
            raise NotFound("입고 행이 없습니다. 다시 조회하십시오.")
        pj.validate_project_ref(s, row.pjt_seq, unit_seq=row.unit_seq, user=user, new_input=True)
        biz = biz or biz_unit
        used = out_qty_of_in(s, kind, int(seq), int(serl)) if for_out else req_qty_of_in(s, kind, int(seq), int(serl))
        remain = _d(row.in_qty) - used
        if remain <= 0:
            continue
        d = {"_state": "A", "pjt_seq": row.pjt_seq, "unit_seq": row.unit_seq, "item_seq": row.item_seq, "wh_seq": row.wh_seq,
             "qty_unit_seq": unit, "from_kind": kind, "from_seq": int(seq), "from_serl": int(serl)}
        if for_out:
            d.update(qty=remain, lot_seq=row.lot_seq)
        else:
            d.update(req_qty=remain)
        items.append(d)
    if not items:
        raise Conflict("넘길 수 있는 입고 행이 없습니다(고르지 않았거나 이미 모두 " + ("출고" if for_out else "요청") + "했습니다).")
    return items, biz


def _fill_item_cols(s: Session, items: list[dict]) -> list[dict]:
    return decorate_rows(s, items)


def init_req_from_in(s: Session, user: Principal, rows: list[dict]) -> dict:
    """출고대상조회(S36)의 고른 입고 행 → 프로젝트자재출고요청 새 문서. 요청수량 = 입고수량 − 이미 요청한 수량."""
    items, biz = _in_items(s, user, rows, for_out=False)
    head = {"biz_unit_seq": biz or user.biz_unit_seq, "req_date": clock.today(), "req_emp_seq": user.emp_seq, "req_dept_seq": user.dept_seq}
    for f, k in (("biz_unit_seq", "biz_unit"), ("req_emp_seq", "emp"), ("req_dept_seq", "dept")):
        fill_help(s, [head], f, k)
    return {"head": head, "sheets": {"items": _fill_item_cols(s, items)}}


def init_out_from_in(s: Session, user: Principal, rows: list[dict]) -> dict:
    """출고대상조회(S36)의 고른 입고 행 → 프로젝트자재출고 새 문서(출고구분 프로젝트출고). 수량 = 입고수량 − 이미 출고한 수량."""
    items, biz = _in_items(s, user, rows, for_out=True)
    return {"head": _out_head(s, user, biz), "sheets": {"items": _fill_item_cols(s, items)}}


def _out_head(s: Session, user: Principal, biz) -> dict:
    head = {"biz_unit_seq": biz or user.biz_unit_seq, "out_date": clock.today(), "emp_seq": user.emp_seq, "dept_seq": user.dept_seq,
            "out_kind_cd": code("7011", "프로젝트출고", session=s)}
    for f, k in (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept")):
        fill_help(s, [head], f, k)
    return head


def init_out_from_req(s: Session, user: Principal, keys: list[tuple[int, int]]) -> dict:
    """출고요청 행 → 프로젝트자재출고 새 문서. 미진행·진행중이고 중단되지 않은 요청만(S39 규칙 3). 수량 = 요청수량 − 출고수량."""
    items: list[dict] = []
    biz = None
    for req_seq, serl in keys:
        r = s.get(PjMatOutReqRow, (req_seq, serl))
        hdr = s.get(PjMatOutReq, req_seq)
        if r is None or hdr is None:
            raise NotFound("출고요청 행이 없습니다. 다시 조회하십시오.")
        if r.is_stopped:
            raise Conflict(f"요청 {hdr.req_no}의 {serl}행은 중단되어 출고할 수 없습니다.")
        if code_name(r.progress_cd) == "완료":
            raise Conflict(f"요청 {hdr.req_no}의 {serl}행은 이미 모두 출고했습니다.")
        if r.pjt_seq:  # 이미 진행 중인 요청의 다음 단계라 완료·중단 프로젝트도 진행한다(4.2절)
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, new_input=False)
        biz = biz or hdr.biz_unit_seq
        remain = _d(r.req_qty) - _d(r.done_qty)
        items.append({"_state": "A", "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "wbs_key": r.wbs_key, "item_seq": r.item_seq,
                      "wh_seq": r.wh_seq, "qty_unit_seq": r.qty_unit_seq, "qty": remain if remain > 0 else _d(r.req_qty),
                      "wo_seq": r.wo_seq, "from_kind": FROM_OUTREQ, "from_seq": req_seq, "from_serl": serl})
    if not items:
        raise Invalid("출고할 요청 행을 고르십시오.")
    return {"head": _out_head(s, user, biz), "sheets": {"items": _fill_item_cols(s, items)}}


def requested_of_bom(s: Session, pjt_seq: int, serl: int) -> Decimal:
    """그 재료자원 행(`PJBOM`)에서 이미 출고요청한 수량(중단된 요청은 나간 수량만)."""
    total = Decimal(0)
    for r in s.scalars(select(PjMatOutReqRow).where(PjMatOutReqRow.from_kind == FROM_BOM, PjMatOutReqRow.from_seq == pjt_seq,
                                                    PjMatOutReqRow.from_serl == serl)):
        total += _d(r.done_qty) if r.is_stopped else _d(r.req_qty)
    return total


def wo_item_rows(s: Session, user: Principal, wo_seq: int) -> list[dict]:
    """04 작업지시조회 [자재출고요청]: 작업지시 품목의 재료자원 하위 행(사내제작 모듈의 자재)을 잔량과 함께 출고요청 행으로 만든다(S37).
    행마다 프로젝트·호기·WBS·작업지시번호가 채워지고 원천은 재료자원 행(`PJBOM`)이다. 잔량 = 하위 행 총소요량 − 이미 출고요청한 수량."""
    wo = s.get(PdWorkorder, wo_seq)
    if wo is None:
        raise NotFound("작업지시가 없습니다.")
    if not wo.pjt_seq:
        raise Conflict("프로젝트가 없는 작업지시(표준품)는 프로젝트자재출고요청으로 넘기지 않습니다.")
    pj.validate_project_ref(s, wo.pjt_seq, unit_seq=wo.unit_seq, user=user, new_input=True)
    parents = [b for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == wo.pjt_seq, PjBom.item_seq == wo.item_seq, PjBom.del_yn == False))  # noqa: E712
               if wo.unit_seq is None or b.unit_seq in (None, wo.unit_seq)]
    if not parents:
        raise Conflict("작업지시 품목의 재료자원 행이 없습니다. 프로젝트재료자원등록에서 먼저 등록하십시오.")
    top = sorted(parents, key=lambda b: (b.unit_seq is None, b.bom_level))[0]
    rows: list[dict] = []
    for c in s.scalars(select(PjBom).where(PjBom.pjt_seq == wo.pjt_seq, PjBom.parent_serl == top.serl, PjBom.del_yn == False)  # noqa: E712
                       .order_by(PjBom.bom_level)):
        if not c.item_seq:
            continue
        remain = _d(c.total_qty) - requested_of_bom(s, c.pjt_seq, c.serl)
        if remain <= 0:
            continue
        rows.append({"_state": "A", "pjt_seq": wo.pjt_seq, "unit_seq": wo.unit_seq or c.unit_seq, "wbs_key": wo.wbs_key, "wo_seq": wo.wo_seq,
                     "item_seq": c.item_seq, "qty_unit_seq": c.pur_unit_seq, "req_qty": remain, "from_kind": FROM_BOM,
                     "from_seq": c.pjt_seq, "from_serl": c.serl})
    if not rows:
        raise Conflict("요청할 하위 자재가 없습니다(하위 행이 없거나 이미 모두 요청했습니다).")
    return _fill_item_cols(s, rows)


def init_req_from_wo(s: Session, user: Principal, wo_seq: int) -> dict:
    """04 작업지시조회 [자재출고요청]이 `FrmWPJMatOutReq`를 여는 `init`(프로젝트·호기·WBS·작업지시번호가 채워진 자재 행). 04 Jump가 부르거나,
    입력 화면의 [작업지시자재가져오기]가 같은 행을 만든다."""
    rows = wo_item_rows(s, user, wo_seq)
    wo = s.get(PdWorkorder, wo_seq)
    biz = wo.biz_unit_seq or user.biz_unit_seq
    head = {"biz_unit_seq": biz, "req_date": clock.today(), "req_emp_seq": user.emp_seq, "req_dept_seq": user.dept_seq}
    for f, k in (("biz_unit_seq", "biz_unit"), ("req_emp_seq", "emp"), ("req_dept_seq", "dept")):
        fill_help(s, [head], f, k)
    return {"head": head, "sheets": {"items": rows}}


# ---------------------------------------------------------------- 04 수불 마감 점검에 주는 값 (04 7.10절)

@dataclass
class UnissuedOutReqs:
    """그 달·사업단위의 미출고 출고요청. `row_count` 요청 행 수, `doc_count` 요청 문서 수, `qty` 미출고수량 합(요청 행의 단위 그대로 더한 값)."""

    row_count: int = 0
    doc_count: int = 0
    qty: Decimal = Decimal(0)
    req_nos: list[str] = field(default_factory=list)


def unissued_out_requests(s: Session, *, biz_unit_seqs: Sequence[int], ym: str) -> UnissuedOutReqs:
    """04 `ledger_close_check`의 "미출고 출고요청" 점검용. 요청일이 `ym`(`YYYYMM`)의 달이고 사업단위가 `biz_unit_seqs`에 드는 출고요청
    가운데 중단되지 않았고 출고수량이 요청수량에 못 미치는 행. 아무것도 쓰지 않는다."""
    if len(ym) != 6 or not ym.isdigit():
        raise Invalid("연월은 YYYYMM 형식이어야 합니다.")
    first = date(int(ym[:4]), int(ym[4:]), 1)
    nxt = date(first.year + (first.month == 12), first.month % 12 + 1, 1)
    res = UnissuedOutReqs()
    nos: set[str] = set()
    q = (select(PjMatOutReq, PjMatOutReqRow).join(PjMatOutReqRow, PjMatOutReqRow.req_seq == PjMatOutReq.req_seq)
         .where(PjMatOutReq.req_kind == REQ_KIND_OUT, PjMatOutReq.biz_unit_seq.in_(list(biz_unit_seqs) or [-1]),
                PjMatOutReq.req_date >= first, PjMatOutReq.req_date < nxt, or_(PjMatOutReqRow.is_stopped.is_(False), PjMatOutReqRow.is_stopped.is_(None))))
    for hdr, row in s.execute(q):
        left = _d(row.req_qty) - _d(row.done_qty)
        if left <= 0:
            continue
        res.row_count += 1
        res.qty += left
        nos.add(hdr.req_no)
    res.doc_count = len(nos)
    res.req_nos = sorted(nos)
    return res


# ---------------------------------------------------------------- 화면이 같이 쓰는 표시·권한 도우미

def project_visible(s: Session, user: Principal, col):
    """조회에서 권한 없는 프로젝트의 행을 빼는 조건(8.3절). 프로젝트가 없는 행은 보인다. 모든 프로젝트를 볼 수 있으면 `None`."""
    ok = pj.accessible_pjt_seqs(s, user)
    if ok is None:
        return None
    return or_(col.is_(None), col.in_(ok or [-1]))


def decorate_rows(s: Session, rows: list[dict], *, biz_unit_seq: int | None = None, onhand: bool = False) -> list[dict]:
    """출고요청·출고 행의 표시 칸: 프로젝트·호기·자재·창고·단위·Lot 코드도움 이름, 규격, WBS 이름, 작업지시번호, (선택) 현재고."""
    from .models import PjWbs

    for f, k in (("pjt_seq", "pjt"), ("unit_seq", "pj_unit"), ("item_seq", "item"), ("wh_seq", "wh"), ("qty_unit_seq", "unit"),
                 ("base_unit_seq", "unit"), ("lot_seq", "lot")):
        if any(f in r for r in rows):
            fill_help(s, rows, f, k)
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r.get("item_seq") for r in rows if r.get("item_seq")} or [-1])))}
    wos = {w.wo_seq: w.wo_no for w in s.scalars(select(PdWorkorder).where(PdWorkorder.wo_seq.in_({r.get("wo_seq") for r in rows if r.get("wo_seq")} or [-1])))}
    for r in rows:
        it = items.get(r.get("item_seq"))
        r["spec"] = it.spec if it else None
        r["wo_no"] = wos.get(r.get("wo_seq"))
        w = s.scalars(select(PjWbs).where(PjWbs.pjt_seq == r.get("pjt_seq"), PjWbs.wbs_key == r["wbs_key"])).first() if r.get("wbs_key") and r.get("pjt_seq") else None
        r["wbs_seq"], r["wbs_cd"], r["wbs_nm"] = (w.wbs_seq, w.wbs_order, w.wbs_name) if w else (None, None, None)
        if onhand and r.get("item_seq"):
            r["onhand"] = stock_qty(s, item_seq=r["item_seq"], pjt_seq=r.get("pjt_seq"), unit_seq=r.get("unit_seq"), wh_seq=r.get("wh_seq"),
                                    biz_unit_seq=biz_unit_seq)
    return rows


def resolve_wbs(s: Session, row: dict, i: int, errs, block: str) -> None:
    """화면이 WBS를 코드도움(`wbs_seq`)으로 골랐으면 키(`wbs_key`)로 바꾸고, 그 프로젝트의 WBS인지 본다."""
    from .models import PjWbs

    if row.get("wbs_seq") and not row.get("wbs_key"):
        w = s.get(PjWbs, int(row["wbs_seq"]))
        row["wbs_key"] = w.wbs_key if w else None
    if row.get("wbs_key") and (not row.get("pjt_seq") or s.scalars(select(PjWbs.wbs_seq).where(
            PjWbs.pjt_seq == row["pjt_seq"], PjWbs.wbs_key == row["wbs_key"])).first() is None):
        errs.add(block, i, "wbs_seq", "이 프로젝트의 WBS가 아닙니다.")


def check_wo(s: Session, row: dict, i: int, errs, block: str) -> None:
    """작업지시번호가 있으면 04 작업지시이고 같은 프로젝트의 것이어야 한다."""
    if not row.get("wo_seq"):
        return
    wo = s.get(PdWorkorder, int(row["wo_seq"]))
    if wo is None:
        errs.add(block, i, "wo_seq", "없는 작업지시입니다.")
    elif wo.pjt_seq != row.get("pjt_seq"):
        errs.add(block, i, "wo_seq", "작업지시의 프로젝트가 행의 프로젝트와 다릅니다.")


_ = (PjMatOut,)
