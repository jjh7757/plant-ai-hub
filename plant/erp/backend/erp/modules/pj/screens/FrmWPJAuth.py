"""프로젝트권한등록 (ERP 02 5.1절 S12, 3.8절·8.3절) — 프로젝트마다 등록·조회 권한이 있는 사원 목록.

- 왼쪽 시트 `project`: 조건에 맞는 프로젝트(현재 차수). 행을 고르면 가운데 `auth`(권한 사원)와 오른쪽 `nonauth`(수행조직 중 권한 없는 사원)를 준다.
- 권한 사원은 인적자원(`pj_resource`)에 연결된 사원만 넣을 수 있다. [사원추가]는 시트의 행추가와 코드도움 `pj_auth_emp`이고, 수행조직에 없는 사원도 고를 수 있다.
- 오른쪽 `nonauth`(수행조직 `pj_org`의 인적자원 중 사원이 연결되고 권한이 없는 사람)에서 [권한 부여]를 누르면 권한이 생긴다(= 가운데로 옮긴다).
- 권한 변경은 모델의 변경 이력(`pj_auth`)과 01의 권한변경내역조회(권한설정유형 `코드권한`, 종류 `프로젝트`)에 같이 남는다. 처리는 `master_services.grant_project_auth`.
- 8.3절: 이 화면에도 프로젝트 데이터 권한이 걸려 슈퍼 권한자·Administrator가 아니면 자기가 권한을 가진 프로젝트만 보고 고친다(저장도 다시 검사한다).
- 프로젝트를 확정할 때 책임자·PM을 자동으로 넣는 일은 프로젝트확정처리(S18)가 같은 처리(`grant_project_auth(..., "자동")`)로 한다.
"""

from __future__ import annotations

from sqlalchemy import select


from plant_common.errors import Errors, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Layout, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help
from erp.modules.da.models import DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.sy.auth_services import user_label_map

from ..master_services import grant_project_auth, resource_emp, revoke_project_auth
from ..models import PjAuth, PjOrg, PjPosition, PjProject, PjResource
from ..services import accessible_pjt_seqs, has_project_access

