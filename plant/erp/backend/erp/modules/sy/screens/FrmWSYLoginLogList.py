"""로그인내역조회 (ERP 01 5.34절) — 로그인 기록(`sy_login_log`)을 기간으로 조회한다. 읽기만 하는 조회 화면.

조건: 로그인일자(기간, 필수), 사용자(ID 일부), 부서(그 부서만, 하위 부서는 넣지 않는다 7.2절), 로그인결과, 실패만(성공이 아닌 결과).
사원·부서는 로그인한 사용자(`sy_user` → `hr_emp`)에서 읽는다. 없는 사용자 ID로 시도한 기록은 사원·부서가 비어 있다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from ...da.models import DaDept
from ...hr.models import HrEmp
from ..models import SyLoginLog, SyUser

MAX_ROWS = 5000

COLS = [
    F("log_seq", "번호", "int", hidden=True),
    F("login_at", "로그인일시", "datetime", readonly=True, width=140),
    F("input_user_id", "입력한 사용자ID", readonly=True, width=110),
    F("emp_no", "사번", readonly=True, width=80),
    F("emp_name", "사원", readonly=True, width=90),
    F("dept_name", "부서", readonly=True, width=110),
    F("client_ip", "접속IP", readonly=True, width=110),
    F("result", "로그인결과", "code", major="1022", readonly=True, width=100),
    F("mfa_method", "2단계인증수단", "code", major="1004", readonly=True, width=90),
    F("logout_at", "로그아웃일시", "datetime", readonly=True, width=140),
    F("logout_kind", "로그아웃구분", readonly=True, width=80),
]


@screen("FrmWSYLoginLogList")
class LoginLogListScreen(Screen):
    name = "로그인내역조회"
    kind = "조회"
    cond = [
        F("login_from", "로그인일자(부터)", "date", required=True, default="this_month"),
        F("login_to", "로그인일자(까지)", "date", required=True, default="this_month"),
        F("user_id", "사용자"),
        F("dept_seq", "부서", "help", help="dept"),
        F("result", "로그인결과", "code", major="1022"),
        F("only_fail", "실패만", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="로그인 내역", key=["log_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        start = datetime.combine(cond["login_from"], time(0))
        end = datetime.combine(cond["login_to"], time(0)) + timedelta(days=1)
        if end <= start:
            raise Invalid("로그인일자의 끝이 시작보다 빠릅니다.")
        q = (select(SyLoginLog, HrEmp.emp_no, HrEmp.emp_name, DaDept.dept_name)
             .outerjoin(SyUser, SyUser.user_seq == SyLoginLog.user_seq)
             .outerjoin(HrEmp, HrEmp.emp_seq == SyUser.emp_seq)
             .outerjoin(DaDept, DaDept.dept_seq == HrEmp.dept_seq)
             .where(SyLoginLog.login_at >= start, SyLoginLog.login_at < end)
             .order_by(SyLoginLog.login_at.desc(), SyLoginLog.log_seq.desc()).limit(MAX_ROWS))
        if (cond.get("user_id") or "").strip():
            q = q.where(SyLoginLog.input_user_id.contains(cond["user_id"].strip()))
        if cond.get("dept_seq"):
            q = q.where(HrEmp.dept_seq == cond["dept_seq"])
        if cond.get("result"):
            q = q.where(SyLoginLog.result == cond["result"])
        if cond.get("only_fail"):
            q = q.where(SyLoginLog.result != code("1022", "성공"))
        rows = []
        for lg, emp_no, emp_name, dept_name in ctx.session.execute(q):
            d = {c.name: getattr(lg, c.name, None) for c in COLS}
            d.update(emp_no=emp_no, emp_name=emp_name, dept_name=dept_name)
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}
