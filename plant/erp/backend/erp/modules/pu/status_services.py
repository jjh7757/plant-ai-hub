"""프로젝트자재구매진행 행 만들기 (ERP 03 5.8절, 7.1·7.7절, 9.1절 IF-PMS-08 자재 부분).

`services.procurement_status_rows`가 이 파일을 부른다(진행조회 화면과 IF-PMS-08 예약 작업이 같은 함수를 쓴다).
테이블은 읽기만 한다: 03(요청·품의·발주·납품·입고), 02(`pj_bom`·`pj_mat_out_req_row`·`pj_mat_out_row`·`pj_unit`·`pj_project`), 04(`lg_stock`).

행의 기준과 줄 나누기(5.8절):
- 행의 기준은 재료자원(`pj_bom`) 중 조달구분(7010)의 구매여부(추가 열 1)가 켜진 행이다. 지운 표시(`del_yn`)가 선 행은 요청이 한 번이라도 나간 것만 보인다.
- 호기가 있는 재료자원 행은 그 호기 한 줄(필요수량 = 총소요량). 호기가 빈 행은 그 행에서 나간 요청 행의 호기별로 줄을 나누고
  호기를 비운 요청과 요청 전 잔량은 "호기 공통" 줄(`unit_seq = None`)에 둔다. 줄들의 필요수량 합 = 재료자원 총소요량.
  (호기 줄의 필요수량 = 그 호기로 나간 요청수량, 공통 줄 = 총소요량 − 호기 줄 합. 호기 줄 합이 총소요량을 넘으면 공통 줄은 0이고 그 줄은
  공통 줄에 요청이 없으면 만들지 않는다.)
- 요청 이후 수량은 `from_kind/from_seq/from_serl`을 따라 모은다. 중단된 행은 "이미 진행한 만큼"만 센다(7.1절과 같다:
  요청 − 품의진행, 품의 − 발주, 발주 − 납품 중 중단 행의 미진행 잔량은 빼고 센다). 그래서 중단된 요청의 미품의 잔량은 재료자원 잔량으로 돌아간다.
- 진행 단계: 그 줄에서 가장 앞선 단계(요청 전 · 요청 · 품의 · 발주 · 납품 · 입고). 단계의 수량이 0보다 커야 그 단계에 닿은 것이다.
- 출고요청수량·출고수량·프로젝트재고는 (프로젝트, 호기, 품목) 축으로 읽는다(출고요청·출고는 재료자원 행이 아니라 프로젝트·호기·품목을 가리킨다, 02 6.9절).
  같은 (프로젝트, 호기, 품목)이 여러 줄에 나오면 앞선 줄 한 곳에만 넣어 두 번 세지 않는다.

납기(7.7절): 납품예정일은 그 줄에서 중단되지 않은 발주 행 가운데 미납이 남은 행의 가장 늦은 `due_date`(없으면 모든 행 중 가장 늦은 것)이고
최초 납품예정일은 같은 행의 `orig_due_date`다. 지연일수는 중단되지 않은 발주 행마다 `max(0, 기준일 − due_date)`를 구해 가장 큰 값이다.
기준일은 그 행에 미납수량이 있으면 `base_date`(오늘), 다 납품됐으면 마지막 납품일이다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code

ZERO = Decimal(0)
STAGES = ("요청 전", "요청", "품의", "발주", "납품", "입고")
PROC_MAJOR = "7010"


def eff(qty: Decimal, done: Decimal, stopped: bool) -> Decimal:
    """중단된 행은 이미 진행한 만큼만 센다(7.1절): `qty − 미진행 잔량`."""
    return min(done, qty) if stopped else qty


@dataclass
class _Line:
    pjt_seq: int
    bom_serl: int
    unit_seq: int | None
    need: Decimal = ZERO
    req_qty: Decimal = ZERO
    appro_qty: Decimal = ZERO
    po_qty: Decimal = ZERO
    delv_qty: Decimal = ZERO
    in_qty: Decimal = ZERO
    req_stopped: bool = False
    appro_stopped: bool = False
    po_stopped: bool = False
    req_nos: set = field(default_factory=set)
    req_dates: set = field(default_factory=set)
    req_cust: tuple | None = None  # (정렬값, cust_seq) 가장 늦은 요청 행의 거래처
    appro_cust: tuple | None = None
    po_rows: list = field(default_factory=list)  # (PuPoRow, 납품수량, 마지막 납품일)
    last_po: tuple | None = None  # (po_date, po_seq, po_no, cust_seq)


def _proc_flags(s: Session) -> dict[str, tuple[str, bool]]:
    from ..sy.models import SyMinorCode

    return {m.minor_cd: (m.minor_name, (m.attr1 or "") in ("1", "true", "True"))
            for m in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == PROC_MAJOR))}


def build_rows(s: Session, *, biz_unit_seq: int, pjt_seq: int | None, base_date: date | None) -> list[dict]:
    from ..pj.models import PjProject

    today = base_date or clock.today()
    flags = _proc_flags(s)
    q = select(PjProject).where(PjProject.is_current == True, PjProject.is_confirmed == True,  # noqa: E712
                                PjProject.biz_unit_seq == biz_unit_seq)
    if pjt_seq is not None:
        q = q.where(PjProject.pjt_seq == pjt_seq)
    out: list[dict] = []
    for p in s.scalars(q.order_by(PjProject.pjt_no, PjProject.pjt_seq)):
        out.extend(_project_rows(s, p, flags, today))
    return out


def _project_rows(s: Session, p, flags: dict, today: date) -> list[dict]:
    from ..da.models import DaItem
    from ..lg.models import LgStock
    from ..pj.models import PjBom, PjMatOut, PjMatOutReq, PjMatOutReqRow, PjMatOutRow, PjUnit
    from .models import PuAppro, PuApproRow, PuDelv, PuDelvRow, PuInRow, PuPo, PuPoRow, PuReq, PuReqRow

    pjt = p.pjt_seq
    boms = {b.serl: b for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt).order_by(PjBom.serl))}
    if not boms:
        return []
    units = {u.unit_seq: u for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt))}

    # ---- 요청 → 품의 → 발주 → 납품 → 입고 사슬을 줄에 묶는다
    from_bom = and_(PuReqRow.from_kind == "PJBOM", PuReqRow.from_seq == pjt)
    req_line: dict[tuple, tuple] = {}
    lines: dict[tuple, _Line] = {}

    def line_of(bom_serl: int, unit_seq: int | None) -> _Line:
        k = (bom_serl, unit_seq)
        if k not in lines:
            lines[k] = _Line(pjt, bom_serl, unit_seq)
        return lines[k]

    appro_by_req: dict[tuple, Decimal] = {}
    po_by_appro: dict[tuple, Decimal] = {}
    delv_by_po: dict[tuple, Decimal] = {}

    reqs = list(s.execute(select(PuReqRow, PuReq).join(PuReq, PuReq.req_seq == PuReqRow.req_seq).where(from_bom)))
    appros = list(s.execute(
        select(PuApproRow, PuAppro, PuReqRow).join(PuAppro, PuAppro.appro_seq == PuApproRow.appro_seq)
        .join(PuReqRow, and_(PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == PuReqRow.req_seq,
                             PuApproRow.from_serl == PuReqRow.serl)).where(from_bom)))
    pos = list(s.execute(
        select(PuPoRow, PuPo, PuApproRow).join(PuPo, PuPo.po_seq == PuPoRow.po_seq)
        .join(PuApproRow, and_(PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == PuApproRow.appro_seq,
                               PuPoRow.from_serl == PuApproRow.serl))
        .join(PuReqRow, and_(PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == PuReqRow.req_seq,
                             PuApproRow.from_serl == PuReqRow.serl)).where(from_bom)))
    delvs = list(s.execute(
        select(PuDelvRow, PuDelv, PuPoRow).join(PuDelv, PuDelv.delv_seq == PuDelvRow.delv_seq)
        .join(PuPoRow, and_(PuDelvRow.from_kind == "PUPO", PuDelvRow.from_seq == PuPoRow.po_seq,
                            PuDelvRow.from_serl == PuPoRow.serl))
        .join(PuApproRow, and_(PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == PuApproRow.appro_seq,
                               PuPoRow.from_serl == PuApproRow.serl))
        .join(PuReqRow, and_(PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == PuReqRow.req_seq,
                             PuApproRow.from_serl == PuReqRow.serl)).where(from_bom)))
    ins = list(s.execute(
        select(PuInRow, PuDelvRow).join(PuDelvRow, and_(PuInRow.delv_seq == PuDelvRow.delv_seq, PuInRow.delv_serl == PuDelvRow.serl))
        .join(PuPoRow, and_(PuDelvRow.from_kind == "PUPO", PuDelvRow.from_seq == PuPoRow.po_seq, PuDelvRow.from_serl == PuPoRow.serl))
        .join(PuApproRow, and_(PuPoRow.from_kind == "PUAPPRO", PuPoRow.from_seq == PuApproRow.appro_seq,
                               PuPoRow.from_serl == PuApproRow.serl))
        .join(PuReqRow, and_(PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == PuReqRow.req_seq,
                             PuApproRow.from_serl == PuReqRow.serl)).where(from_bom)))

    for a, _h, rq in appros:
        appro_by_req[(rq.req_seq, rq.serl)] = appro_by_req.get((rq.req_seq, rq.serl), ZERO) + Decimal(a.appro_qty or 0)
    for po, _h, a in pos:
        po_by_appro[(a.appro_seq, a.serl)] = po_by_appro.get((a.appro_seq, a.serl), ZERO) + Decimal(po.po_qty or 0)
    for d, _h, po in delvs:
        delv_by_po[(po.po_seq, po.serl)] = delv_by_po.get((po.po_seq, po.serl), ZERO) + Decimal(d.delv_qty or 0)

    # 요청 행
    for r, h in reqs:
        bom = boms.get(r.from_serl)
        if bom is None:
            continue
        unit = bom.unit_seq or r.unit_seq
        ln = line_of(r.from_serl, unit)
        req_line[(r.req_seq, r.serl)] = (r.from_serl, unit)
        ln.req_qty += eff(Decimal(r.req_qty or 0), appro_by_req.get((r.req_seq, r.serl), ZERO), bool(r.is_stopped))
        ln.req_stopped = ln.req_stopped or bool(r.is_stopped)
        ln.req_nos.add(h.req_no)
        ln.req_dates.add(h.req_date)
        if r.cust_seq and (ln.req_cust is None or (h.req_date, h.req_seq) >= ln.req_cust[0]):
            ln.req_cust = ((h.req_date, h.req_seq), r.cust_seq)
    # 품의 행
    appro_line: dict[tuple, tuple] = {}
    for a, h, rq in appros:
        lk = req_line.get((rq.req_seq, rq.serl))
        if lk is None:
            continue
        ln = lines[lk]
        appro_line[(a.appro_seq, a.serl)] = lk
        ln.appro_qty += eff(Decimal(a.appro_qty or 0), po_by_appro.get((a.appro_seq, a.serl), ZERO), bool(a.is_stopped))
        ln.appro_stopped = ln.appro_stopped or bool(a.is_stopped)
        if a.cust_seq and (ln.appro_cust is None or (h.appro_date, h.appro_seq) >= ln.appro_cust[0]):
            ln.appro_cust = ((h.appro_date, h.appro_seq), a.cust_seq)
    # 납품: 발주 행별 납품수량과 마지막 납품일
    last_delv: dict[tuple, date] = {}
    delv_line: dict[tuple, tuple] = {}
    po_line: dict[tuple, tuple] = {}
    for po, _h, a in pos:
        lk = appro_line.get((a.appro_seq, a.serl))
        if lk is not None:
            po_line[(po.po_seq, po.serl)] = lk
    for d, h, po in delvs:
        lk = po_line.get((po.po_seq, po.serl))
        if lk is None:
            continue
        delv_line[(d.delv_seq, d.serl)] = lk
        k = (po.po_seq, po.serl)
        if h.delv_date and (k not in last_delv or h.delv_date > last_delv[k]):
            last_delv[k] = h.delv_date
        lines[lk].delv_qty += Decimal(d.delv_qty or 0)
    for i, d in ins:
        lk = delv_line.get((d.delv_seq, d.serl))
        if lk is not None:
            lines[lk].in_qty += Decimal(i.in_qty or 0)
    # 발주 행
    for po, h, a in pos:
        lk = po_line.get((po.po_seq, po.serl))
        if lk is None:
            continue
        ln = lines[lk]
        delivered = delv_by_po.get((po.po_seq, po.serl), ZERO)
        ln.po_qty += eff(Decimal(po.po_qty or 0), delivered, bool(po.is_stopped))
        ln.po_stopped = ln.po_stopped or bool(po.is_stopped)
        ln.po_rows.append((po, delivered, last_delv.get((po.po_seq, po.serl))))
        key = (h.po_date, h.po_seq)
        if ln.last_po is None or key >= (ln.last_po[0], ln.last_po[1]):
            ln.last_po = (h.po_date, h.po_seq, h.po_no, h.cust_seq)

    # ---- 재료자원 행마다 줄을 정한다
    chosen: list[_Line] = []
    for serl, bom in boms.items():
        if not flags.get(bom.proc_cd or "", ("", False))[1]:
            continue
        total = Decimal(bom.total_qty or 0)
        mine = [ln for (bs, _u), ln in lines.items() if bs == serl]
        if bom.del_yn and not mine:
            continue
        if bom.unit_seq:
            ln = line_of(serl, bom.unit_seq)
            ln.need = total
            chosen.append(ln)
            continue
        unit_lines = [ln for ln in mine if ln.unit_seq is not None]
        for ln in unit_lines:
            ln.need = ln.req_qty
        common = lines.get((serl, None))
        rest = max(total - sum((ln.need for ln in unit_lines), ZERO), ZERO)
        if common is None and rest > 0:
            common = line_of(serl, None)
        if common is not None:
            common.need = rest
            chosen.append(common)
        chosen.extend(unit_lines)

    # ---- 출고요청·출고·재고(프로젝트, 호기, 품목 축)
    req_sum: dict[tuple, Decimal] = {}
    for r, h in s.execute(select(PjMatOutReqRow, PjMatOutReq).join(PjMatOutReq, PjMatOutReq.req_seq == PjMatOutReqRow.req_seq)
                          .where(PjMatOutReqRow.pjt_seq == pjt)):
        if h.req_kind == "반품요청":
            continue
        k = (r.item_seq, r.unit_seq)
        req_sum[k] = req_sum.get(k, ZERO) + Decimal(r.req_qty or 0)
    ret_cd = code("7011", "프로젝트반품", session=s)
    in_cds = {code("7011", "프로젝트출고", session=s), code("7011", "사급출고", session=s)}
    out_sum: dict[tuple, Decimal] = {}
    for r, h in s.execute(select(PjMatOutRow, PjMatOut).join(PjMatOut, PjMatOut.out_seq == PjMatOutRow.out_seq)
                          .where(PjMatOutRow.pjt_seq == pjt)):
        k = (r.item_seq, r.unit_seq)
        if h.out_kind_cd in in_cds:
            out_sum[k] = out_sum.get(k, ZERO) + Decimal(r.qty or 0)
        elif h.out_kind_cd == ret_cd:
            out_sum[k] = out_sum.get(k, ZERO) - Decimal(r.qty or 0)
    stock_sum: dict[tuple, Decimal] = {}
    for st in s.scalars(select(LgStock).where(LgStock.pjt_seq == pjt)):
        k = (st.item_seq, st.unit_seq or None)
        stock_sum[k] = stock_sum.get(k, ZERO) + Decimal(st.qty or 0)

    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({b.item_seq for b in boms.values() if b.item_seq} or [-1])))}
    used_axis: set[tuple] = set()
    rows: list[dict] = []
    for ln in sorted(chosen, key=lambda x: (x.bom_serl, 0 if x.unit_seq is None else 1,
                                            units[x.unit_seq].unit_order if x.unit_seq in units else 9999)):
        bom = boms[ln.bom_serl]
        item_seq = bom.item_seq
        axis = (item_seq, ln.unit_seq)
        out_req = out_q = stock = ZERO
        if axis not in used_axis:
            used_axis.add(axis)
            out_req, out_q, stock = req_sum.get(axis, ZERO), out_sum.get(axis, ZERO), stock_sum.get(axis, ZERO)
        stage = _stage(ln)
        due, orig, delay = _due(ln, today)
        cust = ln.last_po[3] if ln.last_po else (ln.appro_cust[1] if ln.appro_cust else (ln.req_cust[1] if ln.req_cust else None))
        it = items.get(item_seq)
        grade, origin = _grade(p, it)
        pur_unit = bom.pur_unit_seq or (it.purchase_unit_seq or it.base_unit_seq if it else None)
        rows.append({
            "pjt_seq": pjt, "bom_serl": ln.bom_serl, "unit_seq": ln.unit_seq, "item_seq": item_seq,
            "proc_kind": flags.get(bom.proc_cd or "", ("", False))[0], "req_qty": ln.need, "req_row_qty": ln.req_qty,
            "appro_qty": ln.appro_qty, "po_qty": ln.po_qty, "delv_qty": ln.delv_qty, "in_qty": ln.in_qty,
            "out_req_qty": out_req, "out_qty": out_q, "pjt_stock_qty": stock, "stage": stage,
            "last_po_no": ln.last_po[2] if ln.last_po else None, "cust_seq": cust, "orig_due_date": orig, "due_date": due,
            "delay_days": delay,
            # 설계서의 열 가운데 서명 목록에 없는 것(진행조회 화면과 IF-PMS-08이 쓴다)
            "proc_cd": bom.proc_cd, "bom_level": bom.bom_level, "pur_unit_seq": pur_unit, "req_stopped": ln.req_stopped,
            "appro_stopped": ln.appro_stopped, "po_stopped": ln.po_stopped, "bom_check": bool(bom.check_yn),
            "bom_change_note": bom.change_note, "req_nos": sorted(ln.req_nos), "req_dates": sorted(ln.req_dates),
            "sec_grade": grade, "data_origin": origin,
        })
    return rows


def _stage(ln: _Line) -> str:
    if ln.in_qty > 0:
        return "입고"
    if ln.delv_qty > 0:
        return "납품"
    if ln.po_qty > 0:
        return "발주"
    if ln.appro_qty > 0:
        return "품의"
    if ln.req_qty > 0:
        return "요청"
    return "요청 전"


def _due(ln: _Line, today: date) -> tuple[date | None, date | None, int]:
    """(현재 납품예정일, 최초 납품예정일, 지연일수). 7.7절."""
    active = [(po, dq, ld) for po, dq, ld in ln.po_rows if not po.is_stopped]
    if not active:
        return None, None, 0
    open_rows = [x for x in active if Decimal(x[0].po_qty or 0) > x[1]]
    pick = max(open_rows or active, key=lambda x: (x[0].due_date, x[0].po_seq, x[0].serl))
    delay = 0
    for po, dq, ld in active:
        base = today if Decimal(po.po_qty or 0) > dq else ld
        if base is not None and po.due_date is not None:
            delay = max(delay, (base - po.due_date).days)
    return pick[0].due_date, pick[0].orig_due_date, max(delay, 0)


def _grade(p, it) -> tuple[int | None, int | None]:
    """행의 자료 속성 = 프로젝트와 품목 중 높은 쪽(7.13절)."""
    gs = [x for x in (p.sec_grade, getattr(it, "sec_grade", None)) if x is not None]
    os_ = [x for x in (p.data_origin, getattr(it, "data_origin", None)) if x is not None]
    return (max(gs) if gs else None), (max(os_) if os_ else None)
