"""작업공수조회 (ERP 04 5.4.4절, 7.5절, 7.13절) — 조회 화면. 작업자별 작업공수(`pd_work_labor`)를 보인다(첫 행 합계).

06이 이 화면의 데이터(`pd_work_labor`)를 배부기준 "프로젝트 공수"로 직접 읽는다. 02의 인적자원실적으로 복사하지 않는다.
취소된 실적의 공수는 취소 때 지워지므로 나오지 않는다. 프로젝트 데이터 권한(7.1절)이 없는 프로젝트의 공수는 빠진다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import or_, select

from plant_common.screen import F, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...hr.models import HrEmp
from ...pj.models import PjWbs
from .. import req_services
from ..models import PdWorkLabor, PdWorkorder, PdWorkResult

COLS = [
    F("result_seq", "실적", "int", hidden=True),
    F("emp_seq", "작업자", "int", hidden=True),
    F("work_date", "작업일", "date", readonly=True, width=100),
    F("emp_no", "사번", readonly=True, width=100),
    F("emp_name", "작업자명", readonly=True, width=100),
    F("wc_seq", "워크센터", "help", help="wc", readonly=True, width=120),
    F("proc_seq", "공정", "help", help="proc", readonly=True, width=100),
    F("wo_no", "작업지시번호", readonly=True, width=120),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_nm", "호기품명", readonly=True, width=120),
    F("wbs_name", "WBS", readonly=True, width=120),
    F("work_min", "작업시간(분)", "int", readonly=True, width=90),
    F("labor_hr", "작업공수", "qty", readonly=True, width=90),
    F("result_no", "실적번호", readonly=True, width=130),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("unit_seq", "호기", "int", hidden=True),
    F("wbs_key", "WBS키", hidden=True),
]


@screen("FrmWPDWorkLaborList")
class WorkLaborListScreen(Screen):
    name = "작업공수조회"
    kind = "조회"
    cond = [
        F("work_date_from", "작업일(부터)", "date", default="this_month"), F("work_date_to", "작업일(까지)", "date"),
        F("prod_dept_seq", "생산부서", "help", help="dept"), F("wc_seq", "워크센터", "help", help="wc"),
        F("emp_seq", "사번", "help", help="emp"),
        F("pjt_seq", "프로젝트", "help", help="pjt"), F("unit_seq", "호기", "help", help="pj_unit", help_ctx=["pjt_seq"]),
        F("wbs_name", "WBS"),
    ]
    sheets = [Sheet(id="list", label="작업공수", key=["result_seq", "emp_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, total_row=True)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PdWorkLabor, PdWorkResult, PdWorkorder, HrEmp)
             .join(PdWorkResult, PdWorkResult.result_seq == PdWorkLabor.result_seq)
             .join(PdWorkorder, PdWorkorder.wo_seq == PdWorkResult.wo_seq)
             .join(HrEmp, HrEmp.emp_seq == PdWorkLabor.emp_seq)
             .where(PdWorkResult.is_canceled == False)  # noqa: E712
             .order_by(PdWorkLabor.work_date, PdWorkResult.result_no, HrEmp.emp_no))
        if cond.get("work_date_from"):
            q = q.where(PdWorkLabor.work_date >= cond["work_date_from"])
        if cond.get("work_date_to"):
            q = q.where(PdWorkLabor.work_date <= cond["work_date_to"])
        for f, col in (("prod_dept_seq", PdWorkResult.result_dept_seq), ("wc_seq", PdWorkLabor.wc_seq), ("emp_seq", PdWorkLabor.emp_seq),
                       ("pjt_seq", PdWorkLabor.pjt_seq), ("unit_seq", PdWorkLabor.unit_seq)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("wbs_name"):
            like = cond["wbs_name"]
            q = q.where(PdWorkLabor.wbs_key.in_(select(PjWbs.wbs_key).where(or_(PjWbs.wbs_name.contains(like), PjWbs.wbs_order.contains(like)))))
        if (vis := req_services.project_visible(s, ctx.user, PdWorkLabor.pjt_seq)) is not None:
            q = q.where(vis)
        rows, mins, hrs = [], 0, Decimal(0)
        for lb, res, wo, emp in s.execute(q):
            rows.append({"result_seq": lb.result_seq, "emp_seq": lb.emp_seq, "work_date": lb.work_date, "emp_no": emp.emp_no,
                         "emp_name": emp.emp_name, "wc_seq": lb.wc_seq, "proc_seq": res.proc_seq, "wo_no": wo.wo_no, "work_min": lb.work_min,
                         "labor_hr": lb.labor_hr, "result_no": res.result_no, "pjt_seq": lb.pjt_seq, "unit_seq": lb.unit_seq,
                         "wbs_key": lb.wbs_key})
            mins += int(lb.work_min or 0)
            hrs += Decimal(str(lb.labor_hr or 0))
        fill_help(s, rows, "wc_seq", "wc")
        fill_help(s, rows, "proc_seq", "proc")
        req_services.fill_project_cols(s, rows)
        return {"head": None, "sheets": {"list": {"rows": rows, "total": {"work_date": f"합계 {len(rows)}건", "work_min": mins, "labor_hr": hrs}}}}
