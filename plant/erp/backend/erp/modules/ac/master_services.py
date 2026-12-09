"""회계 기본정보 화면 7개(5.8~5.14절)가 함께 쓰는 사용 여부 조사·검사 도우미 (ERP 05).

기준정보(계정과목·관리항목·증빙·전표유형)가 전표에 쓰였는지, 다른 모듈(06 원가계정·02 예산구조)이 가리키는지를
읽기만 해서 판단한다. 지우거나 핵심 속성을 바꾸는 규칙은 화면 저장이 이 조사로 서버에서 막는다(화면은 버튼만 숨긴다).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import CHAR, exists, func, select
from sqlalchemy.orm import Session

from ...db import Base
from ..da.models import DaItemAsset
from ..sy.models import SyMinorCode
from .models import (
    AcAccount, AcAutoSlipAcct, AcAutoSlipCfg, AcBankAccount, AcEvidence, AcMgmtItem, AcMgmtItemValue, AcSlip, AcSlipRow, AcSlipType,
)

# 자동전표환경설정에서 계정과목을 하나 가리키는 설정구분(범위·기본 상대계정은 여러 행). 값만 있는 것은 부가세율·전표번호 생성 여부.
CFG_ACCT_KINDS = ("EXP_ACCT_RANGE", "VAT_ACCT_RANGE", "DEFAULT_COUNTER", "RECV_ACCT", "PAY_ACCT", "ADVANCE_ACCT", "PROG_RECV_ACCT")
CFG_MULTI_KINDS = ("EXP_ACCT_RANGE", "VAT_ACCT_RANGE", "DEFAULT_COUNTER")  # 같은 구분의 행이 여럿 있을 수 있다
CFG_VALUE_KINDS = ("VAT_RATE", "SLIP_NO_GEN")
# 자동전표계정설정의 계정결정방식 `CONFIG`가 가리킬 수 있는 설정구분: `get_cfg_acct`가 한 계정을 돌려주는 것만
CFG_RULE_KINDS = ("RECV_ACCT", "PAY_ACCT", "ADVANCE_ACCT", "PROG_RECV_ACCT", "DEFAULT_COUNTER")


def _ex(s: Session, model: Any, *cond: Any) -> bool:
    return bool(s.scalar(select(exists().where(*cond))))


# ---------------------------------------------------------------- 계정과목 (5.8절)


def account_slip_used(s: Session, acct_seq: int) -> bool:
    return _ex(s, AcSlipRow, AcSlipRow.acct_seq == acct_seq)


def account_core_lock(s: Session, acct_seq: int) -> str | None:
    """계정의 핵심 속성(대분류·잔액방향·비용구분·원가관리계정유형)을 바꾸지 못하게 하는 이유. 없으면 None.
    전표가 쓴 계정, 06 원가계정·02 예산구조가 가리키는 계정이다."""
    from ..co.models import CoAcctScope, CoCostAcct, CoProfitStructRow
    from ..pj.models import PjBudgetStruct, PjCostItem

    if account_slip_used(s, acct_seq):
        return "전표에 쓰인 계정"
    for model, col, name in ((CoCostAcct, "acct_seq", "06 원가계정"), (CoProfitStructRow, "acct_seq", "06 재무제표 구조"),
                             (CoAcctScope, "acct_seq", "06 원가계정범위"), (PjBudgetStruct, "account_seq", "02 예산구조"),
                             (PjCostItem, "account_seq", "02 비용항목")):
        if _ex(s, model, getattr(model, col) == acct_seq):
            return f"{name}가 가리키는 계정"
    return None


def account_delete_block(s: Session, acct_seq: int) -> str | None:
    """계정을 지우지 못하는 이유. 없으면 None. 사용 중이면 사용여부만 끈다."""
    lock = account_core_lock(s, acct_seq)
    if lock:
        return lock
    for model, col, name in ((AcAutoSlipAcct, "acct_seq", "자동전표계정설정"), (AcAutoSlipCfg, "acct_seq", "자동전표환경설정"),
                             (AcEvidence, "vat_acct_seq", "증빙의 기본부가세계정"), (AcBankAccount, "acct_seq", "금융기관 계좌의 연결계정과목"),
                             (DaItemAsset, "inv_acc_seq", "품목자산분류의 재고자산계정"), (DaItemAsset, "sales_acc_seq", "품목자산분류의 매출계정"),
                             (DaItemAsset, "cogs_acc_seq", "품목자산분류의 매출원가계정"), (DaItemAsset, "material_acc_seq", "품목자산분류의 재료비계정")):
        if _ex(s, model, getattr(model, col) == acct_seq):
            return f"{name}에 쓰인 계정"
    if _ex(s, SyMinorCode, SyMinorCode.major_cd == "3005", SyMinorCode.attr1 == str(acct_seq)):
        return "입금구분(3005)의 계정으로 쓰인 계정"
    return None


# ---------------------------------------------------------------- 관리항목 (5.9절)


def _slip_rows_with_mgmt(s: Session, item_seq: int, n: int, *extra: Any) -> bool:
    """계정의 관리항목 n이 `item_seq`인 계정의 전표 행 중 관리항목 n의 값이 있는(+ 추가 조건) 행이 있는가."""
    value_col = getattr(AcSlipRow, f"mgmt{n}_value")
    item_col = getattr(AcAccount, f"mgmt{n}_seq")
    q = (select(exists().where(AcSlipRow.acct_seq == AcAccount.acct_seq, item_col == item_seq, value_col.is_not(None), *extra)))
    return bool(s.scalar(q))


def mgmt_item_slip_used(s: Session, item_seq: int) -> bool:
    return any(_slip_rows_with_mgmt(s, item_seq, n) for n in range(1, 5))


def mgmt_item_accounts(s: Session, item_seq: int) -> list[str]:
    """이 관리항목을 관리항목1~4로 쓰는 계정 코드."""
    out: list[str] = []
    for n in range(1, 5):
        out += list(s.scalars(select(AcAccount.acct_code).where(getattr(AcAccount, f"mgmt{n}_seq") == item_seq)))
    return sorted(set(out))


def mgmt_value_used(s: Session, item_seq: int, value_seq: int, value_name: str) -> bool:
    """관리항목값이 전표에 쓰였는가: 계정세목(관리항목1의 값 `acct_sub_seq`) 또는 관리항목 n의 값 글(`mgmt{n}_value`)."""
    if _slip_rows_with_mgmt(s, item_seq, 1, AcSlipRow.acct_sub_seq == value_seq):
        return True
    return any(_slip_rows_with_mgmt(s, item_seq, n, getattr(AcSlipRow, f"mgmt{n}_value") == value_name) for n in range(1, 5))


# ---------------------------------------------------------------- 증빙 (5.10절)


def evidence_use(s: Session, evidence_cd: str) -> str | None:
    """증빙(코드값 char(7))을 쓰는 곳. 전표 행이 먼저, 그 밖에 코드값 칸(다른 모듈의 문서)을 훑는다. 코드 표와 증빙 속성 자신은 뺀다."""
    if _ex(s, AcSlipRow, AcSlipRow.evidence_cd == evidence_cd):
        return "전표에 쓰인 증빙"
    if _ex(s, SyMinorCode, SyMinorCode.major_cd == "3006", SyMinorCode.attr1 == evidence_cd):
        return "세금계산서종류(3006)의 기본 증빙으로 쓰인 증빙"
    for t in Base.metadata.sorted_tables:
        if t.name in ("sy_minor_code", "sy_major_code", "ac_evidence", "ac_slip_row", "sy_data_change_log"):
            continue
        for c in t.columns:
            if isinstance(c.type, CHAR) and c.type.length == 7 and c.name != "minor_cd":
                if s.scalar(select(func.count()).select_from(t).where(c == evidence_cd)):
                    return f"{t.name}에 쓰인 증빙"
    return None


def evidence_slip_used(s: Session, evidence_cd: str) -> bool:
    return _ex(s, AcSlipRow, AcSlipRow.evidence_cd == evidence_cd)


# ---------------------------------------------------------------- 전표유형 (5.12절)


def slip_type_slip_used(s: Session, slip_type_seq: int) -> bool:
    return _ex(s, AcSlip, AcSlip.slip_type_seq == slip_type_seq)


def slip_type_setting_use(s: Session, slip_type_seq: int) -> str | None:
    if _ex(s, AcAutoSlipAcct, AcAutoSlipAcct.slip_type_seq == slip_type_seq):
        return "자동전표계정설정이 있는 유형"
    if _ex(s, AcAutoSlipCfg, AcAutoSlipCfg.slip_type_seq == slip_type_seq):
        return "자동전표환경설정이 있는 유형"
    return None


# ---------------------------------------------------------------- 공용

def same(a: Any, b: Any) -> bool:
    """화면이 보낸 값과 DB 값이 같은가(빈 값은 같게 본다)."""
    if a in (None, "") and b in (None, ""):
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    return a == b


def options(d: dict[str, str]) -> list[dict]:
    return [{"value": k, "label": v} for k, v in d.items()]


def used_mgmt_values_of(s: Session, item: AcMgmtItem) -> list[AcMgmtItemValue]:
    return list(s.scalars(select(AcMgmtItemValue).where(AcMgmtItemValue.mgmt_item_seq == item.mgmt_item_seq)))

