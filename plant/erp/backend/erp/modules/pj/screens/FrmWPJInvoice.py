"""프로젝트거래명세서 (ERP 02 5.8절 S47, 4.4·7.9·7.10절, 9절 IF-PMS-09) — 머리 + 명세 시트.

- 행은 프로젝트납품예정내역조회(S46)의 Jump로만 만든다(원천 `PJDELV` = 프로젝트, 납품품목 순번). 프로젝트·호기·품목·판매단위는 원천 납품품목에서 서버가 정한다
  (판매단위는 납품단위와 같아야 하고 수량은 그 단위다) [자체]. 확정된 프로젝트만, 프로젝트마감·영업매출마감 달은 막는다. 거래처는 프로젝트 매출처,
  통화는 프로젝트 통화와 같아야 하고 내외구분(`Local구분`, 코드 1103)·매출시점이 다른 행을 한 문서에 섞을 수 없다. 수량은 납품품목 잔량(다른 거래명세서가 쥔 수량 포함)을 넘을 수 없다(7.10절).
- [출고/취소] 한 버튼이 출고 ↔ 출고취소를 오간다. 출고: 04 수불 기록(`판매출고`, 원천 `SLINV`), 납품품목 기납품수량·진행상태, 호기 납품(`pj_unit`), IF-PMS-09(출고),
  행의 호기마다 04 미결 부적합을 물어 **경고만** 한다(규칙 8, 저장 때와 출고 때. 화면 틀에 확인 창이 없어 메시지로 알린다). 취소: 세금계산서가 걸렸거나 출고매출 전표가 있으면 막는다(규칙 5·6).
- 출고한 거래명세서는 수불·납품 실적이 걸려 있어 출고취소 뒤에야 고치거나 지울 수 있다 [자체]. 세금계산서가 걸린 것은 고칠 수 없다(규칙 5).
- 매출시점은 프로젝트유형의 거래명세서매출시점이다(회색). `출고매출`이면 [매출전표처리](전표유형 출고매출), `세금계산서매출`이면 세금계산서(매출)에서 매출을 잡는다(규칙 4).
- [여신조회]는 05 거래처별채권채무잔액조회로 가는 Jump다. 여신한도는 만들지 않아 `over_credit_yn`은 늘 0이다(규칙 7). 만들지 않은 것: 출력 [거래명세서]·[프로젝트거래명세표].
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code, code_name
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
from ..models import SlPjtInvoice, SlPjtInvoiceRow
from .FrmWPJProject import CCY_OPTIONS

HEAD = [
    F("inv_seq", "거래명세서", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("inv_date", "거래명세서일", "date", required=True, default="today"),
    F("inv_no", "거래명세서번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("local_cd", "Local구분", "code", major="1103", required=True),
    F("is_shipped", "출고확인", "check", readonly=True),
    F("cust_seq", "거래처", "help", help="cust", required=True),
    F("cust_cd", "거래처번호", readonly=True),
    F("emp_seq", "담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("dept_seq", "부서", "help", help="dept", required=True, default="my_dept"),
    F("out_kind_cd", "출고구분", "code", major="4001", required=True),
    F("consign_cd", "위탁구분", "code", major="4002"),
    F("sales_point_cd", "매출시점", "code", major="7006", readonly=True),
    F("over_credit_yn", "여신초과", "check", readonly=True),
    F("over_disc_yn", "할인초과", "check", readonly=True),
    F("curr_cd", "통화", "select", options=CCY_OPTIONS, required=True, default="KRW"),
    F("exch_rate", "환율", "price", default="1"),
    F("sales_amt", "판매가액계", "price", readonly=True, amount=True),
    F("vat_amt", "부가세계", "price", readonly=True, amount=True),
    F("total_amt", "총액", "price", readonly=True, amount=True),
    F("krw_sales_amt", "원화판매가액계", "amount", readonly=True, amount=True),
    F("krw_vat_amt", "원화부가세계", "amount", readonly=True, amount=True),
    F("krw_total_amt", "원화총액", "amount", readonly=True, amount=True),
    F("vat_account_seq", "부가세계정", "help", help="account", readonly=True),
    F("ar_account_seq", "채권계정", "help", help="account", readonly=True),
    F("slip_no", "전표번호", readonly=True),
    F("note", "비고", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("inv_seq", "거래명세서", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기번호", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("sale_unit_seq", "판매단위", "help", help="unit", readonly=True, width=70),
    F("std_price", "판매기준가", "price", readonly=True, amount=True, width=100),
    F("price", "판매단가", "price", amount=True, width=100),
    F("qty", "수량", "qty", required=True, width=90),
    F("vat_incl_yn", "부가세포함", "check", width=70),
    F("amt", "판매금액", "price", readonly=True, amount=True, width=100),
    F("vat_amt", "부가세액", "price", readonly=True, amount=True, width=90),
    F("total_amt", "판매금액계", "price", readonly=True, amount=True, width=100),
    F("krw_amt", "원화판매금액", "amount", readonly=True, amount=True, width=100),
    F("krw_vat_amt", "원화부가세액", "amount", readonly=True, amount=True, width=90),
    F("krw_total_amt", "원화판매금액계", "amount", readonly=True, amount=True, width=100),
    F("base_unit_seq", "기준단위", "help", help="unit", readonly=True, width=70),
    F("wh_seq", "창고", "help", help="wh", required=True, width=110),
    F("billed_qty", "세금계산서수량", "qty", readonly=True, width=90),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
HEAD_SUMS = ("sales_amt", "vat_amt", "total_amt", "krw_sales_amt", "krw_vat_amt", "krw_total_amt")


@screen("FrmWPJInvoice")
class InvoiceScreen(Screen):
    name = "프로젝트거래명세서"
    kind = "입력"
    cond = [F("inv_no", "거래명세서번호")]
    head = Head(key=["inv_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="거래명세서 명세", key=["inv_seq", "serl"], columns=ITEM_COLS)]  # 행은 납품예정에서 채워 넣는다(A 행). 공용 틀이 row_add=False를 강제하므로 플래그를 실제 동작에 맞춘다
    actions = [
        Action(id="ship", label="출고/취소", need="rw", scope="doc", ask="출고 처리하거나(출고확인 꺼짐) 출고를 취소합니다(출고확인 켜짐). 진행하시겠습니까?"),
        Action(id="slip", label="매출전표처리", need="rw", scope="doc"),
        Action(id="slip_cancel", label="전표취소", need="rw", scope="doc", ask="이 거래명세서의 출고매출 전표를 지우시겠습니까?"),
    ]
    jumps = [
        Jump(id="to_tax_bill", label="프로젝트세금계산서입력(매출)", target="FrmWPJTaxBillSales", **{"from": "head"}),
        Jump(id="credit", label="여신조회", target="FrmWACCustBal", **{"from": "head"}),
        Jump(id="to_stock", label="현재고", target="FrmWLGStock", **{"from": "items"}),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("inv_seq"):
            o = s.get(SlPjtInvoice, int(key["inv_seq"]))
        else:
            q = select(SlPjtInvoice).order_by(SlPjtInvoice.inv_date.desc(), SlPjtInvoice.inv_seq.desc())
            if cond.get("inv_no"):
                q = q.where(SlPjtInvoice.inv_no == cond["inv_no"].strip())
            o = next((x for x in s.scalars(q.limit(200)) if ss.can_open(ss.assert_invoice_access, s, ctx.user, x.inv_seq)), None)
        if o is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        ss.assert_invoice_access(s, ctx.user, o.inv_seq)  # 권한 없는 프로젝트의 행이 하나라도 있으면 머리(총액)도 막는다
        head = {f.name: getattr(o, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("cust_seq", "cust"),
                     ("vat_account_seq", "account"), ("ar_account_seq", "account")):
            fill_help(s, [head], f, k)
        q = select(SlPjtInvoiceRow).where(SlPjtInvoiceRow.inv_seq == o.inv_seq).order_by(SlPjtInvoiceRow.serl)
        if (vis := ms.project_visible(s, ctx.user, SlPjtInvoiceRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        ms.decorate_rows(s, rows)
        fill_help(s, rows, "sale_unit_seq", "unit")
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = [dict(r) for r in sheets.get("items", [])]
        if not ctx.auth.can_amount:
            for r in rows:
                r.pop("price", None)
        is_new = not head.get("inv_seq")
        o = SlPjtInvoice() if is_new else s.get(SlPjtInvoice, int(head["inv_seq"]))
        if o is None:
            raise NotFound("거래명세서가 없습니다. 다시 조회하십시오.")
        if not is_new:
            ss.assert_invoice_access(s, ctx.user, o.inv_seq)
        check_updated_at(o, head.get("updated_at"))
        if not is_new and (why := ss.invoice_edit_reason(s, o)):
            raise Conflict(why)
        old_date = None if is_new else o.inv_date
        apply(o, head, HEAD, is_new=is_new)
        errs = Errors()
        if ss.money_ctx(s, o.curr_cd, o.exch_rate)[1]:
            o.exch_rate = Decimal(1)
        elif not o.exch_rate or Decimal(o.exch_rate) <= 0:
            errs.add("head", None, "exch_rate", "원화가 아닌 통화는 환율이 필요합니다.")
        errs.raise_if_any()
        ss.assert_sales_open(s, old_date, o.biz_unit_seq)  # 영업매출마감(S47 규칙 5)
        ss.assert_sales_open(s, o.inv_date, o.biz_unit_seq)
        if is_new:
            no = next_no("SL_PJT_INV", o.inv_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("inv_no") or "").strip()
                if not no:
                    errs.add("head", None, "inv_no", "거래명세서번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(SlPjtInvoice).where(SlPjtInvoice.inv_no == no)).first():
                    errs.add("head", None, "inv_no", f"거래명세서번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            o.inv_no = no
            o.is_shipped = False
            o.over_credit_yn = o.over_disc_yn = False  # 여신한도를 만들지 않는다(규칙 7)
            s.add(o)
        s.flush()
        acct = ss.default_accounts(s, o.biz_unit_seq)
        o.vat_account_seq, o.ar_account_seq = acct["vat"], acct["ar"]
        rate, base = ss.money_ctx(s, o.curr_cd, o.exch_rate)

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, o, row, i, errs)

        def after_apply(obj: SlPjtInvoiceRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                p, d = ss.project_and_deliv(s, int(row["from_seq"]), int(row["from_serl"]))
                obj.from_kind, obj.from_seq, obj.from_serl = ss.FROM_DELIV, p.pjt_seq, d.serl
                obj.pjt_seq, obj.unit_seq, obj.item_seq, obj.sale_unit_seq = p.pjt_seq, d.unit_seq, d.item_seq, d.qty_unit_seq
                obj.std_price = d.price
                if obj.price is None:
                    obj.price = d.price
                obj.billed_qty = Decimal(0)
            it = s.get(DaItem, obj.item_seq)
            obj.base_unit_seq = it.base_unit_seq
            obj.base_qty = convert_to_base(s, obj.item_seq, obj.sale_unit_seq, obj.qty)
            for k, v in ss.calc_values(s, obj.item_seq, obj.qty, obj.price, rate=rate, is_base=base, vat_incl=bool(obj.vat_incl_yn)).items():
                if k != "vat_rate":
                    setattr(obj, k, v)

        save_rows(s, SlPjtInvoiceRow, rows, parent={"inv_seq": o.inv_seq}, fields=ITEM_COLS, block="items", validate=validate,
                  after_apply=after_apply)
        s.flush()
        now = ss.invoice_rows(s, o.inv_seq)
        self._finish(ctx, o, now, errs)
        msg = f"저장했습니다. 거래명세서번호 {o.inv_no}"
        notes = ss.open_ncr_notes(s, [r.unit_seq for r in now])
        if notes:
            msg += " " + " / ".join(notes) + " 그래도 저장했습니다."
        return {"key": {"inv_seq": o.inv_seq}, "message": msg}

    def _validate_row(self, ctx: ScreenContext, o: SlPjtInvoice, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        if row.get("qty") is not None and Decimal(row["qty"]) <= 0:
            errs.add("items", i, "qty", "수량은 0보다 커야 합니다.")
        if row.get("price") is not None and Decimal(row["price"]) < 0:
            errs.add("items", i, "price", "판매단가는 0 이상입니다.")
        if state == "A":
            if row.get("from_kind") != ss.FROM_DELIV or not row.get("from_seq") or not row.get("from_serl"):
                errs.add("items", i, "from_kind", "거래명세서의 행은 프로젝트납품예정내역조회에서 넘어온 납품품목이어야 합니다.")
                return
            key = (int(row["from_seq"]), int(row["from_serl"]))
        else:
            old = s.get(SlPjtInvoiceRow, (o.inv_seq, row.get("serl")))
            if old is None:
                return  # `save_rows`가 없는 행으로 알린다
            key = (old.from_seq, old.from_serl)
        try:
            p, d = ss.project_and_deliv(s, *key)
        except NotFound as e:
            errs.add("items", i, "from_serl", e.message)
            return
        if not ss.is_deliv_project(s, p) or d.non_sales_yn:
            errs.add("items", i, "from_serl", "매출인식기준이 납품기준이 아니거나 매출대상외인 납품품목입니다.")
            return
        try:  # 확정된 프로젝트만, 프로젝트마감·권한·호기 검사(개요 4.4절, 7.10절)
            pj.validate_project_ref(s, p.pjt_seq, unit_seq=d.unit_seq, user=ctx.user, ref_date=o.inv_date, new_input=state == "A",
                                    check_close=True)
        except (Forbidden, Conflict):
            raise  # 권한(403)·확정 전·마감(409)은 행 오류가 아니라 문서를 거절하는 오류다
        except AppError as e:
            errs.add("items", i, "pjt_seq", e.message)
            return
        if p.cust_seq != o.cust_seq:
            errs.add("items", i, "pjt_seq", "프로젝트의 매출처가 거래명세서의 거래처와 다릅니다. 같은 매출처끼리만 한 거래명세서로 만듭니다.")
        if p.curr_cd != o.curr_cd:
            errs.add("items", i, "pjt_seq", f"프로젝트의 통화({p.curr_cd})가 거래명세서의 통화({o.curr_cd})와 다릅니다.")
        if p.dom_exp_cd != o.local_cd:
            errs.add("items", i, "pjt_seq", "프로젝트의 내외구분이 거래명세서의 Local구분과 다릅니다.")
        if row.get("qty") is not None:
            left = ss.deliv_remain(s, p.pjt_seq, d.serl, exclude_inv=o.inv_seq)
            if Decimal(row["qty"]) > left:
                errs.add("items", i, "qty", f"수량이 납품품목의 잔량({left.normalize():f})을 넘습니다.")  # 7.10절

    def _finish(self, ctx: ScreenContext, o: SlPjtInvoice, now: list[SlPjtInvoiceRow], errs: Errors) -> None:
        """저장한 행 전체에 대한 검사(같은 납품품목을 두 행에 나눈 합·매출시점)와 머리 합계."""
        s = ctx.session
        per: dict[tuple, Decimal] = {}
        points = set()
        if not now:
            errs.add("items", None, "qty", "거래명세서에 행이 없습니다. 프로젝트납품예정내역조회에서 납품품목을 넘기십시오.")
        for r in now:
            per[(r.from_seq, r.from_serl)] = per.get((r.from_seq, r.from_serl), Decimal(0)) + Decimal(str(r.qty or 0))
            p = pj.current_project(s, r.pjt_seq) if r.pjt_seq else None
            if p is not None:
                points.add(ss.sales_point_name(s, p))
                # 머리를 고쳐 이미 저장한 행과 어긋나지 않게 한다(같은 매출처·통화·내외구분)
                for f, mine, theirs in (("cust_seq", o.cust_seq, p.cust_seq), ("curr_cd", o.curr_cd, p.curr_cd), ("local_cd", o.local_cd, p.dom_exp_cd)):
                    if mine != theirs:
                        errs.add("head", None, f, "머리의 거래처·통화·Local구분이 행의 프로젝트와 다릅니다.")
        for (pjt, serl), qty in per.items():
            if qty > ss.deliv_remain(s, pjt, serl, exclude_inv=o.inv_seq):
                errs.add("items", None, "qty", "같은 납품품목의 수량 합이 납품품목의 잔량을 넘습니다.")  # 7.10절
        if len(points) > 1:
            errs.add("head", None, "sales_point_cd", "거래명세서매출시점이 다른 프로젝트를 한 거래명세서에 섞을 수 없습니다.")
        errs.raise_if_any()
        if points:
            o.sales_point_cd = code("7006", next(iter(points)), session=s) if next(iter(points)) else None
        for f, src in zip(HEAD_SUMS, ("amt", "vat_amt", "total_amt", "krw_amt", "krw_vat_amt", "krw_total_amt")):
            tot = sum((Decimal(str(getattr(r, src) or 0)) for r in now), Decimal(0))
            setattr(o, f, int(tot) if f.startswith("krw") else tot)
        s.flush()

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        o = s.get(SlPjtInvoice, int(key["inv_seq"]))
        if o is None:
            raise NotFound("거래명세서가 없습니다.")
        ss.assert_invoice_access(s, ctx.user, o.inv_seq)
        if why := ss.invoice_edit_reason(s, o):
            raise Conflict(why)
        ss.assert_sales_open(s, o.inv_date, o.biz_unit_seq)
        for r in ss.invoice_rows(s, o.inv_seq):
            s.delete(r)
        s.flush()
        s.delete(o)
        s.flush()
        return {"message": f"거래명세서 {o.inv_no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ 처리
    def _doc(self, ctx: ScreenContext, key: dict | None) -> SlPjtInvoice:
        if not key or not key.get("inv_seq"):
            raise Invalid("거래명세서를 먼저 저장하십시오.")
        o = ctx.session.get(SlPjtInvoice, int(key["inv_seq"]))
        if o is None:
            raise NotFound("거래명세서가 없습니다. 다시 조회하십시오.")
        ss.assert_invoice_access(ctx.session, ctx.user, o.inv_seq)
        return o

    def action_ship(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        o = self._doc(ctx, key)
        if o.is_shipped:
            ss.cancel_ship_invoice(s, o, ctx.user)
            return {"message": f"거래명세서 {o.inv_no}의 출고를 취소했습니다."}
        notes = ss.ship_invoice(s, o, ctx.user)
        msg = f"거래명세서 {o.inv_no}을(를) 출고 처리했습니다."
        if notes:
            msg += " " + " / ".join(notes) + " 그래도 출고했습니다."
        return {"message": msg}

    def action_slip(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        o = self._doc(ctx, key)
        if not o.is_shipped:
            raise Conflict("출고 처리된 거래명세서만 매출전표를 만들 수 있습니다. [출고/취소]를 먼저 하십시오.")
        if code_name(o.sales_point_cd, session=s) != ss.SALES_POINT_INV:
            raise Conflict("거래명세서매출시점이 세금계산서매출인 거래명세서는 세금계산서(매출)에서 매출을 잡습니다.")
        return ss.open_slip_window(s, ctx.user, ss.build_invoice_request(s, o.inv_seq), o)

    def action_slip_cancel(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        o = self._doc(ctx, key)
        no = ss.cancel_slip(ctx.session, ctx.user, o, ss.ORIGIN_INV, o.inv_seq)
        return {"message": f"전표 {no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ Jump
    def jump_to_tax_bill(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("inv_seq"):
            raise Invalid("거래명세서를 먼저 저장하십시오.")
        return {"init": ss.init_bill_from_invoice(ctx.session, ctx.user, int(r["inv_seq"]))}

    def jump_credit(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        if not r.get("cust_seq"):
            raise Invalid("거래처를 먼저 정하십시오.")
        return {"cond": {"cust_seq": r["cust_seq"]}}  # 05 5.22: 거래처(+기준일 = 거래명세서일)로 연다

    def jump_to_stock(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"cond": {k: r[k] for k in ("item_seq", "pjt_seq", "wh_seq") if r.get(k)}}

