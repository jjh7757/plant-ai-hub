"""사원등록 (ERP 01 5.7절, 4.1절) — 머리 + 탭(발령이력·사용자정보).

- 버튼: 신규, 조회, 저장, 삭제, Jump [인사발령입력]·[사용자등록]. 시트는 모두 읽기 전용이라 행삭제 버튼이 없다.
- 머리: 사원번호(회색, 저장 때 채번 `HR_EMP`, 기준일 = 입사일), 성명★, 영문성명, 내/외부사원유형(회색 `내부사원`), 고용형태★(정규직·기간제),
  입사일★, 사업단위·부서·근무부서·직급·직책·직무·재직구분·퇴사일(회색, 발령으로만 바뀐다 4.2절), 계약시작일·계약종료일, 이메일★, 사내전화, 휴대전화, 비고.
- 규칙: 기간제는 계약기간이 필수. 이메일은 회사 도메인(환경설정 `HR_EMAIL_DOMAIN`)만. 발령 이력이나 사용자가 있는 사원은 지울 수 없다.
  휴대전화는 다른 시스템으로 보내지 않는다(`hr/org_sync.py`가 싣지 않는다). 저장하면 IF-GW-01·IF-PMS-01(생산 사업단위면 IF-MES-01)을 쌓는다.
  계약종료일을 줄이면 사용자의 사용종료일도 따라 줄인다(4.3절 "사용종료일은 계약종료일을 넘을 수 없다").
- 외부직원은 이 화면에서 열지 않는다(외부직원등록).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, screen,
)

from ....lookups import fill_help
from ...da.models import DaBizUnit, DaDept
from ...sy.org_services import user_name
from ..emp_services import delete_blocker, email_domain, is_external, user_rows
from ..models import HrEmp, HrOrder, HrOrderItem
from ..org_sync import push_emp
from ..services import clamp_use_to

HEAD = [
    F("emp_seq", "사원", "int", hidden=True),
    F("emp_no", "사원번호", readonly=True, width=2),
    F("emp_name", "성명", required=True, width=2),
    F("emp_name_en", "영문성명", width=3),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True),
    F("employ_type", "고용형태", "code", major="2002", required=True),
    F("join_date", "입사일", "date", required=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", readonly=True),
    F("dept_seq", "부서", "help", help="dept", readonly=True),
    F("work_dept_seq", "근무부서", "help", help="dept", readonly=True),
    F("grade", "직급", "code", major="2004", readonly=True),
    F("duty", "직책", "code", major="2005", readonly=True),
    F("job", "직무", "code", major="2006", readonly=True),
    F("work_status", "재직구분", "code", major="2003", readonly=True),
    F("retire_date", "퇴사일", "date", readonly=True),
    F("contract_from", "계약시작일", "date"),
    F("contract_to", "계약종료일", "date"),
    F("email", "이메일", required=True, width=3),
    F("office_tel", "사내전화"),
    F("mobile", "휴대전화"),
    F("remark", "비고", "textarea", width=6),
    F("updated_by_nm", "최종작업자", readonly=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ORDER_COLS = [
    F("order_seq", "발령", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("order_date", "발령일", "date", readonly=True),
    F("order_no", "발령번호", readonly=True),
    F("order_kind", "발령구분", "code", major="2007", readonly=True),
    F("biz_unit_nm", "사업단위", readonly=True),
    F("dept_nm", "부서", readonly=True),
    F("grade", "직급", "code", major="2004", readonly=True),
    F("duty", "직책", "code", major="2005", readonly=True),
    F("is_applied", "반영여부", "check", readonly=True),
]
USER_COLS = [
    F("user_seq", "사용자", "int", hidden=True),
    F("user_id", "사용자ID", readonly=True),
    F("login_status", "로그인상태", "code", major="1001", readonly=True),
    F("last_login_at", "최종로그인일시", "datetime", readonly=True),
]
INTERNAL_TYPES = ("정규직", "기간제")


@screen("FrmWHREmp")
class EmpScreen(Screen):
    name = "사원등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete"]
    jumps = [Jump(id="to_order", label="인사발령입력", target="FrmWHROrder", **{"from": "head"}),
             Jump(id="to_user", label="사용자등록", target="FrmWSYUser", **{"from": "head"})]
    cond = [F("emp_seq", "사원", "help", help="emp"), F("emp_no", "사원번호")]
    head = Head(key=["emp_seq"], fields=HEAD)
    tabs = [Tab(id="order", label="발령이력", blocks=["order"]), Tab(id="user", label="사용자정보", blocks=["user"])]
    sheets = [
        Sheet(id="order", label="발령이력", key=["order_seq", "serl"], columns=ORDER_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="user", label="사용자정보", key=["user_seq"], columns=USER_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    change_log = ChangeLog(tables=["hr_emp"], key="emp_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        e = None
        if key and key.get("emp_seq"):
            e = s.get(HrEmp, int(key["emp_seq"]))
            if e is None:
                raise NotFound("사원이 없습니다. 다시 조회하십시오.")
        else:
            q = select(HrEmp).where((HrEmp.emp_kind.is_(None)) | (HrEmp.emp_kind != code("2001", "외부사원"))).order_by(HrEmp.emp_no)
            if cond.get("emp_seq"):
                q = q.where(HrEmp.emp_seq == cond["emp_seq"])
            if cond.get("emp_no"):
                q = q.where(HrEmp.emp_no.contains(cond["emp_no"].strip()))
            e = s.scalars(q.limit(1)).first()
        if e is None:
            return {"head": None, "sheets": {"order": {"rows": []}, "user": {"rows": []}}}
        if is_external(e):
            raise NotFound("외부직원은 외부직원등록 화면에서 엽니다.")
        head = {f.name: getattr(e, f.name, None) for f in HEAD}
        for field, kind in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("work_dept_seq", "dept")):
            fill_help(s, [head], field, kind)
        head["updated_by_nm"] = user_name(s, e.updated_by)
        orders = []
        q = (select(HrOrderItem, HrOrder).join(HrOrder, HrOrder.order_seq == HrOrderItem.order_seq)
             .where(HrOrderItem.emp_seq == e.emp_seq).order_by(HrOrder.order_date.desc(), HrOrderItem.order_seq.desc()))
        for it, od in s.execute(q).all():
            bu = s.get(DaBizUnit, it.biz_unit_seq) if it.biz_unit_seq else None
            d = s.get(DaDept, it.dept_seq) if it.dept_seq else None
            orders.append({"order_seq": it.order_seq, "serl": it.serl, "order_date": od.order_date, "order_no": od.order_no,
                           "order_kind": it.order_kind, "biz_unit_nm": bu.biz_unit_name if bu else None,
                           "dept_nm": d.dept_name if d else None, "grade": it.grade, "duty": it.duty,
                           "is_applied": bool(it.is_applied)})
        return {"head": head, "sheets": {"order": {"rows": orders}, "user": {"rows": user_rows(s, e.emp_seq)}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        is_new = not head.get("emp_seq")
        e = HrEmp() if is_new else s.get(HrEmp, int(head["emp_seq"]))
        if e is None:
            raise NotFound("사원이 없습니다. 다시 조회하십시오.")
        if not is_new:
            if is_external(e):
                raise Conflict("외부직원은 외부직원등록 화면에서 고칩니다.")
            check_updated_at(e, head.get("updated_at"))
        errs = Errors()
        name = None
        if head.get("employ_type"):
            name = next((n for n in INTERNAL_TYPES if head["employ_type"] == code("2002", n)), None)
            if name is None:
                errs.add("head", None, "employ_type", "사원등록의 고용형태는 정규직·기간제입니다(소속외근로자는 외부직원등록).")
        if name == "기간제":
            for f, label in (("contract_from", "계약시작일"), ("contract_to", "계약종료일")):
                if not head.get(f):
                    errs.add("head", None, f, f"기간제는 {label}이 필수입니다.")
        cf, ct = head.get("contract_from"), head.get("contract_to")
        if cf and ct and ct < cf:
            errs.add("head", None, "contract_to", "계약종료일은 계약시작일보다 앞설 수 없습니다.")
        email = (head.get("email") or "").strip()
        if email:
            domain = email_domain(s)
            if not email.lower().endswith("@" + domain):
                errs.add("head", None, "email", f"이메일은 회사 도메인(@{domain}) 주소만 받습니다.")
        errs.raise_if_any()
        head["email"] = email or None
        apply(e, head, HEAD, is_new=is_new)
        e.emp_kind = code("2001", "내부사원")
        if is_new:
            no = next_no("HR_EMP", head.get("join_date"), session=s)
            if no is None:  # 자동생성이 꺼진 규칙: 사람이 넣은 번호의 중복만 검사한다(7.5절)
                no = (head.get("emp_no") or "").strip()
                if not no:
                    errs.add("head", None, "emp_no", "사원번호 자동 생성이 꺼져 있습니다. 사원번호를 넣으십시오.")
                    errs.raise_if_any()
                if s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == no)).first():
                    errs.add("head", None, "emp_no", f"사원번호 {no}가 이미 있습니다.")
                    errs.raise_if_any()
            e.emp_no = no
            s.add(e)
        s.flush()
        if not is_new:
            clamp_use_to(s, e, e.contract_to)
        push_emp(s, e)
        return {"key": {"emp_seq": e.emp_seq}, "message": f"저장했습니다. 사원번호 {e.emp_no}"}

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        e = s.get(HrEmp, int(key["emp_seq"]))
        if e is None:
            raise NotFound("사원이 없습니다.")
        if is_external(e):
            raise Conflict("외부직원은 외부직원등록 화면에서 지웁니다.")
        why = delete_blocker(s, e)
        if why:
            raise Conflict(f"사원 {e.emp_no}는 지울 수 없습니다: {why}.")
        no = e.emp_no
        push_emp(s, e, deleted=True)
        s.delete(e)
        return {"message": f"사원 {no}를 지웠습니다."}

    # ---------- Jump ----------
    def jump_to_order(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """선택한 사원을 담아 인사발령입력의 새 문서를 채운다."""
        s = ctx.session
        e = s.get(HrEmp, int((rows[0] if rows else {}).get("emp_seq") or 0))
        if e is None:
            raise NotFound("먼저 사원을 저장하거나 조회하십시오.")
        return {"init": {"head": {"order_date": clock.today(), "biz_unit_seq": e.biz_unit_seq},
                         "sheets": {"items": [{"emp_seq": e.emp_seq, "emp_no": e.emp_no, "emp_nm": e.emp_name}]}}}

    def jump_to_user(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """사용자등록을 이 사원으로 연다(사용자등록 화면은 사용자 묶음이 만든다)."""
        e = ctx.session.get(HrEmp, int((rows[0] if rows else {}).get("emp_seq") or 0))
        if e is None:
            raise NotFound("먼저 사원을 저장하거나 조회하십시오.")
        # 사용자등록은 머리 없는 시트 화면이라 그 사원을 조회조건으로 연다(응답 ③, 규격 2.6절)
        return {"cond": {"emp_seq": e.emp_seq, "emp_no": e.emp_no, "emp_nm": e.emp_name}}