EMP_MAP = {"emp_seq": "emp_seq", "emp_no": "emp_no", "emp_nm": "emp_nm", "dept_nm": "dept_nm"}
PROJECT_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("pjt_name", "프로젝트", readonly=True, width=160),
    F("status_cd", "진행구분", "code", major="7003", readonly=True, width=70),
    F("resp_emp_seq", "책임자", "help", help="emp", readonly=True, width=80),
    F("pm_emp_seq", "PM", "help", help="emp", readonly=True, width=80),
]
AUTH_COLS = [
    F("auth_seq", "프로젝트권한", "int", hidden=True),
    F("emp_seq", "사원", "help", help="pj_auth_emp", required=True, key_edit=True, help_map=EMP_MAP, width=90),
    F("emp_no", "사번", readonly=True, width=80),
    F("dept_nm", "부서", readonly=True, width=110),
    F("grant_kind", "구분", readonly=True, width=50),
    F("granted_at", "등록일", "datetime", readonly=True, width=130),
    F("granted_by_nm", "등록자", readonly=True, width=80),
]
NONAUTH_COLS = [
    F("res_seq", "인적자원", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("emp_seq", "사원", "int", hidden=True),
    F("res_name", "인적자원", readonly=True, width=100),
    F("emp_no", "사번", readonly=True, width=80),
    F("emp_nm", "사원", readonly=True, width=90),
    F("position_nm", "포지션", readonly=True, width=90),
]


@screen("FrmWPJAuth")
class AuthScreen(Screen):
    name = "프로젝트권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["project"], left_width=520)
    actions = [Action(id="grant", label="권한 부여 →", need="rw", scope="rows")]
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_name", "프로젝트명"),
        F("pjt_no", "프로젝트번호"),
        F("status_cd", "진행구분", "code", major="7003"),
    ]
    head = Head(key=["pjt_seq"], fields=[
        F("pjt_seq", "프로젝트", "int", hidden=True),
        F("pjt_no", "프로젝트번호", readonly=True),
        F("pjt_name", "프로젝트", readonly=True),
    ])
    sheets = [
        Sheet(id="project", label="프로젝트", key=["pjt_seq"], columns=PROJECT_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="auth", label="권한 사원", key=["auth_seq"], columns=AUTH_COLS),
        Sheet(id="nonauth", label="수행조직 중 권한 없는 사원", key=["res_seq"], columns=NONAUTH_COLS, editable=False,
              row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"project": {"rows": self._projects(ctx, cond)}}}
        pjt_seq = int(key.get("pjt_seq") or 0)
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).first()  # noqa: E712
        if p is None:
            raise NotFound("프로젝트가 없습니다. 다시 조회하십시오.")
        self._check_access(ctx, pjt_seq, p.pjt_no)
        return {"head": {"pjt_seq": p.pjt_seq, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name},
                "sheets": {"auth": {"rows": self._auth_rows(s, pjt_seq)}, "nonauth": {"rows": self._nonauth_rows(s, pjt_seq)}}}

    def _check_access(self, ctx: ScreenContext, pjt_seq: int, pjt_no: str) -> None:
        if not has_project_access(ctx.session, pjt_seq, ctx.user):
            raise Forbidden(f"프로젝트 {pjt_no}에 대한 권한이 없습니다.")

    def _projects(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        q = select(PjProject).where(PjProject.is_current == True).order_by(PjProject.pjt_no)  # noqa: E712
        for f in ("biz_unit_seq", "type_seq", "status_cd"):
            if cond.get(f):
                q = q.where(getattr(PjProject, f) == cond[f])
        if cond.get("pjt_name"):
            q = q.where(PjProject.pjt_name.contains(cond["pjt_name"].strip()))
        if cond.get("pjt_no"):
            q = q.where(PjProject.pjt_no.contains(cond["pjt_no"].strip()))
        allowed = accessible_pjt_seqs(s, ctx.user)
        if allowed is not None:
            q = q.where(PjProject.pjt_seq.in_(allowed or [-1]))
        rows = [{c.name: getattr(p, c.name, None) for c in PROJECT_COLS} for p in s.scalars(q.limit(2000))]
        fill_help(s, rows, "resp_emp_seq", "emp")
        fill_help(s, rows, "pm_emp_seq", "emp")
        return rows

    def _auth_rows(self, s, pjt_seq: int) -> list[dict]:
        auths = list(s.scalars(select(PjAuth).where(PjAuth.pjt_seq == pjt_seq).order_by(PjAuth.auth_seq)))
        rows = [{"auth_seq": a.auth_seq, "emp_seq": a.emp_seq, "grant_kind": a.grant_kind, "granted_at": a.granted_at,
                 "granted_by": a.granted_by} for a in auths]
        fill_help(s, rows, "emp_seq", "emp")
        emps = {e.emp_seq: e for e in s.scalars(select(HrEmp).where(HrEmp.emp_seq.in_([a.emp_seq for a in auths] or [-1])))}
        depts = {d.dept_seq: d.dept_name for d in s.scalars(select(DaDept))}
        who = user_label_map(s, {a.granted_by for a in auths if a.granted_by})
        for r in rows:
            e = emps.get(r["emp_seq"])
            r["dept_nm"] = depts.get(e.dept_seq) if e else None
            r["granted_by_nm"] = who.get(r.pop("granted_by"), (None, None))[1]
        return rows

    def _nonauth_rows(self, s, pjt_seq: int) -> list[dict]:
        have = {x for (x,) in s.execute(select(PjAuth.emp_seq).where(PjAuth.pjt_seq == pjt_seq))}
        q = (select(PjResource, PjPosition.position_name, HrEmp)
             .join(PjOrg, PjOrg.res_seq == PjResource.res_seq)
             .join(HrEmp, HrEmp.emp_seq == PjResource.emp_seq)
             .join(PjPosition, PjPosition.position_seq == PjOrg.position_seq, isouter=True)
             .where(PjOrg.pjt_seq == pjt_seq).order_by(PjOrg.serl))
        rows, seen = [], set()
        for res, pos, emp in s.execute(q):
            if res.emp_seq in have or res.emp_seq in seen:
                continue
            seen.add(res.emp_seq)
            rows.append({"res_seq": res.res_seq, "pjt_seq": pjt_seq, "emp_seq": res.emp_seq, "res_name": res.res_name,
                         "emp_no": emp.emp_no, "emp_nm": emp.emp_name, "position_nm": pos})
        return rows

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        pjt_seq = int((head or {}).get("pjt_seq") or 0)
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).first()  # noqa: E712
        if p is None:
            raise NotFound("왼쪽에서 프로젝트를 고르십시오.")
        self._check_access(ctx, pjt_seq, p.pjt_no)
        rows = sheets.get("auth", [])
        errs = Errors()
        have = {a.emp_seq: a for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == pjt_seq))}
        adds: list[int] = []
        dels: list[PjAuth] = []
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "A":
                emp = r.get("emp_seq")
                if s.get(HrEmp, emp) is None:
                    errs.add("auth", i, "emp_seq", "없는 사원입니다.")
                elif resource_emp(s, emp) is None:
                    errs.add("auth", i, "emp_seq", "인적자원에 연결된 사원만 프로젝트권한을 받을 수 있습니다.")
                elif emp in have or emp in adds:
                    errs.add("auth", i, "emp_seq", "이미 권한이 있는 사원입니다.")
                else:
                    adds.append(emp)
            elif st == "D":
                a = s.get(PjAuth, r.get("auth_seq")) if r.get("auth_seq") else None
                if a is None or a.pjt_seq != pjt_seq:
                    errs.add("auth", i, "emp_seq", "이미 지워졌거나 이 프로젝트의 권한이 아닙니다. 다시 조회하십시오.")
                else:
                    dels.append(a)
        errs.raise_if_any()
        for a in dels:
            revoke_project_auth(s, a)
        for emp in adds:
            grant_project_auth(s, pjt_seq, emp, "수동")
        return {"key": {"pjt_seq": pjt_seq}, "message": f"저장했습니다(추가 {len(adds)}건, 삭제 {len(dels)}건)."}

    # ---------- 버튼: 권한 없는 수행조직 사원을 가운데로 ----------
    def action_grant(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        if not rows:
            raise Invalid("권한을 줄 사원을 오른쪽 목록에서 고르십시오.")
        n = 0
        for r in rows:
            pjt_seq, emp = int(r.get("pjt_seq") or 0), int(r.get("emp_seq") or 0)
            p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt_seq, PjProject.is_current == True)).first()  # noqa: E712
            if p is None or not emp:
                raise NotFound("프로젝트나 사원이 없습니다. 다시 조회하십시오.")
            self._check_access(ctx, pjt_seq, p.pjt_no)
            if grant_project_auth(s, pjt_seq, emp, "수동") is not None:
                n += 1
        return {"message": f"{n}명에게 프로젝트권한을 주었습니다."}



