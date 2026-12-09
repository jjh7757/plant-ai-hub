"""전사정보 화면(회사·사업자·회계단위·사업단위·부서, ERP 01 5.1~5.5절)이 같이 쓰는 도우미.

- `cost_center_process`: 부서를 저장·종료할 때 부르는 06의 코스트센터 처리 자리(5.5절 마지막 규칙, 9.7절).
  06이 아직 없어 처리 함수가 등록되지 않은 동안은 아무것도 하지 않는다. 06은 자기 `interfaces/` 폴더의 파일에서
  `register_cost_center_handler(fn)`으로 등록한다(불러오기만 하면 등록되는 폴더라서 따로 목록 파일을 고치지 않는다).
  처리 함수가 예외를 던지면 부서 저장도 같은 트랜잭션에서 되돌아간다("06이 실패를 돌려주면 부서 저장도 되돌린다").
- `biz_unit_has_documents`: 사업단위에 문서가 생겼는지(회계단위를 바꿀 수 없는 조건, 5.4절).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...db import Base
from ..da.models import DaBizReg, DaDept
from ..hr.models import HrEmp
from .models import SyUser

# (session, 입력 dict) → 없음. 입력은 06 4.5절의 표: 원천 종류·원천 키·동작·이름·사업단위·책임자·책임부서
CostCenterHandler = Callable[[Session, dict[str, Any]], Any]
COST_CENTER_HANDLERS: list[CostCenterHandler] = []

# 사업단위를 가리키지만 "문서"가 아닌 조직 구조 테이블. 이 밖에 `biz_unit_seq` 칸을 가진 테이블에 행이 있으면 문서가 있다고 본다.
ORG_TABLES = {"da_biz_unit", "da_dept", "hr_emp", "hr_order", "hr_order_item"}


def register_cost_center_handler(fn: CostCenterHandler) -> CostCenterHandler:
    COST_CENTER_HANDLERS.append(fn)
    return fn


def cost_center_process(s: Session, dept: DaDept, action: str) -> None:
    """06 코스트센터 처리(원천 종류 `부서`, 원천 키 `dept_seq`). `action`은 생성·변경·사용중지(5.5절)."""
    if not COST_CENTER_HANDLERS:
        return
    payload = {
        "source_kind": "부서",
        "source_key": dept.dept_seq,
        "action": action,
        "name": dept.dept_name,
        "biz_unit_seq": dept.biz_unit_seq,
        "head_emp_seq": dept.head_emp_seq,
        "dept_seq": dept.dept_seq,
    }
    for fn in COST_CENTER_HANDLERS:
        fn(s, payload)


def biz_unit_has_documents(s: Session, biz_unit_seq: int) -> str | None:
    """사업단위에 문서(조직 구조가 아닌 `biz_unit_seq` 행)가 있으면 그 테이블 이름."""
    for t in Base.metadata.sorted_tables:
        if t.name in ORG_TABLES or "biz_unit_seq" not in t.columns:
            continue
        if s.scalar(select(func.count()).select_from(t).where(t.c.biz_unit_seq == biz_unit_seq)):
            return t.name
    return None


def user_name(s: Session, user_seq: int | None) -> str | None:
    """`최종작업자` 칸에 보일 이름. 사원이 없는 계정(admin)은 사용자ID."""
    if not user_seq:
        return None
    u = s.get(SyUser, user_seq)
    if u is None:
        return None
    e = s.get(HrEmp, u.emp_seq) if u.emp_seq else None
    return e.emp_name if e else u.user_id


def main_biz_reg(s: Session) -> DaBizReg | None:
    return s.scalars(select(DaBizReg).where(DaBizReg.is_main == True)).first()  # noqa: E712
