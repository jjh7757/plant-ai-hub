"""02 화면(02-03~02-08)과 02-06·02-07 API가 같이 쓰는 작은 도우미. 판정과 규칙은 처리 함수가 하고 여기는 모양만 맞춘다."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import FieldError, Invalid

from ..og.models import OgDept, OgEmp
from ..og.services import emp_get, emp_label


def emp_no_of_seq(s: Session, seq) -> str | None:
    """코드도움이 준 `emp_seq`(정수) → 사번. 없으면 None."""
    if seq in (None, ""):
        return None
    return s.scalar(select(OgEmp.emp_no).where(OgEmp.emp_seq == int(seq)))


def emp_seq_of_no(s: Session, emp_no: str | None) -> int | None:
    return s.scalar(select(OgEmp.emp_seq).where(OgEmp.emp_no == emp_no)) if emp_no else None


def dept_cd_of_seq(s: Session, seq) -> str | None:
    if seq in (None, ""):
        return None
    return s.scalar(select(OgDept.dept_cd).where(OgDept.dept_seq == int(seq)))


def dept_seq_of_cd(s: Session, dept_cd: str | None) -> int | None:
    return s.scalar(select(OgDept.dept_seq).where(OgDept.dept_cd == dept_cd)) if dept_cd else None


def dept_name_of_cd(s: Session, dept_cd: str | None) -> str | None:
    return s.scalar(select(OgDept.dept_name).where(OgDept.dept_cd == dept_cd)) if dept_cd else None


def person_text(s: Session, emp_no: str | None) -> str | None:
    """`이름 직급(직책) / 부서`(02 5.5절 시트의 사람 칸)."""
    if not emp_no:
        return None
    e = emp_get(emp_no, session=s)
    base = emp_label(emp_no, "full", session=s)
    return f"{base} / {e['dept_name']}" if e and e["dept_name"] else base


def emp_cols(s: Session, prefix: str, emp_no: str | None) -> dict:
    """사원 코드도움 칸 셋(`{prefix}_seq`·`{prefix}_no`·`{prefix}_nm`) — 화면 틀의 기본 채움 규칙(규격 2.5절)."""
    if not emp_no:
        return {f"{prefix}_seq": None, f"{prefix}_no": None, f"{prefix}_nm": None}
    e = emp_get(emp_no, session=s)
    return {f"{prefix}_seq": emp_seq_of_no(s, emp_no), f"{prefix}_no": emp_no, f"{prefix}_nm": e["name"] if e else emp_no}


def dept_cols(s: Session, prefix: str, dept_cd: str | None) -> dict:
    name = dept_name_of_cd(s, dept_cd)
    return {f"{prefix}_seq": dept_seq_of_cd(s, dept_cd), f"{prefix}_cd": dept_cd, f"{prefix}_nm": name}


def remap_errors(exc: Invalid, block: str = "head", field_map: dict[str, str] | None = None, block_map: dict[str, str] | None = None,
                 row_map: list[int | None] | None = None) -> Invalid:
    """처리 함수가 던진 `Invalid`의 칸 이름·시트 이름·행 번호를 화면의 것으로 바꾼다(처리 함수는 `delegate_emp_no`·`steps`, 화면은 `delegate_seq`·시트 id).
    `row_map`은 처리 함수에 넘긴 목록의 순서 → 요청 행 순서(없으면 None)."""
    out: list[FieldError] = []
    for f in exc.errors or [FieldError(None, None, None, exc.message)]:
        blk = f.block or block
        blk = (block_map or {}).get(blk, blk)
        row = f.row
        if row is not None and row_map is not None:
            row = row_map[row] if 0 <= row < len(row_map) else None
        out.append(FieldError(blk, row, (field_map or {}).get(f.field, f.field), f.message))
    return Invalid(exc.message, out)
