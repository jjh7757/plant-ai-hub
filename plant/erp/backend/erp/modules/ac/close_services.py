"""업무마감과 회계월마감의 점검·마감·마감취소 (ERP 05 5.19·5.20절, 4.5절 월마감 순서, 7.5절 마감 통제).

화면(`screens/FrmWACBizClose`·`FrmWACMonthClose`)이 부른다. 다른 모듈이 저장 전에 부르는 `services.get_close_status`·`assert_open`과
전표 처리의 `slip_services.ensure_open`은 이 파일이 쓰는 칸(`ac_biz_close`, `ac_close`)을 그대로 읽는다.

## 업무마감 (5.19절)

| 업무구분 | 키 | 점검 항목 (모두 차단 = 0건이어야 마감) | 읽는 테이블 |
|---|---|---|---|
| 구매/외주마감 | `PURCHASE` | 정산 안 된 구매입고 행 / 전표 없는 구매입고정산 / 전표 없는 외주정산 | 03 `pu_in`·`pu_in_row`(`settle_status`), `pu_settle`(`slip_seq`), `os_settle`(`slip_seq`) |
| 영업매출마감 | `SALES` | 전표 없는 출고 거래명세서 / 전표 없는 세금계산서 / 전표 없는 입금 / 전표 없는 진행률 매출 | 02 `sl_pjt_invoice`(`is_shipped`·`slip_seq`), `sl_pjt_tax_bill`, `sl_pjt_receipt`, `sl_pjt_progress_sales` |
| 생산실적마감 | `PRODUCTION` | MES 수신 오류(IF-MES-03~06) / 생산입고 대기 실적 | 01 `if_log`·`if_outbox`, 04 `pd_work_result`(`in_status`) |
| 물류(수불)마감 | `LOGISTICS` | 04 `lg.services.ledger_close_check`가 돌려주는 항목 그대로(차단·경고 구분도 04의 것) | 04 `lg_close`와 위 점검이 읽는 04 테이블 |
| 회계비용전표마감 | `ACCEXP` | 마감연월 회계일의 미승인 비용 전표(비용구분이 든 계정 행이 있는 전표) | 05 `ac_slip`·`ac_slip_row`·`ac_account` |

- 점검결과(`check_cnt`)는 차단 항목 건수의 합이다. 경고 항목은 점검내역에 보이기만 하고 마감을 막지 않는다(물류(수불)만 경고가 있다).
- 04 7.10절과 05 5.19절의 점검 분류가 어긋나는 곳(`ac/NEEDS.md` 4절 4번)은 05의 표를 따른다. 생산실적의 MES 수신 오류는 실적·공수·투입·입고대상
  (IF-MES-03·04·05·06)만 보고, 물류(수불) 행은 04가 돌려준 것(IF-MES 전체의 수신 오류·보류와 경고 넷)을 그대로 보인다. 그래서 같은
  수신 오류가 두 행에 함께 보일 수 있다.
- 물류(수불) 행은 `ac_biz_close`에 저장하지 않는다. 마감·취소는 04의 `close_ledger`·`reopen_ledger`를 자재·제상품 둘 다에 부르고,
  마감 여부는 그 회계단위의 사용 중인 사업단위 전부가 둘 다 마감일 때만 참이다(`services.get_close_status`와 같은 셈).
- 마감취소는 06의 원가 결산이 시작됐으면(`co.services.cost_close_status`의 실행 상태가 `미실행`이 아니거나 제조원가마감이 끝남) 막는다
  (5.19절 ④). 생산실적마감을 취소하면 마감 동안 보류된 MES 수신을 `release_hold("생산실적마감 YYYYMM")`로 푼다(⑤).

## 회계월마감 (5.20절)

단계는 전표입력 → 전표승인 → 회계SuperUser. 마감은 앞 단계가 끝나야 하고 취소는 역순이다. 전표승인 월마감은 그 달 미승인·결재중 전표가
0건이어야 하고, 회계SuperUser 월마감은 06 프로젝트 제조원가마감이 끝나야 한다. 한 단계를 마감·취소할 때 아래 칸을 채우고 비운다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound

from ..da.models import DaAccUnit, DaBizUnit
from .constants import BIZ_LABELS, BIZ_ORDER, LOGISTICS
from .models import AcAccount, AcBizClose, AcClose, AcSlip, AcSlipRow, AcSlipType
from .report_services import ym_next_start, ym_start

CLOSE_KINDS = ("자재", "제상품")  # 04 마감구분(6040). 물류(수불)마감은 둘을 함께 다룬다
STAGES = {"input": "전표입력 월마감", "approve": "전표승인 월마감", "super": "회계SuperUser 월마감"}
STAGE_ORDER = ["input", "approve", "super"]


def check_ym(ym: str | None) -> str:
    if not ym or len(ym) != 6 or not ym.isdigit() or not 1 <= int(ym[4:]) <= 12:
        raise Invalid("마감연월은 YYYYMM 형식이어야 합니다.")
    return ym


def check_acc_unit(s: Session, acc_unit_seq: int | None) -> int:
    if not acc_unit_seq or s.get(DaAccUnit, acc_unit_seq) is None:
        raise NotFound("회계단위를 찾을 수 없습니다.")
    return acc_unit_seq


def _ym_label(ym: str) -> str:
    return f"{ym[:4]}년 {int(ym[4:])}월"


# ================================================================ 업무마감 점검 (5.19절)


@dataclass
class CheckItem:
    """점검 항목 하나. `jump_*`는 점검내역 Jump가 열 화면(`jump_cond`는 조회조건, `jump_key`는 문서 한 건의 키)이다."""

    name: str
    level: str  # "차단" 또는 "경고"
    count: int
    detail: str | None = None
    jump_program: str | None = None
    jump_cond: dict | None = None
    jump_key: dict | None = None


def _list(items) -> str | None:
    items = sorted({str(i) for i in items})
    if not items:
        return None
    return ", ".join(items[:5]) + (f" 외 {len(items) - 5}건" if len(items) > 5 else "")


def _units(s: Session, acc_unit_seq: int) -> list[int]:
    return list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == acc_unit_seq).order_by(DaBizUnit.biz_unit_seq)))


def _iso(d: date) -> str:
    return d.isoformat()


def _last_day(ym: str) -> date:
    return date.fromordinal(ym_next_start(ym).toordinal() - 1)


def _check_purchase(s: Session, acc: int, ym: str) -> list[CheckItem]:
    from ..os.models import OsSettle
    from ..pu.models import PuIn, PuInRow, PuSettle

    units, first, nxt = _units(s, acc), ym_start(ym), ym_next_start(ym)
    cond = {"biz_unit_seq": units[0] if units else None, "in_date_from": _iso(first), "in_date_to": _iso(_last_day(ym)), "settle_state": "미처리"}
    unsettled = s.execute(select(PuIn.in_no, PuInRow.serl).join(PuInRow, PuInRow.in_seq == PuIn.in_seq).where(
        PuIn.biz_unit_seq.in_(units), PuIn.in_date >= first, PuIn.in_date < nxt, PuInRow.settle_status == code("5008", "미정산", session=s))).all()
    no_slip = s.scalars(select(PuSettle.settle_no).where(PuSettle.biz_unit_seq.in_(units), PuSettle.acc_date >= first, PuSettle.acc_date < nxt,
                                                         PuSettle.slip_seq.is_(None), PuSettle.is_canceled.is_(False))).all()
    os_no_slip = s.scalars(select(OsSettle.settle_no).where(OsSettle.biz_unit_seq.in_(units), OsSettle.settle_date >= first,
                                                            OsSettle.settle_date < nxt, OsSettle.slip_seq.is_(None))).all()
    prog = "FrmWPUPjtSettle"
    return [CheckItem("정산 안 된 구매입고", "차단", len(unsettled), _list(f"{n}-{r}" for n, r in unsettled), prog, cond),
            CheckItem("전표 없는 구매입고정산", "차단", len(no_slip), _list(no_slip), prog, cond),
            CheckItem("전표 없는 외주정산", "차단", len(os_no_slip), _list(os_no_slip))]


def _check_sales(s: Session, acc: int, ym: str) -> list[CheckItem]:
    from ..pj.models import SlPjtInvoice, SlPjtProgressSales, SlPjtReceipt, SlPjtTaxBill, SlPjtTaxBillRow

    units, first, nxt = _units(s, acc), ym_start(ym), ym_next_start(ym)
    # 거래명세서매출시점(7006)이 `세금계산서매출`인 거래명세서는 전표를 갖지 않는다. 매출은 세금계산서(매출)의 전표가 잡는다(02 S47·S48).
    # 그런 거래명세서를 "전표 없는 출고 거래명세서"로 세면 마감이 영원히 막히므로 따로 본다: 세금계산서가 아직 없으면 경고만 한다
    # (세금계산서가 다음 달에 나가는 경우가 있다. 06 7.7절). 발행된 세금계산서에 전표가 없는 것은 아래 "전표 없는 세금계산서"가 막는다.
    by_bill = code("7006", "세금계산서매출", session=s)
    shipped = s.execute(select(SlPjtInvoice.inv_no, SlPjtInvoice.inv_seq, SlPjtInvoice.sales_point_cd).where(
        SlPjtInvoice.biz_unit_seq.in_(units), SlPjtInvoice.is_shipped.is_(True), SlPjtInvoice.inv_date >= first, SlPjtInvoice.inv_date < nxt,
        SlPjtInvoice.slip_seq.is_(None)).order_by(SlPjtInvoice.inv_date, SlPjtInvoice.inv_seq)).all()
    inv = [(n, q) for n, q, pt in shipped if pt != by_bill]
    bill_inv = [(n, q) for n, q, pt in shipped if pt == by_bill]
    billed = set(s.scalars(select(SlPjtTaxBillRow.from_seq).where(SlPjtTaxBillRow.from_kind == "SLINV",
                                                                  SlPjtTaxBillRow.from_seq.in_([q for _, q in bill_inv] or [-1]))))
    no_bill = [(n, q) for n, q in bill_inv if q not in billed]
    bill = s.scalars(select(SlPjtTaxBill.bill_no).where(SlPjtTaxBill.biz_unit_seq.in_(units), SlPjtTaxBill.bill_date >= first,
                                                        SlPjtTaxBill.bill_date < nxt, SlPjtTaxBill.slip_seq.is_(None))).all()
    rcpt = s.execute(select(SlPjtReceipt.rcpt_no, SlPjtReceipt.rcpt_seq).where(
        SlPjtReceipt.biz_unit_seq.in_(units), SlPjtReceipt.rcpt_date >= first, SlPjtReceipt.rcpt_date < nxt,
        SlPjtReceipt.slip_seq.is_(None)).order_by(SlPjtReceipt.rcpt_date, SlPjtReceipt.rcpt_seq)).all()
    prog = s.scalars(select(SlPjtProgressSales.sales_no).where(
        SlPjtProgressSales.biz_unit_seq.in_(units), SlPjtProgressSales.sales_ym == ym, SlPjtProgressSales.is_processed.is_(True),
        SlPjtProgressSales.slip_seq.is_(None))).all()
    bill_cond = {"biz_unit_seq": units[0] if units else None, "bill_date_from": _iso(first), "bill_date_to": _iso(_last_day(ym))}
    return [CheckItem("전표 없는 출고 거래명세서", "차단", len(inv), _list(n for n, _ in inv),
                      "FrmWPJInvoice", jump_key={"inv_seq": inv[0][1]} if inv else None),
            CheckItem("세금계산서가 없는 출고 거래명세서(세금계산서매출)", "경고", len(no_bill), _list(n for n, _ in no_bill),
                      "FrmWPJInvoice", jump_key={"inv_seq": no_bill[0][1]} if no_bill else None),
            CheckItem("전표 없는 세금계산서", "차단", len(bill), _list(bill), "FrmWPJTaxBillList", bill_cond),
            CheckItem("전표 없는 입금", "차단", len(rcpt), _list(n for n, _ in rcpt),
                      "FrmWPJReceipt", jump_key={"rcpt_seq": rcpt[0][1]} if rcpt else None),
            CheckItem("전표 없는 진행률 매출", "차단", len(prog), _list(x or "(번호 없음)" for x in prog))]


MES_RESULT_IFS = ("IF-MES-03", "IF-MES-04", "IF-MES-05", "IF-MES-06")  # 작업실적·공수·생산입고 대상·자재투입 수신


def mes_receive_errors(s: Session, ym: str, if_nos: tuple[str, ...]) -> set[tuple]:
    """그 달 `if_nos` 수신의 반영 오류(연동 기록의 실패와 대기열의 실패). 같은 연동 키로 뒤에 성공한 기록이 있으면 풀린 오류로 본다
    (04 `ledger_close_check`의 첫째 항목과 같은 셈)."""
    from plant_common.integration.iflog import result_value

    from ..ifm.models import IfLog, IfOutbox

    first, nxt = ym_start(ym), ym_next_start(ym)
    t0, t1 = datetime(first.year, first.month, 1), datetime(nxt.year, nxt.month, 1)
    recv = code("1025", "받음", session=s)
    failed = result_value("실패")
    ok_values = {result_value("성공"), result_value("경고")}
    errors: set[tuple] = set()
    for lg in s.scalars(select(IfLog).where(IfLog.direction == recv, IfLog.if_no.in_(if_nos), IfLog.erp_result == failed,
                                            IfLog.created_at >= t0, IfLog.created_at < t1)):
        solved = lg.if_key is not None and s.scalars(select(IfLog.log_seq).where(
            IfLog.direction == recv, IfLog.if_no == lg.if_no, IfLog.if_key == lg.if_key, IfLog.log_seq > lg.log_seq,
            IfLog.erp_result.in_(ok_values)).limit(1)).first() is not None
        if not solved:
            errors.add((lg.if_no, lg.if_key if lg.if_key is not None else f"#{lg.log_seq}"))
    for ob in s.scalars(select(IfOutbox).where(IfOutbox.direction == recv, IfOutbox.if_no.in_(if_nos),
                                               IfOutbox.state == code("1010", "실패", session=s),
                                               IfOutbox.created_at >= t0, IfOutbox.created_at < t1)):
        errors.add((ob.if_no, ob.if_key))
    return errors


def _log_cond(ym: str) -> dict:
    nxt = ym_next_start(ym)
    return {"log_from": _iso(ym_start(ym)), "log_to": _iso(_last_day(ym)), "direction": code("1025", "받음"),
            "result": code("1028", "실패")}


def _check_production(s: Session, acc: int, ym: str) -> list[CheckItem]:
    from ..pd.models import PdWorkResult

    units, first, nxt = _units(s, acc), ym_start(ym), ym_next_start(ym)
    errs = mes_receive_errors(s, ym, MES_RESULT_IFS)
    wait = s.scalar(select(func.count()).select_from(PdWorkResult).where(
        PdWorkResult.in_status == code("6015", "입고대기", session=s), PdWorkResult.is_canceled.is_(False),
        PdWorkResult.work_date >= first, PdWorkResult.work_date < nxt, PdWorkResult.biz_unit_seq.in_(units)))
    wait_cond = {"work_date_from": _iso(first), "work_date_to": _iso(_last_day(ym))}
    return [CheckItem("MES 수신 오류(실적·공수·입고대상·자재투입)", "차단", len(errs), _list(f"{a}:{b}" for a, b in errs), "FrmWIFLogList", _log_cond(ym)),
            CheckItem("생산입고 대기 실적", "차단", int(wait or 0), None, "FrmWPDProdInWait", wait_cond)]


_LG_JUMPS = {  # 04 점검 이름 → (화면, 조회조건 만들기)
    "MES 수신 오류": ("FrmWIFLogList", _log_cond),
    "MES 수신 보류": ("FrmWIFLogList", None),
    "입고대기 실적": ("FrmWPDProdInWait", lambda ym: {"work_date_from": _iso(ym_start(ym)),
                                                 "work_date_to": _iso(_last_day(ym))}),
    "미검사 검사의뢰": ("FrmWQCInspReqList", None),
    "미출고 출고요청": ("FrmWPJMatOutReqList", None),
}


def _check_logistics(s: Session, acc: int, ym: str) -> list[CheckItem]:
    """04가 돌려주는 점검을 그대로 보인다(이름·차단/경고·건수·내역). 자재·제상품 두 구분의 같은 이름은 큰 쪽 하나로 합친다."""
    from ..lg.services import ledger_close_check

    merged: dict[str, object] = {}
    order: list[str] = []
    for k in CLOSE_KINDS:
        for c in ledger_close_check(s, acc_unit_seq=acc, ym=ym, close_kind=k):
            if c.name not in merged:
                order.append(c.name)
            if c.name not in merged or c.count > merged[c.name].count:
                merged[c.name] = c
    out = []
    for name in order:
        c = merged[name]
        prog, mk = _LG_JUMPS.get(name, (None, None))
        out.append(CheckItem(c.name, c.level, c.count, c.detail, prog, mk(ym) if mk else None))
    return out


def has_cost_row_query():
    """비용구분이 든 계정의 행이 하나라도 있는 전표(`slip_services.has_cost_account`와 같은 기준: 계정의 `cost_type`)."""
    return exists().where(AcSlipRow.slip_seq == AcSlip.slip_seq, AcSlipRow.acct_seq == AcAccount.acct_seq, AcAccount.cost_type.is_not(None))


def _check_accexp(s: Session, acc: int, ym: str) -> list[CheckItem]:
    first, nxt = ym_start(ym), ym_next_start(ym)
    nos = s.scalars(select(AcSlip.slip_no).where(AcSlip.acc_unit_seq == acc, AcSlip.acct_date >= first, AcSlip.acct_date < nxt,
                                                 AcSlip.is_approved.is_(False), has_cost_row_query()).order_by(AcSlip.slip_no)).all()
    cond = {"acc_unit_seq": acc, "acct_date_from": _iso(first), "acct_date_to": _iso(_last_day(ym)), "approved": "N"}
    return [CheckItem("미승인 비용 전표", "차단", len(nos), _list(nos), "FrmWACSlipList", cond)]


_CHECKS = {"PURCHASE": _check_purchase, "SALES": _check_sales, "PRODUCTION": _check_production, LOGISTICS: _check_logistics,
           "ACCEXP": _check_accexp}


def check_biz(s: Session, acc_unit_seq: int, ym: str, biz_kind: str) -> list[CheckItem]:
    """업무구분 하나의 점검 항목들. 아무것도 쓰지 않는다."""
    if biz_kind not in _CHECKS:
        raise Invalid(f"알 수 없는 업무구분입니다: {biz_kind}")
    return _CHECKS[biz_kind](s, check_acc_unit(s, acc_unit_seq), check_ym(ym))


def blocking_count(items: list[CheckItem]) -> int:
    return sum(i.count for i in items if i.level == "차단")


# ================================================================ 업무마감 상태·점검·마감·취소


def logistics_state(s: Session, acc: int, ym: str) -> tuple[bool, datetime | None, int | None]:
    """물류(수불)마감 행의 상태: (마감 여부, 마감일시, 처리자). 04 `lg_close`를 읽는다. 마감일시·처리자는 마감된 행 가운데 가장 늦은 것."""
    from ..lg.models import LgClose
    from .services import _logistics_closed

    closed = _logistics_closed(s, acc, ym)
    units = _units(s, acc)
    last = s.scalars(select(LgClose).where(LgClose.biz_unit_seq.in_(units or [-1]), LgClose.close_ym == ym, LgClose.is_closed.is_(True))
                     .order_by(LgClose.closed_at.desc())).first() if closed else None
    return closed, (last.closed_at if last else None), (last.closed_by if last else None)


def _logistics_any_closed(s: Session, acc: int, ym: str) -> bool:
    from ..lg.services import is_ledger_closed

    return any(is_ledger_closed(s, biz_unit_seq=b, ym=ym) for b in _units(s, acc))


def biz_closed(s: Session, acc: int, ym: str, biz_kind: str) -> bool:
    if biz_kind == LOGISTICS:
        return logistics_state(s, acc, ym)[0]
    r = s.get(AcBizClose, (acc, ym, biz_kind))
    return bool(r and r.is_closed)


def _row(s: Session, acc: int, ym: str, biz_kind: str) -> AcBizClose:
    r = s.get(AcBizClose, (acc, ym, biz_kind))
    if r is None:
        r = AcBizClose(acc_unit_seq=acc, yyyymm=ym, biz_kind=biz_kind, is_closed=False)
        s.add(r)
    return r


def run_check(s: Session, acc_unit_seq: int, ym: str, biz_kind: str) -> list[CheckItem]:
    """[점검]: 점검하고 점검결과(`check_cnt`, `checked_at`)를 저장한다. 물류(수불)는 저장하지 않는다(04의 것을 그때그때 읽는다)."""
    items = check_biz(s, acc_unit_seq, ym, biz_kind)
    if biz_kind != LOGISTICS:
        r = _row(s, acc_unit_seq, ym, biz_kind)
        r.check_cnt, r.checked_at = blocking_count(items), clock.now()
        s.flush()
    return items


def close_biz(s: Session, acc_unit_seq: int, ym: str, biz_kind: str, *, user_seq: int | None) -> None:
    """[마감]: 점검결과가 0건이어야 한다(5.19절 ①). 물류(수불)는 04의 수불마감 처리를 자재·제상품에 부른다(차단 점검이 있으면 04가 `Conflict`)."""
    acc, ym = check_acc_unit(s, acc_unit_seq), check_ym(ym)
    label = BIZ_LABELS[biz_kind]
    if biz_closed(s, acc, ym, biz_kind):
        raise Conflict(f"{_ym_label(ym)} {label}는 이미 마감되었습니다.")
    if biz_kind == LOGISTICS:
        from ..lg.services import close_ledger

        for k in CLOSE_KINDS:
            close_ledger(s, acc_unit_seq=acc, ym=ym, close_kind=k)
        return
    items = check_biz(s, acc, ym, biz_kind)
    cnt = blocking_count(items)
    if cnt:
        names = ", ".join(f"{i.name} {i.count}건" for i in items if i.level == "차단" and i.count)
        raise Conflict(f"{_ym_label(ym)} {label}를 마감할 수 없습니다. 점검결과가 {cnt}건입니다({names}). 점검내역에서 처리한 뒤 다시 마감하십시오.")
    r = _row(s, acc, ym, biz_kind)
    r.check_cnt, r.checked_at = 0, clock.now()
    r.is_closed, r.closed_at, r.closed_by = True, clock.now(), user_seq
    s.flush()


def reopen_biz(s: Session, acc_unit_seq: int, ym: str, biz_kind: str) -> int:
    """[마감취소]: 06 원가 결산이 시작됐으면 막는다(5.19절 ④). 생산실적마감을 취소하면 보류된 MES 수신을 푼다(⑤). 푼 건수를 돌려준다."""
    from ..co.services import cost_close_status

    acc, ym = check_acc_unit(s, acc_unit_seq), check_ym(ym)
    label = BIZ_LABELS[biz_kind]
    closed = _logistics_any_closed(s, acc, ym) if biz_kind == LOGISTICS else biz_closed(s, acc, ym, biz_kind)
    if not closed:
        raise Conflict(f"{_ym_label(ym)} {label}는 마감되어 있지 않습니다.")
    st = cost_close_status(s, yyyymm=ym, acc_unit_seq=acc)
    if st["run_status"] != "미실행" or st["is_closed"]:
        raise Conflict(f"{_ym_label(ym)} 원가 결산이 이미 시작되어(상태 {st['run_status']}) {label}를 취소할 수 없습니다. "
                       "원가 결산 결과를 지운 뒤에 취소하십시오.")
    if biz_kind == LOGISTICS:
        from ..lg.services import reopen_ledger

        for k in CLOSE_KINDS:
            reopen_ledger(s, acc_unit_seq=acc, ym=ym, close_kind=k)
        return 0
    r = _row(s, acc, ym, biz_kind)
    r.is_closed, r.closed_at, r.closed_by = False, None, None
    s.flush()
    if biz_kind == "PRODUCTION":
        from plant_common.integration import release_hold

        return release_hold(f"생산실적마감 {ym}", session=s)
    return 0


def biz_rows(s: Session, acc_unit_seq: int, ym: str) -> list[dict]:
    """5.19절 시트의 다섯 행. 점검결과는 마지막 점검(`ac_biz_close.check_cnt`)이고 물류(수불)는 04 점검의 차단 건수를 그때그때 센다."""
    acc, ym = check_acc_unit(s, acc_unit_seq), check_ym(ym)
    out = []
    for k in BIZ_ORDER:
        if k == LOGISTICS:
            closed, at, by = logistics_state(s, acc, ym)
            try:
                cnt, checked = blocking_count(check_biz(s, acc, ym, k)), clock.now()
            except Invalid:  # 회계단위에 사용 중인 사업단위가 없으면 04가 점검하지 못한다
                cnt, checked = None, None
        else:
            r = s.get(AcBizClose, (acc, ym, k))
            closed, at, by = bool(r and r.is_closed), (r.closed_at if r else None), (r.closed_by if r else None)
            cnt, checked = (r.check_cnt, r.checked_at) if r else (None, None)
        out.append({"biz_kind": k, "biz_label": BIZ_LABELS[k], "is_closed": closed, "closed_at": at, "closed_by": by,
                    "check_cnt": cnt, "checked_at": checked})
    return out


# ================================================================ 회계월마감 (5.20절)


def month_slip_counts(s: Session, acc: int, ym: str) -> tuple[int, int]:
    """그 달 회계일 전표의 (미승인 수, 결재중 수). 결재중 = 결재연동 유형이고 결재 상태가 결재중·보류인 미승인 전표, 미승인 = 그 밖의 미승인 전표."""
    first, nxt = ym_start(ym), ym_next_start(ym)
    in_appr = {code("1008", "결재중", session=s), code("1008", "보류", session=s)}
    unapproved = in_review = 0
    for need_appr, status in s.execute(select(AcSlipType.need_appr, AcSlip.appr_status).join(AcSlipType, AcSlipType.slip_type_seq == AcSlip.slip_type_seq)
                                       .where(AcSlip.acc_unit_seq == acc, AcSlip.acct_date >= first, AcSlip.acct_date < nxt,
                                              AcSlip.is_approved.is_(False))):
        if need_appr and status in in_appr:
            in_review += 1
        else:
            unapproved += 1
    return unapproved, in_review


def _close_row(s: Session, acc: int, ym: str) -> AcClose:
    r = s.get(AcClose, (acc, ym))
    if r is None:
        r = AcClose(acc_unit_seq=acc, yyyymm=ym, input_closed=False, approve_closed=False, super_closed=False)
        s.add(r)
    return r


def close_month(s: Session, acc_unit_seq: int, ym: str, stage: str, *, user_seq: int | None) -> None:
    """[마감처리]: `stage`는 `input`·`approve`·`super`. 순서(5.20절 ①)·미승인/결재중 0건(②)·원가마감(③)을 서버가 지킨다."""
    from ..co.services import is_cost_closed

    acc, ym = check_acc_unit(s, acc_unit_seq), check_ym(ym)
    if stage not in STAGES:
        raise Invalid("마감 단계를 고르십시오.")
    r = s.get(AcClose, (acc, ym))
    flags = {"input": bool(r and r.input_closed), "approve": bool(r and r.approve_closed), "super": bool(r and r.super_closed)}
    if flags[stage]:
        raise Conflict(f"{_ym_label(ym)} {STAGES[stage]}는 이미 끝났습니다.")
    prev = STAGE_ORDER[STAGE_ORDER.index(stage) - 1] if stage != "input" else None
    if prev and not flags[prev]:
        raise Conflict(f"{STAGES[prev]}가 먼저 끝나야 {STAGES[stage]}를 할 수 있습니다(순서: 전표입력 → 전표승인 → 회계SuperUser).")
    if stage == "approve":
        un, rv = month_slip_counts(s, acc, ym)
        if un or rv:
            raise Conflict(f"{_ym_label(ym)}에 미승인 전표 {un}건, 결재중 전표 {rv}건이 남아 있어 전표승인 월마감을 할 수 없습니다.")
    if stage == "super" and not is_cost_closed(s, yyyymm=ym, acc_unit_seq=acc):
        raise Conflict(f"{_ym_label(ym)} 프로젝트 제조원가마감이 끝나지 않아 회계SuperUser 월마감을 할 수 없습니다.")
    row = _close_row(s, acc, ym)
    setattr(row, f"{stage}_closed", True)
    setattr(row, f"{stage}_closed_at", clock.now())
    setattr(row, f"{stage}_closed_by", user_seq)
    s.flush()


def cancel_month(s: Session, acc_unit_seq: int, ym: str, stage: str) -> None:
    """[마감취소]: 역순(5.20절 ①). 회계SuperUser → 전표승인 → 전표입력."""
    acc, ym = check_acc_unit(s, acc_unit_seq), check_ym(ym)
    if stage not in STAGES:
        raise Invalid("마감 단계를 고르십시오.")
    r = s.get(AcClose, (acc, ym))
    flags = {"input": bool(r and r.input_closed), "approve": bool(r and r.approve_closed), "super": bool(r and r.super_closed)}
    if not flags[stage]:
        raise Conflict(f"{_ym_label(ym)} {STAGES[stage]}는 끝나지 않았습니다.")
    nxt = STAGE_ORDER[STAGE_ORDER.index(stage) + 1] if stage != "super" else None
    if nxt and flags[nxt]:
        raise Conflict(f"{STAGES[nxt]}를 먼저 취소해야 {STAGES[stage]}를 취소할 수 있습니다(취소는 역순).")
    setattr(r, f"{stage}_closed", False)
    setattr(r, f"{stage}_closed_at", None)
    setattr(r, f"{stage}_closed_by", None)
    s.flush()


def month_rows(s: Session, acc_unit_seq: int, year: int) -> list[dict]:
    """5.20절 시트: 한 해 12행. 원가마감여부는 06 프로젝트 제조원가마감(회색)."""
    from ..co.services import is_cost_closed

    acc = check_acc_unit(s, acc_unit_seq)
    if not 1900 <= year <= 9999:
        raise Invalid("회계연도를 확인하십시오.")
    have = {c.yyyymm: c for c in s.scalars(select(AcClose).where(AcClose.acc_unit_seq == acc, AcClose.yyyymm.like(f"{year:04d}%")))}
    out = []
    for m in range(1, 13):
        ym = f"{year:04d}{m:02d}"
        c = have.get(ym)
        un, rv = month_slip_counts(s, acc, ym)
        out.append({"yyyymm": ym, "acc_unit_seq": acc,
                    "input_closed": bool(c and c.input_closed), "input_closed_at": c.input_closed_at if c else None,
                    "input_closed_by": c.input_closed_by if c else None,
                    "approve_closed": bool(c and c.approve_closed), "approve_closed_at": c.approve_closed_at if c else None,
                    "approve_closed_by": c.approve_closed_by if c else None,
                    "super_closed": bool(c and c.super_closed), "super_closed_at": c.super_closed_at if c else None,
                    "super_closed_by": c.super_closed_by if c else None,
                    "unapproved_cnt": un, "in_appr_cnt": rv, "cost_closed": is_cost_closed(s, yyyymm=ym, acc_unit_seq=acc)})
    return out

