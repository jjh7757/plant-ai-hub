"""물류(lg)가 다른 모듈에 주는 처리 — ERP 04 6.6절(수불 기록·수불 취소·수불마감 여부·수불 단가 되쓰기·Lot 등록)과 7.10절(수불마감).

이 파일은 02·03·05·06이 부르는 **처리의 계약**이다. 함수 이름·인자·반환·오류가 계약이고, 본문은 다음 단계에서 채운다.
본문이 아직 없는 함수는 `NotImplementedError`를 던지고 `PENDING`에 이름이 있다(다음 단계가 끝나면 `PENDING`이 비어야 한다).

원칙(모든 함수 공통):
- 첫 인자 `s`는 SQLAlchemy 세션이다. 호출한 문서의 트랜잭션 안에서 부르고, 이 파일은 `commit()`하지 않는다.
- 수량은 `Decimal`(기준단위, 소수 5자리), 단가는 `Decimal`(소수 4자리), 금액은 정수 원화다. 입력 단위가 기준단위가 아니면 부르는 쪽이
  `erp.modules.da.services.convert_to_base`로 바꿔서 넘긴다.
- 날짜 인자는 `datetime.date`, 연월은 `"YYYYMM"` 문자 6자리.
- 업무 오류는 `plant_common.errors`의 `Invalid`(422, 입력이 틀림)·`Conflict`(409, 마감·보류·마이너스 재고)로 던진다.
  호출한 문서의 저장은 이 예외로 롤백된다.
- 다른 모듈의 테이블(02·03·05·06)은 읽지도 쓰지도 않는다. 01(`da_*`)은 읽는다.

수불 기록 처리의 호출 지점(원천 키 `src_kind`):

| 호출하는 문서 | 처리 | `src_kind`, `src_seq`, `src_serl` | 입출고종류 |
|---|---|---|---|
| 03 구매입고 저장·수정 | `record_ledger` | `PUIN`, `in_seq`, `serl` | 구매입고 |
| 03 구매반품(2차) | `record_ledger` | `PURET`, 반품 키 | 구매반품 |
| 02 프로젝트자재출고(S39) 저장 | `record_ledger` | `PJOUT`, `out_seq`, `serl` | 프로젝트출고 |
| 02 프로젝트자재반품(S42, 2차) | `record_ledger` | `PJRET`, `out_seq`, `serl` | 프로젝트반품 |
| 02 프로젝트거래명세서(S47) 출고 | `record_ledger` | `SLINV`, `invoice_seq`, `serl` | 판매출고 |
| 04 생산입고·이동·기타입출고·대체·실사 | `record_ledger` | `PDIN`·`PDMAT`·`LGMOV`·`LGETC`·`LGTRF`·`LGCNT` | 각 종류 |
| 위 문서의 삭제·출고취소 | `cancel_ledger` | 같은 원천 키 | — |
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.errors import Conflict

from ..da.models import DaItem, DaItemAsset
from .models import LgClose, LgStock, LgStockLedger

# 다음 단계가 본문을 채울 함수. 채우면 이 목록에서 뺀다.
PENDING = [
    "record_ledger", "cancel_ledger", "close_ledger", "reopen_ledger", "ledger_close_check",
    "write_back_prices", "set_etc_slip", "register_lot", "available_stock",
]


# ============================================================================ 입출고종류(6020)와 원천 — 6.6절 표

class IoKind(NamedTuple):
    """입출고종류 한 행. `src_kind`는 이 종류를 부르는 문서의 원천 종류(원장 `src_kind`)다."""

    code: str
    name: str
    io_dir: int  # +1 입고, -1 출고
    src_kind: str


IO_KINDS: dict[str, IoKind] = {k.code: k for k in [
    IoKind("6020001", "구매입고", +1, "PUIN"),
    IoKind("6020002", "구매반품", -1, "PURET"),
    IoKind("6020003", "프로젝트출고", -1, "PJOUT"),
    IoKind("6020004", "프로젝트반품", +1, "PJRET"),
    IoKind("6020005", "판매출고", -1, "SLINV"),
    IoKind("6020006", "생산입고", +1, "PDIN"),
    IoKind("6020007", "생산투입", -1, "PDMAT"),
    IoKind("6020008", "이동출고", -1, "LGMOV"),
    IoKind("6020009", "이동입고", +1, "LGMOV"),
    IoKind("6020010", "기타입고", +1, "LGETC"),
    IoKind("6020011", "기타출고", -1, "LGETC"),
    IoKind("6020012", "대체출고", -1, "LGTRF"),
    IoKind("6020013", "대체입고", +1, "LGTRF"),
    IoKind("6020014", "실사조정입고", +1, "LGCNT"),
    IoKind("6020015", "실사조정출고", -1, "LGCNT"),
    IoKind("6020016", "기초재고", +1, "INIT"),
]}
_BY_NAME = {k.name: k for k in IO_KINDS.values()}

# 마감구분(6040): 품목의 제상품자재구분(1115)에 따라 정해진다.
CLOSE_KIND_MATERIAL = "자재"
CLOSE_KIND_GOODS = "제상품"


def io_kind_of(io_kind: str) -> IoKind:
    """입출고종류의 코드값(`"6020001"`) 또는 이름(`"구매입고"`)으로 `IoKind`를 찾는다. 없으면 `KeyError`."""
    return IO_KINDS[io_kind] if io_kind in IO_KINDS else _BY_NAME[io_kind]


# ============================================================================ 오류 (모두 `Conflict`, 409)

class LedgerClosedError(Conflict):
    """수불이 마감된 달의 날짜로 기록·취소하려 했다(7.10절)."""

    code = "ledger_closed"


class LotHoldError(Conflict):
    """보류 Lot(`lg_lot.is_hold`)은 출고·이동·대체할 수 없다(7.11절)."""

    code = "lot_hold"


class NegativeStockError(Conflict):
    """"마이너스 재고 허용"이 꺼져 있는데 현재고가 0 아래로 간다(7.11절)."""

    code = "negative_stock"


class ProjectStockError(Conflict):
    """다른 프로젝트·호기나 공용재고를 쓰려 했다. 프로젝트자재대체를 먼저 해야 한다(7.11절)."""

    code = "project_stock"


# ============================================================================ 수불 기록·취소 (6.6절)

@dataclass
class LedgerResult:
    """`record_ledger`가 돌려주는 값. 부른 쪽은 보통 `amount`와 플래그만 본다."""

    ledger_seq: int
    io_dir: int
    qty: Decimal
    unit_price: Decimal | None
    amount: int | None
    is_valued: bool  # 01 품목의 평가대상(`da_item.is_valued`)을 그대로 옮긴 값
    is_stocked: bool  # 01 품목의 재고관리여부(`da_item.is_stock`). 0이면 원장에만 남고 `lg_stock`은 그대로


def record_ledger(
    s: Session, *,
    src_kind: str, src_seq: int, src_serl: int,
    io_kind: str, io_date: date, wh_seq: int, item_seq: int, qty: Decimal,
    biz_unit_seq: int | None = None, lot_seq: int | None = None,
    pjt_seq: int | None = None, unit_seq: int | None = None, wbs_key: str | None = None,
    unit_price: Decimal | None = None,
    wo_seq: int | None = None, cust_seq: int | None = None, dept_seq: int | None = None, cc_seq: int | None = None,
    remark: str | None = None,
) -> LedgerResult:
    """수불 기록 처리 (ERP 04 6.6절, 7.10·7.11절). 02·03·04가 원장(`lg_stock_ledger`)을 쓰는 유일한 길이다.

    인자:
        src_kind, src_seq, src_serl: 원천 문서 종류와 키. 위 표의 값. `io_kind`의 `src_kind`와 같아야 한다.
            원장의 고유키는 (`src_kind`, `src_seq`, `src_serl`, 방향)이므로 이동·대체·실사처럼 한 원천 행이 입고와 출고
            두 줄을 만드는 문서는 입출고종류를 바꿔 두 번 부른다.
        io_kind: 입출고종류(6020). 코드값(`"6020006"`) 또는 이름(`"생산입고"`). 방향(+1/-1)은 종류가 정한다.
        io_date: 입출고일. 마감 판단은 이 날짜의 연월(`ym`)로 한다.
        wh_seq: 01 `da_wh`. 필수.
        item_seq: 01 `da_item`.
        qty: 기준단위 수량. 항상 양수(방향은 `io_kind`가 정한다).
        biz_unit_seq: 사업단위. 비우면 창고(`da_wh.biz_unit_seq`)의 사업단위.
        lot_seq: `register_lot`가 돌려준 Lot 키. Lot 관리 품목(`da_item.is_lot`)이면 필수, 아니면 비운다.
        pjt_seq, unit_seq, wbs_key: 프로젝트·호기·WBS 축. `pjt_seq`가 없으면 공용재고, `unit_seq`가 없으면 호기 공통.
        unit_price: 입고(구매입고·기타입고·기초재고 등)의 원천 단가(원화, 소수 4자리). 출고·대체·기타출고는 비운다(06이 결산 때
            `write_back_prices`로 채운다). 평가대상이 아닌 행(`is_valued = 0`)은 단가·금액을 채우지 않는다.
        wo_seq, cust_seq, dept_seq, cc_seq: 생산 관련·구매판매·사용부서·코스트센터. 모두 참고 칸이다.
        remark: 비고(200자).

    반환: `LedgerResult`. `amount` = 평가대상 입고 행이면 `round(qty × unit_price)`(원 단위 반올림), 아니면 `None`.

    던지는 오류:
        Invalid(422): 수량이 0 이하, 창고·품목이 없음, `io_kind`·`src_kind` 불일치, Lot 관리 품목인데 `lot_seq`가 없음.
        LedgerClosedError(409): `io_date`의 달이 그 사업단위·마감구분(품목 자산분류가 자재면 `자재`, 아니면 `제상품`)으로 마감됨.
            같은 원천 키의 기존 행이 마감된 달의 것이어도 막는다(수정으로 마감된 달의 수불을 바꾸지 못하게).
        LotHoldError(409): 출고 방향인데 `lot_seq`의 Lot이 보류.
        NegativeStockError(409): 출고 방향이고 환경설정 `LG_MINUS_STOCK`이 꺼져 있는데 `is_stocked = 1` 행의 현재고가 0 아래로 감.
        ProjectStockError(409): 출고 방향인데 그 프로젝트·호기 축에 재고가 없고 다른 프로젝트나 공용재고에만 있음(7.11절).

    같은 트랜잭션에서 하는 일:
        1. 같은 (`src_kind`, `src_seq`, `src_serl`, 방향)의 기존 행이 있으면 그 행의 `lg_stock` 영향을 되돌리고 지운다(수정도 같은 호출).
        2. `da_item.is_valued`를 원장 `is_valued`에, `da_item.is_stock`을 `is_stocked`에 그대로 넣는다(판정은 01이 품목 저장 때 한다).
        3. 새 행을 쓴다. `ym`은 `io_date`의 `YYYYMM`.
        4. `is_stocked = 1`이면 `lg_stock`(사업단위, 창고, 품목, Lot, 프로젝트, 호기; 없는 축은 0)에 ±수량을 더하고
           `last_io_date`를 갱신한다. 재고관리를 하지 않는 품목(호기 품목 등)은 마이너스 검사도 하지 않는다.
    """
    raise NotImplementedError("record_ledger — 다음 단계에서 구현")


def cancel_ledger(s: Session, *, src_kind: str, src_seq: int, src_serl: int, io_dir: int | None = None) -> int:
    """수불 취소 처리 (ERP 04 6.6절). 거래명세서 출고취소·입고 삭제·문서 삭제가 부른다.

    인자:
        src_kind, src_seq, src_serl: `record_ledger`에 넘긴 원천 키.
        io_dir: +1 또는 -1이면 그 방향의 행만, `None`이면 그 원천 키의 모든 행(이동·대체처럼 두 줄인 문서).

    반환: 지운 원장 행의 수. 0이면 아무것도 하지 않은 것이다(오류가 아니다. 호출한 쪽이 멱등하게 부를 수 있다).

    던지는 오류:
        LedgerClosedError(409): 지울 행이 마감된 달의 것.
        NegativeStockError(409): 입고 행을 지우면 현재고가 0 아래로 가고 마이너스 재고가 허용되지 않음.

    같은 트랜잭션에서 하는 일: 그 행들의 `lg_stock` 영향을 되돌리고(`is_stocked = 1`인 행만) 원장 행을 지운다.
    """
    raise NotImplementedError("cancel_ledger — 다음 단계에서 구현")


def is_ledger_closed(s: Session, *, biz_unit_seq: int, ym: str, close_kind: str | None = None) -> bool:
    """수불마감 여부 (ERP 04 6.6절). 03·02가 입고·출고 저장 전에 확인한다.

    인자:
        biz_unit_seq: 사업단위.
        ym: 연월 `"YYYYMM"`.
        close_kind: `"자재"` 또는 `"제상품"`. `None`이면 둘 중 하나라도 마감됐는지 본다.

    반환: 마감됐으면 `True`. 마감된 적이 없거나 마감취소됐으면 `False`.
    """
    q = select(LgClose.is_closed).where(LgClose.biz_unit_seq == biz_unit_seq, LgClose.close_ym == ym)
    if close_kind:
        q = q.where(LgClose.close_kind == code("6040", close_kind, session=s))
    return any(s.scalars(q))


def item_close_kind(s: Session, item_seq: int) -> str:
    """품목이 속하는 마감구분 이름. 품목자산분류의 제상품자재구분(1115)이 `자재`면 `"자재"`, 아니면(제상품·분류 없음) `"제상품"`."""
    it = s.get(DaItem, item_seq)
    asset = s.get(DaItemAsset, it.asset_seq) if it and it.asset_seq else None
    if asset and asset.item_group == code("1115", "자재", session=s):
        return CLOSE_KIND_MATERIAL
    return CLOSE_KIND_GOODS


# ============================================================================ 수불마감 (7.10절)

@dataclass
class CloseCheck:
    """마감 전 점검 한 항목. 05 업무마감의 점검결과로 그대로 보인다."""

    name: str  # 예: "MES 수신 오류·보류", "입고대기 실적", "미확정 재고실사", "미검사 검사의뢰", "미출고 출고요청"
    level: str  # "차단"(0건이 아니면 마감되지 않음) 또는 "경고"
    count: int
    detail: str | None = None


@dataclass
class CloseResult:
    """`close_ledger`·`reopen_ledger`의 결과. `biz_units`는 처리한 사업단위(`lg_close` 행을 쓴 곳)."""

    ym: str
    close_kind: str
    biz_units: list[int] = field(default_factory=list)
    already: bool = False  # 이미 마감(또는 이미 열림)이라 통과함
    checks: list[CloseCheck] = field(default_factory=list)


def ledger_close_check(s: Session, *, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None, ym: str,
                       close_kind: str) -> list[CloseCheck]:
    """수불마감 전 점검 (ERP 04 7.10절). 05 업무마감의 점검결과 화면이 부른다. 아무것도 쓰지 않는다.

    인자: 회계단위(`acc_unit_seq`, 그 회계단위의 모든 사업단위) 또는 사업단위(`biz_unit_seq`) 중 하나. `ym`, `close_kind`.
    반환: `CloseCheck` 목록. 점검 항목은 다섯이다.
        1. 그 달의 MES 수신 오류(연동 대기열·기록의 실패) — 차단
        2. 그 달의 MES 수신 `보류` 건 — 차단
        3. 입고대기 실적(`pd_work_result.in_status = 입고대기`) — 경고
        4. 미확정 재고실사(`lg_count.status = 작성`) — 경고
        5. 미검사 검사의뢰(`qc_insp_req.insp_status = 미검사`) — 경고
       출고요청 중 미출고 수량(02 `pj_mat_out_req_row`)은 02 테이블을 읽어야 하므로 02가 제공하는 조회가 정해지면 더한다(NEEDS.md).
    던지는 오류: Invalid(422) — 회계단위와 사업단위를 둘 다 주거나 둘 다 안 줌.
    """
    raise NotImplementedError("ledger_close_check — 다음 단계에서 구현")


def close_ledger(s: Session, *, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None, ym: str,
                 close_kind: str) -> CloseResult:
    """수불마감 처리 (ERP 04 7.10절). 05 업무마감 [마감]과 06 결산 1단계 "수불마감 처리"가 부른다.

    인자:
        acc_unit_seq / biz_unit_seq: 05·06은 회계단위로 부른다. 이 처리가 그 회계단위의 사업단위마다 `lg_close` 행을 쓴다.
            둘 중 하나만 준다.
        ym: 마감연월 `"YYYYMM"`.
        close_kind: 마감구분 `"자재"` 또는 `"제상품"`(6040).

    반환: `CloseResult`. 이미 마감된 사업단위는 건너뛰고(오류 아님) 모두 이미 마감이면 `already = True`로 통과한다.

    던지는 오류:
        Invalid(422): 인자 조합이 틀림.
        Conflict(409): 차단 점검(MES 수신 오류·보류)이 0건이 아님. `message`에 점검 내용을 싣는다.

    같은 트랜잭션에서 하는 일: 사업단위마다 `lg_close`(사업단위, 연월, 마감구분) 행을 만들거나 `is_closed = 1`,
    `closed_at`, `closed_by`를 채우고 `reopened_*`를 비운다. 마감된 달의 날짜로는 이후 `record_ledger`·`cancel_ledger`가 막힌다.
    """
    raise NotImplementedError("close_ledger — 다음 단계에서 구현")


def reopen_ledger(s: Session, *, acc_unit_seq: int | None = None, biz_unit_seq: int | None = None, ym: str,
                  close_kind: str) -> CloseResult:
    """수불마감 취소 처리 (ERP 04 7.10절). 05 업무마감 [마감취소]가 부른다.

    인자·반환은 `close_ledger`와 같다. 마감되지 않은 사업단위는 건너뛴다.

    던지는 오류:
        Conflict(409): 06의 프로젝트 제조원가마감이 된 달(06의 "원가 마감 상태 조회"로 확인. NEEDS.md).

    같은 트랜잭션에서 하는 일: `lg_close.is_closed = 0`, `reopened_at`, `reopened_by`를 채운다(행은 남겨 기록으로 둔다).
    """
    raise NotImplementedError("reopen_ledger — 다음 단계에서 구현")


# ============================================================================ 06이 결산 때 부르는 되쓰기 (6.6절)

@dataclass
class PriceWriteBack:
    """단가 되쓰기 대상 한 줄. 원장 행 키(`ledger_seq`) 또는 원천 키(`src_kind`, `src_seq`, `src_serl`, `io_dir`) 중 하나로 가리킨다."""

    unit_price: Decimal | None  # None이면 단가를 지운다(06 결산처리취소)
    amount: int | None
    ledger_seq: int | None = None
    src_kind: str | None = None
    src_seq: int | None = None
    src_serl: int | None = None
    io_dir: int | None = None


def write_back_prices(s: Session, *, rows: Sequence[PriceWriteBack], biz_unit_seq: int | None = None,
                      acc_unit_seq: int | None = None, ym: str | None = None) -> int:
    """수불 단가 되쓰기 처리 (ERP 04 6.6절). 06이 결산 단가계산 뒤와 결산처리취소 때 부른다. 06은 04의 테이블에 직접 쓰지 않는다.

    인자:
        rows: 대상 행 목록(`PriceWriteBack`). 원장의 평가대상(`is_valued = 1`) 출고·대체·기타출고 행이어야 한다.
        biz_unit_seq / acc_unit_seq, ym: 결산 범위(사업단위 또는 회계단위, 연월). 범위 밖 행이 섞여 있으면 거부한다.

    반환: 값을 쓴(또는 지운) 원장 행의 수. `is_valued = 0` 행은 건너뛰고 세지 않는다.

    던지는 오류: Invalid(422) — 행을 찾을 수 없거나 범위 밖이거나 입고 행(입고 단가는 원천 문서의 값이다).

    같은 트랜잭션에서 하는 일: 원장 `unit_price`·`amount`를 채우고, 원천이 `LGTRF`면 `lg_pjt_transfer`, `LGETC`면
    `lg_etc_inout_row`의 같은 칸도 같은 값으로 채운다(원장과 원천 행이 같은 값을 갖는다). `rows[*].unit_price`가 `None`이면
    같은 칸들을 비운다. 수불마감과 관계없이 06만 부를 수 있다(마감된 달에도 쓴다).
    """
    raise NotImplementedError("write_back_prices — 다음 단계에서 구현")


def set_etc_slip(s: Session, *, etc_seq: int, slip_seq: int | None) -> None:
    """기타입출고 전표번호 되쓰기 (ERP 04 6.6절). 06 결산 단계의 기타입출고전표처리가 만든 전표를 `lg_etc_inout.slip_seq`에 넣는다.

    인자: `etc_seq`(`lg_etc_inout` 키), `slip_seq`(05 `ac_slip` 키). `slip_seq = None`이면 칸을 비운다(전표 삭제·결산처리취소).
    던지는 오류: NotFound(404) — `etc_seq`가 없음.
    같은 트랜잭션에서 하는 일: `lg_etc_inout.slip_seq`만 바꾼다. 마감과 관계없이 06만 부른다.
    """
    raise NotImplementedError("set_etc_slip — 다음 단계에서 구현")


# ============================================================================ Lot 등록 (6.6절)

def register_lot(
    s: Session, *, item_seq: int, lot_no: str,
    src_kind: str, src_seq: int, src_serl: int | None = None,
    heat_no: str | None = None, mill_cert_no: str | None = None, maker_name: str | None = None,
    cust_seq: int | None = None, first_in_date: date | None = None, valid_date: date | None = None,
    parent_lot_seq: int | None = None,
) -> int:
    """Lot 등록 처리 (ERP 04 6.6절). 03 납품 저장·04 생산입고 저장·기타입고 저장이 부른다. (품목, LotNo)로 처음 나타날 때 한 번 만든다.

    03 구매입고 행은 이 처리를 부르지 않고 납품 행의 `lot_seq`를 이어받는다.

    인자:
        item_seq, lot_no: Lot의 키(`lg_lot`의 고유 (`item_seq`, `lot_no`)).
        src_kind, src_seq, src_serl: 처음 만든 문서(예: `PUDELV`·`PDIN`·`LGETC`). 이미 있는 Lot에는 덮어쓰지 않는다.
        heat_no, mill_cert_no, maker_name, cust_seq: 용해번호·자재성적서번호·제조사·공급처.
        first_in_date, valid_date, parent_lot_seq: 입고일·유효일·나눈 Lot의 원 Lot.

    반환: `lot_seq`. 이미 있으면 그 키.

    던지는 오류:
        Invalid(422): 이미 있는 Lot의 용해번호가 넘어온 `heat_no`와 다름(사유를 한국어로 돌려준다), `lot_no`가 비어 있음.

    같은 트랜잭션에서 하는 일: 없으면 만들고 원천 키를 처음 만든 문서로 남긴다. 이미 있으면 비어 있는 용해번호·자재성적서번호·
    제조사·공급처만 채운다(이미 값이 있는 칸은 바꾸지 않는다).
    """
    raise NotImplementedError("register_lot — 다음 단계에서 구현")


# ============================================================================ 가용재고 (7.9절, 2차 화면과 주간생산계획입력의 품목별가용재고조회)

@dataclass
class AvailableStock:
    item_seq: int
    wh_seq: int | None
    on_hand: Decimal  # 현재고
    in_plan: Decimal  # 입고예정수량
    out_plan: Decimal  # 출고예정수량
    available: Decimal  # 현재고 + 입고예정 − 출고예정
    detail: dict[str, Decimal] = field(default_factory=dict)  # 예상입출고분류별 수량


def available_stock(s: Session, *, item_seq: int, wh_seq: int | None = None, pjt_seq: int | None = None,
                    base_date: date | None = None) -> list[AvailableStock]:
    """가용재고 계산 (ERP 04 7.9절). 가용재고조회(2차)와 주간생산계획입력의 `품목별가용재고조회` 팝업이 쓴다.

    인자: `item_seq`, `wh_seq`(없으면 창고별로 여러 줄), `pjt_seq`(없으면 공용재고, 있으면 그 프로젝트 축의 재고와 예정만),
    `base_date`(기준일, 없으면 오늘).
    반환: 창고별 `AvailableStock` 목록. 가용재고 = 현재고 + 입고예정수량 − 출고예정수량.
        입고예정 = 확정 생산계획의 미입고 잔량 + 미계획 생산의뢰 잔량 + 미입고 구매발주 잔량(03) + 미검사 납품(03).
        출고예정 = 미출고 프로젝트자재출고요청(02) + 확정 생산계획의 표준품 소요자재 미투입분 + 미출고 납품예정(02).
    03·02 몫은 그 모듈의 조회 처리를 부른다(NEEDS.md). 그 처리가 없는 동안은 그 항목을 0으로 둔다.
    """
    raise NotImplementedError("available_stock — 다음 단계에서 구현")


# ============================================================================ 등록형 확장점이 쓰는 검사 (ERP 01 da.services에 등록, 6절 표)

def item_ledger_reason(s: Session, item_seq: int) -> str | None:
    """`register_item_ledger_check`: 수불이 있는 품목이면 사유, 없으면 `None`. 기준단위·자산분류·조달구분 변경과 삭제를 막는다."""
    hit = s.scalars(select(LgStockLedger.ledger_seq).where(LgStockLedger.item_seq == item_seq).limit(1)).first()
    return "수불이 있는 품목" if hit is not None else None


def item_stock_reason(s: Session, item_seq: int) -> str | None:
    """`register_item_stock_check`: 현재고(`lg_stock`)가 0이 아닌 품목이면 사유, 아니면 `None`. 품목 `중지`를 막는다."""
    from sqlalchemy import func

    total = s.scalar(select(func.coalesce(func.sum(LgStock.qty), 0)).where(LgStock.item_seq == item_seq))
    return "현재고가 남은 품목" if total and Decimal(total) != 0 else None


def wh_in_use_reason(s: Session, wh_seq: int) -> str | None:
    """`register_in_use_check("da_wh", …)`: 재고나 수불이 있는 창고면 사유, 아니면 `None`. 창고 삭제를 막는다.

    수불 원장, 현재고, 이동·기타입출고·재고실사·대체 문서의 창고 칸을 본다. 생산 쪽(생산입고 명세·워크센터 현장창고·
    생산사업장별생산품목의 입고창고)은 `pd.services.wh_in_use_reason`이 따로 등록한다.
    """
    from .models import LgCount, LgEtcInoutRow, LgMove, LgPjtTransfer, LgPjtTransferReq

    checks = [
        (LgStockLedger.wh_seq, "수불이 있는 창고"), (LgStock.wh_seq, "재고가 있는 창고"),
        (LgEtcInoutRow.wh_seq, "기타입출고 문서가 쓰는 창고"), (LgCount.wh_seq, "재고실사 문서가 쓰는 창고"),
        (LgPjtTransfer.wh_seq, "프로젝트자재대체 문서가 쓰는 창고"), (LgPjtTransferReq.wh_seq, "자재대체요청 문서가 쓰는 창고"),
        (LgMove.out_wh_seq, "자재이동 문서가 쓰는 창고"), (LgMove.in_wh_seq, "자재이동 문서가 쓰는 창고"),
    ]
    for col, reason in checks:
        if s.scalars(select(col).where(col == wh_seq).limit(1)).first() is not None:
            return reason
    return None
