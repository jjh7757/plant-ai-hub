"""02 화면 묶음(02-01·03·04·05·12) 테스트 도우미: 프로젝트·팀을 이름으로 만들고, 화면 API를 부른다."""

from __future__ import annotations

import uuid
from datetime import date

from plant_common.codes import code

from pms.modules.pj.models import PjProject, PjTeam, PjTeamRole

from .pjkit import root


def mkproj(s, no: str, *, pm: int | None = None, name: str | None = None, status: str = "시작전", mgmt: str = "진행", kind: str = "국내 수주",
           grade: str = "사내", origin: str = "자사", type_seq: int | None = None, cust: str | None = "시험고객(주)", plan=(date(2027, 3, 2), date(2027, 9, 30)),
           resp_dept_seq: int | None = None, with_root: bool = True, **kw) -> PjProject:
    """프로젝트 한 줄(+PROJECT 행). `pm`을 주면 팀 구성에 역할 PM으로 넣는다."""
    p = PjProject(pjt_guid=str(uuid.uuid4()), erp_pjt_no=no, pjt_name=name or f"시험 {no}", kind_cd=code("2003", kind, session=s),
                  mgmt_status_cd=code("2002", mgmt, session=s), status_cd=code("2001", status, session=s),
                  sec_grade_cd=code("1008", grade, session=s), data_origin_cd=code("1009", origin, session=s), type_seq=type_seq,
                  cust_name=cust, erp_plan_from=plan[0], erp_plan_to=plan[1], resp_dept_seq=resp_dept_seq, pm_user_seq=pm, **kw)
    s.add(p)
    s.flush()
    if with_root:
        root(s, p.pjt_seq, p.pjt_name, plan=plan)
    if pm:
        join(s, p, pm, "PM")
    return p


def join(s, p: PjProject, user_seq: int, *roles: str, source: str = "화면", join_from=date(2026, 1, 1), join_to=None, active: bool = True) -> PjTeam:
    m = PjTeam(pjt_seq=p.pjt_seq, user_seq=user_seq, join_from=join_from, join_to=join_to, source_cd=source, is_active=active)
    s.add(m)
    s.flush()
    for r in roles:
        s.add(PjTeamRole(team_seq=m.team_seq, role_cd=code("1010", r, session=s)))
    s.flush()
    return m


def url(program_id: str, what: str = "query", module: str = "pj") -> str:
    return f"/api/v1/pms/{module}/{program_id}/{what}"


def query(c, program_id: str, cond: dict | None = None, key: dict | None = None, **extra):
    body = {"cond": cond or {}}
    if key:
        body["key"] = key
    body.update(extra)
    return c.post(url(program_id), json=body)


def rows(r, sheet: str = "sheet1") -> list[dict]:
    assert r.status_code == 200, r.text
    return r.json()["sheets"][sheet]["rows"]
