"""프로젝트 납품기준 매출(S46~S50) 처리 도우미 (ERP 02 5.8·5.9절, 4.4절, 7.9·7.10절, 9절).

| 처리 | 설계서 | 함수 |
|---|---|---|
| 납품품목의 거래명세서 사용량·기납품수량·진행상태 | S46, S47 규칙 3, 4.4절 | `used_qty`, `refresh_deliv`, `deliv_row` |
| 행 금액(수량 × 단가, 부가세 절사, 원화 반올림) | 7.2절 | `calc_values` |
| 거래명세서 [출고/취소] | S47 규칙 2·3·5·6 | `ship_invoice`, `cancel_ship_invoice` |
| 세금계산서(매출) 거래명세서 사용량·입금 배분 | S48, S50 | `refresh_billed`, `bill_received`, `refresh_bill_received` |
| 자동전표 요청 만들기 | 7.9절, 05 7.2절 | `build_invoice_request`, `build_bill_request`, `build_receipt_request` |
| 업무 화면 [전표처리]·[전표취소] | 05 4.4절 | `open_slip_window`, `cancel_slip` |
| 다음 화면으로 넘기는 `init` | S46·S47·S48·S49 Jump | `init_invoice_from_deliv`, `init_bill_from_invoice`, `init_receipt_from_bills` |

이 모듈의 테이블(`sl_pjt_invoice*`, `sl_pjt_tax_bill*`, `sl_pjt_receipt*`)은 화면과 이 파일만 고친다. 납품품목(`pj_deliv_item`)·호기(`pj_unit`)의 기납품수량·납품 칸은
02 안의 같은 묶음이라 여기서 쓴다. 수불은 04 `lg.services`, 전표는 05 `ac.services`, 미결 부적합은 04 `qc.services`의 처리로만 쓴다.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.web.principal import Principal

from erp.lookups import fill_help

from ..ac import services as ac
from ..ac.models import AcSlip, AcSlipRow
from ..da.models import DaBizReg, DaBizUnit, DaDept, DaItem
from ..lg.services import cancel_ledger, record_ledger
from ..qc.services import open_ncr_of_unit
from ..sy.models import SyMinorCode
from . import project_services as ps
from . import services as pj
from .interfaces import pms_delivery as pms
from .matout_services import FROM_DELIV
from .models import (
    PjDelivItem, PjMatOutRow, PjProject, PjType, PjUnit, SlPjtInvoice, SlPjtInvoiceRow, SlPjtReceipt, SlPjtReceiptAlloc,
    SlPjtReceiptRow, SlPjtTaxBill, SlPjtTaxBillRow,
)

ORIGIN_INV, ORIGIN_BILL, ORIGIN_RCPT = "SLINV", "SLTAXBILL", "SLRECEIPT"  # 05 `constants.ORIGIN_KINDS`
FROM_INV = "SLINV"  # 세금계산서 명세의 원천: 거래명세서 행
SLIP_WINDOW = "FrmWACSlipAuto"
DELIV_BASES = ("납품기준", "예산투입진행률+납품기준")  # S46 규칙: 매출인식기준이 납품기준(또는 +납품기준)
SALES_POINT_INV, SALES_POINT_BILL = "출고매출", "세금계산서매출"  # 7006


def dec(v) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


# ---------------------------------------------------------------- 마감·계정

def acc_unit_of(s: Session, biz_unit_seq: int | None) -> int | None:
    bu = s.get(DaBizUnit, biz_unit_seq) if biz_unit_seq else None
    return bu.acc_unit_seq if bu is not None else None


def assert_sales_open(s: Session, on_date: date | None, biz_unit_seq: int | None) -> None:
    """영업매출마감(05 업무마감 `SALES`)이 끝난 달이면 `Conflict`. 사업단위에 회계단위가 없으면 검사할 마감이 없다."""
    unit = acc_unit_of(s, biz_unit_seq)
    if on_date is not None and unit:
        ac.assert_open(s, on_date, "SALES", acc_unit_seq=unit)


def default_accounts(s: Session, biz_unit_seq: int | None) -> dict:
    """자동전표환경설정의 채권계정(외상매출금)·선수금계정과 부가세예수금(25500). 전표는 05가 이 설정으로 계정을 정한다."""
    unit = acc_unit_of(s, biz_unit_seq)
    vat = ac.find_account(s, "25500")
    return {"ar": ac.get_cfg_acct(s, unit, "RECV_ACCT") if unit else None,
            "advance": ac.get_cfg_acct(s, unit, "ADVANCE_ACCT") if unit else None,
            "vat": vat.acct_seq if vat else None}


def slip_no_gen_on(s: Session, biz_unit_seq: int | None) -> bool:
    """자동전표환경설정의 `세금계산서 전표번호 생성 여부`(없으면 예)."""
    from ..ac.models import AcAutoSlipCfg

    unit = acc_unit_of(s, biz_unit_seq)
    if not unit:
        return True
    row = s.scalars(select(AcAutoSlipCfg).where(AcAutoSlipCfg.acc_unit_seq == unit, AcAutoSlipCfg.cfg_kind == "SLIP_NO_GEN",
                                                AcAutoSlipCfg.slip_type_seq.is_(None))).first()
    return row is None or (row.cfg_value or "예") != "아니오"


# ---------------------------------------------------------------- 금액 (7.2절)

def calc_values(s: Session, item_seq: int | None, qty, price, *, rate, is_base: bool, vat_incl: bool = False) -> dict:
    """행 금액. 부가세 = 금액 × 품목 부가세율(원 미만 절사), 원화 = 외화 × 환율(원 미만 반올림). 부가세포함이면 단가가 부가세를 포함한 값이다 [자체]."""
    pct = ps.vat_pct_of_item(s, item_seq)
    q, p = dec(qty), dec(price)
    if vat_incl:
        gross = (q * p).quantize(Decimal(1) if is_base else Decimal("0.0001"), ROUND_HALF_UP)
        vat = (gross * pct / (100 + pct)).quantize(Decimal(1) if is_base else Decimal("0.01"), ROUND_DOWN)
        amt = gross - vat
        r = Decimal(1) if is_base else dec(rate or 1)
        krw_amt, krw_vat = int((amt * r).quantize(Decimal(1), ROUND_HALF_UP)), int((vat * r).quantize(Decimal(1), ROUND_HALF_UP))
        return {"amt": amt, "vat_amt": vat, "total_amt": gross, "krw_amt": krw_amt, "krw_vat_amt": krw_vat,
                "krw_total_amt": krw_amt + krw_vat, "vat_rate": pct}
    m = ps.money(q, p, pct, rate, is_base)
    return {"amt": m.amt, "vat_amt": m.vat, "total_amt": m.total, "krw_amt": m.krw_amt, "krw_vat_amt": m.krw_vat,
            "krw_total_amt": m.krw_total, "vat_rate": pct}


def money_ctx(s: Session, curr_cd: str | None, exch_rate) -> tuple[Decimal, bool]:
    return (dec(exch_rate or 1), ps.is_base_currency(s, curr_cd))


# ---------------------------------------------------------------- 납품품목 (S46, 4.4절)

def project_and_deliv(s: Session, pjt_seq: int, serl: int) -> tuple[PjProject, PjDelivItem]:
    p = pj.current_project(s, pjt_seq)
    if p is None:
        raise NotFound("프로젝트가 없습니다.")
    d = s.get(PjDelivItem, (pjt_seq, p.rev, serl))
    if d is None:
        raise NotFound("납품품목이 없습니다. 다시 조회하십시오.")
    return p, d


def _inv_qty(s: Session, pjt_seq: int, serl: int, *, shipped: bool, exclude_inv: int | None) -> Decimal:
    q = (select(func.coalesce(func.sum(SlPjtInvoiceRow.qty), 0)).join(SlPjtInvoice, SlPjtInvoice.inv_seq == SlPjtInvoiceRow.inv_seq)
         .where(SlPjtInvoiceRow.from_kind == FROM_DELIV, SlPjtInvoiceRow.from_seq == pjt_seq, SlPjtInvoiceRow.from_serl == serl,
                SlPjtInvoice.is_shipped == shipped))  # noqa: E712
    if exclude_inv:
        q = q.where(SlPjtInvoice.inv_seq != exclude_inv)
    return dec(s.scalar(q))


def used_qty(s: Session, pjt_seq: int, serl: int, *, exclude_inv: int | None = None) -> tuple[Decimal, Decimal]:
    """(납품 처리한 수량, 아직 출고하지 않은 다른 거래명세서가 쥔 수량). 납품 처리한 수량 = 출고한 거래명세서 + 매출대상외출고(S39)."""
    shipped = _inv_qty(s, pjt_seq, serl, shipped=True, exclude_inv=exclude_inv)
    nonsales = dec(s.scalar(select(func.coalesce(func.sum(PjMatOutRow.qty), 0)).where(
        PjMatOutRow.from_kind == FROM_DELIV, PjMatOutRow.from_seq == pjt_seq, PjMatOutRow.from_serl == serl)))
    return shipped + nonsales, _inv_qty(s, pjt_seq, serl, shipped=False, exclude_inv=exclude_inv)


def refresh_deliv(s: Session, pjt_seq: int, serl: int) -> PjDelivItem:
    """납품품목의 기납품수량(출고한 거래명세서 + 매출대상외출고)과 진행상태(미진행·진행중·완료, 4.4절)를 다시 센다."""
    _p, d = project_and_deliv(s, pjt_seq, serl)
    done, _pending = used_qty(s, pjt_seq, serl)
    d.deliv_qty = done
    d.progress_cd = code("1019", "완료" if done > 0 and done >= dec(d.qty) else "진행중" if done > 0 else "미진행", session=s)
    s.flush()
    return d


def deliv_remain(s: Session, pjt_seq: int, serl: int, *, exclude_inv: int | None = None) -> Decimal:
    """다른 문서가 쥔 수량(납품 처리분 + 다른 거래명세서)을 뺀 납품품목의 남은 수량."""
    _p, d = project_and_deliv(s, pjt_seq, serl)
    done, pending = used_qty(s, pjt_seq, serl, exclude_inv=exclude_inv)
    return dec(d.qty) - done - pending


def sales_point_name(s: Session, p: PjProject) -> str | None:
    t = s.get(PjType, p.type_seq)
    return code_name(t.inv_sales_point_cd, session=s) if t is not None and t.inv_sales_point_cd else None


def is_deliv_project(s: Session, p: PjProject) -> bool:
    return code_name(p.sales_basis_cd, session=s) in DELIV_BASES


# ---------------------------------------------------------------- 미결 부적합 경고 (S47 규칙 8)

def open_ncr_notes(s: Session, unit_seqs) -> list[str]:
    """행의 호기마다 04 `open_ncr_of_unit`을 불러 미결 부적합 안내 문장을 만든다. 막지 않는다(경고만)."""
    notes: list[str] = []
    for unit_seq in dict.fromkeys(u for u in unit_seqs if u):
        res = open_ncr_of_unit(s, unit_seq=unit_seq)
        if res.count:
            u = s.get(PjUnit, unit_seq)
            items = ", ".join(f"{n.ncr_no}({n.status})" for n in res.items)
            notes.append(f"호기 {u.unit_no if u else unit_seq}에 미결 부적합 {res.count}건이 있습니다: {items}")
    return notes


# ---------------------------------------------------------------- 거래명세서 [출고/취소] (S47 규칙 2·3·5·6)

def invoice_rows(s: Session, inv_seq: int) -> list[SlPjtInvoiceRow]:
    return list(s.scalars(select(SlPjtInvoiceRow).where(SlPjtInvoiceRow.inv_seq == inv_seq).order_by(SlPjtInvoiceRow.serl)))


def slip_of(s: Session, origin_kind: str, origin_seq: int) -> AcSlip | None:
    return s.scalars(select(AcSlip).where(AcSlip.origin_kind == origin_kind, AcSlip.origin_seq == origin_seq)).first()


def invoice_edit_reason(s: Session, inv: SlPjtInvoice) -> str | None:
    """거래명세서를 고치거나 지울 수 없는 이유(없으면 None). 출고한 거래명세서는 수불·납품 실적이 걸려 있어 출고취소 뒤에 고친다 [자체]."""
    if inv.is_shipped:
        return "출고 처리된 거래명세서입니다. [출고/취소]로 출고를 취소한 뒤에 고치십시오."
    if inv.slip_seq or slip_of(s, ORIGIN_INV, inv.inv_seq):
        return "출고매출 전표가 있는 거래명세서입니다. [전표취소]를 먼저 하십시오."
    if any(dec(r.billed_qty) > 0 for r in invoice_rows(s, inv.inv_seq)):
        return "세금계산서가 걸린 거래명세서는 고치거나 지울 수 없습니다."
    return None


def ship_invoice(s: Session, inv: SlPjtInvoice, user: Principal) -> list[str]:
    """출고: 04 수불 기록(`판매출고`, 원천 `SLINV`), 납품품목 기납품수량, 호기 납품, IF-PMS-09(출고). 경고 문장 목록을 돌려준다."""
    rows = invoice_rows(s, inv.inv_seq)
    if not rows:
        raise Invalid("출고할 행이 없습니다.")
    assert_sales_open(s, inv.inv_date, inv.biz_unit_seq)
    for r in rows:
        if r.pjt_seq:
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, ref_date=inv.inv_date, new_input=False, check_close=True)
        if r.from_kind == FROM_DELIV and deliv_remain(s, r.from_seq, r.from_serl, exclude_inv=inv.inv_seq) - dec(r.qty) < 0:
            raise Conflict("출고수량이 납품품목의 잔량을 넘습니다.")  # 7.10절
    for r in rows:
        record_ledger(s, src_kind=ORIGIN_INV, src_seq=inv.inv_seq, src_serl=r.serl, io_kind="판매출고", io_date=inv.inv_date,
                      wh_seq=r.wh_seq, item_seq=r.item_seq, qty=dec(r.base_qty or r.qty), biz_unit_seq=inv.biz_unit_seq,
                      pjt_seq=r.pjt_seq, unit_seq=r.unit_seq, cust_seq=inv.cust_seq, dept_seq=inv.dept_seq)
    inv.is_shipped, inv.shipped_at, inv.shipped_by = True, clock.now(), user.user_seq
    s.flush()
    for r in rows:
        if r.from_kind == FROM_DELIV:
            refresh_deliv(s, r.from_seq, r.from_serl)
        if r.unit_seq:
            u = s.get(PjUnit, r.unit_seq)
            if u is not None:
                u.is_delivered, u.deliv_date, u.inv_seq, u.inv_serl = True, inv.inv_date, inv.inv_seq, r.serl
        pms.enqueue_delivery(s, inv, r, pms.KIND_OUT)
    s.flush()
    return open_ncr_notes(s, [r.unit_seq for r in rows])


def cancel_ship_invoice(s: Session, inv: SlPjtInvoice, user: Principal) -> None:
    """출고취소: 세금계산서·출고매출 전표가 걸렸으면 막는다(S47 규칙 5·6). 04 수불 취소, 기납품수량·호기 되돌리기, IF-PMS-09(출고취소)."""
    rows = invoice_rows(s, inv.inv_seq)
    if any(dec(r.billed_qty) > 0 for r in rows):
        raise Conflict("세금계산서가 걸린 거래명세서는 출고를 취소할 수 없습니다.")
    if inv.slip_seq or slip_of(s, ORIGIN_INV, inv.inv_seq):
        raise Conflict("출고매출 전표가 있는 거래명세서입니다. [전표취소]를 먼저 하십시오.")
    assert_sales_open(s, inv.inv_date, inv.biz_unit_seq)
    for r in rows:
        if r.pjt_seq:
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, ref_date=inv.inv_date, new_input=False, check_close=True)
    for r in rows:
        cancel_ledger(s, src_kind=ORIGIN_INV, src_seq=inv.inv_seq, src_serl=r.serl)
    inv.is_shipped, inv.shipped_at, inv.shipped_by = False, None, None
    s.flush()
    for r in rows:
        if r.from_kind == FROM_DELIV:
            refresh_deliv(s, r.from_seq, r.from_serl)
        if r.unit_seq:
            u = s.get(PjUnit, r.unit_seq)
            if u is not None and (u.inv_seq, u.inv_serl) == (inv.inv_seq, r.serl):
                u.is_delivered, u.deliv_date, u.inv_seq, u.inv_serl = False, None, None, None
        pms.enqueue_delivery(s, inv, r, pms.KIND_CANCEL)
    s.flush()


# ---------------------------------------------------------------- 세금계산서(매출)·입금 (S48·S50)

def refresh_billed(s: Session, keys) -> None:
    """거래명세서 행의 `billed_qty`(세금계산서로 넘어간 수량)를 세금계산서 명세 합으로 다시 쓴다. `keys` = {(inv_seq, serl)}."""
    for inv_seq, serl in set(keys):
        row = s.get(SlPjtInvoiceRow, (inv_seq, serl))
        if row is None:
            continue
        row.billed_qty = dec(s.scalar(select(func.coalesce(func.sum(SlPjtTaxBillRow.qty), 0)).where(
            SlPjtTaxBillRow.from_kind == FROM_INV, SlPjtTaxBillRow.from_seq == inv_seq, SlPjtTaxBillRow.from_serl == serl)))
    s.flush()


def bill_rows(s: Session, bill_seq: int) -> list[SlPjtTaxBillRow]:
    return list(s.scalars(select(SlPjtTaxBillRow).where(SlPjtTaxBillRow.bill_seq == bill_seq).order_by(SlPjtTaxBillRow.serl)))


def invoice_projects(s: Session, inv_seq: int) -> set[int]:
    return {r.pjt_seq for r in invoice_rows(s, inv_seq) if r.pjt_seq}


def bill_projects(s: Session, bill_seq: int) -> set[int]:
    return {r.pjt_seq for r in bill_rows(s, bill_seq) if r.pjt_seq}


def receipt_projects(s: Session, rcpt_seq: int) -> set[int]:
    """입금이 걸린 프로젝트: 배분한 세금계산서 행들의 프로젝트와 배분 행에 적힌 프로젝트."""
    out: set[int] = set()
    for a in s.scalars(select(SlPjtReceiptAlloc).where(SlPjtReceiptAlloc.rcpt_seq == rcpt_seq)):
        if a.pjt_seq:
            out.add(a.pjt_seq)
        out |= bill_projects(s, a.bill_seq)
    return out


def assert_invoice_access(s: Session, user: Principal | None, inv_seq: int) -> None:
    """문서의 행 프로젝트 전부에 권한이 있어야 읽고 고치고 지우고 전표 처리한다(8.3절). 하나라도 없으면 `Forbidden`."""
    pj.assert_projects_access(s, user, invoice_projects(s, inv_seq))


def assert_bill_access(s: Session, user: Principal | None, bill_seq: int) -> None:
    pj.assert_projects_access(s, user, bill_projects(s, bill_seq))


def assert_receipt_access(s: Session, user: Principal | None, rcpt_seq: int) -> None:
    pj.assert_projects_access(s, user, receipt_projects(s, rcpt_seq))


def can_open(check, *args) -> bool:
    """`assert_*_access`가 거절하지 않으면 참(목록에서 권한 없는 문서를 건너뛸 때)."""
    from plant_common.errors import Forbidden

    try:
        check(*args)
    except Forbidden:
        return False
    return True


def bill_rep_project(s: Session, bill_seq: int) -> int | None:
    """세금계산서의 대표 프로젝트(첫 행의 프로젝트)."""
    rows = bill_rows(s, bill_seq)
    return next((r.pjt_seq for r in rows if r.pjt_seq), None)


def bill_received(s: Session, bill_seq: int, *, exclude_rcpt: int | None = None) -> tuple[Decimal, int]:
    """(배분된 금회입금액 합(통화), 금회원화입금액 합). 입금 하나를 빼고 셀 수 있다(그 입금을 고칠 때의 한도 계산)."""
    q = select(func.coalesce(func.sum(SlPjtReceiptAlloc.this_amt), 0), func.coalesce(func.sum(SlPjtReceiptAlloc.this_krw_amt), 0)).where(
        SlPjtReceiptAlloc.bill_seq == bill_seq)
    if exclude_rcpt:
        q = q.where(SlPjtReceiptAlloc.rcpt_seq != exclude_rcpt)
    a, k = s.execute(q).one()
    return dec(a), int(k or 0)


def bill_unreceived(s: Session, bill: SlPjtTaxBill, *, exclude_rcpt: int | None = None) -> tuple[Decimal, int]:
    """(미수액, 원화미수액)."""
    a, k = bill_received(s, bill.bill_seq, exclude_rcpt=exclude_rcpt)
    return dec(bill.total_amt) - a, int(bill.krw_total_amt or 0) - k


def refresh_bill_received(s: Session, bill_seq: int) -> None:
    """세금계산서의 누계입금액(원화) = 입금 배분의 금회원화입금액 합."""
    b = s.get(SlPjtTaxBill, bill_seq)
    if b is not None:
        b.received_amt = bill_received(s, bill_seq)[1]
        s.flush()


def bill_edit_reason(s: Session, bill: SlPjtTaxBill) -> str | None:
    if bill.slip_seq or slip_of(s, ORIGIN_BILL, bill.bill_seq):
        return "전표가 있는 세금계산서입니다. [전표취소]를 먼저 하십시오."
    if int(bill.received_amt or 0) > 0 or bill_received(s, bill.bill_seq)[0] > 0:
        return "입금이 배분된 세금계산서는 고치거나 지울 수 없습니다."
    return None


def receipt_edit_reason(s: Session, rcpt: SlPjtReceipt) -> str | None:
    if rcpt.slip_seq or slip_of(s, ORIGIN_RCPT, rcpt.rcpt_seq):
        return "전표가 있는 입금입니다. [전표취소]를 먼저 하십시오."
    return None


def user_biz_reg_no(s: Session, user: Principal) -> str | None:
    """공급사업자번호 기본값: 로그인 사용자 부서의 사업자번호(S48 규칙)."""
    dept = s.get(DaDept, user.dept_seq) if user.dept_seq else None
    reg = s.get(DaBizReg, dept.biz_reg_seq) if dept is not None and dept.biz_reg_seq else None
    return reg.biz_reg_no if reg is not None else None


def default_evidence(s: Session, bill_type_cd: str | None) -> str | None:
    """세금계산서종류(3006)의 기본 증빙(추가 열 `기본 증빙`)."""
    m = s.get(SyMinorCode, bill_type_cd) if bill_type_cd else None
    return getattr(m, "attr1", None) if m is not None else None


# ---------------------------------------------------------------- 자동전표 (05 4.4절, 7.9절)

def build_invoice_request(s: Session, inv_seq: int) -> ac.AutoSlipRequest:
    """전표유형 `출고매출`(원천 `SLINV`): 차) 선수금 / 대) 제품매출. 행마다 공급가액(원화)·호기·품목(매출계정은 품목자산분류)."""
    inv = s.get(SlPjtInvoice, inv_seq)
    if inv is None:
        raise NotFound("거래명세서가 없습니다.")
    L = ac.AutoSlipLine
    lines = [L({"SUPPLY": int(r.krw_amt or 0)}, cust_seq=inv.cust_seq, pjt_seq=r.pjt_seq, unit_seq=r.unit_seq, item_seq=r.item_seq,
               origin_serl=r.serl, summary_vars={"거래명세서번호": inv.inv_no}) for r in invoice_rows(s, inv_seq)]
    return ac.AutoSlipRequest("출고매출", _need_unit(s, inv.biz_unit_seq), inv.inv_date, ORIGIN_INV, inv_seq, lines,
                              biz_unit_seq=inv.biz_unit_seq, dept_seq=inv.dept_seq, emp_seq=inv.emp_seq)


def build_bill_request(s: Session, bill_seq: int) -> ac.AutoSlipRequest:
    """전표유형 `세금계산서매출`(원천 `SLTAXBILL`): 차) 외상매출금 / 대) 제품매출·부가세예수금. 행마다 공급가액·부가세(원화), 증빙은 세금계산서의 증빙."""
    b = s.get(SlPjtTaxBill, bill_seq)
    if b is None:
        raise NotFound("세금계산서가 없습니다.")
    L = ac.AutoSlipLine
    lines = [L({"SUPPLY": int(r.krw_amt or 0), "VAT": int(r.krw_vat_amt or 0)}, cust_seq=b.bill_cust_seq, pjt_seq=r.pjt_seq,
               unit_seq=r.unit_seq, item_seq=r.item_seq, evidence_cd=b.evid_cd, origin_serl=r.serl,
               summary_vars={"세금계산서번호": b.bill_no}) for r in bill_rows(s, bill_seq)]
    return ac.AutoSlipRequest("세금계산서매출", _need_unit(s, b.biz_unit_seq), b.bill_date, ORIGIN_BILL, bill_seq, lines,
                              biz_unit_seq=b.biz_unit_seq, dept_seq=b.dept_seq, emp_seq=b.emp_seq)


def bill_clear_row(s: Session, bill: SlPjtTaxBill) -> tuple[int, int] | None:
    """입금이 반제할 채권 행: 세금계산서 전표의 외상매출금(채권계정) 차변 행. 전표가 없으면 None."""
    slip = slip_of(s, ORIGIN_BILL, bill.bill_seq)
    unit = acc_unit_of(s, bill.biz_unit_seq)
    acct = ac.get_cfg_acct(s, unit, "RECV_ACCT") if unit else None
    if slip is None or acct is None:
        return None
    row = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip.slip_seq, AcSlipRow.acct_seq == acct, AcSlipRow.dr_amt > 0)
                    .order_by(AcSlipRow.serl)).first()
    return (row.slip_seq, row.serl) if row is not None else None


def build_receipt_request(s: Session, rcpt_seq: int) -> ac.AutoSlipRequest:
    """전표유형 `입금`(원천 `SLRECEIPT`): 차) 입금구분의 계정 / 대) 외상매출금(세금계산서별 반제). 선수금이면 대) 선수금(`settle_kind`).

    입금 수단 행과 세금계산서 배분 행을 차례로 맞대어 쪼갠다: 한 줄 = (입금구분, 반제할 채권 행, 금액).
    """
    r = s.get(SlPjtReceipt, rcpt_seq)
    if r is None:
        raise NotFound("입금이 없습니다.")
    L = ac.AutoSlipLine
    pays = [[x.rcpt_kind_cd, int(x.krw_amt or 0), x.serl] for x in s.scalars(select(SlPjtReceiptRow).where(SlPjtReceiptRow.rcpt_seq == rcpt_seq)
                                                                        .order_by(SlPjtReceiptRow.serl))]
    lines = []
    if r.is_advance:
        for kind, amt, serl in pays:
            lines.append(L({"RECEIPT": amt}, cust_seq=r.payer_cust_seq, recv_kind=kind, settle_kind="ADVANCE_ACCT", origin_serl=serl,
                           summary_vars={"입금번호": r.rcpt_no}))
    else:
        allocs = list(s.scalars(select(SlPjtReceiptAlloc).where(SlPjtReceiptAlloc.rcpt_seq == rcpt_seq).order_by(SlPjtReceiptAlloc.serl)))
        targets = []
        for a in allocs:
            bill = s.get(SlPjtTaxBill, a.bill_seq)
            clear = bill_clear_row(s, bill)
            if clear is None:
                raise Conflict(f"세금계산서 {bill.bill_no}의 전표가 없습니다. 세금계산서의 [전표처리]를 먼저 하십시오.")
            targets.append([a, clear, int(a.this_krw_amt or 0)])
        i = j = 0
        while i < len(pays) and j < len(targets):
            amt = min(pays[i][1], targets[j][2])
            if amt > 0:
                a, (cs, cr), _left = targets[j]
                lines.append(L({"RECEIPT": amt}, cust_seq=r.payer_cust_seq, pjt_seq=a.pjt_seq, recv_kind=pays[i][0], clear_slip_seq=cs,
                               clear_serl=cr, origin_serl=pays[i][2], summary_vars={"입금번호": r.rcpt_no}))
            pays[i][1] -= amt
            targets[j][2] -= amt
            if pays[i][1] == 0:
                i += 1
            if targets[j][2] == 0:
                j += 1
    return ac.AutoSlipRequest("입금", _need_unit(s, r.biz_unit_seq), r.rcpt_date, ORIGIN_RCPT, rcpt_seq, lines,
                              biz_unit_seq=r.biz_unit_seq, dept_seq=r.dept_seq, emp_seq=r.emp_seq)


def _need_unit(s: Session, biz_unit_seq: int | None) -> int:
    unit = acc_unit_of(s, biz_unit_seq)
    if not unit:
        raise Conflict("사업단위에 회계단위가 없어 전표를 만들 수 없습니다. 사업단위의 회계단위를 확인하십시오.")
    return unit


def on_invoice_posted(s: Session, origin_seq: int, slip_seq: int, slip_no: str) -> None:
    inv = s.get(SlPjtInvoice, origin_seq)
    if inv is not None:
        inv.slip_seq, inv.slip_no = slip_seq, slip_no


def on_bill_posted(s: Session, origin_seq: int, slip_seq: int, slip_no: str) -> None:
    b = s.get(SlPjtTaxBill, origin_seq)
    if b is not None:
        b.slip_seq, b.slip_no = slip_seq, slip_no


def on_receipt_posted(s: Session, origin_seq: int, slip_seq: int, slip_no: str) -> None:
    r = s.get(SlPjtReceipt, origin_seq)
    if r is not None:
        r.slip_seq, r.slip_no = slip_seq, slip_no


def open_slip_window(s: Session, user: Principal, req: ac.AutoSlipRequest, doc) -> dict:
    """업무 화면 [전표처리]: 분개를 미리 만들어 오류(마감·사용 중지·계정 결정 실패)를 먼저 알리고, 자동분개 유형이면 전표입력(자동전표) 창을 연다.
    시스템분개 유형이면 창 없이 바로 저장한다."""
    if doc.slip_seq or slip_of(s, req.origin_kind, req.origin_seq):
        raise Conflict("이미 전표가 있습니다. 다시 만들려면 [전표취소]를 먼저 하십시오.")
    res = ac.create_auto_slip(s, req, preview=True, user_seq=user.user_seq)
    if ac.journal_method_of(s, req.slip_type) == "시스템분개":
        out = ac.create_auto_slip(s, req, user_seq=user.user_seq)
        return {"message": f"전표 {out.slip_no}를 만들었습니다."}
    msg = " ".join(res.draft.notices) or "전표입력(자동전표) 창에서 분개를 확인하고 저장하십시오."
    return {"message": msg, "open": {"program_id": SLIP_WINDOW, "key": {"origin_kind": req.origin_kind, "origin_seq": req.origin_seq}}}


def cancel_slip(s: Session, user: Principal, doc, origin_kind: str, origin_seq: int) -> str:
    """업무 화면 [전표취소]: 05 `delete_auto_slip`. 못 지우면 사유를 `Conflict`로 보인다(승인된 전표는 승인취소가 먼저). 문서의 전표 칸을 비운다."""
    slip = slip_of(s, origin_kind, origin_seq)
    slip_seq = slip.slip_seq if slip is not None else doc.slip_seq
    if not slip_seq:
        raise Conflict("지울 전표가 없습니다.")
    res = ac.delete_auto_slip(s, slip_seq, origin_kind=origin_kind, origin_seq=origin_seq, user_seq=user.user_seq)
    if not res.ok:
        raise Conflict(res.reason or "전표를 지울 수 없습니다.")
    doc.slip_seq, doc.slip_no = None, None
    s.flush()
    return res.slip_no or ""


# ---------------------------------------------------------------- Jump의 init

def _user_head(user: Principal, biz_unit_seq) -> dict:
    return {"biz_unit_seq": biz_unit_seq or user.biz_unit_seq, "emp_seq": user.emp_seq, "dept_seq": user.dept_seq}


def _fill_head(s: Session, head: dict, pairs) -> dict:
    for f, k in pairs:
        fill_help(s, [head], f, k)
    return head


def init_invoice_from_deliv(s: Session, user: Principal, rows: list[dict]) -> dict:
    """납품예정내역조회(S46)의 고른 납품품목 → 거래명세서 새 문서. 수량 = 납품품목 잔량. 내외구분·매출처·통화·매출시점이 다른 행을 함께 고르면 막는다."""
    items: list[dict] = []
    first: PjProject | None = None
    seen_dom, seen_pt = set(), set()
    for r in rows:
        if not (r.get("pjt_seq") and r.get("serl")):
            continue
        p, d = project_and_deliv(s, int(r["pjt_seq"]), int(r["serl"]))
        pj.validate_project_ref(s, p.pjt_seq, unit_seq=d.unit_seq, user=user, new_input=True)
        if not is_deliv_project(s, p) or d.non_sales_yn:
            raise Conflict(f"프로젝트 {p.pjt_no}의 납품품목은 거래명세서 대상이 아닙니다(납품기준이 아니거나 매출대상외입니다).")
        remain = deliv_remain(s, p.pjt_seq, d.serl)
        if remain <= 0:
            continue
        first = first or p
        seen_dom.add(p.dom_exp_cd)
        seen_pt.add(sales_point_name(s, p))
        if len(seen_dom) > 1:
            raise Conflict("내외구분이 다른 납품품목을 함께 고를 수 없습니다.")
        if (p.cust_seq, p.curr_cd) != (first.cust_seq, first.curr_cd):
            raise Conflict("같은 매출처·통화의 납품품목끼리만 한 거래명세서로 넘길 수 있습니다.")
        if len(seen_pt) > 1:
            raise Conflict("거래명세서매출시점이 다른 납품품목을 함께 고를 수 없습니다.")
        rate, base = money_ctx(s, p.curr_cd, p.exch_rate)
        item = {"_state": "A", "pjt_seq": p.pjt_seq, "unit_seq": d.unit_seq, "item_seq": d.item_seq, "sale_unit_seq": d.qty_unit_seq,
                "std_price": d.price, "price": d.price, "qty": remain, "vat_incl_yn": False,
                "from_kind": FROM_DELIV, "from_seq": p.pjt_seq, "from_serl": d.serl}
        it = s.get(DaItem, d.item_seq)
        item["base_unit_seq"] = it.base_unit_seq if it else None
        item.update(calc_values(s, d.item_seq, remain, d.price, rate=rate, is_base=base))
        items.append(item)
    if not items or first is None:
        raise Conflict("넘길 수 있는 납품품목이 없습니다(고르지 않았거나 이미 모두 거래명세서로 넘겼습니다).")
    acct = default_accounts(s, first.biz_unit_seq)
    head = {**_user_head(user, first.biz_unit_seq), "inv_date": clock.today(), "local_cd": first.dom_exp_cd, "cust_seq": first.cust_seq,
            "out_kind_cd": code("4001", "정상판매", session=s), "consign_cd": code("4002", "일반", session=s),
            "sales_point_cd": next(iter(seen_pt)) and code("7006", next(iter(seen_pt)), session=s), "curr_cd": first.curr_cd,
            "exch_rate": first.exch_rate, "vat_account_seq": acct["vat"], "ar_account_seq": acct["ar"]}
    _fill_head(s, head, (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("cust_seq", "cust")))
    for f, k in (("pjt_seq", "pjt"), ("unit_seq", "pj_unit"), ("item_seq", "item"), ("sale_unit_seq", "unit"), ("base_unit_seq", "unit")):
        fill_help(s, items, f, k)
    return {"head": head, "sheets": {"items": items}}


def init_bill_from_invoice(s: Session, user: Principal, inv_seq: int) -> dict:
    """거래명세서(S47)의 [프로젝트세금계산서입력(매출)] Jump → 세금계산서(매출) 새 문서. 출고 처리된 거래명세서의 아직 청구하지 않은 수량만(S48 규칙)."""
    inv = s.get(SlPjtInvoice, inv_seq)
    if inv is None:
        raise NotFound("거래명세서가 없습니다. 먼저 저장하십시오.")
    assert_invoice_access(s, user, inv_seq)
    if not inv.is_shipped:
        raise Conflict("출고 처리된 거래명세서만 세금계산서로 넘길 수 있습니다. [출고/취소]를 먼저 하십시오.")
    if code_name(inv.sales_point_cd, session=s) != SALES_POINT_BILL:
        raise Conflict("거래명세서매출시점이 출고매출인 거래명세서는 세금계산서(매출)로 넘길 수 없습니다(청구는 청구조건을 따라 세금계산서(청구)로 합니다).")
    rate, base = money_ctx(s, inv.curr_cd, inv.exch_rate)
    items = []
    for r in invoice_rows(s, inv_seq):
        left = dec(r.qty) - dec(r.billed_qty)
        if left <= 0:
            continue
        it = s.get(DaItem, r.item_seq)
        sales_acc = sales_account_of(s, it)
        row = {"_state": "A", "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "inv_date": inv.inv_date, "inv_no": inv.inv_no,
               "item_seq": r.item_seq, "sale_unit_seq": r.sale_unit_seq, "base_unit_seq": r.base_unit_seq, "std_price": r.std_price,
               "price": r.price, "qty": left, "vat_incl_yn": bool(r.vat_incl_yn), "sales_account_seq": sales_acc,
               "from_kind": FROM_INV, "from_seq": inv_seq, "from_serl": r.serl}
        row.update(calc_values(s, r.item_seq, left, r.price, rate=rate, is_base=base, vat_incl=bool(r.vat_incl_yn)))
        items.append(row)
    if not items:
        raise Conflict("이 거래명세서는 이미 모두 세금계산서로 넘겼습니다.")
    acct = default_accounts(s, inv.biz_unit_seq)
    bill_type = code("3006", "세금계산서(일반)", session=s)
    head = {**_user_head(user, inv.biz_unit_seq), "bill_date": max(clock.today(), inv.inv_date), "local_cd": inv.local_cd,
            "bill_cust_seq": inv.cust_seq, "bill_type_cd": bill_type, "sales_kind_cd": code("3008", "프로젝트매출", session=s),
            "supplier_biz_no": user_biz_reg_no(s, user), "receipt_type": "청구", "evid_cd": default_evidence(s, bill_type),
            "curr_cd": inv.curr_cd, "exch_rate": inv.exch_rate, "contra_account_seq": acct["ar"], "vat_account_seq": acct["vat"]}
    _fill_head(s, head, (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("bill_cust_seq", "cust"),
                         ("contra_account_seq", "account"), ("vat_account_seq", "account")))
    for f, k in (("pjt_seq", "pjt"), ("unit_seq", "pj_unit"), ("item_seq", "item"), ("sale_unit_seq", "unit"), ("base_unit_seq", "unit"),
                 ("sales_account_seq", "account")):
        fill_help(s, items, f, k)
    return {"head": head, "sheets": {"items": items}}


def sales_account_of(s: Session, item: DaItem | None) -> int | None:
    from ..da.models import DaItemAsset

    a = s.get(DaItemAsset, item.asset_seq) if item is not None and item.asset_seq else None
    return getattr(a, "sales_acc_seq", None) if a is not None else None


def bill_sheet_row(s: Session, bill: SlPjtTaxBill, *, exclude_rcpt: int | None = None) -> dict:
    """입금입력의 세금계산서내역 시트 한 줄(미수액 계산 포함)."""
    unr, krw_unr = bill_unreceived(s, bill, exclude_rcpt=exclude_rcpt)
    pjt = bill_rep_project(s, bill.bill_seq)
    p = pj.current_project(s, pjt) if pjt else None
    return {"bill_seq": bill.bill_seq, "pjt_seq": pjt, "type_seq": p.type_seq if p else None, "bill_no": bill.bill_no, "bill_date": bill.bill_date,
            "bill_type_cd": bill.bill_type_cd, "dept_seq": bill.dept_seq, "emp_seq": bill.emp_seq, "collect_plan_date": bill.collect_plan_date,
            "bill_total": bill.total_amt, "krw_bill_total": bill.krw_total_amt, "unreceived": unr, "krw_unreceived": krw_unr}


def decorate_bill_rows(s: Session, rows: list[dict]) -> list[dict]:
    for f, k in (("pjt_seq", "pjt"), ("type_seq", "pj_type"), ("dept_seq", "dept"), ("emp_seq", "emp")):
        fill_help(s, rows, f, k)
    return rows


def init_receipt_from_bills(s: Session, user: Principal, bill_seqs: list[int]) -> dict:
    """세금계산서(S48·S49)의 [프로젝트입금입력] Jump → 입금 새 문서. 같은 수금처·통화의 미수 세금계산서만. 금회입금액 = 미수액."""
    bills = [s.get(SlPjtTaxBill, b) for b in dict.fromkeys(bill_seqs)]
    bills = [b for b in bills if b is not None]
    if not bills:
        raise NotFound("세금계산서가 없습니다. 먼저 저장하십시오.")
    for b in bills:
        assert_bill_access(s, user, b.bill_seq)
    if len({(b.bill_cust_seq, b.curr_cd) for b in bills}) > 1:
        raise Conflict("같은 수금처·통화의 세금계산서끼리만 한 입금으로 묶을 수 있습니다.")
    rows = []
    for b in bills:
        r = bill_sheet_row(s, b)
        if dec(r["unreceived"]) <= 0:
            continue
        rate, base = money_ctx(s, b.curr_cd, b.exch_rate)
        r.update(_state="A", this_amt=r["unreceived"], this_krw_amt=int((dec(r["unreceived"]) * (1 if base else rate)).quantize(Decimal(1), ROUND_HALF_UP)))
        rows.append(r)
    if not rows:
        raise Conflict("미수액이 남은 세금계산서가 없습니다.")
    first = bills[0]
    acct = default_accounts(s, first.biz_unit_seq)
    head = {**_user_head(user, first.biz_unit_seq), "rcpt_date": clock.today(), "payer_cust_seq": first.bill_cust_seq, "is_advance": False,
            "contra_account_seq": acct["ar"], "curr_cd": first.curr_cd, "exch_rate": first.exch_rate}
    _fill_head(s, head, (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("payer_cust_seq", "cust"),
                         ("contra_account_seq", "account")))
    return {"head": head, "sheets": {"bills": decorate_bill_rows(s, rows)}}

