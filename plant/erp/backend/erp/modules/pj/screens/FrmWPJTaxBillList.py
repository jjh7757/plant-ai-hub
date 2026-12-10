"""프로젝트세금계산서조회 (ERP 02 5.9절 S49) — 조회 화면. 청구·매출 세금계산서와 입금 현황을 본다.

- 조건: 사업단위·세금계산서일(필수), 세금계산서구분(청구·매출), 종류, 번호, 청구처, 부서, 담당자, 진행상태(미수·완료), 프로젝트유형·프로젝트·프로젝트번호(세금계산서의 어느 행이든).
- 금액은 원화다. 누계입금액은 입금 배분의 금회원화입금액 합, 미수금잔액 = 원화 총액 − 누계입금액. 진행상태 미수 = 잔액이 남음, 완료 = 모두 입금됨. 첫 행 합계(TOTAL).
- 프로젝트는 세금계산서의 대표 프로젝트(첫 행)다. 대표 프로젝트에 권한이 없는 세금계산서는 나오지 않는다(8.3절). 청구 세금계산서(S45)는 2차라 1차에는 매출만 있다.
- Jump [프로젝트입금입력](새 문서): 고른 세금계산서를 미수액만큼 배분한 입금. 같은 수금처·통화끼리만 한 입금으로 묶는다.
- 만들지 않은 것: 출력 [세금계산서].
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from .. import sales_services as ss
from .. import services as pj
from ..models import PjProject, SlPjtTaxBill, SlPjtTaxBillRow

KIND_OPTIONS = [{"value": "청구", "label": "청구"}, {"value": "매출", "label": "매출"}]
STATE_OPTIONS = [{"value": "미수", "label": "미수"}, {"value": "완료", "label": "완료"}]
COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("bill_date_from", "세금계산서일(시작)", "date", required=True, default="this_month"),
    F("bill_date_to", "세금계산서일(끝)", "date", required=True, default="this_month"),
    F("bill_kind", "세금계산서구분", "select", options=KIND_OPTIONS),
    F("bill_type_cd", "세금계산서종류", "code", major="3006"),
    F("bill_no", "세금계산서번호"),
    F("bill_cust_seq", "청구처", "help", help="cust"),
    F("dept_seq", "부서", "help", help="dept"),
    F("emp_seq", "담당자", "help", help="emp"),
    F("state", "진행상태", "select", options=STATE_OPTIONS),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("pjt_no", "프로젝트번호"),
]
COLS = [
    F("bill_seq", "세금계산서", "int", hidden=True),
    F("bill_no", "세금계산서번호", readonly=True, width=120),
    F("bill_date", "세금계산서일", "date", readonly=True, width=90),
    F("bill_kind", "세금계산서구분", readonly=True, width=80),
    F("bill_type_cd", "세금계산서종류", "code", major="3006", readonly=True, width=110),
    F("bill_cust_seq", "청구처", "help", help="cust", readonly=True, width=130),
    F("pjt_seq", "프로젝트(대표)", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("dept_seq", "부서", "help", help="dept", readonly=True, width=110),
    F("emp_seq", "담당자", "help", help="emp", readonly=True, width=90),
    F("collect_plan_date", "수금예정일", "date", readonly=True, width=90),
    F("krw_sales_amt", "판매금액", "amount", readonly=True, amount=True, width=110),
    F("krw_vat_amt", "부가세", "amount", readonly=True, amount=True, width=100),
    F("krw_total_amt", "판매합계금액", "amount", readonly=True, amount=True, width=110),
    F("received_amt", "누계입금액", "amount", readonly=True, amount=True, width=110),
    F("unreceived_amt", "미수금잔액", "amount", readonly=True, amount=True, width=110),
]
TOTALS = ("krw_sales_amt", "krw_vat_amt", "krw_total_amt", "received_amt", "unreceived_amt")


@screen("FrmWPJTaxBillList")
class TaxBillListScreen(Screen):
    name = "프로젝트세금계산서조회"
    kind = "조회"
    cond = COND
    sheets = [Sheet(id="list", label="세금계산서", key=["bill_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True)]
    jumps = [Jump(id="to_receipt", label="프로젝트입금입력", target="FrmWPJReceipt", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(SlPjtTaxBill).where(SlPjtTaxBill.biz_unit_seq == int(cond["biz_unit_seq"]), SlPjtTaxBill.bill_date >= cond["bill_date_from"],
                                       SlPjtTaxBill.bill_date <= cond["bill_date_to"]).order_by(SlPjtTaxBill.bill_date, SlPjtTaxBill.bill_no)
        for f in ("bill_kind", "bill_type_cd", "bill_cust_seq", "dept_seq", "emp_seq"):
            if cond.get(f):
                q = q.where(getattr(SlPjtTaxBill, f) == (cond[f] if f in ("bill_kind", "bill_type_cd") else int(cond[f])))
        if cond.get("bill_no"):
            q = q.where(SlPjtTaxBill.bill_no.like(cond["bill_no"].strip() + "%"))
        if cond.get("pjt_seq"):
            q = q.where(SlPjtTaxBill.bill_seq.in_(select(SlPjtTaxBillRow.bill_seq).where(SlPjtTaxBillRow.pjt_seq == int(cond["pjt_seq"]))))
        if cond.get("pjt_no"):
            q = q.where(SlPjtTaxBill.bill_seq.in_(select(SlPjtTaxBillRow.bill_seq).where(SlPjtTaxBillRow.pjt_seq.in_(
                select(PjProject.pjt_seq).where(PjProject.pjt_no.like(cond["pjt_no"].strip() + "%"), PjProject.is_current == True)))))  # noqa: E712
        if cond.get("type_seq"):
            q = q.where(SlPjtTaxBill.bill_seq.in_(select(SlPjtTaxBillRow.bill_seq).where(SlPjtTaxBillRow.pjt_seq.in_(
                select(PjProject.pjt_seq).where(PjProject.type_seq == int(cond["type_seq"]), PjProject.is_current == True)))))  # noqa: E712
        vis = pj.accessible_pjt_seqs(s, ctx.user)
        rows: list[dict] = []
        for b in s.scalars(q):
            pjt = ss.bill_rep_project(s, b.bill_seq)
            if vis is not None and not ss.bill_projects(s, b.bill_seq) <= vis:  # 행의 프로젝트 전부에 권한이 있어야 한다
                continue
            unreceived = int(b.krw_total_amt or 0) - int(b.received_amt or 0)
            if (cond.get("state") == "미수" and unreceived <= 0) or (cond.get("state") == "완료" and unreceived > 0):
                continue
            r = {c.name: getattr(b, c.name, None) for c in COLS if c.name not in ("pjt_seq", "unreceived_amt")}
            r["pjt_seq"], r["unreceived_amt"] = pjt, unreceived
            rows.append(r)
        for f, k in (("bill_cust_seq", "cust"), ("pjt_seq", "pjt"), ("dept_seq", "dept"), ("emp_seq", "emp")):
            fill_help(s, rows, f, k)
        total = {"bill_no": "TOTAL", **{f: sum((int(r[f] or 0) for r in rows), 0) for f in TOTALS}}
        return {"head": None, "sheets": {"list": {"rows": rows, "total": total}}}

    def jump_to_receipt(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"init": ss.init_receipt_from_bills(ctx.session, ctx.user, [int(r["bill_seq"]) for r in rows if r.get("bill_seq")])}

