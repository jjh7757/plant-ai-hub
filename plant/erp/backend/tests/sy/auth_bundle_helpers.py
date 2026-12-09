"""사용자·권한 화면 묶음(5.12~5.25) 테스트가 같이 쓰는 도우미."""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.mail import mailer

from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyUser, SyUserGroup

BASE = "/api/v1/sy"


def P(program_id: str) -> str:
    return f"{BASE}/{program_id}"


def query(c, program_id: str, cond=None, key=None, frm=None):
    body = {"cond": cond or {}}
    if key is not None:
        body["key"] = key
    if frm:
        body["from"] = frm
    return c.post(f"{P(program_id)}/query", json=body)


def rows(c, program_id: str, sheet: str, cond=None, key=None, frm=None) -> list[dict]:
    r = query(c, program_id, cond, key, frm)
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]


def save(c, program_id: str, head=None, sheets=None):
    return c.post(f"{P(program_id)}/save", json={"head": head, "sheets": sheets or {}})


def action(c, program_id: str, action_id: str, rows=None, key=None, params=None):
    return c.post(f"{P(program_id)}/actions/{action_id}", json={"rows": rows or [], "key": key, "params": params or {}})


def period_cond() -> dict:
    t = clock.today()
    return {"work_from": str(date.fromordinal(t.toordinal() - 1)), "work_to": str(date.fromordinal(t.toordinal() + 1))}


def new_emp(db, emp_no: str, name: str | None = None, *, ext: bool = False, retired: bool = False,
            email: str | None = None, contract_to=None, employ: str | None = None, dept_seq=None) -> int:
    """사용자가 없는 사원 한 명."""
    with db() as s:
        e = HrEmp(emp_no=emp_no, emp_name=name or f"{emp_no}님", email=email if email is not None else f"{emp_no.lower()}@example.invalid",
                  emp_kind=code("2001", "외부사원" if ext else "내부사원", session=s),
                  work_status=code("2003", "퇴직" if retired else "재직", session=s), contract_to=contract_to,
                  employ_type=code("2002", employ, session=s) if employ else None, dept_seq=dept_seq)
        s.add(e)
        s.flush()
        return e.emp_seq


def user_seq(db, user_id: str) -> int:
    with db() as s:
        return s.scalars(select(SyUser.user_seq).where(SyUser.user_id == user_id)).one()


def group_seq(db, name: str) -> int:
    with db() as s:
        return s.scalars(select(SyUserGroup.group_seq).where(SyUserGroup.group_name == name)).one()


def last_temp_password() -> str:
    """가장 최근 임시 비밀번호 메일에서 비밀번호를 읽는다."""
    for m in reversed(mailer().sent):
        found = re.search(r"임시 비밀번호: (\S+)", m.body)
        if found:
            return found.group(1)
    raise AssertionError("임시 비밀번호 메일이 없습니다.")
