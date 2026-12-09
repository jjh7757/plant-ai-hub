"""외주(os)가 다른 모듈에 주는 처리 — 계약 (ERP 03 7.1·7.8·7.12·9.1·9.2절). 화면과 처리는 모두 2차다.

| 처리 (설계서의 이름) | 함수 | 부르는 쪽 | 절 | 지금 |
|---|---|---|---|---|
| 재료자원 진행수량 조회 처리 (외주 부분) | `contract_request_progress` | 구매의 `bom_progress_qty`(02에는 그쪽이 한 번에 준다) | 7.1 | 구현 |
| 외주계약확정 | `confirm_contract` | 01 결재 연동, 외주계약확정입력 | 4.2·5.25·7.9 | 다음 단계(2차) |
| 결재 본문 만들기(IF-GW-02) | `build_contract_body` | 01 결재상신 | 5.23·9.1 | 다음 단계(2차) |
| 외주 조달 현황 행(IF-PMS-08 외주 부분) | `procurement_status_rows` | IF-PMS-08 예약 작업 | 5.8·7.7·9.1 | 다음 단계(2차) |
| 전표 삭제 통지 받기 | `receive_slip_deleted` | 05 전표입력 삭제 | 5.27·05 9절 | 구현 |

모든 함수는 부르는 쪽 트랜잭션 안에서 돌고 `commit()`하지 않는다. 이 파일은 구매(`pu`)를 import하지 않는다(구매가 이 파일을 부른다).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import NotFound

from .models import OsContractReqRow, OsSettle

PENDING = [
    "confirm_contract",
    "build_contract_body",
    "procurement_status_rows",
]

SRC_SETTLE = "OSSETTLE"  # 05가 전표 삭제 통지에 싣는 원천 종류(외주정산)


def contract_request_progress(s: Session, pjt_seq: int, bom_serl: int | None = None) -> list[tuple[int, int | None, Decimal]]:
    """재료자원 진행수량 조회 처리의 외주 부분 (ERP 03 7.1절).

    인자: `pjt_seq`, `bom_serl`(없으면 그 프로젝트의 모든 행).
    반환: `(재료자원 행 번호, 호기(pj_unit) 또는 None, 요청 단계 수량)` 목록. 수량 = 외주계약요청 행의 수량에서,
    중단된 행이면 미진행 잔량(수량 − 계약수량)을 뺀 값. 02는 이 값을 직접 부르지 않고 구매의 `bom_progress_qty`를 부른다.
    던지는 오류: 없음. 같은 트랜잭션에서 하는 일: 읽기만 한다.
    """
    q = select(OsContractReqRow).where(OsContractReqRow.from_kind == "PJBOM", OsContractReqRow.from_seq == pjt_seq)
    if bom_serl is not None:
        q = q.where(OsContractReqRow.from_serl == bom_serl)
    out = []
    for r in s.scalars(q):
        left = max(r.qty - r.ctr_qty, Decimal(0)) if r.is_stopped else Decimal(0)
        out.append((r.from_serl, r.unit_seq, r.qty - left))
    return out


def confirm_contract(s: Session, ctr_seq: int, confirmer_user_seq: int | None) -> dict:
    """외주계약확정 (ERP 03 4.2절, 5.23절, 5.25절, 7.9절). 2차. 결재완료(IF-GW-03) 또는 외주계약확정입력의 [확정]이 부른다.

    인자: `ctr_seq` 확정할 차수(현재 차수), `confirmer_user_seq` 확정자(결재 경로면 실제 처리자).
    반환: 처리결과 필드 dict(`ctr_no`, `rev`, `confirmed_at`). 01이 IF-GW-04로 회신한다.
    던지는 오류: `AppError`/`Conflict`(지급내역을 만들지 않은 계약, 결재완료가 아닌데 결재를 쓰는 계약, 예산 통제 초과 —
      `confirm_fail_msg`에 사유), `NotFound`.
    같은 트랜잭션에서 하는 일: (1) 확정권한(`프로젝트외주계약`, 결재 경로면 건너뜀) (2) `PU_BUDGET_CTRL`이면 7.8절 검사 (3) `status = 확정`,
    `is_confirmed`, 확정일·확정자 (4) 그 차수의 `os_pay_plan.is_confirmed` 켬.
    """
    raise NotImplementedError("외주계약확정 — 다음 단계(2차)에서 구현")


def build_contract_body(s: Session, ctr_seq: int):
    """프로젝트외주계약 결재 본문(IF-GW-02) 만들기 (ERP 03 5.23절, 9.1절). 2차. 문서 종류 `PjtOSContract`, 문서 번호 = 계약번호 + 차수.

    인자: `ctr_seq`. 반환: `plant_common.approval.ApprBody`. 던지는 오류: `NotFound`. 읽기만 한다.
    """
    raise NotImplementedError("외주계약 결재 본문 — 다음 단계(2차)에서 구현")


def procurement_status_rows(s: Session, *, biz_unit_seq: int, pjt_seq: int | None = None) -> list[dict]:
    """외주 조달 현황 행 (ERP 03 5.8절의 "외주는 2차", 7.7절, 9.1절 IF-PMS-08). 2차.

    반환: 외주계약 조달자원 행마다 dict — `pjt_seq`, `unit_seq`, `item_seq`, `qty`, `delv_qty`, `due_date`, `last_delv_date`, `delay_days`
    (7.7절: 기준일 − 납기예정일, 다 납품되면 최종납품일 기준). 읽기만 한다.
    """
    raise NotImplementedError("외주 조달 현황 — 다음 단계(2차)에서 구현")


def receive_slip_deleted(s: Session, src_kind: str, src_seq: int, slip_seq: int) -> bool:
    """전표 삭제 통지 받기 (ERP 05 9절, 03 5.27절). 05가 `외주정산처리` 전표를 전표입력에서 삭제할 때 같은 트랜잭션에서 부른다.
    05의 등록 자리 `register_slip_origin("OSSETTLE", on_deleted=…)`에는 `codehelps/links.py`가 이 함수를 `src_kind = "OSSETTLE"`로 감싼 함수를 등록한다.

    인자: `src_kind`(`OSSETTLE`), `src_seq`(`os_settle.settle_seq`), `slip_seq`. 반환: 비웠는지(이미 비었으면 True, 다른 전표면 False).
    던지는 오류: `NotFound`. 하는 일: 정산 머리의 `slip_seq`·`slip_no`를 비운다. 전표가 만들어진 정산만 수정·삭제가 막혀 있었으므로(5.27절)
    이후 정산을 고치거나 지울 수 있다.
    """
    if src_kind != SRC_SETTLE:
        return False
    st = s.get(OsSettle, src_seq)
    if st is None:
        raise NotFound(f"외주정산 {src_seq}이(가) 없습니다.")
    if st.slip_seq is None:
        return True
    if st.slip_seq != slip_seq:
        return False
    st.slip_seq = None
    st.slip_no = None
    return True
