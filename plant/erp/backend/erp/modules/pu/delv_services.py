"""프로젝트구매납품 도우미 (ERP 03 5.11·5.12절, 7.1·7.2·7.4·7.6절).

프로젝트구매납품입력·프로젝트구매납품품목조회와 구매입고 도우미(`in_services.py`)가 같이 쓴다.

납품 쪽 불변식:
- 납품 행의 원천은 늘 발주 행(`from_kind = 'PUPO'`)이다. 프로젝트·호기·WBS·품목·단위는 발주 행에서 승계하고 바꿀 수 없다(7.2절).
- 입고나 검사의뢰가 만들어진 납품 행(`row_lock_reason`)은 수정할 수 없다(5.11절 문구 그대로). 입고가 만들어진 행은 지울 수도 없다(자동입고된 건은
  입고를 먼저 지우는 처리(2차)가 필요하다). 검사의뢰만 있는 행은 지울 수 있다: 04의 `cancel_insp_req`로 의뢰를 먼저 지우고(`cancel_row_insp`),
  검사가 시작된 의뢰면 04의 사유로 막는다.
- 납품을 저장·삭제하면 같은 트랜잭션에서 발주 행의 납품수량·진행상태를 다시 합산한다(`po_services.sync_po_progress`).
- 납품수량은 발주 행 미납수량 × (1 + `PU_OVER_DELV_RATE`)를 넘을 수 없다(5.11절).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, FieldError, Invalid
from plant_common.settings import env_bool, env_value
from plant_common.web.principal import Principal

from ..da.models import DaItem
from . import doc_common as dc
from . import in_services as ins
from . import po_services as pos
from .models import PuDelv, PuDelvRow, PuInRow, PuPoRow

FROM_PO = "PUPO"


# ---------------------------------------------------------------- 잠금 (5.11절, 7.4절)


def row_lock_reason(s: Session, d: PuDelvRow, *, for_delete: bool = False) -> str | None:
    """입고나 검사의뢰가 만들어진 납품 행은 수정할 수 없다(5.11절). 삭제(`for_delete`)는 입고가 만들어진 행만 막고,
    검사의뢰는 `cancel_row_insp`가 지운다."""
    if d.insp_req_seq is not None and not for_delete:
        return "수입검사 의뢰가 만들어진 납품 행은 고치거나 지울 수 없습니다."
    if Decimal(d.in_qty or 0) > 0 or Decimal(d.pass_qty or 0) > 0 or Decimal(d.fail_qty or 0) > 0 or s.scalars(
            select(PuInRow.in_seq).where(PuInRow.delv_seq == d.delv_seq, PuInRow.delv_serl == d.serl).limit(1)).first() is not None:
        return "입고가 만들어진 납품 행은 고치거나 지울 수 없습니다(자동입고된 건은 입고를 먼저 지워야 합니다)."
    return None


# ---------------------------------------------------------------- 검사구분 (5.11절)


def default_insp_kind(s: Session, item_seq: int) -> str:
    """검사구분의 기본값 = 품목의 수입검사여부(켜져 있으면 `미검사`, 아니면 `무검사`)."""
    it = s.get(DaItem, item_seq)
    return code("6030", "미검사" if it is not None and it.in_insp_yn else "무검사", session=s)


def check_insp_kind(s: Session, kind: str | None, i: int, errs: Errors) -> None:
    if kind and code_name(kind, session=s) not in ("무검사", "미검사"):
        errs.add("items", i, "insp_kind", "납품의 검사구분은 무검사 또는 미검사입니다.")


# ---------------------------------------------------------------- 납품수량 한도 (5.11절)


def over_delv_rate(s: Session) -> Decimal:
    try:
        return max(Decimal(str(env_value("PU_OVER_DELV_RATE", "0", session=s) or 0)), Decimal(0))
    except ArithmeticError:
        return Decimal(0)


def check_over_delivery(s: Session, delv_seq: int, first_row: dict[tuple[int, int], int]) -> None:
    """발주 행마다 이번 납품의 수량 합이 (발주수량 − 다른 납품의 수량) × (1 + 허용률)을 넘지 않는가. `first_row`는 발주 행 → 요청의 행 순서."""
    errs = Errors()
    rate = over_delv_rate(s)
    for (po_seq, serl), idx in sorted(first_row.items()):
        pr = s.get(PuPoRow, (po_seq, serl))
        if pr is None:
            continue
        total = pos.delv_qty_of(s, po_seq, serl)
        this = Decimal(s.scalar(select(func.coalesce(func.sum(PuDelvRow.delv_qty), 0)).where(
            PuDelvRow.delv_seq == delv_seq, PuDelvRow.from_kind == FROM_PO, PuDelvRow.from_seq == po_seq,
            PuDelvRow.from_serl == serl)) or 0)
        others = total - this
        open_qty = max(Decimal(pr.po_qty) - others, Decimal(0))
        allowed = (open_qty * (1 + rate / 100)).quantize(Decimal("0.00001"))
        if this > allowed:
            errs.add("items", idx, "delv_qty",
                     f"발주 행의 미납수량 {dc.fmt_dec(open_qty)}"
                     + (f"에 허용률 {dc.fmt_dec(rate)}%를 더한 {dc.fmt_dec(allowed)}" if rate else "")
                     + f"을(를) 넘는 납품입니다(납품수량 {dc.fmt_dec(this)}).")
    errs.raise_if_any()


# ---------------------------------------------------------------- Lot·검사의뢰·자동입고 (04 연결)


def register_row_lot(s: Session, dv: PuDelv, obj: PuDelvRow, *, lot_no: str | None, heat_no: str | None, mill_cert_no: str | None,
                     row_index: int) -> None:
    """Lot 관리 품목은 04의 Lot 등록 처리를 불러 `lot_seq`를 남긴다(5.11절). 아니면 `lot_seq`를 비운다."""
    from ..lg import services as lg

    it = s.get(DaItem, obj.item_seq)
    if it is None or not it.is_lot:
        obj.lot_seq = None
        return
    try:
        obj.lot_seq = lg.register_lot(s, item_seq=obj.item_seq, lot_no=lot_no or "", src_kind="PUDELV", src_seq=dv.delv_seq,
                                      src_serl=obj.serl, heat_no=heat_no, mill_cert_no=mill_cert_no, maker_name=obj.maker,
                                      cust_seq=dv.cust_seq, first_in_date=dv.delv_date)
    except Invalid as e:
        raise Invalid(e.message, [FieldError("items", row_index, "lot_no" if "LotNo" in e.message else "heat_no", e.message)]) from None


def request_inspection(s: Session, dv: PuDelv, obj: PuDelvRow) -> None:
    """미검사 행은 04의 검사의뢰 생성 처리를 부른다(검사종류 수입검사, 원천 `PUDELV` = 이 납품 행)."""
    from ..qc import services as qc

    if obj.insp_kind != code("6030", "미검사", session=s):
        return
    obj.insp_req_seq = qc.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=dv.delv_seq, src_serl=obj.serl,
                                          item_seq=obj.item_seq, req_qty=Decimal(obj.delv_qty), req_date=dv.delv_date,
                                          biz_unit_seq=dv.biz_unit_seq, lot_seq=obj.lot_seq, pjt_seq=obj.pjt_seq,
                                          unit_seq=obj.unit_seq, cust_seq=dv.cust_seq)


def cancel_row_insp(s: Session, d: PuDelvRow) -> bool:
    """납품 행을 지우기 전에 04의 검사의뢰 취소 처리를 불러 의뢰를 지우고 `insp_req_seq`를 비운다(5.11절, 04 6.5절).
    의뢰가 없으면 `False`. 검사가 시작된 의뢰면 `Conflict`(행 번호를 앞에 붙인 04의 사유)."""
    from ..qc import services as qc

    try:
        done = qc.cancel_insp_req(s, src_kind="PUDELV", src_seq=d.delv_seq, src_serl=d.serl)
    except Conflict as e:
        raise Conflict(f"행 {d.serl}: {e}") from e
    d.insp_req_seq = None
    return done


def auto_in(s: Session, dv: PuDelv, objs: list[PuDelvRow], user: Principal | None) -> int:
    """무검사 행이고 `PU_AUTO_IN_NOINSP`가 켜져 있으면 같은 수량·Lot으로 구매입고(입고구분 납품자동)를 만든다. 입고일 = 납품일(5.11절).
    만든 입고 행 수를 돌려준다."""
    if not env_bool("PU_AUTO_IN_NOINSP", True, session=s):
        return 0
    no_insp = code("6030", "무검사", session=s)
    targets = [(d, ins.capacity(s, d), d.lot_seq) for d in objs if d.insp_kind == no_insp and ins.capacity(s, d) > 0]
    if not targets:
        return 0
    ins.create_in_doc(s, delv=dv, items=targets, in_date=dv.delv_date, in_kind="납품자동", user=user)
    return len(targets)
