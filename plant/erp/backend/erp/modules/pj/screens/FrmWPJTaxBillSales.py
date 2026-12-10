"""프로젝트세금계산서입력(매출) (ERP 02 5.8절 S48, 7.9·7.10절, 9절) — 머리 + 매출내역 시트. 매출과 청구가 동시에 일어난다.

- 행은 거래명세서(S47)의 Jump로 넘어온 **출고 처리된 거래명세서 행**(원천 `SLINV`)뿐이고, 거래명세서매출시점이 `세금계산서매출`인 거래명세서만 가져온다. 수량은 거래명세서 행의
  아직 청구하지 않은 수량 이하로 줄일 수 있다(부분 청구). 단가·품목·호기·판매단위는 거래명세서 행 그대로다. 저장·삭제할 때 거래명세서 행의 `billed_qty`를 다시 센다.
- 세금계산서일은 거래명세서일보다 앞설 수 없다. 통화는 거래명세서와 같아야 하고, 수금처 기본값은 거래처(프로젝트 매출처)이며 바꿀 수 있다. 공급사업자번호 기본값은 로그인 사용자 부서의 사업자번호다.
  확정된 프로젝트만, 프로젝트마감·영업매출마감 달은 막는다. 증빙은 세금계산서종류의 기본 증빙이 기본값이다.
- 상대계정(외상매출금)·부가세계정(부가세예수금)·매출계정은 05 자동전표계정설정이 전표에서 정하는 값이라 서버가 채우고 고치지 못하게 했다(회색) [자체].
- [전표처리]는 전표유형 `세금계산서매출`(원천 `SLTAXBILL`)의 전표입력(자동전표) 창을 연다. 자동전표환경설정의 `세금계산서 전표번호 생성 여부`가 `아니오`면 전표번호가 생기지 않으므로
  05의 자동전표환경설정을 확인하라고 알린다(S48 규칙). [전표취소]는 05 `delete_auto_slip`(승인된 전표는 승인취소가 먼저). 전표가 있거나 입금이 배분된 세금계산서는 고치거나 지울 수 없다.
- 만들지 않은 것: 출력 [세금계산서].
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select

from plant_common.codes import code_name
from plant_common.errors import AppError, Conflict, Forbidden, Errors, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from erp.lookups import fill_help

from ...da.models import DaItem
from ...da.services import convert_to_base
from .. import matout_services as ms
from .. import sales_services as ss
from .. import services as pj
from ..models import SlPjtInvoice, SlPjtInvoiceRow, SlPjtTaxBill, SlPjtTaxBillRow
from .FrmWPJProject import CCY_OPTIONS

TYPE_OPTIONS = [{"value": "영수", "label": "영수"}, {"value": "청구", "label": "청구"}]
HEAD = [
    F("bill_seq", "세금계산서", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("bill_date", "세금계산서일", "date", required=True, default="today"),
    F("bill_no", "세금계산서번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("local_cd", "Local구분", "code", major="1103", required=True),
    F("bill_cust_seq", "수금처", "help", help="cust", required=True),
    F("bill_type_cd", "세금계산서종류", "code", major="3006", required=True),
    F("sales_kind_cd", "매출구분", "code", major="3008", required=True),
    F("collect_plan_date", "수금예정일", "date"),
    F("emp_seq", "담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("dept_seq", "부서", "help", help="dept", required=True, default="my_dept"),
    F("supplier_biz_no", "공급사업자번호"),
    F("receipt_type", "세금계산서유형", "select", options=TYPE_OPTIONS),
    F("evid_cd", "증빙", "code", major="3007"),
    F("book_no", "권"),
    F("book_seq", "호"),
    F("curr_cd", "통화", "select", options=CCY_OPTIONS, required=True, default="KRW"),
    F("exch_rate", "환율", "price", default="1"),
    F("sales_amt", "판매가액계", "price", readonly=True, amount=True),
    F("vat_amt", "부가세계", "price", readonly=True, amount=True),
    F("total_amt", "총액", "price", readonly=True, amount=True),
    F("krw_sales_amt", "원화판매가액계", "amount", readonly=True, amount=True),
    F("krw_vat_amt", "원화부가세계", "amount", readonly=True, amount=True),
    F("krw_total_amt", "원화총액", "amount", readonly=True, amount=True),
    F("contra_account_seq", "상대계정", "help", help="account", readonly=True),
    F("vat_account_seq", "부가세계정", "help", help="account", readonly=True),
    F("received_amt", "누계입금액", "amount", readonly=True, amount=True),
    F("slip_no", "전표번호", readonly=True),
    F("note", "비고", "textarea", width=6),
    F("print_date_yn", "일자인쇄", "check"),
    F("print_supplier_yn", "공급자인쇄", "check"),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("bill_seq", "세금계산서", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기번호", "help", help="pj_unit", readonly=True, width=130),
    F("inv_date", "거래명세서일", "date", readonly=True, width=90),
    F("inv_no", "거래명세서번호", readonly=True, width=120),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("sale_unit_seq", "판매단위", "help", help="unit", readonly=True, width=70),
    F("base_unit_seq", "기준단위", "help", help="unit", readonly=True, width=70),
    F("std_price", "판매기준가", "price", readonly=True, amount=True, width=100),
    F("price", "판매단가", "price", readonly=True, amount=True, width=100),
    F("qty", "수량", "qty", required=True, width=90),
    F("vat_rate", "부가세율", "rate", readonly=True, width=70),
    F("vat_incl_yn", "부가세포함", "check", readonly=True, width=70),
    F("amt", "판매금액", "price", readonly=True, amount=True, width=100),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=90),
    F("total_amt", "판매금액계", "price", readonly=True, amount=True, width=100),
    F("krw_amt", "원화판매금액", "amount", readonly=True, amount=True, width=100),
    F("krw_vat_amt", "원화부가세", "amount", readonly=True, amount=True, width=90),
    F("sales_account_seq", "매출계정", "help", help="account", readonly=True, width=120),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
SUMS = (("sales_amt", "amt"), ("vat_amt", "vat_amt"), ("total_amt", "total_amt"), ("krw_sales_amt", "krw_amt"),
        ("krw_vat_amt", "krw_vat_amt"))
KIND = "매출"


def _others(s, inv_seq: int, serl: int, bill_seq: int | None) -> Decimal:
    """같은 거래명세서 행을 원천으로 한 다른 세금계산서의 수량 합."""
    q = select(func.coalesce(func.sum(SlPjtTaxBillRow.qty), 0)).where(
        SlPjtTaxBillRow.from_kind == ss.FROM_INV, SlPjtTaxBillRow.from_seq == inv_seq, SlPjtTaxBillRow.from_serl == serl)
    if bill_seq:
        q = q.where(SlPjtTaxBillRow.bill_seq != bill_seq)
    return ss.dec(s.scalar(q))


@screen("FrmWPJTaxBillSales")
class TaxBillSalesScreen(Screen):
    name = "프로젝트세금계산서입력(매출)"
    kind = "입력"
    cond = [F("bill_no", "세금계산서번호")]
    head = Head(key=["bill_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="매출내역", key=["bill_seq", "serl"], columns=ITEM_COLS)]  # 행은 매출 명세에서 채워 넣는다(A 행). 공용 틀이 row_add=False를 강제하므로 플래그를 실제 동작에 맞춘다
    actions = [
        Action(id="slip", label="전표처리", need="rw", scope="doc"),
        Action(id="slip_cancel", label="전표취소", need="rw", scope="doc", ask="이 세금계산서의 전표를 지우시겠습니까?"),
    ]
    jumps = [Jump(id="to_receipt", label="프로젝트입금입력", target="FrmWPJReceipt", **{"from": "head"})]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("bill_seq"):
            o = s.get(SlPjtTaxBill, int(key["bill_seq"]))
        else:
            q = select(SlPjtTaxBill).where(SlPjtTaxBill.bill_kind == KIND).order_by(SlPjtTaxBill.bill_date.desc(), SlPjtTaxBill.bill_seq.desc())
            if cond.get("bill_no"):
                q = q.where(SlPjtTaxBill.bill_no == cond["bill_no"].strip())
            o = next((x for x in s.scalars(q.limit(200)) if ss.can_open(ss.assert_bill_access, s, ctx.user, x.bill_seq)), None)
        if o is None or o.bill_kind != KIND:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        ss.assert_bill_access(s, ctx.user, o.bill_seq)  # 권한 없는 프로젝트의 행이 하나라도 있으면 머리(총액)도 막는다
        head = {f.name: getattr(o, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("bill_cust_seq", "cust"),
                     ("contra_account_seq", "account"), ("vat_account_seq", "account")):
            fill_help(s, [head], f, k)
        q = select(SlPjtTaxBillRow).where(SlPjtTaxBillRow.bill_seq == o.bill_seq).order_by(SlPjtTaxBillRow.serl)
        if (vis := ms.project_visible(s, ctx.user, SlPjtTaxBillRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        for r in rows:
            inv = s.get(SlPjtInvoice, r["from_seq"]) if r["from_kind"] == ss.FROM_INV and r["from_seq"] else None
            r["inv_date"], r["inv_no"] = (inv.inv_date, inv.inv_no) if inv is not None else (None, None)
        ms.decorate_rows(s, rows)
        for f, k in (("sale_unit_seq", "unit"), ("sales_account_seq", "account")):
            fill_help(s, rows, f, k)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = [dict(r) for r in sheets.get("items", [])]
        is_new = not head.get("bill_seq")
        o = SlPjtTaxBill() if is_new else s.get(SlPjtTaxBill, int(head["bill_seq"]))
        if o is None or (not is_new and o.bill_kind != KIND):
            raise NotFound("세금계산서가 없습니다. 다시 조회하십시오.")
        if not is_new:
            ss.assert_bill_access(s, ctx.user, o.bill_seq)
        check_updated_at(o, head.get("updated_at"))
        if not is_new and (why := ss.bill_edit_reason(s, o)):
            raise Conflict(why)
        old_date = None if is_new else o.bill_date
        apply(o, head, HEAD, is_new=is_new)
        errs = Errors()
        if ss.money_ctx(s, o.curr_cd, o.exch_rate)[1]:
            o.exch_rate = Decimal(1)
        elif not o.exch_rate or Decimal(o.exch_rate) <= 0:
            errs.add("head", None, "exch_rate", "원화가 아닌 통화는 환율이 필요합니다.")
        errs.raise_if_any()
        ss.assert_sales_open(s, old_date, o.biz_unit_seq)  # 영업매출마감
        ss.assert_sales_open(s, o.bill_date, o.biz_unit_seq)
        if is_new:
            no = next_no("SL_PJT_TAX", o.bill_date, session=s)
            if no is None:
                no = (head.get("bill_no") or "").strip()
                if not no:
                    errs.add("head", None, "bill_no", "세금계산서번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(SlPjtTaxBill).where(SlPjtTaxBill.bill_no == no)).first():
                    errs.add("head", None, "bill_no", f"세금계산서번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            o.bill_no = no
            o.bill_kind = KIND
            o.received_amt = 0
            s.add(o)
        s.flush()
        acct = ss.default_accounts(s, o.biz_unit_seq)
        o.contra_account_seq, o.vat_account_seq = acct["ar"], acct["vat"]
        o.supplier_biz_no = (o.supplier_biz_no or "").strip() or ss.user_biz_reg_no(s, ctx.user)
        o.evid_cd = o.evid_cd or ss.default_evidence(s, o.bill_type_cd)
        rate, base = ss.money_ctx(s, o.curr_cd, o.exch_rate)
        touched: set[tuple[int, int]] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, o, row, i, errs)

        def before_delete(obj: SlPjtTaxBillRow, i: int) -> None:
            touched.add((obj.from_seq, obj.from_serl))

        def after_apply(obj: SlPjtTaxBillRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                src = s.get(SlPjtInvoiceRow, (int(row["from_seq"]), int(row["from_serl"])))
                obj.from_kind, obj.from_seq, obj.from_serl = ss.FROM_INV, src.inv_seq, src.serl
                obj.pjt_seq, obj.unit_seq, obj.item_seq = src.pjt_seq, src.unit_seq, src.item_seq
                obj.sale_unit_seq, obj.base_unit_seq, obj.std_price, obj.price = src.sale_unit_seq, src.base_unit_seq, src.std_price, src.price
                obj.vat_incl_yn = bool(src.vat_incl_yn)
                obj.sales_account_seq = ss.sales_account_of(s, s.get(DaItem, src.item_seq))
            touched.add((obj.from_seq, obj.from_serl))
            obj.base_qty = convert_to_base(s, obj.item_seq, obj.sale_unit_seq, obj.qty)
            vals = ss.calc_values(s, obj.item_seq, obj.qty, obj.price, rate=rate, is_base=base, vat_incl=bool(obj.vat_incl_yn))
            for k, v in vals.items():
                if k in SlPjtTaxBillRow.__table__.columns:
                    setattr(obj, k, v)

        save_rows(s, SlPjtTaxBillRow, rows, parent={"bill_seq": o.bill_seq}, fields=ITEM_COLS, block="items", validate=validate,
                  before_delete=before_delete, after_apply=after_apply)
        s.flush()
        now = ss.bill_rows(s, o.bill_seq)
        if not now:
            raise Invalid("세금계산서에 매출내역이 없습니다. 거래명세서에서 [프로젝트세금계산서입력(매출)]로 넘기십시오.",
                          [])
        for r in now:  # 머리를 고쳐 이미 저장한 행과 어긋나지 않게 한다(통화, 세금계산서일 ≥ 거래명세서일)
            inv = s.get(SlPjtInvoice, r.from_seq)
            if inv is not None and inv.curr_cd != o.curr_cd:
                raise Invalid(f"거래명세서 {inv.inv_no}의 통화({inv.curr_cd})가 세금계산서의 통화({o.curr_cd})와 다릅니다.", [])
            if inv is not None and o.bill_date is not None and inv.inv_date is not None and o.bill_date < inv.inv_date:
                raise Invalid("세금계산서일은 거래명세서일보다 앞설 수 없습니다.", [])
        ss.refresh_billed(s, touched | {(r.from_seq, r.from_serl) for r in now})
        for f, src in SUMS:
            tot = sum((ss.dec(getattr(r, src)) for r in now), Decimal(0))
            setattr(o, f, int(tot) if f.startswith("krw") else tot)
        o.krw_total_amt = int(o.krw_sales_amt or 0) + int(o.krw_vat_amt or 0)
        s.flush()
        return {"key": {"bill_seq": o.bill_seq}, "message": f"저장했습니다. 세금계산서번호 {o.bill_no}"}

    def _validate_row(self, ctx: ScreenContext, o: SlPjtTaxBill, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        if row.get("qty") is not None and Decimal(row["qty"]) <= 0:
            errs.add("items", i, "qty", "수량은 0보다 커야 합니다.")
        if state == "A":
            if row.get("from_kind") != ss.FROM_INV or not row.get("from_seq") or not row.get("from_serl"):
                errs.add("items", i, "from_kind", "세금계산서(매출)의 행은 출고 처리된 거래명세서 행에서 넘어와야 합니다.")
                return
            key = (int(row["from_seq"]), int(row["from_serl"]))
        else:
            old = s.get(SlPjtTaxBillRow, (o.bill_seq, row.get("serl")))
            if old is None:
                return
            key = (old.from_seq, old.from_serl)
        src = s.get(SlPjtInvoiceRow, key)
        inv = s.get(SlPjtInvoice, key[0])
        if src is None or inv is None:
            errs.add("items", i, "from_serl", "원천 거래명세서 행이 없습니다.")
            return
        if not inv.is_shipped:
            errs.add("items", i, "from_serl", f"거래명세서 {inv.inv_no}가 출고 처리되지 않았습니다. 출고 처리된 거래명세서 행만 가져옵니다.")
        if code_name(inv.sales_point_cd, session=s) != ss.SALES_POINT_BILL:
            errs.add("items", i, "from_serl", f"거래명세서 {inv.inv_no}의 매출시점이 세금계산서매출이 아닙니다(출고매출 거래명세서의 청구는 세금계산서(청구)로 합니다).")
        if inv.curr_cd != o.curr_cd:
            errs.add("items", i, "from_serl", f"거래명세서의 통화({inv.curr_cd})가 세금계산서의 통화({o.curr_cd})와 다릅니다.")
        if o.bill_date is not None and inv.inv_date is not None and o.bill_date < inv.inv_date:
            errs.add("head", None, "bill_date", "세금계산서일은 거래명세서일보다 앞설 수 없습니다.")
        try:
            pj.validate_project_ref(s, src.pjt_seq, unit_seq=src.unit_seq, user=ctx.user, ref_date=o.bill_date, new_input=state == "A", check_close=True)
        except (Forbidden, Conflict):
            raise  # 권한(403)·확정 전·마감(409)은 행 오류가 아니라 문서를 거절하는 오류다
        except AppError as e:
            errs.add("items", i, "pjt_seq", e.message)
        if row.get("qty") is not None:
            left = ss.dec(src.qty) - _others(s, key[0], key[1], o.bill_seq)
            if Decimal(row["qty"]) > left:
                errs.add("items", i, "qty", f"수량이 거래명세서 행의 청구할 수 있는 수량({left.normalize():f})을 넘습니다.")

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        o = s.get(SlPjtTaxBill, int(key["bill_seq"]))
        if o is None or o.bill_kind != KIND:
            raise NotFound("세금계산서가 없습니다.")
        ss.assert_bill_access(s, ctx.user, o.bill_seq)
        if why := ss.bill_edit_reason(s, o):
            raise Conflict(why)
        ss.assert_sales_open(s, o.bill_date, o.biz_unit_seq)
        rows = ss.bill_rows(s, o.bill_seq)
        keys = {(r.from_seq, r.from_serl) for r in rows}
        for r in rows:
            s.delete(r)
        s.flush()
        ss.refresh_billed(s, keys)
        s.delete(o)
        s.flush()
        return {"message": f"세금계산서 {o.bill_no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ 처리
    def _doc(self, ctx: ScreenContext, key: dict | None) -> SlPjtTaxBill:
        if not key or not key.get("bill_seq"):
            raise Invalid("세금계산서를 먼저 저장하십시오.")
        o = ctx.session.get(SlPjtTaxBill, int(key["bill_seq"]))
        if o is None or o.bill_kind != KIND:
            raise NotFound("세금계산서가 없습니다. 다시 조회하십시오.")
        ss.assert_bill_access(ctx.session, ctx.user, o.bill_seq)
        return o

    def action_slip(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        o = self._doc(ctx, key)
        if not ss.slip_no_gen_on(s, o.biz_unit_seq):
            raise Conflict("자동전표환경설정의 '세금계산서 전표번호 생성 여부'가 아니오라 전표번호가 생기지 않습니다. 05의 자동전표환경설정을 확인하십시오.")
        return ss.open_slip_window(s, ctx.user, ss.build_bill_request(s, o.bill_seq), o)

    def action_slip_cancel(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        o = self._doc(ctx, key)
        no = ss.cancel_slip(ctx.session, ctx.user, o, ss.ORIGIN_BILL, o.bill_seq)
        return {"message": f"전표 {no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ Jump
    def jump_to_receipt(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("bill_seq"):
            raise Invalid("세금계산서를 먼저 저장하십시오.")
        return {"init": ss.init_receipt_from_bills(ctx.session, ctx.user, [int(r["bill_seq"])])}

