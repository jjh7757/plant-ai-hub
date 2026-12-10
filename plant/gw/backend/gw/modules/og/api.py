"""조직도 API (그룹웨어 01 5.4절 01-04, 7.7절, 9.5절, 백엔드-약속.md 5절).

| 주소 (`/api/v1/gw/org`) | 응답 |
|---|---|
| `GET tree?biz_unit=` | `{root_name, biz_units, nodes}` — 트리 순서로 늘어놓은 부서 `{dept_cd, dept_name, up_dept_cd, level, sort_order, member_count, biz_unit_cd, head_emp_no, head_label}` |
| `GET members?dept=&sub=&page=&size=` | `{dept, sub, total, page, page_size, rows}` — `사원목록` 보기. `dept`가 없으면 전사 |
| `GET search?q=&dept=&sub=&limit=` | `{q, total, rows}` — 이름·영문성명·부서명(포함), 사번·이메일(앞부분). `q`는 두 글자 이상(아니면 422) |
| `GET emp/{사번}` | 사원 상세 창 |

- 로그인한 재직 내부사원 모두가 부른다(01-04는 `all_staff` 화면, 7.1절 2번). 읽기 전용이라 고치는 주소가 없다(개요 1.2절).
- 사원 줄 `{emp_no, name, name_en, label(이름 직급), grade, duty, dept_cd, dept_name, work_dept_cd, work_dept_name, email,
  office_tel, is_external, work_status, badges}`. `badges`는 `외부`·`근무`·`휴직`: 외부직원이면 `외부`, 소속 부서가 아니라 근무부서에서
  보이는 줄이면 `근무`(한 번 더 보이는 줄), 휴직이면 `휴직`. `dept_name`은 소속 부서(외부직원처럼 없으면 근무부서).
- 보이는 사람은 재직·휴직 사원과(`og.show_external`이 켜져 있으면) 외부직원이다. 퇴직자·ERP가 지운 사원은 보이지 않는다.
  숨긴(`조직도에서 숨김`)·종료 부서는 트리와 `sub` 펼치기에서 빠지지만 그 부서의 사람은 `search`로 찾힌다(7.7절).
- 조회는 프로그램 사용 기록에 건수만 남긴다(5.4절 "규칙").
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.web import Principal, SessionAuth

from ..sy.services import code_name, env_int, program_by_id, prog_use_log, screen_auth
from .models import OgBizUnit, OgEmp
from .services import (
    _all_depts, _dept, _dept_order, _descendants, _emp, _emp_sorter, _head_of, _label, _root_name, _search, _shown_depts, dept_get, dept_tree,
    is_external, is_visible,
)

PROGRAM_ID = "01-04"
EXTERNAL_NOTICE = "결재선에 넣을 수 없는 외부직원입니다"


def _check(s: Session, user: Principal) -> None:
    if not screen_auth(s, user, PROGRAM_ID).can_read:
        raise Forbidden("조직도를 볼 수 있는 사원이 아닙니다.")


def _log(s: Session, user: Principal, n: int, summary: str) -> None:
    p = program_by_id(s, PROGRAM_ID)
    if p is not None:
        prog_use_log(s, program_seq=p.program_seq, action="조회", user_seq=user.user_seq, row_count=n, params_summary=summary)


def _row(s: Session, e: OgEmp, depts: dict, *, via_work: bool = False) -> dict:
    """사원 줄(5.4절 `사원목록` 보기)."""
    d, w = depts.get(e.dept_cd), depts.get(e.work_dept_cd)
    shown = d or w
    badges = []
    if is_external(e):
        badges.append("외부")
    if via_work and e.dept_cd is not None:
        badges.append("근무")
    if code_name(e.work_status) == "휴직":
        badges.append("휴직")
    return {"emp_no": e.emp_no, "name": e.emp_name, "name_en": e.emp_name_en, "label": _label(s, e, "short"),
            "grade": code_name(e.grade_cd), "duty": code_name(e.duty_cd), "dept_cd": shown.dept_cd if shown else None,
            "dept_name": shown.dept_name if shown else None, "work_dept_cd": e.work_dept_cd,
            "work_dept_name": w.dept_name if w else None, "email": e.email, "office_tel": e.office_tel,
            "is_external": is_external(e), "work_status": code_name(e.work_status), "badges": badges}


def build_og_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw/org", tags=["og"])
    user_dep = sa.dependency()

    @r.get("/tree", summary="조직도 트리 (01-04 왼쪽 트리, 조직도 보기)")
    def tree(biz_unit: str | None = Query(None), user: Principal = Depends(user_dep)):
        with database.session() as s:
            _check(s, user)
            depts = _all_depts(s)
            nodes = []
            for n in dept_tree(biz_unit, True, session=s):
                d = depts[n["dept_cd"]]
                head = _head_of(s, d)
                he = _emp(s, head) if head else None
                nodes.append({**n, "biz_unit_cd": d.biz_unit_cd, "head_emp_no": head,
                              "head_label": _label(s, he, "short") if he else None})
            bus = [{"biz_unit_cd": b.biz_unit_cd, "biz_unit_name": b.biz_unit_name}
                   for b in s.scalars(select(OgBizUnit).where(OgBizUnit.use_yn == True,  # noqa: E712
                                                              OgBizUnit.erp_deleted == False)  # noqa: E712
                                      .order_by(OgBizUnit.biz_unit_cd))]
            _log(s, user, len(nodes), f"트리 {biz_unit or '전체'}")
            return {"root_name": _root_name(s), "biz_units": bus, "nodes": nodes}

    @r.get("/members", summary="고른 부서의 사원 표 (사원목록 보기)")
    def members(dept: str | None = Query(None), sub: bool = Query(False), page: int = Query(1, ge=1),
                size: int | None = Query(None, ge=1, le=500), user: Principal = Depends(user_dep)):
        with database.session() as s:
            _check(s, user)
            depts = _all_depts(s)
            q = select(OgEmp).where(OgEmp.erp_deleted == False)  # noqa: E712
            scope: set[str] | None = None
            if dept:
                if dept not in depts:
                    raise NotFound("부서를 찾을 수 없습니다.")
                scope = _descendants(depts, dept, among=_shown_depts(depts)) if sub else {dept}
                q = q.where(or_(OgEmp.dept_cd.in_(scope), OgEmp.work_dept_cd.in_(scope)))
            emps = sorted((e for e in s.scalars(q) if is_visible(e, s)), key=_emp_sorter(_dept_order(s)))
            total = len(emps)
            n = size or env_int("og.page_size", 50, session=s)
            rows = [_row(s, e, depts, via_work=scope is not None and e.dept_cd not in scope)
                    for e in emps[(page - 1) * n: page * n]]
            _log(s, user, total, f"사원목록 {dept or '전사'}{' 하위 포함' if sub else ''}")
            return {"dept": dept_get(dept, session=s) if dept else None, "sub": sub, "total": total, "page": page,
                    "page_size": n, "rows": rows}

    @r.get("/search", summary="사원 검색 (이름, 부서, 이메일)")
    def search(q: str = Query(""), dept: str | None = Query(None), sub: bool = Query(True),
               limit: int = Query(50, ge=1, le=200), user: Principal = Depends(user_dep)):
        if len((q or "").strip()) < 2:
            raise Invalid("검색어는 두 글자 이상 입력하십시오.")
        with database.session() as s:
            _check(s, user)
            depts = _all_depts(s)
            found = _search(s, q, dept, sub, False, limit)
            rows = [_row(s, e, depts) for e in found]
            _log(s, user, len(rows), "검색")
            return {"q": q.strip(), "total": len(rows), "rows": rows}

    @r.get("/emp/{emp_no}", summary="사원 상세 창")
    def emp(emp_no: str, user: Principal = Depends(user_dep)):
        with database.session() as s:
            _check(s, user)
            e = _emp(s, emp_no)
            if e is None or not is_visible(e, s):
                raise NotFound("사원을 찾을 수 없습니다.")
            depts = _all_depts(s)
            row = _row(s, e, depts)
            d = _dept(s, e.dept_cd)
            ext = is_external(e)
            _log(s, user, 1, "사원 상세")
            return {**row, "label_full": _label(s, e, "full"), "grade_cd": e.grade_cd, "duty_cd": e.duty_cd,
                    "job": code_name(e.job_cd), "dept_path": dept_get(e.dept_cd, session=s)["path"] if d else None,
                    # 근무부서가 소속 부서와 다를 때만 채운다(5.4절 사원 상세 창)
                    "work_dept": ({"dept_cd": e.work_dept_cd, "dept_name": row["work_dept_name"]}
                                  if e.work_dept_cd and e.work_dept_cd != e.dept_cd else None),
                    "ext_company_name": e.ext_company_name if ext else None,
                    "notice": EXTERNAL_NOTICE if ext else None}

    return r
