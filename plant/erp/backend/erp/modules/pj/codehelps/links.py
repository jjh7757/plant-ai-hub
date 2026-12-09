"""다른 모듈의 자리에 거는 등록형 확장점 (ERP 02, 모듈 구현 안내 6절 표의 02 몫).

| 등록 | 위치 | 하는 일 |
|---|---|---|
| `register_pjt_no_resolver` | `da/services.py` | 품목 화면·IF-MES-01 품목에 프로젝트번호를 보인다 |
| `register_initial_source("프로젝트유형")` | `sy/config_services.py` | 코드별이니셜등록에 프로젝트유형 목록을 준다 |
| `register_in_use_check` (`da_cust`·`da_wh`·`da_item`·`da_unit`) | `da/services.py` | 프로젝트·출고·매출·입금 문서가 쓴 거래처·창고·품목·단위는 01 화면에서 지우지 못한다 |
| `register_item_unit_use_check` | `da/services.py` | 문서가 쓴 (품목, 단위)의 환산값을 바꾸지 못한다 |
| `register_env_choices` | `sy/config_services.py` | 환경설정 `프로젝트` 노드의 선택지 |

코드도움 `pjt`는 `pjt.py`, 02 마스터의 코드도움·`register_lookup`은 `pj_master.py`에 있다. 이 파일들은 `autodiscover`가 불러와 등록한다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from erp.modules.da import services as da_services
from erp.modules.da.services import (
    register_in_use_check, register_item_unit_use_check, register_pjt_no_resolver,
)
from erp.modules.sy.config_services import register_env_choices, register_initial_source

from ..models import (
    PjBom, PjContractItem, PjDelivItem, PjItemDefault, PjMatOut, PjMatOutReqRow, PjMatOutRow, PjProject, PjResource,
    PjType, SlPjtInvoice, SlPjtInvoiceRow, SlPjtReceipt, SlPjtTaxBill, SlPjtTaxBillRow,
)
from ..services import pjt_no_of


def _type_refs(s: Session) -> list[tuple[int, str | None, str]]:
    """코드별이니셜등록의 `프로젝트유형` 값 목록: (type_seq, 보이는 코드 없음, 유형명)."""
    return [(t.type_seq, None, t.type_name) for t in s.scalars(select(PjType).order_by(PjType.type_name))]


# 3.9절 선택 항목. 선택지가 코드 값이 아니라 이름이다(예: 활동센터명 생성 기준 = 프로젝트명 / 프로젝트번호)
register_env_choices("PJ_CC_NAME_BASIS", ("프로젝트명", "프로젝트번호"))
register_env_choices("PJ_MH_BASE_UNIT", ("Man/Hour", "Man/Day", "Man/Month"))
register_env_choices("PJ_RES_INPUT_UNIT", ("월별",))  # 일별은 만들지 않는다(3.9절)


def _any(s: Session, *conds) -> bool:
    return any(s.scalars(select(col).where(col == val).limit(1)).first() is not None for col, val in conds)


def _cust_in_use(s: Session, cust_seq: int) -> str | None:
    used = _any(s, (PjProject.cust_seq, cust_seq), (PjResource.cust_seq, cust_seq), (PjMatOut.outsrc_cust_seq, cust_seq),
                (SlPjtInvoice.cust_seq, cust_seq), (SlPjtTaxBill.bill_cust_seq, cust_seq), (SlPjtReceipt.payer_cust_seq, cust_seq))
    return "프로젝트·매출·입금 문서가 쓴 거래처입니다." if used else None


def _wh_in_use(s: Session, wh_seq: int) -> str | None:
    used = _any(s, (PjMatOutReqRow.wh_seq, wh_seq), (PjMatOutRow.wh_seq, wh_seq), (SlPjtInvoiceRow.wh_seq, wh_seq))
    return "프로젝트 출고·거래명세서가 쓴 창고입니다." if used else None


def _item_in_use(s: Session, item_seq: int) -> str | None:
    used = _any(s, (PjProject.item_seq, item_seq), (PjContractItem.item_seq, item_seq), (PjDelivItem.item_seq, item_seq),
                (PjBom.item_seq, item_seq), (PjMatOutReqRow.item_seq, item_seq), (PjMatOutRow.item_seq, item_seq),
                (SlPjtInvoiceRow.item_seq, item_seq), (SlPjtTaxBillRow.item_seq, item_seq), (PjType.type_item_seq, item_seq))
    return "프로젝트 문서가 쓴 품목입니다." if used else None


def _unit_in_use(s: Session, unit_seq: int) -> str | None:
    used = _any(s, (PjContractItem.qty_unit_seq, unit_seq), (PjDelivItem.qty_unit_seq, unit_seq), (PjBom.pur_unit_seq, unit_seq),
                (PjMatOutReqRow.qty_unit_seq, unit_seq), (PjMatOutRow.qty_unit_seq, unit_seq),
                (PjMatOutRow.base_unit_seq, unit_seq), (SlPjtInvoiceRow.sale_unit_seq, unit_seq),
                (SlPjtInvoiceRow.base_unit_seq, unit_seq), (SlPjtTaxBillRow.sale_unit_seq, unit_seq),
                (SlPjtTaxBillRow.base_unit_seq, unit_seq), (PjItemDefault.stock_unit_seq, unit_seq))
    return "프로젝트 문서가 쓴 단위입니다." if used else None


def _item_unit_in_use(s: Session, item_seq: int, unit_seq: int) -> str | None:
    pairs = [(PjContractItem.item_seq, PjContractItem.qty_unit_seq), (PjDelivItem.item_seq, PjDelivItem.qty_unit_seq),
             (PjBom.item_seq, PjBom.pur_unit_seq), (PjMatOutReqRow.item_seq, PjMatOutReqRow.qty_unit_seq),
             (PjMatOutRow.item_seq, PjMatOutRow.qty_unit_seq), (SlPjtInvoiceRow.item_seq, SlPjtInvoiceRow.sale_unit_seq),
             (SlPjtTaxBillRow.item_seq, SlPjtTaxBillRow.sale_unit_seq)]
    for item_col, unit_col in pairs:
        if s.scalars(select(item_col).where(item_col == item_seq, unit_col == unit_seq).limit(1)).first() is not None:
            return "프로젝트 문서가 쓴 단위입니다."
    return None


IN_USE_CHECKS = {"da_cust": _cust_in_use, "da_wh": _wh_in_use, "da_item": _item_in_use, "da_unit": _unit_in_use}


def register_all() -> None:
    """01의 등록 자리에 이 모듈의 처리를 건다. 가져올 때 한 번 부르고, 두 번 불러도 겹치지 않는다(시험이 등록 목록을 비운 뒤 다시 걸 때 쓴다)."""
    if pjt_no_of not in da_services.PJT_NO_RESOLVERS:
        register_pjt_no_resolver(pjt_no_of)
    for table, fn in IN_USE_CHECKS.items():
        if fn not in da_services.IN_USE.get(table, []):
            register_in_use_check(table, fn)
    if _item_unit_in_use not in da_services.ITEM_UNIT_USE_CHECKS:
        register_item_unit_use_check(_item_unit_in_use)
    register_initial_source("프로젝트유형", _type_refs)


register_all()
