"""외부직원등록 (ERP 01 5.8절, 4.1절, 8.3절) — 사내에 상주하는 소속 외 근로자. 발령을 쓰지 않고 이 화면에서 바로 넣는다.

- 조회조건: 소속업체, 사원, ☐계약종료포함(`include_ended`: 계약종료일이 지났거나 퇴직한 사람도 본다).
- 머리: 외부직원번호(회색, 채번 `HR_EXT_EMP`, 기준일 = 계약시작일), 성명★, 내/외부사원유형(회색 `외부사원`), 고용형태(회색 `소속외근로자`),
  소속업체★, 계약시작일★, 계약종료일★, 사업단위★, 근무부서★(부서도 같은 값으로 둔다), 직무, 재직구분★, 이메일★, 사내전화, 비고.
- 탭 [사용자정보]: 사용자ID, 로그인상태, 사용종료일(모두 회색).
- 규칙: 근무부서·계약기간이 바뀌면 이 화면에서 고치고 변경 기록이 남는다(`hr_emp`의 `__change_log__`). 계약종료일을 앞당기면 사용자의 사용종료일도
  따라 당긴다. 재직구분을 `퇴직`으로 바꾸면 4.2절의 퇴사 처리(영구중지·그룹 구성원 제거·세션 끊기)를 한다(퇴사일이 비면 오늘).
  발령 이력이나 사용자가 있는 외부직원은 지울 수 없다. 저장하면 IF-GW-01·IF-PMS-01(생산 사업단위면 IF-MES-01과 소속업체 거래처)을 쌓는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import ChangeLog, F, Head, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, screen

from ....lookups import fill_help
from ...da.models import DaBizUnit, DaCust, DaDept
from ...sy.org_services import user_name
from ..emp_services import delete_blocker, is_external, user_rows
from ..models import HrEmp
from ..org_sync import push_emp
from ..services import clamp_use_to, retire_account

HEAD = [
    F("emp_seq", "외부직원", "int", hidden=True),
    F("emp_no", "외부직원번호", readonly=True, width=2),
    F("emp_name", "성명", required=True, width=2),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True),
    F("employ_type", "고용형태", "code", major="2002", readonly=True),
    F("cust_seq", "소속업체", "help", help="cust", required=True),
    F("contract_from", "계약시작일", "date", required=True),
    F("contract_to", "계약종료일", "date", required=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("work_dept_seq", "근무부서", "help", help="dept", help_ctx=["biz_unit_seq"], required=True),
    F("job", "직무", "code", major="2006"),
    F("work_status", "재직구분", "code", major="2003", required=True),
    F("email", "이메일", required=True, width=3),
    F("office_tel", "사내전화"),
    F("remark", "비고", "textarea", width=6),
    F("updated_by_nm", "최종작업자", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
USER_COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("user_id", "사용자ID", readonly=True),
    F("login_status", "로그인상태", "code", major="1001", readonly=True),
    F("use_to", "사용종료일", "date", readonly=True),
]


@screen("FrmWHRExtEmp")
class ExtEmpScreen(Screen):
    name = "외부직원등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete"]
    cond = [
        F("cust_seq", "소속업체", "help", help="cust"),
        F("emp_seq", "사원", "help", help="emp"),
        F("include_ended", "계약종료포함", "check"),
    ]
    head = Head(key=["emp_seq"], fields=HEAD)
    tabs = [Tab(id="user", label="사용자정보", blocks=["user"])]
    sheets = [Sheet(id="user", label="사용자정보", key=["user_seq"], columns=USER_COLS, editable=False, row_add=False,
                    row_delete=False)]
    change_log = ChangeLog(tables=["hr_emp"], key="emp_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("emp_seq"):
            e = s.get(HrEmp, int(key["emp_seq"]))
            if e is None:
                raise NotFound("외부직원이 없습니다. 다시 조회하십시오.")
            if not is_external(e):
                raise NotFound("내부 사원은 사원등록 화면에서 엽니다.")
        else:
            q = select(HrEmp).where(HrEmp.emp_kind == code("2001", "외부사원")).order_by(HrEmp.emp_no)
            if cond.get("cust_seq"):
                q = q.where(HrEmp.cust_seq == cond["cust_seq"])
            if cond.get("emp_seq"):
                q = q.where(HrEmp.emp_seq == cond["emp_seq"])
            if not cond.get("include_ended"):
                q = q.where((HrEmp.contract_to.is_(None)) | (HrEmp.contract_to >= clock.today())).where(
                    (HrEmp.work_status.is_(None)) | (HrEmp.work_status != code("2003", "퇴직")))
            e = s.scalars(q.limit(1)).first()
        if e is None:
            return {"head": None, "sheets": {"user": {"rows": []}}}
        head = {f.name: getattr(e, f.name, None) for f in HEAD}
        for field, kind in (("cust_seq", "cust"), ("biz_unit_seq", "biz_unit"), ("work_dept_seq", "dept")):
            fill_help(s, [head], field, kind)
        head["updated_by_nm"] = user_name(s, e.updated_by)
        return {"head": head, "sheets": {"user": {"rows": user_rows(s, e.emp_seq)}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        is_new = not head.get("emp_seq")
        e = HrEmp() if is_new else s.get(HrEmp, int(head["emp_seq"]))
        if e is None:
            raise NotFound("외부직원이 없습니다. 다시 조회하십시오.")
        if not is_new:
            if not is_external(e):
                raise Conflict("내부 사원은 사원등록 화면에서 고칩니다.")
            check_updated_at(e, head.get("updated_at"))
        errs = Errors()
        cf, ct = head.get("contract_from"), head.get("contract_to")
        if cf and ct and ct < cf:
            errs.add("head", None, "contract_to", "계약종료일은 계약시작일보다 앞설 수 없습니다.")
        if head.get("cust_seq") and s.get(DaCust, int(head["cust_seq"])) is None:
            errs.add("head", None, "cust_seq", "없는 소속업체입니다.")
        if head.get("biz_unit_seq") and s.get(DaBizUnit, int(head["biz_unit_seq"])) is None:
            errs.add("head", None, "biz_unit_seq", "없는 사업단위입니다.")
        if head.get("work_dept_seq") and s.get(DaDept, int(head["work_dept_seq"])) is None:
            errs.add("head", None, "work_dept_seq", "없는 부서입니다.")
        errs.raise_if_any()
        was_retired = (not is_new) and e.work_status == code("2003", "퇴직")
        apply(e, head, HEAD, is_new=is_new)
        e.emp_kind = code("2001", "외부사원")
        e.employ_type = code("2002", "소속외근로자")
        e.dept_seq = e.work_dept_seq  # 외부직원은 발령이 없어 부서와 근무부서가 같다
        if is_new:
            no = next_no("HR_EXT_EMP", head.get("contract_from"), session=s)
            if no is None:
                no = (head.get("emp_no") or "").strip()
                if not no:
                    errs.add("head", None, "emp_no", "외부직원번호 자동 생성이 꺼져 있습니다. 번호를 넣으십시오.")
                    errs.raise_if_any()
                if s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == no)).first():
                    errs.add("head", None, "emp_no", f"외부직원번호 {no}가 이미 있습니다.")
                    errs.raise_if_any()
            e.emp_no = no
            s.add(e)
        retiring = e.work_status == code("2003", "퇴직") and not was_retired
        if retiring and e.retire_date is None:
            e.retire_date = clock.today()
        s.flush()
        if not is_new:
            clamp_use_to(s, e, e.contract_to)  # 계약종료일을 앞당기면 사용종료일도 당긴다
        if retiring:
            retire_account(s, e, "퇴사")
        push_emp(s, e)
        return {"key": {"emp_seq": e.emp_seq}, "message": f"저장했습니다. 외부직원번호 {e.emp_no}"}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        e = s.get(HrEmp, int(key["emp_seq"]))
        if e is None:
            raise NotFound("외부직원이 없습니다.")
        if not is_external(e):
            raise Conflict("내부 사원은 사원등록 화면에서 지웁니다.")
        why = delete_blocker(s, e)
        if why:
            raise Conflict(f"외부직원 {e.emp_no}는 지울 수 없습니다: {why}.")
        no = e.emp_no
        push_emp(s, e, deleted=True)
        s.delete(e)
        return {"message": f"외부직원 {no}를 지웠습니다."}
