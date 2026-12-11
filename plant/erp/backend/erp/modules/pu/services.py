"""구매(pu)가 다른 모듈에 주는 처리 — 계약 (ERP 03 7.1·7.5·7.6·7.9·9.2절, ERP 개요 5절).

다른 모듈은 `pu_*` 테이블에 직접 쓰지 않고 여기 함수를 부른다(개요 4.2절). 읽는 것은 테이블을 바로 읽어도 된다
(06이 `pu_appro_row`·`pu_in_row`·`pu_settle`을 읽는 것처럼 설계서가 그렇게 정한 곳).
모든 함수는 부르는 쪽 트랜잭션 안에서 돌고 `commit()`하지 않는다. 막을 일은 `plant_common.errors`의 예외로 알린다.

| 처리 (설계서의 이름) | 함수 | 부르는 쪽 | 절 | 지금 |
|---|---|---|---|---|
| 구매단가 조회 처리 | `lookup_purchase_price` | 02 재료자원 단가 기본값 | 7.5·9.2 | 구현 |
| 재료자원 진행수량 조회 처리 | `bom_progress_qty`, `bom_progress_total` | 02 재료자원 진행수량 갱신 | 7.1·9.2 | 구현(구매요청 + 외주계약요청) |
| 구매입고 생성 처리 | `create_purchase_in` | 04 수입검사입력 저장 | 7.6·9.2 | 구현(`in_services.py`) |
| (수입검사 확정 취소 때 입고 삭제) | `cancel_purchase_in` | 04 (2차) | 11.2절 2번 | 다음 단계(2차) |
| 구매품의확정 | `confirm_appro` | 01 결재 연동(IF-GW-03 완료) | 7.9 | 구현 |
| 결재 본문 만들기(IF-GW-02) | `build_appro_body` | 01 결재상신 | 5.5·9.1 | 구현 |
| 조달 현황 행(5.8절, IF-PMS-08 자재 부분) | `procurement_status_rows` | IF-PMS-08 예약 작업 | 5.8·9.1 | 구현(`status_services.py`) |
| 미입고 발주 잔량·미검사 납품 조회 처리 | `open_po_and_uninspected_qty` | 04 가용재고조회(2차) | 9.2 | 다음 단계(2차) |
| 전표 삭제 통지 받기 | `receive_slip_deleted` | 05 전표입력 삭제 | 5.15·05 9절 | 구현 |
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import AppError, NotFound

from .models import PuAppro, PuApproRow, PuPrice, PuReqRow, PuSettle

# 다음 단계가 끝나면 이 목록이 비어야 한다.
PENDING = [
    "cancel_purchase_in",
    "open_po_and_uninspected_qty",
]

SRC_SETTLE = "PUSETTLE"  # 05가 전표 삭제 통지에 싣는 원천 종류(입고정산). 개요 4.2절의 from_kind 목록과 별개다


# ============================================================================ 구매단가 조회 처리 (7.5절)


@dataclass(frozen=True)
class PurchasePrice:
    """구매단가 조회 결과. 원화가 아닌 단가는 그대로 돌려주고 환산은 부른 쪽이 한다."""

    cust_seq: int  # 구매거래처
    cur_code: str  # 통화
    price: Decimal  # 단가
    pu_unit: int  # 구매단위(da_unit.unit_seq)
    is_vat_incl: bool  # 부가세포함여부
    price_seq: int


def lookup_purchase_price(s: Session, item_seq: int, base_date: date, cust_seq: int | None = None) -> PurchasePrice | None:
    """구매단가 조회 처리 (ERP 03 7.5절, 3.1절).

    인자: `item_seq` 품목, `base_date` 기준일(문서일), `cust_seq` 구매거래처(선택).
    반환: 맞는 단가 한 건 `PurchasePrice`, 없으면 `None`(부른 쪽이 비워 두고 사람이 넣는다).
    던지는 오류: 없음.
    규칙: 확정(`is_confirmed`)되고 사용 중(`is_unused` 꺼짐)이며 `valid_from <= 기준일 <= valid_to`(비면 무기한)인 단가만.
    거래처를 주면 그 거래처의 단가, 안 주면 기본거래처(`is_default`)의 단가. 여럿이면 적용시작일이 늦은 것.
    같은 트랜잭션에서 하는 일: 읽기만 한다.
    """
    q = select(PuPrice).where(
        PuPrice.item_seq == item_seq, PuPrice.is_confirmed == True, PuPrice.is_unused == False,  # noqa: E712
        PuPrice.valid_from <= base_date, or_(PuPrice.valid_to.is_(None), PuPrice.valid_to >= base_date))
    q = q.where(PuPrice.cust_seq == cust_seq) if cust_seq is not None else q.where(PuPrice.is_default == True)  # noqa: E712
    p = s.scalars(q.order_by(PuPrice.valid_from.desc(), PuPrice.price_seq.desc()).limit(1)).first()
    if p is None:
        return None
    return PurchasePrice(p.cust_seq, p.cur_code, p.price, p.pu_unit, p.is_vat_incl, p.price_seq)


# ============================================================================ 재료자원 진행수량 조회 처리 (7.1절)


@dataclass
class BomProgress:
    """재료자원 한 행의 요청 단계 수량. 구매요청 행과 외주계약요청 행을 합친 값이다."""

    pjt_seq: int
    bom_serl: int  # 02 pj_bom.serl
    qty: Decimal = Decimal(0)
    by_unit: dict[int | None, Decimal] = field(default_factory=dict)  # 호기(pj_unit) 별. None = 호기 공통


def bom_progress_qty(s: Session, pjt_seq: int, bom_serl: int | None = None) -> list[BomProgress]:
    """재료자원 진행수량 조회 처리 (ERP 03 7.1절, 9.2절). 02의 재료자원 진행수량 갱신 처리가 부른다.

    인자: `pjt_seq` 프로젝트, `bom_serl` 재료자원 행 번호(없으면 그 프로젝트의 요청이 있는 모든 행).
    반환: 재료자원 행마다 `BomProgress`. `bom_serl`을 주면 요청이 없어도 수량 0인 한 건을 돌려준다(02가 진행수량을 0으로 되돌리도록).
    값 = 그 재료자원 행을 원천(`from_kind = 'PJBOM'`, `from_seq = pjt_seq`, `from_serl = bom_serl`)으로 한 구매요청 행의 요청수량 합
    + 외주계약요청 행의 수량 합에서, 중단된 행의 미진행 잔량(요청수량 − 품의진행수량, 수량 − 계약수량)을 뺀 것.
    던지는 오류: 없음.
    같은 트랜잭션에서 하는 일: 읽기만 한다(아직 flush되지 않은 부른 쪽의 변경도 보이도록 부르는 쪽이 flush한 뒤 부른다).
    """
    from ..os.services import contract_request_progress  # 외주 쪽 합계(같은 03 문서). 순환을 피하려고 안에서 불러온다

    out: dict[int, BomProgress] = {}

    def add(serl: int, unit_seq: int | None, qty: Decimal) -> None:
        b = out.setdefault(serl, BomProgress(pjt_seq, serl))
        b.qty += qty
        b.by_unit[unit_seq] = b.by_unit.get(unit_seq, Decimal(0)) + qty

    q = select(PuReqRow).where(PuReqRow.from_kind == "PJBOM", PuReqRow.from_seq == pjt_seq)
    if bom_serl is not None:
        q = q.where(PuReqRow.from_serl == bom_serl)
    for r in s.scalars(q):
        left = max(r.req_qty - r.appro_qty, Decimal(0)) if r.is_stopped else Decimal(0)
        add(r.from_serl, r.unit_seq, r.req_qty - left)
    for serl, unit_seq, qty in contract_request_progress(s, pjt_seq, bom_serl):
        add(serl, unit_seq, qty)
    if bom_serl is not None:
        out.setdefault(bom_serl, BomProgress(pjt_seq, bom_serl))
    return [out[k] for k in sorted(out)]


def bom_progress_total(s: Session, pjt_seq: int, serl: int) -> Decimal:
    """`bom_progress_qty`의 합계 하나. 02가 받는 등록 자리 `register_bom_progress_source(fn(s, pjt_seq, serl) -> Decimal)`에
    그대로 등록하는 모양이다. `codehelps/links.py`가 가져올 때 등록한다(외주 몫이 이미 들어 있어 외주는 따로 등록하지 않는다)."""
    return sum((b.qty for b in bom_progress_qty(s, pjt_seq, serl)), Decimal(0))


# ============================================================================ 구매입고 생성 처리 (7.6절)


class InRowKey(NamedTuple):
    """만든 구매입고 행의 키. 04가 `qc_incoming_insp.pu_in_ref`(varchar 40)에 `ref`로 남긴다."""

    in_seq: int
    serl: int

    @property
    def ref(self) -> str:
        return f"{self.in_seq}:{self.serl}"

    @staticmethod
    def parse(ref: str) -> "InRowKey":
        a, b = ref.split(":")
        return InRowKey(int(a), int(b))


def create_purchase_in(s: Session, *, delv_seq: int, delv_serl: int, insp_seq: int, insp_serl: int,
                       pass_qty: Decimal, fail_qty: Decimal, lot_seq: int | None = None,
                       in_date: date | None = None) -> InRowKey | None:
    """구매입고 생성 처리 (ERP 03 7.6절, 9.2절). 04의 수입검사입력 저장(= 검사 확정)이 같은 트랜잭션에서 부른다.

    인자:
      `delv_seq`, `delv_serl` — 납품 행 키(`pu_delv_row`). 검사의뢰의 원천(`src_kind = 'PUDELV'`)이다.
      `insp_seq`, `insp_serl` — 수입검사 키(`qc_incoming_insp`). 입고 행의 `from_kind = 'QCINSP'`, `from_seq`, `from_serl`이 된다.
      `pass_qty`, `fail_qty` — 합격·불합격수량(수량 5자리).
      `lot_seq` — 04 `lg_lot`. 없으면 납품 행의 Lot을 이어받는다.
      `in_date` — 입고일. 설계서에 입력이 없어 선택으로 두었다(없으면 오늘). 04가 검사일을 넘기면 그것을 쓴다.
    반환: 입고를 만들었으면 입고 행 키 `InRowKey`. 환경설정 `PU_AUTO_IN_PASS`가 꺼져 있거나 합격수량이 0이면 `None`.
    던지는 오류: `NotFound`(납품 행 없음), `Conflict`(이미 이 검사 키로 만든 입고가 있음, 검사 수량이 납품수량을 넘음,
      수불마감·프로젝트마감된 달), `Invalid`(합격수량 < 0).
    같은 트랜잭션에서 하는 일:
      1. 납품 행의 `pass_qty`, `fail_qty`를 채운다(04는 `pu_delv_row`에 직접 쓰지 않는다). `PU_AUTO_IN_PASS`가 꺼져 있으면 여기까지다.
      2. 켜져 있으면 `pu_in`(입고구분 `검사자동`, 입고부서·담당자는 납품 머리의 것)과 `pu_in_row`를 만든다. 번호는 `next_no("PU_IN", 입고일)`.
         프로젝트·호기·WBS·품목·단위·창고·단가는 납품 행에서 승계하고 금액은 7.3절로 다시 계산한다.
      3. 04의 수불 기록 처리를 부른다(`PUIN`, 평가대상 1, 행의 프로젝트·호기·Lot, 입고 원화단가·금액).
      4. 납품 행의 `in_qty`·`in_progress`(입고수량 + 불합격수량 ≥ 납품수량이면 `입고완료`)와 발주 행의 `in_qty`·`in_progress`를 7.1절로 갱신한다.
    """
    from .in_services import create_purchase_in_impl

    return create_purchase_in_impl(s, delv_seq=delv_seq, delv_serl=delv_serl, insp_seq=insp_seq, insp_serl=insp_serl,
                                   pass_qty=pass_qty, fail_qty=fail_qty, lot_seq=lot_seq, in_date=in_date)


def cancel_purchase_in(s: Session, in_seq: int, serl: int | None = None) -> None:
    """수입검사 확정 취소 때 부르는 구매입고 삭제 (ERP 03 11.2절 2번). 2차.

    인자: `in_seq`, `serl`(없으면 입고 전체). 반환: 없음.
    던지는 오류: `Conflict`(정산된 입고는 막는다 — 전표 삭제와 정산취소가 먼저), `NotFound`.
    같은 트랜잭션에서 하는 일: 04의 수불 취소 처리(`PUIN`), 입고 행 삭제, 납품·발주 행의 입고수량과 진행상태 되돌림(7.1절).
    """
    raise NotImplementedError("구매입고 삭제(검사 확정 취소) — 다음 단계(2차)에서 구현")


# ============================================================================ 구매품의확정과 결재 본문 (7.9절, 5.5절)


def confirm_appro(s: Session, appro_seq: int, confirmer_user_seq: int | None) -> dict:
    """구매품의확정 (ERP 03 7.9절). 01의 결재 연동이 결재완료(IF-GW-03 완료)를 받으면 `@appr_confirm("구매품의확정")`으로 부른다.

    인자: `appro_seq` 품의, `confirmer_user_seq` 확정자(완료 이벤트의 실제 처리자, 대결이면 대결자의 사용자 키).
    반환: 처리결과 필드 dict(`appro_no`, `confirmed_at`, `confirmed_by`). 01이 IF-GW-04로 회신한다.
    던지는 오류: `AppError`(예산 통제 초과 등 — 사유를 `confirm_fail_msg`에 남기고 확정은 실패한다), `NotFound`.
    같은 트랜잭션에서 하는 일: (1) `PU_BUDGET_CTRL`이 켜져 있으면 7.8절 검사 (2) `is_confirmed`, `confirmed_at`, `confirmed_by` 기록
    (3) 행을 발주 대상으로 연다(발주 대상 = 확정된 품의의 `미완료` 행). 이미 확정이면 같은 결과를 다시 돌려준다.

    (3)은 쓰는 것이 없다: 발주 대상은 `확정된 품의의 미완료 행`으로 늘 계산한다(프로젝트구매품의품목조회가 그렇게 거른다).
    확정 실패의 사유는 결재 엔진이 되돌림 뒤 `@appr_confirm_failed`(`approvals/appro.py`)로 `confirm_fail_msg`에 쓴다.
    """
    from plant_common.audit import log_change

    from .appro_services import check_budget

    a = s.get(PuAppro, appro_seq)
    if a is None:
        raise NotFound(f"구매품의 {appro_seq}이(가) 없습니다.")
    if a.is_confirmed:
        return _confirm_result(a)
    try:
        check_budget(s, appro_seq)
    except AppError as e:
        msg = e.message[:500]
        a.confirm_fail_msg = msg
        raise
    a.is_confirmed = True
    a.confirmed_at = clock.now().replace(microsecond=0)
    a.confirmed_by = confirmer_user_seq
    a.confirm_fail_msg = None
    s.flush()
    log_change("pu_appro", appro_seq, "확정", {"is_confirmed": [False, True]}, session=s)
    return _confirm_result(a)


def _confirm_result(a: PuAppro) -> dict:
    return {"appro_no": a.appro_no, "confirmed_at": a.confirmed_at.isoformat() if a.confirmed_at else None,
            "confirmed_by": a.confirmed_by}


def build_appro_body(s: Session, appro_seq: int):
    """프로젝트구매품의 결재 본문(IF-GW-02) 만들기 (ERP 03 5.5절, 9.1절). 01의 결재상신이 `@appr_body("ApprovalReqPMS.body")`로 부른다.

    인자: `appro_seq`. 반환: `plant_common.approval.ApprBody`(머리표·명세표 키는 5.5절, 결재 금액 = 총원화금액(부가세 제외),
    프로젝트번호 = 원화금액 합이 가장 큰 프로젝트, 프로젝트 책임자 사번, 자료 속성 7.13절).
    던지는 오류: `NotFound`. 같은 트랜잭션에서 하는 일: 읽기만 한다.

    제목은 `구매품의_{품의부서}_{품의번호}`가 되도록 `title_values`가 문서명·부서·문서번호를 덮는다(전자결재문서설정의 제목형식은
    `{문서명}_{부서}_{문서번호}`라 문서명 `구매품의`, 부서 = 품의부서로 채운다). 일반 구매품의(`GEN`)는 `pjt_no`·`unit_no` 열을 빼고
    프로젝트번호·PM 사번을 빈 값으로 보낸다(5.5절 마지막 규칙, 2차).
    """
    from plant_common.approval import ApprBody

    from ..da.models import DaCust, DaDept, DaItem, DaUnit
    from ..hr.models import HrEmp
    from ..pj import services as pj
    from ..pj.models import PjUnit
    from .appro_services import doc_attributes
    from .doc_common import dec, fmt_dec

    a = s.get(PuAppro, appro_seq)
    if a is None:
        raise NotFound(f"구매품의 {appro_seq}이(가) 없습니다.")
    rows = list(s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == appro_seq).order_by(PuApproRow.serl)))
    dept = s.get(DaDept, a.dept_seq)
    emp = s.get(HrEmp, a.emp_seq)
    dept_name = dept.dept_name if dept else ""
    total_qty = sum((dec(r.appro_qty) for r in rows), Decimal(0))
    head = [
        {"key": "appr_no", "label": "품의번호", "value": a.appro_no},
        {"key": "appr_date", "label": "품의일", "value": a.appro_date.isoformat()},
        {"key": "appr_dept", "label": "품의부서", "value": dept_name},
        {"key": "appr_emp", "label": "품의담당자", "value": emp.emp_name if emp else ""},
        {"key": "total_qty", "label": "총수량", "value": fmt_dec(total_qty)},
        {"key": "total_krw", "label": "총원화금액", "value": int(a.krw_amt_sum or 0)},
        {"key": "total_amt", "label": "총금액계", "value": int(a.krw_tot_sum or 0)},
        {"key": "total_vat", "label": "총부가세액", "value": int(a.krw_vat_sum or 0)},
        {"key": "remark", "label": "특이사항", "value": a.remark or ""},
    ]
    project = a.doc_kind == "PJT"
    cols = [{"key": "no", "label": "No", "type": "int"}]
    if project:
        cols += [{"key": "pjt_no", "label": "프로젝트번호", "type": "text"}, {"key": "unit_no", "label": "호기", "type": "text"}]
    cols += [{"key": "item_name", "label": "품명", "type": "text"}, {"key": "item_no", "label": "품번", "type": "text"},
             {"key": "spec", "label": "규격", "type": "text"}, {"key": "unit", "label": "단위", "type": "text"},
             {"key": "currency", "label": "통화", "type": "text"}, {"key": "qty", "label": "수량", "type": "qty"},
             {"key": "price", "label": "단가", "type": "price"}, {"key": "amount", "label": "금액", "type": "price"},
             {"key": "due_date", "label": "납기일", "type": "date"}, {"key": "vendor", "label": "구매거래처", "type": "text"},
             {"key": "remark", "label": "비고", "type": "text"}]
    out_rows = []
    pjt_sum: dict[int, int] = {}  # 프로젝트별 원화금액 합(먼저 나온 프로젝트가 앞)
    amount_sum = Decimal(0)
    for n, r in enumerate(rows, start=1):
        it = s.get(DaItem, r.item_seq)
        unit = s.get(DaUnit, r.pu_unit)
        cust = s.get(DaCust, r.cust_seq)
        pr = pj.current_project(s, r.pjt_seq) if r.pjt_seq else None
        pu = s.get(PjUnit, r.unit_seq) if r.unit_seq else None
        row = {"no": n}
        if project:
            row.update({"pjt_no": pr.pjt_no if pr else "", "unit_no": pu.unit_no if pu else ""})
        row.update({"item_name": it.item_name if it else "", "item_no": it.item_no if it else "", "spec": (it.spec if it else "") or "",
                    "unit": unit.unit_name if unit else "", "currency": r.cur_code, "qty": fmt_dec(r.appro_qty),
                    "price": fmt_dec(r.price), "amount": fmt_dec(r.amt), "due_date": r.due_req_date.isoformat(),
                    "vendor": cust.cust_name if cust else "", "remark": r.maker or ""})
        out_rows.append(row)
        amount_sum += dec(r.amt)
        if r.pjt_seq:
            pjt_sum[r.pjt_seq] = pjt_sum.get(r.pjt_seq, 0) + int(r.krw_amt or 0)
    pjt_no = pm_no = None
    if project and pjt_sum:
        top = max(pjt_sum, key=lambda k: pjt_sum[k])  # 같으면 앞 행(dict 순서가 첫 등장 순서이고 max는 처음 것을 고른다)
        p = pj.current_project(s, top)
        pjt_no = p.pjt_no if p else None
        pm = s.get(HrEmp, p.pm_emp_seq) if p and p.pm_emp_seq else None
        pm_no = pm.emp_no if pm else None
    grade, origin = doc_attributes(s, rows)
    return ApprBody(head=head, spec={"cols": cols, "rows": out_rows, "total": {"qty": fmt_dec(total_qty), "amount": fmt_dec(amount_sum)}},
                    amount=int(a.krw_amt_sum or 0), title_values={"문서명": "구매품의", "부서": dept_name, "문서번호": a.appro_no},
                    pjt_no=pjt_no, pjt_pm_emp_no=pm_no, sec_grade=grade, data_origin=origin, attach_group_seq=a.attach_group_seq)


# ============================================================================ 조달 현황과 가용재고 조회


def procurement_status_rows(s: Session, *, biz_unit_seq: int, pjt_seq: int | None = None,
                            base_date: date | None = None) -> list[dict]:
    """프로젝트자재구매진행조회 행 (ERP 03 5.8절). IF-PMS-08 자재 부분의 원천이기도 하다(9.1절).

    인자: `biz_unit_seq`, `pjt_seq`(없으면 전체), `base_date`(없으면 오늘 — 지연일수 기준일, 7.7절).
    반환: 프로젝트 × 재료자원 행 × 호기 한 줄씩의 dict. 키: `pjt_seq`, `bom_serl`, `unit_seq`, `item_seq`, `proc_kind`, `req_qty`(필요수량),
    `req_row_qty`, `appro_qty`, `po_qty`, `delv_qty`, `in_qty`, `out_req_qty`, `out_qty`, `pjt_stock_qty`, `stage`(요청 전·요청·품의·발주·납품·입고),
    `last_po_no`, `cust_seq`, `orig_due_date`, `due_date`, `delay_days`.
    던지는 오류: 없음. 같은 트랜잭션에서 하는 일: 읽기만 한다(02 `pj_bom`·`pj_mat_out_req_row`·`pj_mat_out_row`, 04 `lg_stock`).

    추가 키(2026-12-09, 화면과 IF-PMS-08이 쓴다. 위 키는 그대로다): `proc_cd`(조달구분 코드), `bom_level`, `pur_unit_seq`(단위), `req_stopped`·
    `appro_stopped`·`po_stopped`(그 줄의 요청·품의·발주 중 중단 행이 있는가), `bom_check`·`bom_change_note`(02 확인필요·변경내역), `req_nos`·`req_dates`
    (그 줄의 구매요청번호·요청일 목록), `sec_grade`·`data_origin`(7.13절). 호기 공통 줄은 `unit_seq = None`이다. 규칙은 `status_services.py`의 머리말.
    """
    from .status_services import build_rows

    return build_rows(s, biz_unit_seq=biz_unit_seq, pjt_seq=pjt_seq, base_date=base_date)


def open_po_and_uninspected_qty(s: Session, *, item_seq: int | None = None, wh_seq: int | None = None,
                                pjt_seq: int | None = None, biz_unit_seq: int | None = None) -> list[dict]:
    """미입고 발주 잔량과 미검사 납품 수량 조회 처리 (ERP 03 9.2절 "04 가용재고"). 04의 가용재고조회가 부른다. 2차.

    인자: 품목·창고·프로젝트·사업단위 조건(모두 선택).
    반환: 품목·창고·프로젝트(호기)별 dict — `item_seq`, `wh_seq`, `pjt_seq`, `unit_seq`, `open_po_qty`(발주수량 − 입고수량, 중단 제외),
    `uninspected_qty`(검사의뢰 중인 납품 행의 수량 − 합격 − 불합격). 던지는 오류: 없음. 읽기만 한다.
    """
    raise NotImplementedError("미입고 발주·미검사 납품 조회 — 다음 단계(2차)에서 구현")


# ============================================================================ 전표 삭제 통지 받기 (05 9절)


def receive_slip_deleted(s: Session, src_kind: str, src_seq: int, slip_seq: int) -> bool:
    """전표 삭제 통지 받기 (ERP 05 9절, 03 5.15절). 05가 `구매매입정산처리` 전표를 전표입력에서 삭제할 때 같은 트랜잭션에서 부른다.
    05의 등록 자리 `register_slip_origin("PUSETTLE", on_deleted=fn(s, origin_seq, slip_seq) -> bool)`에는 `codehelps/links.py`가
    이 함수를 `src_kind = "PUSETTLE"`로 감싼 함수를 등록한다(이 함수의 서명은 그대로다).

    인자: `src_kind` 원천 종류(`PUSETTLE`), `src_seq` 입고정산 키(`pu_settle.settle_seq`), `slip_seq` 지워지는 전표.
    반환: 원천 문서가 `slip_seq`·`slip_no`를 비웠는지(이미 비어 있었으면 True, 다른 전표를 가리키면 False).
    던지는 오류: `NotFound`(없는 정산). 05가 실패를 받으면 전표 삭제도 되돌린다.
    같은 트랜잭션에서 하는 일: 정산 머리의 전표 키를 비운다. 이후 [정산취소]를 누를 수 있다(입고 행은 정산취소 때 `미정산`으로 돌아간다).
    """
    if src_kind != SRC_SETTLE:
        return False
    st = s.get(PuSettle, src_seq)
    if st is None:
        raise NotFound(f"입고정산 {src_seq}이(가) 없습니다.")
    if st.slip_seq is None:
        return True
    if st.slip_seq != slip_seq:
        return False
    st.slip_seq = None
    st.slip_no = None
    return True
