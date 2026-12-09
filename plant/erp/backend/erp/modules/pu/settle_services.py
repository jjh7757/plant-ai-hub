"""프로젝트구매입고정산 도우미 (ERP 03 5.15절, 7.4·7.6·7.11절).

- [분개전표처리](`create_settle`): 선택한 입고 행을 정산단위(건별·구매처별)의 한 묶음으로 `pu_settle`·`pu_settle_row`에 담는다. 정산 행은 입고 행의
  금액 그대로이고(7.6절) 입고 행은 `settle_seq`·`settle_serl`로 그 정산 행을 가리킨다. 전표는 05 자동전표(전표유형 `구매매입정산처리`, 원천
  `PUSETTLE`)가 만든다. 전표가 저장되면(05가 `on_posted`를 부른다) 정산에 `slip_seq`·`slip_no`가 남고 입고 행이 `정산`이 된다.
- 전표를 저장하기 전의 정산(입고 행은 `settle_seq`만 있고 `미정산`)은 "처리 중"이다. 그 행들은 입고입력에서 고치거나 지울 수 없고, 다시 [분개전표처리]를
  하면 옛 처리 중 정산을 지우고 새로 만든다.
- [정산취소](`cancel_settle`): 전표가 05에서 삭제돼 정산의 `slip_seq`가 비었을 때만 한다(05가 전표입력의 삭제를 `receive_slip_deleted`로 알린다).
  입고 행이 `미정산`으로 돌아가고 정산은 `is_canceled`로 남는다(전표 없이 처리 중이던 정산은 그냥 지운다).
- 전표 삭제 통지(`on_deleted`)는 `services.receive_slip_deleted`다. 05의 `register_slip_origin`은 원천 종류마다 한 번에 등록해야 해서(다시 등록하면
  앞의 것이 지워진다) `codehelps/links.py`가 세 처리(`build_request`·`on_posted`·`on_deleted`)를 한꺼번에 등록한다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Conflict, NotFound
from plant_common.numbering import next_no

from ..pj import services as pj
from .models import PuIn, PuInRow, PuSettle, PuSettleRow

SRC_SETTLE = "PUSETTLE"
SLIP_TYPE = "구매매입정산처리"
FROM_IN = "PUIN"
DOC_PJT = "PJT"
UNIT_PER_DOC = "건별"
UNIT_PER_CUST = "구매처별"


# ---------------------------------------------------------------- 마감 검사 (7.4절)


def check_acc_open(s: Session, biz_unit_seq: int, acc_date: date, rows: Iterable[PuInRow], *, input_close: bool = True) -> None:
    """회계일이 05의 구매/외주마감(·전표입력 월마감)이 끝난 달이거나, 프로젝트 행이 있고 그 달이 프로젝트마감이면 처리하지 않는다(5.15절, 7.4절)."""
    from ..ac import services as ac

    ac.assert_open(s, acc_date, "PURCHASE", biz_unit_seq=biz_unit_seq)
    if input_close:
        ac.assert_open(s, acc_date, "SLIP_INPUT", biz_unit_seq=biz_unit_seq)
    if any(r.pjt_seq for r in rows) and pj.is_period_closed(s, biz_unit_seq, acc_date):
        raise Conflict(f"{acc_date.year}년 {acc_date.month}월은 프로젝트마감이 끝나 프로젝트 입고를 정산·정산취소할 수 없습니다.")


# ---------------------------------------------------------------- 상태


def is_pending(s: Session, r: PuInRow) -> bool:
    """전표 처리 중: `settle_seq`가 있고 아직 `정산`이 아니다."""
    return r.settle_seq is not None and r.settle_status != code("5008", "정산", session=s)


def settle_rows(s: Session, settle_seq: int) -> list[PuSettleRow]:
    return list(s.scalars(select(PuSettleRow).where(PuSettleRow.settle_seq == settle_seq).order_by(PuSettleRow.serl)))


def in_rows_of(s: Session, settle_seq: int) -> list[PuInRow]:
    return list(s.scalars(select(PuInRow).where(PuInRow.settle_seq == settle_seq).order_by(PuInRow.in_seq, PuInRow.serl)))


def release_rows(s: Session, settle_seq: int) -> None:
    """정산에 묶였던 입고 행을 `미정산`으로 되돌린다."""
    for r in in_rows_of(s, settle_seq):
        r.settle_status = code("5008", "미정산", session=s)
        r.settle_seq = r.settle_serl = None
    s.flush()


def discard_draft(s: Session, st: PuSettle) -> None:
    """전표를 저장하지 못한 처리 중 정산을 지운다(입고 행 해제, 정산 행·머리 삭제)."""
    release_rows(s, st.settle_seq)
    for x in settle_rows(s, st.settle_seq):
        s.delete(x)
    s.flush()
    s.delete(st)
    s.flush()


# ---------------------------------------------------------------- [분개전표처리]


def create_settle(s: Session, *, rows: list[PuInRow], acc_date: date, tax_inv_date: date, evid_code: str, settle_unit: str,
                  pay_due_date: date | None = None, pay_method: str | None = None, summary: str | None = None,
                  row_tax_dates: dict[tuple[int, int], date] | None = None) -> PuSettle:
    """입고 행 묶음 하나로 입고정산(`pu_settle`)을 만든다. `rows`는 같은 정산단위로 묶인 행이다(호출한 쪽이 묶는다).
    입고 행은 `settle_seq`·`settle_serl`만 채우고 `미정산` 그대로 둔다(전표가 저장돼야 `정산`)."""
    if not rows:
        raise Conflict("정산할 입고 행이 없습니다.")
    heads = {r.in_seq: s.get(PuIn, r.in_seq) for r in rows}
    first = heads[rows[0].in_seq]
    no = next_no("PU_SETTLE", acc_date, session=s)
    if no is None:
        raise Conflict("채번 규칙 PU_SETTLE의 자동생성이 꺼져 있어 입고정산 번호를 만들 수 없습니다.")
    row_tax_dates = row_tax_dates or {}
    st = PuSettle(settle_no=no, doc_kind=DOC_PJT, acc_date=acc_date, cust_seq=first.cust_seq, tax_inv_date=tax_inv_date,
                  evid_code=evid_code, pay_due_date=pay_due_date, pay_method=pay_method, settle_unit=settle_unit,
                  krw_amt_sum=sum(int(r.krw_amt or 0) for r in rows), krw_vat_sum=sum(int(r.krw_vat or 0) for r in rows),
                  summary=summary, is_canceled=False, biz_unit_seq=first.biz_unit_seq)
    s.add(st)
    s.flush()
    for n, r in enumerate(rows, start=1):
        s.add(PuSettleRow(settle_seq=st.settle_seq, serl=n, from_kind=FROM_IN, from_seq=r.in_seq, from_serl=r.serl, pjt_seq=r.pjt_seq,
                          unit_seq=r.unit_seq, item_seq=r.item_seq, qty=r.in_qty, krw_amt=int(r.krw_amt or 0), krw_vat=int(r.krw_vat or 0),
                          tax_inv_date=row_tax_dates.get((r.in_seq, r.serl)) or tax_inv_date))
        r.settle_seq, r.settle_serl = st.settle_seq, n
    s.flush()
    return st


# ---------------------------------------------------------------- 05 자동전표 연결 (register_slip_origin에 한꺼번에 등록)


def build_request(s: Session, settle_seq: int):
    """05의 `AutoSlipRequest`: 정산 행마다 공급가액·부가세(원화)와 품목·거래처·증빙·프로젝트·호기를 준다(분개 7.11절).
    재고자산 계정은 05가 품목 → 품목자산분류의 처리계정으로 고른다."""
    from ..ac.services import AutoSlipLine, AutoSlipRequest
    from ..da.models import DaBizUnit

    st = s.get(PuSettle, settle_seq)
    if st is None:
        raise NotFound(f"입고정산 {settle_seq}이(가) 없습니다.")
    if st.is_canceled:
        raise Conflict(f"정산 {st.settle_no}은(는) 취소된 정산이라 전표를 만들 수 없습니다.")
    biz = s.get(DaBizUnit, st.biz_unit_seq)
    if biz is None or not biz.acc_unit_seq:
        raise NotFound("사업단위의 회계단위를 찾을 수 없습니다.")
    lines = [AutoSlipLine(amounts={"SUPPLY": int(x.krw_amt or 0), "VAT": int(x.krw_vat or 0)}, cust_seq=st.cust_seq, pjt_seq=x.pjt_seq,
                          unit_seq=x.unit_seq, item_seq=x.item_seq, evidence_cd=st.evid_code, origin_serl=x.serl)
             for x in settle_rows(s, settle_seq)]
    return AutoSlipRequest(slip_type=SLIP_TYPE, acc_unit_seq=biz.acc_unit_seq, acct_date=st.acc_date, origin_kind=SRC_SETTLE,
                           origin_seq=settle_seq, lines=lines, biz_unit_seq=st.biz_unit_seq, remark=st.summary)


def on_posted(s: Session, settle_seq: int, slip_seq: int, slip_no: str) -> None:
    """전표가 저장되면(05가 같은 트랜잭션에서 부른다) 정산에 전표를 남기고 묶인 입고 행을 `정산`으로 바꾼다(5.15절)."""
    st = s.get(PuSettle, settle_seq)
    if st is None:
        return
    st.slip_seq, st.slip_no = slip_seq, slip_no
    for r in in_rows_of(s, settle_seq):
        r.settle_status = code("5008", "정산", session=s)
    s.flush()


# ---------------------------------------------------------------- [정산취소]


def cancel_settle(s: Session, st: PuSettle) -> str:
    """정산을 취소한다. 전표가 05에서 삭제돼 `slip_seq`가 비어 있어야 한다(5.15절). 입고 행은 `미정산`으로 돌아간다. 처리 결과 문구를 돌려준다."""
    from ..ac.models import AcSlip

    if st.is_canceled:
        raise Conflict(f"정산 {st.settle_no}은(는) 이미 취소됐습니다.")
    if st.slip_seq is not None or s.scalars(select(AcSlip.slip_seq).where(AcSlip.origin_kind == SRC_SETTLE,
                                                                          AcSlip.origin_seq == st.settle_seq)).first() is not None:
        raise Conflict(f"정산 {st.settle_no}의 전표({st.slip_no or '있음'})가 아직 있습니다. 전표입력에서 전표를 지운 뒤 정산취소하십시오.")
    members = in_rows_of(s, st.settle_seq)
    check_acc_open(s, st.biz_unit_seq, st.acc_date, members, input_close=False)
    no = st.settle_no
    draft = all(is_pending(s, r) for r in members)  # 전표를 저장한 적이 없는 처리 중 정산
    if draft:
        discard_draft(s, st)
        return f"{no}: 처리 중이던 정산을 지웠습니다."
    release_rows(s, st.settle_seq)
    st.is_canceled = True
    s.flush()
    return f"{no}: 정산을 취소했습니다(입고 {len(members)}행이 미정산으로 돌아갔습니다)."
