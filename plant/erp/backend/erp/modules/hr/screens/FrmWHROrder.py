"""인사발령입력 (ERP 01 5.10절, 4.2절) — 머리 + 발령 명세 시트.

- 조회조건: 발령일(기간 `order_from`·`order_to`), 발령번호, 사업단위. 머리: 발령번호(회색, 채번 `HR_ORDER`, 기준일 = 발령일), 발령일★, 발령명★,
  사업단위★, 작성자(회색), 비고.
- 시트 `items`: 사원★, 사원번호(회색), 발령구분★, 현 사업단위·부서·직급·직책(회색, 저장 때 사원 값을 복사), 발령 후 사업단위·부서·근무부서·직급·직책·직무·
  고용형태·계약종료일·퇴사일, 반영여부·반영일시(회색), 비고.
- 규칙: 발령구분별 필수 칸(5.10절 표). 한 발령에 같은 사원은 한 번만. 외부사원은 고를 수 없다. 이미 재직 중인 사원에게 입사 발령을 낼 수 없다.
  계약연장은 기간제 사원만. 반영된 행은 수정·행삭제할 수 없고, 반영된 행이 있는 발령은 삭제할 수 없으며 발령일·사업단위도 바꿀 수 없다.
- 반영(4.2절): 발령일이 오늘 이전(오늘 포함)이면 저장과 함께 반영하고, 미래면 반영여부를 끈 채 둔다. 예약 작업 `HR.ORDER.APPLY`가 발령일에 반영한다.
  반영 처리는 `hr/services.apply_order_item`이다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import F, Head, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaBizUnit, DaDept
from ...sy.org_services import user_name
from ..models import HrEmp, HrOrder, HrOrderItem
from ..services import apply_order_item

HEAD = [
    F("order_seq", "발령", "int", hidden=True),
    F("order_no", "발령번호", readonly=True),
    F("order_date", "발령일", "date", required=True, default="today"),
    F("order_title", "발령명", required=True, width=4),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("created_by_nm", "작성자", readonly=True),
    F("remark", "비고", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("order_seq", "발령", "int", hidden=True, readonly=True),
    F("serl", "순번", "int", hidden=True),
    F("emp_seq", "사원", "help", help="emp", required=True, key_edit=True, width=120),
    F("emp_no", "사원번호", readonly=True, width=80),
    F("order_kind", "발령구분", "code", major="2007", required=True, width=90),
    F("prev_biz_unit_seq", "현 사업단위", "help", help="biz_unit", readonly=True, width=100),
    F("prev_dept_seq", "현 부서", "help", help="dept", readonly=True, width=100),
    F("prev_grade", "현 직급", "code", major="2004", readonly=True, width=70),
    F("prev_duty", "현 직책", "code", major="2005", readonly=True, width=70),
    F("biz_unit_seq", "발령 후 사업단위", "help", help="biz_unit", width=110),
    F("dept_seq", "발령 후 부서", "help", help="dept", width=110),
    F("work_dept_seq", "근무부서", "help", help="dept", width=110),
    F("grade", "직급", "code", major="2004", width=70),
    F("duty", "직책", "code", major="2005", width=70),
    F("job", "직무", "code", major="2006", width=80),
    F("employ_type", "고용형태", "code", major="2002", width=80),
    F("contract_to", "계약종료일", "date", width=90),
    F("retire_date", "퇴사일", "date", width=90),
    F("is_applied", "반영여부", "check", readonly=True, width=60),
    F("applied_at", "반영일시", "datetime", readonly=True, width=130),
    F("remark", "비고", width=160),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 5.10절 표: 발령구분 → 필수 칸(칸 이름, 보이는 이름)
REQUIRED = {
    "입사": [("biz_unit_seq", "사업단위"), ("dept_seq", "부서"), ("grade", "직급"), ("duty", "직책")],
    "부서이동": [("dept_seq", "부서")],
    "전보": [("biz_unit_seq", "사업단위"), ("dept_seq", "부서")],
    "승진": [("grade", "직급")],
    "직책변경": [("duty", "직책")],
    "직무변경": [("job", "직무")],
    "계약연장": [("contract_to", "계약종료일")],
    "퇴사": [("retire_date", "퇴사일")],
}


@screen("FrmWHROrder")
class OrderScreen(Screen):
    name = "인사발령입력"
    kind = "입력"
    cond = [
        F("order_from", "발령일(부터)", "date"),
        F("order_to", "발령일(까지)", "date"),
        F("order_no", "발령번호"),
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
    ]
    head = Head(key=["order_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="발령", key=["order_seq", "serl"], columns=ITEM_COLS)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("order_seq"):
            o = s.get(HrOrder, int(key["order_seq"]))
            if o is None:
                raise NotFound("발령이 없습니다. 다시 조회하십시오.")
        else:
            q = select(HrOrder).order_by(HrOrder.order_date.desc(), HrOrder.order_seq.desc())
            if cond.get("order_from"):
                q = q.where(HrOrder.order_date >= cond["order_from"])
            if cond.get("order_to"):
                q = q.where(HrOrder.order_date <= cond["order_to"])
            if cond.get("order_no"):
                q = q.where(HrOrder.order_no.contains(cond["order_no"].strip()))
            if cond.get("biz_unit_seq"):
                q = q.where(HrOrder.biz_unit_seq == cond["biz_unit_seq"])
            o = s.scalars(q.limit(1)).first()
        if o is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(o, f.name, None) for f in HEAD}
        fill_help(s, [head], "biz_unit_seq", "biz_unit")
        head["created_by_nm"] = user_name(s, o.created_by)
        items = list(s.scalars(select(HrOrderItem).where(HrOrderItem.order_seq == o.order_seq).order_by(HrOrderItem.serl)))
        rows = [{c.name: getattr(it, c.name, None) for c in ITEM_COLS} for it in items]
        for field, kind in (("emp_seq", "emp"), ("prev_biz_unit_seq", "biz_unit"), ("prev_dept_seq", "dept"),
                            ("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("work_dept_seq", "dept")):
            fill_help(s, rows, field, kind)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        is_new = not head.get("order_seq")
        o = HrOrder() if is_new else s.get(HrOrder, int(head["order_seq"]))
        if o is None:
            raise NotFound("발령이 없습니다. 다시 조회하십시오.")
        if not is_new:
            check_updated_at(o, head.get("updated_at"))
            applied = s.scalar(select(func.count()).select_from(HrOrderItem).where(
                HrOrderItem.order_seq == o.order_seq, HrOrderItem.is_applied == True))  # noqa: E712
            if applied and (head.get("order_date") != o.order_date or head.get("biz_unit_seq") != o.biz_unit_seq):
                raise Conflict("반영된 행이 있는 발령은 발령일과 사업단위를 바꿀 수 없습니다. 새 발령을 내십시오.")
        if head.get("biz_unit_seq") and s.get(DaBizUnit, int(head["biz_unit_seq"])) is None:
            errs = Errors()
            errs.add("head", None, "biz_unit_seq", "없는 사업단위입니다.")
            errs.raise_if_any()
        apply(o, head, HEAD, is_new=is_new)
        if is_new:
            o.order_no = next_no("HR_ORDER", o.order_date, session=s) or (head.get("order_no") or "").strip() or None
            if not o.order_no:
                errs = Errors()
                errs.add("head", None, "order_no", "발령번호 자동 생성이 꺼져 있습니다. 발령번호를 넣으십시오.")
                errs.raise_if_any()
            s.add(o)
        s.flush()
        saved = self._save_items(ctx, o, sheets.get("items", []))
        today = clock.today()
        n_applied = 0
        if o.order_date <= today:
            for it in saved:
                if not it.is_applied:
                    apply_order_item(s, o, it)
                    n_applied += 1
        msg = f"저장했습니다. 발령번호 {o.order_no}"
        if n_applied:
            msg += f" (발령 {n_applied}건을 반영했습니다)"
        elif saved:
            msg += " (발령일이 되면 반영됩니다)"
        return {"key": {"order_seq": o.order_seq}, "message": msg}

    def _save_items(self, ctx: ScreenContext, o: HrOrder, rows: list[dict]) -> list[HrOrderItem]:
        s = ctx.session
        existing = {it.serl: it for it in s.scalars(select(HrOrderItem).where(HrOrderItem.order_seq == o.order_seq))}
        deleted = {r.get("serl") for r in rows if r.get("_state") == "D"}
        taken = {it.emp_seq for serl, it in existing.items() if serl not in deleted}
        seen: set[int] = set()
        active = (code("2003", "재직"), code("2003", "휴직"))
        ext = code("2001", "외부사원")

        def validate(row: dict, i: int, errs: Errors) -> None:
            st = row.get("_state")
            if st == "U":
                cur = existing.get(row.get("serl"))
                if cur is not None and cur.is_applied:
                    raise Conflict("반영된 발령 행은 고칠 수 없습니다. 바로잡으려면 새 발령을 내십시오.")
            emp = s.get(HrEmp, int(row["emp_seq"])) if row.get("emp_seq") else None
            if emp is None:
                errs.add("items", i, "emp_seq", "없는 사원입니다.")
                return
            if emp.emp_kind == ext:
                errs.add("items", i, "emp_seq", "외부사원은 발령 대상이 아닙니다. 외부직원등록에서 고치십시오.")
            if st == "A":
                if emp.emp_seq in taken or emp.emp_seq in seen:
                    errs.add("items", i, "emp_seq", "한 발령에 같은 사원을 두 번 넣을 수 없습니다.")
                seen.add(emp.emp_seq)
            kind = code_name(row.get("order_kind"))
            for fld, label in REQUIRED.get(kind, []):
                if row.get(fld) in (None, ""):
                    errs.add("items", i, fld, f"{kind} 발령은 {label}이(가) 필수입니다.")
            if kind == "입사" and emp.work_status in active:
                errs.add("items", i, "order_kind", "이미 재직 중인 사원에게 입사 발령을 낼 수 없습니다.")
            if kind == "계약연장" and emp.employ_type != code("2002", "기간제"):
                errs.add("items", i, "order_kind", "계약연장은 기간제 사원만 받을 수 있습니다.")
            if row.get("biz_unit_seq") and s.get(DaBizUnit, int(row["biz_unit_seq"])) is None:
                errs.add("items", i, "biz_unit_seq", "없는 사업단위입니다.")
            for f in ("dept_seq", "work_dept_seq"):
                if row.get(f) and s.get(DaDept, int(row[f])) is None:
                    errs.add("items", i, f, "없는 부서입니다.")

        def before_delete(it: HrOrderItem, i: int) -> None:
            if it.is_applied:
                raise Conflict("반영된 발령 행은 지울 수 없습니다.")

        def after_apply(it: HrOrderItem, row: dict, i: int) -> None:
            e = s.get(HrEmp, it.emp_seq)
            it.prev_biz_unit_seq, it.prev_dept_seq = e.biz_unit_seq, e.dept_seq
            it.prev_grade, it.prev_duty = e.grade, e.duty

        return save_rows(s, HrOrderItem, rows, parent={"order_seq": o.order_seq}, fields=ITEM_COLS, block="items",
                         validate=validate, before_delete=before_delete, after_apply=after_apply)

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        o = s.get(HrOrder, int(key["order_seq"]))
        if o is None:
            raise NotFound("발령이 없습니다.")
        items = list(s.scalars(select(HrOrderItem).where(HrOrderItem.order_seq == o.order_seq)))
        if any(it.is_applied for it in items):
            raise Conflict(f"반영된 행이 있는 발령 {o.order_no}는 지울 수 없습니다. 바로잡으려면 새 발령을 내십시오.")
        for it in items:
            s.delete(it)
        s.flush()
        s.delete(o)
        return {"message": f"발령 {o.order_no}를 지웠습니다."}
