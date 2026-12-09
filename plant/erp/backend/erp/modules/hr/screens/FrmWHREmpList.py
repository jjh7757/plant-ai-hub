"""사원조회 (ERP 01 5.9절) — 조회 화면. 내부 사원과 외부직원을 함께 본다.

- 조회조건: 사업단위, 부서, 사원, 내/외부사원유형, 고용형태, 재직구분, 직급, 직책, 입사일(기간 `join_from`·`join_to`).
- 시트: 사업단위, 부서, 근무부서, 사원번호, 성명, 내/외부사원유형, 고용형태, 직급, 직책, 직무, 입사일, 퇴사일, 재직구분, 계약종료일, 소속업체, 사용자ID.
- Jump [사원등록]·[외부직원등록]: 행의 유형에 따라 열 화면이 정해진다. 두 Jump 모두 행의 유형을 보고 맞는 화면으로 보낸다
  (응답의 `program_id`를 바꾼다). 행을 두 번 누르면 `사원등록` Jump가 돈다. 대상 화면의 읽기 권한은 라우터가 Jump의 `target`만 확인하므로
  유형에 따라 다른 화면이면 여기서 다시 확인한다.
- 코드권한(사업단위, 부서)은 2차라 판정이 끼어들 자리(`code_auth_values`)만 있고 지금은 제한이 없다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Forbidden, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaCust
from ...sy.models import SyUser
from ...sy.services import screen_auth
from ..models import HrEmp

COLS = [
    F("emp_seq", "사원", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", readonly=True, width=110),
    F("dept_seq", "부서", "help", help="dept", readonly=True, width=110),
    F("work_dept_seq", "근무부서", "help", help="dept", readonly=True, width=110),
    F("emp_no", "사원번호", readonly=True, width=80),
    F("emp_name", "성명", readonly=True, width=80),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True, width=90),
    F("employ_type", "고용형태", "code", major="2002", readonly=True, width=80),
    F("grade", "직급", "code", major="2004", readonly=True, width=70),
    F("duty", "직책", "code", major="2005", readonly=True, width=70),
    F("job", "직무", "code", major="2006", readonly=True, width=80),
    F("join_date", "입사일", "date", readonly=True, width=90),
    F("retire_date", "퇴사일", "date", readonly=True, width=90),
    F("work_status", "재직구분", "code", major="2003", readonly=True, width=70),
    F("contract_to", "계약종료일", "date", readonly=True, width=90),
    F("cust_name", "소속업체", readonly=True, width=120),
    F("user_id", "사용자ID", readonly=True, width=90),
]


@screen("FrmWHREmpList")
class EmpListScreen(Screen):
    name = "사원조회"
    kind = "조회"
    jumps = [Jump(id="to_emp", label="사원등록", target="FrmWHREmp", **{"from": "sheet1"}),
             Jump(id="to_ext", label="외부직원등록", target="FrmWHRExtEmp", **{"from": "sheet1"})]
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
        F("dept_seq", "부서", "help", help="dept"),
        F("emp_seq", "사원", "help", help="emp"),
        F("emp_kind", "내/외부사원유형", "code", major="2001"),
        F("employ_type", "고용형태", "code", major="2002"),
        F("work_status", "재직구분", "code", major="2003"),
        F("grade", "직급", "code", major="2004"),
        F("duty", "직책", "code", major="2005"),
        F("join_from", "입사일(부터)", "date"),
        F("join_to", "입사일(까지)", "date"),
    ]
    sheets = [Sheet(id="sheet1", label="사원", key=["emp_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, dblclick_jump="to_emp")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(HrEmp).order_by(HrEmp.biz_unit_seq, HrEmp.dept_seq, HrEmp.emp_no)
        for f in ("biz_unit_seq", "emp_kind", "employ_type", "work_status", "grade", "duty"):
            if cond.get(f):
                q = q.where(getattr(HrEmp, f) == cond[f])
        if cond.get("dept_seq"):
            q = q.where(HrEmp.dept_seq == cond["dept_seq"])
        if cond.get("emp_seq"):
            q = q.where(HrEmp.emp_seq == cond["emp_seq"])
        if cond.get("join_from"):
            q = q.where(HrEmp.join_date >= cond["join_from"])
        if cond.get("join_to"):
            q = q.where(HrEmp.join_date <= cond["join_to"])
        emps = list(s.scalars(q.limit(5000)))
        users = {u.emp_seq: u.user_id for u in s.scalars(select(SyUser).where(
            SyUser.emp_seq.in_([e.emp_seq for e in emps] or [-1]), SyUser.is_deleted == False))}  # noqa: E712
        custs = {c.cust_seq: c.cust_name for c in s.scalars(select(DaCust).where(
            DaCust.cust_seq.in_([e.cust_seq for e in emps if e.cust_seq] or [-1])))}
        rows = []
        for e in emps:
            r = {c.name: getattr(e, c.name, None) for c in COLS}
            r["cust_name"] = custs.get(e.cust_seq)
            r["user_id"] = users.get(e.emp_seq)
            rows.append(r)
        for field, kind in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("work_dept_seq", "dept")):
            fill_help(s, rows, field, kind)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def _open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        e = ctx.session.get(HrEmp, int((rows[0] if rows else {}).get("emp_seq") or 0))
        if e is None:
            raise NotFound("행을 고르십시오.")
        pid = "FrmWHRExtEmp" if e.emp_kind == code("2001", "외부사원") else "FrmWHREmp"
        if not screen_auth(ctx.session, ctx.user, pid).can_read:
            raise Forbidden("그 화면의 권한이 없습니다.")
        return {"program_id": pid, "key": {"emp_seq": e.emp_seq}}

    def jump_to_emp(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(ctx, rows)

    def jump_to_ext(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(ctx, rows)
