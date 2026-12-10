"""프로젝트구매발주 도우미 (ERP 03 5.7·5.9·5.10절, 7.1·7.2·7.4·7.7절).

프로젝트구매발주입력·프로젝트구매발주품목조회·프로젝트구매납기정보등록·프로젝트자재구매진행조회와 다음 묶음(납품·입고)이 같이 쓴다.

발주 쪽 불변식(다음 묶음이 지켜야 한다):
- 발주 행의 `delv_qty`·`in_qty`·`delv_progress`·`in_progress`는 납품·입고 저장·삭제와 같은 트랜잭션에서 `sync_po_progress`로 다시 합산한다(7.1절).
  납품수량은 `pu_delv_row`(원천 `PUPO`)의 합, 입고수량은 그 납품 행에서 나온 `pu_in_row`의 합이다.
- 품의 행의 `po_qty`·`progress`는 발주 행(원천 `PUAPPRO`)의 발주수량 합이다(`po_bulk.sync_appro_po_qty`). 발주 행의 중단은 이 합에 영향을 주지 않는다.
- 납품이 진행된 발주 행은 지울 수 없고 발주수량을 납품수량 밑으로 줄일 수 없다. 납기 변경 이력(`pu_po_due_hist`)이 있는 발주 행은 지울 수 없다(이력은 지우지 않는다).
- 발주 행의 `due_date`를 바꾸는 길은 발주입력과 납기정보등록뿐이고 둘 다 `record_due_change`로 이력을 남긴다. `orig_due_date`는 바뀌지 않는다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, NotFound
from plant_common.web.principal import Principal

from ..pj import services as pj
from . import doc_common as dc
from .models import PuDelv, PuDelvRow, PuInRow, PuPo, PuPoDueHist, PuPoRow

ENTRY_PO = "발주입력"
ENTRY_DUE = "납기정보등록"
DELV_PROGRESS_NOT_SAME = "구매거래처·내외자구분·통화가 같은 발주 행끼리만 한 납품으로 넘길 수 있습니다."


# ---------------------------------------------------------------- 납품·입고 수량과 진행상태 (7.1절)


def delv_qty_of(s: Session, po_seq: int, serl: int) -> Decimal:
    """발주 행을 원천(`PUPO`)으로 한 납품 행의 납품수량 합."""
    return Decimal(s.scalar(select(func.coalesce(func.sum(PuDelvRow.delv_qty), 0)).where(
        PuDelvRow.from_kind == "PUPO", PuDelvRow.from_seq == po_seq, PuDelvRow.from_serl == serl)) or 0)


def in_qty_of(s: Session, po_seq: int, serl: int) -> Decimal:
    """발주 행의 납품 행에서 나온 입고 행의 입고수량 합."""
    return Decimal(s.scalar(
        select(func.coalesce(func.sum(PuInRow.in_qty), 0))
        .join(PuDelvRow, (PuInRow.delv_seq == PuDelvRow.delv_seq) & (PuInRow.delv_serl == PuDelvRow.serl))
        .where(PuDelvRow.from_kind == "PUPO", PuDelvRow.from_seq == po_seq, PuDelvRow.from_serl == serl)) or 0)


def delivered_qty(s: Session, r: PuPoRow) -> Decimal:
    """수정·삭제 잠금(7.4절)이 보는 납품수량: 행의 값과 납품 행의 합 중 큰 쪽."""
    return max(Decimal(r.delv_qty or 0), delv_qty_of(s, r.po_seq, r.serl))


def sync_po_progress(s: Session, keys: set[tuple[int, int]]) -> None:
    """발주 행의 납품수량·입고수량과 진행상태를 납품·입고 행에서 다시 합산한다(7.1절 "납품수량 ≥ 발주수량 → 완료", "입고수량 ≥ 발주수량 → 완료").

    납품·입고 화면이 저장·삭제와 같은 트랜잭션에서 부른다. `keys`는 (`po_seq`, `serl`)."""
    s.flush()
    for po_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        r = s.get(PuPoRow, (po_seq, serl))
        if r is None:
            continue
        r.delv_qty = delv_qty_of(s, po_seq, serl)
        r.in_qty = in_qty_of(s, po_seq, serl)
        r.delv_progress = code("5006", "완료" if r.delv_qty >= r.po_qty else "미완료", session=s)
        r.in_progress = code("5006", "완료" if r.in_qty >= r.po_qty else "미완료", session=s)
    s.flush()


def open_delv_qty(r: PuPoRow) -> Decimal:
    """미납수량 = 발주수량 − 납품수량."""
    return max(Decimal(r.po_qty or 0) - Decimal(r.delv_qty or 0), Decimal(0))


# ---------------------------------------------------------------- 납기와 지연 (7.7절)


def last_delv_date(s: Session, po_seq: int, serl: int) -> date | None:
    return s.scalar(select(func.max(PuDelv.delv_date)).join(PuDelvRow, PuDelvRow.delv_seq == PuDelv.delv_seq).where(
        PuDelvRow.from_kind == "PUPO", PuDelvRow.from_seq == po_seq, PuDelvRow.from_serl == serl))


def delay_days(r: PuPoRow, base_date: date, last_delivery: date | None) -> int:
    """지연일수 = 기준일 − 현재 납품예정일(0보다 작으면 0). 기준일은 미납수량이 있으면 `base_date`(오늘), 다 납품됐으면 마지막 납품일(7.7절).
    중단된 행은 0이다."""
    if r.is_stopped or r.due_date is None:
        return 0
    base = base_date if open_delv_qty(r) > 0 else last_delivery
    if base is None:
        return 0
    return max((base - r.due_date).days, 0)


def due_change_count(s: Session, po_seq: int, serl: int) -> int:
    """납기를 실제로 바꾼 횟수(변경전 ≠ 변경후인 이력 줄 수)."""
    return int(s.scalar(select(func.count()).select_from(PuPoDueHist).where(
        PuPoDueHist.po_seq == po_seq, PuPoDueHist.po_serl == serl, PuPoDueHist.before_due_date != PuPoDueHist.after_due_date)) or 0)


def has_due_hist(s: Session, po_seq: int, serl: int | None = None) -> bool:
    q = select(PuPoDueHist.hist_seq).where(PuPoDueHist.po_seq == po_seq)
    if serl is not None:
        q = q.where(PuPoDueHist.po_serl == serl)
    return s.scalars(q.limit(1)).first() is not None


def record_due_change(s: Session, po: PuPo, r: PuPoRow, *, before: date | None, after: date, reason: str, entry: str,
                      reply_date: date | None = None, delay_reason: str | None = None) -> PuPoDueHist:
    """발주 행의 납기 변경(또는 사유만 남기기) 이력 한 줄(5.7·5.10절). 이력은 지우거나 고치지 않는다. `before == after`면 사유만 남긴 줄이다.
    호출한 쪽이 `r.due_date`를 바꾼다."""
    s.flush()
    n = int(s.scalar(select(func.coalesce(func.max(PuPoDueHist.chg_no), 0)).where(
        PuPoDueHist.po_seq == r.po_seq, PuPoDueHist.po_serl == r.serl)) or 0) + 1
    h = PuPoDueHist(po_seq=r.po_seq, po_serl=r.serl, chg_no=n, before_due_date=before, after_due_date=after, chg_reason=reason,
                    vendor_reply_date=reply_date, delay_reason=delay_reason, entry_screen=entry, biz_unit_seq=po.biz_unit_seq)
    s.add(h)
    s.flush()
    return h


# ---------------------------------------------------------------- 발주 행 → 납품입력 init (5.9절 Jump, 5.7절 Jump)


def init_delv_from_po(s: Session, user: Principal, keys: list[tuple[int, int]]) -> dict:
    """발주 행을 프로젝트구매납품입력의 새 문서 `init`으로 바꾼다(5.9절). 미납수량이 있는 `미완료` 행만, 같은 구매거래처 행끼리만 넘긴다(7.2절).

    납품 머리는 거래처·내외자구분·통화·환율이 하나라서 이 값도 같아야 넘길 수 있다. 납품수량 = 미납수량, 프로젝트·호기·WBS·품목·단위·제조사·창고·단가는
    발주 행 그대로(승계)이고 `from_kind = 'PUPO'`다. 검사구분·Lot은 납품입력 화면이 정한다. 저장은 납품입력 화면이 한다.
    """
    from ...lookups import fill_help
    from .delv_services import default_insp_kind
    from .req_services import fill_item_rows

    if not keys:
        raise Conflict("납품으로 넘길 발주 행을 고르십시오.")
    pairs: list[tuple[PuPo, PuPoRow]] = []
    for po_seq, serl in dict.fromkeys(keys):  # 같은 행 키를 두 번 보내도 한 행으로 센다
        r = s.get(PuPoRow, (po_seq, serl))
        po = s.get(PuPo, po_seq)
        if r is None or po is None:
            raise NotFound("발주 행이 없습니다. 다시 조회하십시오.")
        label = f"{po.po_no}-{r.serl}"
        if po.doc_kind != "PJT":
            raise Conflict(f"{label}: 일반 구매발주는 프로젝트구매납품으로 넘길 수 없습니다.")
        if r.is_stopped:
            raise Conflict(f"{label}: 중단된 행은 납품으로 넘길 수 없습니다.")
        if r.delv_progress == code("5006", "완료", session=s) or open_delv_qty(r) <= 0:
            raise Conflict(f"{label}: 미납수량이 없는 행은 납품으로 넘길 수 없습니다.")
        if r.pjt_seq:
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, new_input=False)
        pairs.append((po, r))
    if len({po.cust_seq for po, _ in pairs}) > 1:
        raise Conflict("같은 구매거래처의 발주 행끼리만 한 납품으로 넘길 수 있습니다.")
    if len({(po.in_out_kind, po.cur_code, po.ex_rate) for po, _ in pairs}) > 1 or len({po.biz_unit_seq for po, _ in pairs}) > 1:
        raise Conflict(DELV_PROGRESS_NOT_SAME)
    first = pairs[0][0]
    mode = dc.krw_mode(s)
    rows = []
    for po, r in pairs:
        qty = open_delv_qty(r)
        rows.append({"_state": "A", "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "wbs_key": r.wbs_key, "item_seq": r.item_seq,
                     "unit_code": r.unit_code, "maker": r.maker, "delv_qty": qty, "price": r.price, "is_vat_incl": bool(r.is_vat_incl),
                     "vat_rate": r.vat_rate, "wh_seq": r.wh_seq, "from_kind": "PUPO", "from_seq": r.po_seq, "from_serl": r.serl,
                     "po_no": po.po_no, "insp_kind": default_insp_kind(s, r.item_seq),  # 5.11절: 기본값은 품목의 수입검사여부
                     **dc.calc_row(qty=qty, price=r.price, ex_rate=po.ex_rate, vat_rate=r.vat_rate, is_vat_incl=bool(r.is_vat_incl),
                                   mode=mode)})
    head = {"biz_unit_seq": first.biz_unit_seq, "delv_date": clock.today(), "dept_seq": user.dept_seq or first.dept_seq,
            "emp_seq": user.emp_seq or first.emp_seq, "cust_seq": first.cust_seq, "in_out_kind": first.in_out_kind,
            "cur_code": first.cur_code, "ex_rate": first.ex_rate, **dc.head_sums(rows)}
    for f, k in (("dept_seq", "dept"), ("emp_seq", "emp"), ("cust_seq", "cust")):
        fill_help(s, [head], f, k)
    return {"head": head, "sheets": {"items": fill_item_rows(s, rows)}}


# ---------------------------------------------------------------- 진행조회 행 → 자재출고요청 init (5.8절 Jump)


def init_out_req_from_status(s: Session, user: Principal, rows: list[dict]) -> dict:
    """진행조회에서 고른 줄을 02의 프로젝트자재출고요청 새 문서 `init`으로 바꾼다(5.8절 Jump [프로젝트자재출고요청]).

    요청수량 = 입고수량 − 출고요청수량(입고됐는데 아직 출고를 요청하지 않은 만큼). 0 이하인 줄은 넘기지 않는다.
    줄은 (`pjt_seq`, `bom_serl`, `unit_seq`)로 찾는다. 출고요청 행의 원천은 재료자원(`from_kind = 'PJBOM'`)이다(02 6.9절).
    """
    from ...lookups import fill_help
    from .req_services import fill_item_rows
    from .services import procurement_status_rows

    picked = [(int(x["pjt_seq"]), int(x["bom_serl"]), x.get("unit_seq") or None) for x in rows if x.get("pjt_seq") and x.get("bom_serl")]
    if not picked:
        raise Conflict("출고를 요청할 줄을 고르십시오.")
    out: list[dict] = []
    biz: set[int | None] = set()
    cache: dict[int, list[dict]] = {}
    for pjt_seq, bom_serl, unit_seq in picked:
        p = pj.validate_project_ref(s, pjt_seq, unit_seq=unit_seq, user=user, new_input=False)
        biz.add(p.biz_unit_seq)
        if pjt_seq not in cache:
            cache[pjt_seq] = procurement_status_rows(s, biz_unit_seq=p.biz_unit_seq, pjt_seq=pjt_seq)
        line = next((x for x in cache[pjt_seq] if x["bom_serl"] == bom_serl and x["unit_seq"] == unit_seq), None)
        if line is None:
            raise NotFound("진행조회의 줄을 찾지 못했습니다. 다시 조회하십시오.")
        qty = Decimal(line["in_qty"]) - Decimal(line["out_req_qty"])
        if qty <= 0:
            continue
        out.append({"_state": "A", "pjt_seq": pjt_seq, "unit_seq": unit_seq, "item_seq": line["item_seq"],
                    "qty_unit_seq": line["pur_unit_seq"], "req_qty": qty, "from_kind": "PJBOM", "from_seq": pjt_seq,
                    "from_serl": bom_serl})
    if not out:
        raise Conflict("출고를 요청할 입고 수량이 없습니다(입고된 수량에서 이미 요청한 수량을 뺀 값이 0입니다).")
    if len(biz) > 1:
        raise Conflict("사업단위가 다른 프로젝트의 줄은 한 출고요청에 담을 수 없습니다.")
    head = {"biz_unit_seq": biz.pop() or user.biz_unit_seq, "req_date": clock.today(), "req_kind": "출고요청",
            "req_emp_seq": user.emp_seq, "req_dept_seq": user.dept_seq}
    fill_help(s, [head], "req_dept_seq", "dept")
    fill_help(s, [head], "req_emp_seq", "emp")
    fill_help(s, [head], "biz_unit_seq", "biz_unit")
    fill_item_rows(s, out, unit_field="qty_unit_seq")
    return {"head": head, "sheets": {"items": out}}
