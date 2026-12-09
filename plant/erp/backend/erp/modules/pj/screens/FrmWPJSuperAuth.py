"""프로젝트슈퍼권한등록 (ERP 02 5.1절 S13, 3.8절·8.3절) — 모든 프로젝트에 등록·조회 권한이 있는 사원 목록.

- 슈퍼 권한자는 프로젝트권한(S12) 없이도 모든 프로젝트를 코드도움에서 고르고 조회 결과에서 본다(`pj.services.accessible_pjt_seqs`가 이 테이블을 읽는다).
- 등록·삭제는 01의 Administrator 그룹만 한다. seed가 그룹 예외로 다른 그룹에는 읽기만 주지만, 서버가 한 번 더 거절한다(403).
- 등록자·등록일은 서버가 정한다. 변경은 모델의 변경 이력(`pj_super_auth`)과 01의 권한변경내역조회(권한설정유형 `코드권한`)에 남는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from erp.lookups import fill_help
from erp.modules.da.models import DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.sy.auth_services import require_admin, user_label_map
from erp.modules.sy.services import auth_log

from ..models import PjSuperAuth

COLS = [
    F("emp_seq", "사원", "help", help="emp", required=True, key_edit=True, width=100),
    F("emp_no", "사번", readonly=True, width=80),
    F("dept_nm", "부서", readonly=True, width=120),
    F("granted_at", "등록일", "datetime", readonly=True, width=130),
    F("granted_by_nm", "등록자", readonly=True, width=80),
    F("note", "비고", width=240),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _auth_log(s, kind: str, row: PjSuperAuth) -> None:
    emp = s.get(HrEmp, row.emp_seq)
    auth_log(s, kind, "코드권한", detail={"코드권한종류": "프로젝트", "구분": "슈퍼권한", "사원": emp.emp_no if emp else row.emp_seq})


@screen("FrmWPJSuperAuth")
class SuperAuthScreen(Screen):
    name = "프로젝트슈퍼권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    sheets = [Sheet(id="sheet1", label="프로젝트 슈퍼 권한자", key=["emp_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pj_super_auth"], key="emp_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        supers = list(s.scalars(select(PjSuperAuth).order_by(PjSuperAuth.granted_at, PjSuperAuth.emp_seq)))
        rows = [{c.name: getattr(a, c.name, None) for c in COLS} for a in supers]
        fill_help(s, rows, "emp_seq", "emp")
        emps = {e.emp_seq: e for e in s.scalars(select(HrEmp).where(HrEmp.emp_seq.in_([a.emp_seq for a in supers] or [-1])))}
        depts = {d.dept_seq: d.dept_name for d in s.scalars(select(DaDept))}
        who = user_label_map(s, {a.granted_by for a in supers if a.granted_by})
        for r, a in zip(rows, supers):
            e = emps.get(a.emp_seq)
            r["dept_nm"] = depts.get(e.dept_seq) if e else None
            r["granted_by_nm"] = who.get(a.granted_by, (None, None))[1]
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        if any(r.get("_state") in ("A", "U", "D") for r in rows):
            require_admin(ctx, "프로젝트 슈퍼 권한 등록·삭제")
        seen: set[int] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") != "A":
                return
            emp = row.get("emp_seq")
            if s.get(HrEmp, emp) is None:
                errs.add("sheet1", i, "emp_seq", "없는 사원입니다.")
            elif s.get(PjSuperAuth, emp) is not None or emp in seen:
                errs.add("sheet1", i, "emp_seq", "이미 슈퍼 권한이 있는 사원입니다.")
            seen.add(emp)

        def after_apply(a: PjSuperAuth, row: dict, i: int) -> None:
            if row.get("_state") == "A":
                a.granted_by, a.granted_at = ctx.user.user_seq, clock.now()
                s.add(a)  # 로그가 먼저 남도록 여기서 flush 전에 올린다
                s.flush()
                _auth_log(s, "추가", a)

        def before_delete(a: PjSuperAuth, i: int) -> None:
            _auth_log(s, "삭제", a)

        saved = save_rows(s, PjSuperAuth, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["emp_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        n = len(saved) + sum(1 for r in rows if r.get("_state") == "D")
        return {"key": None, "message": f"저장했습니다({n}건)."}
