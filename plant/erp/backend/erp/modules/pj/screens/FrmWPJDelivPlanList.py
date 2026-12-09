"""프로젝트납품예정내역조회 (ERP 02 5.8절 S46) — 조회 화면. 납품품목을 보고 거래명세서로 넘긴다.

- 대상: 매출인식기준이 납품기준(또는 예산투입진행률+납품기준)인 **확정** 프로젝트의 납품품목 가운데 매출대상외가 아닌 행. 완료·중단 프로젝트와 납품완료(잔량 0) 행은
  조건을 켜야 나온다. 현재 차수만, 권한 있는 프로젝트(8.3절)만 나온다.
- 기납품수량은 출고한 거래명세서 + 매출대상외출고의 누계(`pj_deliv_item.deliv_qty`), 잔량 = 납품수량 − 기납품수량.
- Jump [프로젝트거래명세서](새 문서): 고른 행의 잔량이 수량이 된다. **내외구분이 다른 행을 함께 고르면 막고, 같은 매출처·통화끼리만** 한 거래명세서로 넘긴다
  (거래명세서매출시점이 다른 행도 막는다). 납품지연사유 등록(2차)과 프로젝트구매요청입력(상품 구매, 03의 2차)은 만들지 않았다.
- 조건 `납품거래처`는 납품품목에 따로 거래처가 없어 프로젝트의 매출처(계약거래처)와 같은 것으로 본다 [자체].
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from ...da.models import DaItem
from .. import project_services as ps
from .. import sales_services as ss
from ..models import PjDelivItem

COND = [
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
    F("type_seq", "프로젝트유형", "help", help="pj_type"),
    F("pjt_seq", "프로젝트", "help", help="pjt"),
    F("pjt_no", "프로젝트번호"),
    F("cust_seq", "계약거래처", "help", help="cust"),
    F("resp_emp_seq", "책임자", "help", help="emp"),
    F("resp_dept_seq", "책임부서", "help", help="dept"),
    F("deliv_cust_seq", "납품거래처", "help", help="cust"),
    F("deliv_date_from", "납품예정일(시작)", "date", required=True, default="this_month"),
    F("deliv_date_to", "납품예정일(끝)", "date", required=True, default="this_month"),
    F("dom_exp_cd", "내외구분", "code", major="1103"),
    F("item_name", "납품품목"),
    F("item_no", "납품품번"),
    F("inspect_date_from", "검수예정일(시작)", "date"),
    F("inspect_date_to", "검수예정일(끝)", "date"),
    F("incl_done", "완료프로젝트 포함", "check"),
    F("incl_stop", "중단프로젝트 포함", "check"),
    F("incl_complete", "납품완료 포함", "check"),
]
COLS = [
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True, width=140),
    F("bill_basis_cd", "청구기준", "code", major="7002", readonly=True, width=90),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("cust_seq", "계약거래처", "help", help="cust", readonly=True, width=130),
    F("curr_cd", "통화", readonly=True, width=50),
    F("exch_rate", "환율", "price", readonly=True, width=70),
    F("dom_exp_cd", "내외구분", "code", major="1103", readonly=True, width=70),
    F("asset_seq", "품목자산분류", "help", help="item_asset", readonly=True, width=110),
    F("unit_seq", "호기번호", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "납품품명", "help", help="item", readonly=True, width=180),
    F("item_no", "납품품번", readonly=True, width=120),
    F("spec", "납품규격", readonly=True, width=120),
    F("qty_unit_seq", "납품단위", "help", help="unit", readonly=True, width=70),
    F("qty", "납품수량", "qty", readonly=True, width=90),
    F("deliv_qty", "기납품수량", "qty", readonly=True, width=90),
    F("remain_qty", "잔량", "qty", readonly=True, width=90),
    F("krw_price", "납품원화단가", "price", readonly=True, amount=True, width=100),
    F("krw_amt", "납품원화금액", "amount", readonly=True, amount=True, width=110),
    F("deliv_plan_date", "납품예정일", "date", readonly=True, width=90),
    F("progress_cd", "진행상태", "code", major="1019", readonly=True, width=80),
    F("serl", "순번", "int", hidden=True),
]
PROJECT_COND = ("biz_unit_seq", "type_seq", "cust_seq", "resp_emp_seq", "resp_dept_seq", "dom_exp_cd", "pjt_no")


@screen("FrmWPJDelivPlanList")
class DelivPlanListScreen(Screen):
    name = "프로젝트납품예정내역조회"
    kind = "조회"
    cond = COND
    sheets = [Sheet(id="list", label="납품품목", key=["pjt_seq", "serl"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    jumps = [Jump(id="to_invoice", label="프로젝트거래명세서", target="FrmWPJInvoice", **{"from": "list"})]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        statuses = ["확정"] + (["완료"] if cond.get("incl_done") else []) + (["중단"] if cond.get("incl_stop") else [])
        base = {k: cond[k] for k in PROJECT_COND if cond.get(k)}
        if cond.get("deliv_cust_seq"):
            base["cust_seq"] = cond["deliv_cust_seq"]
        projects = [p for p in ps.filter_projects(s, ctx.user, base, statuses=tuple(statuses)) if ss.is_deliv_project(s, p)]
        if cond.get("pjt_seq"):
            projects = [p for p in projects if p.pjt_seq == int(cond["pjt_seq"])]
        rows: list[dict] = []
        for p in projects:
            for d in s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == p.pjt_seq, PjDelivItem.rev == p.rev).order_by(PjDelivItem.serl)):
                if d.non_sales_yn:
                    continue
                if cond.get("deliv_date_from") and (d.deliv_plan_date is None or d.deliv_plan_date < cond["deliv_date_from"]):
                    continue
                if cond.get("deliv_date_to") and (d.deliv_plan_date is None or d.deliv_plan_date > cond["deliv_date_to"]):
                    continue
                if cond.get("inspect_date_from") and (d.inspect_plan_date is None or d.inspect_plan_date < cond["inspect_date_from"]):
                    continue
                if cond.get("inspect_date_to") and (d.inspect_plan_date is None or d.inspect_plan_date > cond["inspect_date_to"]):
                    continue
                it = s.get(DaItem, d.item_seq) if d.item_seq else None
                if cond.get("item_name") and (it is None or cond["item_name"].strip() not in (it.item_name or "")):
                    continue
                if cond.get("item_no") and (it is None or not (it.item_no or "").startswith(cond["item_no"].strip())):
                    continue
                remain = Decimal(str(d.qty or 0)) - Decimal(str(d.deliv_qty or 0))
                if remain <= 0 and not cond.get("incl_complete"):
                    continue
                rows.append({
                    "type_seq": p.type_seq, "bill_basis_cd": p.bill_basis_cd, "pjt_seq": p.pjt_seq, "cust_seq": p.cust_seq, "curr_cd": p.curr_cd,
                    "exch_rate": p.exch_rate, "dom_exp_cd": p.dom_exp_cd, "asset_seq": it.asset_seq if it else None, "unit_seq": d.unit_seq,
                    "item_seq": d.item_seq, "spec": d.spec or (it.spec if it else None), "qty_unit_seq": d.qty_unit_seq, "qty": d.qty,
                    "deliv_qty": d.deliv_qty or Decimal(0), "remain_qty": remain, "krw_price": d.krw_price, "krw_amt": d.krw_amt,
                    "deliv_plan_date": d.deliv_plan_date, "progress_cd": d.progress_cd, "serl": d.serl})
        rows.sort(key=lambda r: (r["deliv_plan_date"] or date.max, r["pjt_seq"], r["serl"]))
        for f, k in (("type_seq", "pj_type"), ("pjt_seq", "pjt"), ("cust_seq", "cust"), ("asset_seq", "item_asset"), ("unit_seq", "pj_unit"),
                     ("item_seq", "item"), ("qty_unit_seq", "unit")):
            fill_help(s, rows, f, k)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_invoice(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"init": ss.init_invoice_from_deliv(ctx.session, ctx.user, rows)}

