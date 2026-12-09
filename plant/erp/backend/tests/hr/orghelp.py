"""전사정보·인사 화면 테스트가 같이 쓰는 도우미."""

from __future__ import annotations

import json

from sqlalchemy import select

from erp.modules.da.models import DaBizReg, DaBizUnit, DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from erp.modules.hr.seed.s400_people import DEMO_PASSWORD

__all__ = ["DEMO_PASSWORD", "outbox_rows", "seq_of_bu", "seq_of_dept", "seq_of_emp", "seq_of_reg"]


def outbox_rows(db, if_no: str | None = None, key_prefix: str | None = None) -> list[dict]:
    """대기열의 건(인터페이스, 키, 본문). 오래된 순."""
    with db() as s:
        q = select(IfOutbox).order_by(IfOutbox.outbox_seq)
        if if_no:
            q = q.where(IfOutbox.if_no == if_no)
        out = []
        for o in s.scalars(q):
            if key_prefix and not o.if_key.startswith(key_prefix):
                continue
            out.append({"seq": o.outbox_seq, "if_no": o.if_no, "key": o.if_key, "payload": json.loads(o.payload or "null"), "state": o.state,
                        "last_error": o.last_error})
        return out


def seq_of_bu(db, cd: str) -> int:
    with db() as s:
        return s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == cd)).one().biz_unit_seq


def seq_of_dept(db, cd: str) -> int:
    with db() as s:
        return s.scalars(select(DaDept).where(DaDept.dept_cd == cd)).one().dept_seq


def seq_of_emp(db, no: str) -> int:
    with db() as s:
        return s.scalars(select(HrEmp).where(HrEmp.emp_no == no)).one().emp_seq


def seq_of_reg(db, no: str) -> int:
    with db() as s:
        return s.scalars(select(DaBizReg).where(DaBizReg.biz_reg_no == no)).one().biz_reg_seq
