"""프로젝트입금입력 (ERP 02 5.9절 S50, 7.9·7.10절, 9절) — 머리 + 입금내역 시트 + 세금계산서내역 시트.

- 입금내역(입금 수단)의 합이 입금액이다. 세금계산서내역은 이 입금이 반제하는 세금계산서와 **금회입금액**이다: 한 입금에 여러 세금계산서·여러 프로젝트를 묶을 수 있고, 금회입금액을 줄여 부분 입금을 한다.
  [세금계산서 내역조회](조건: 세금계산서일, 프로젝트명, 프로젝트번호)가 같은 수금처·통화의 미수 세금계산서를 시트에 새 행으로 붙인다.
- **입금액과 금회입금액 합계(처리액)에 차액이 있으면 저장하지 않는다.** 금회입금액은 그 세금계산서의 미수액(다른 입금이 이미 반제한 몫을 뺀 것)을 넘을 수 없다(7.10절). 수금처는
  세금계산서의 수금처와 같고 통화도 같아야 한다 [자체]. 선수금을 켜면 세금계산서 없이 입금만 받는다(세금계산서내역이 있으면 저장하지 않는다. 분개 대변은 선수금).
- 저장·삭제할 때 배분된 세금계산서의 누계입금액(원화)을 다시 센다. 확정된 프로젝트, 프로젝트마감·영업매출마감 달을 본다. 계좌번호는 화면에 뒤 네 자리만 보인다(고치지 않으면 저장된 값이 그대로다) [자체].
- [전표처리]는 전표유형 `입금`(원천 `SLRECEIPT`)의 전표입력(자동전표) 창을 연다. 세금계산서를 가리키는 입금은 그 세금계산서 전표의 외상매출금 행을 반제하므로 세금계산서의 전표가 먼저 있어야 한다.
  선수 입금은 대변이 선수금이다(`settle_kind`). [전표취소]는 05 `delete_auto_slip`. 전표가 있는 입금은 고치거나 지울 수 없다.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from plant_common.errors import AppError, Conflict, Forbidden, Errors, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    Action, F, Head, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from erp.lookups import fill_help

from .. import sales_services as ss
from .. import services as pj
from ..models import PjProject, SlPjtReceipt, SlPjtReceiptAlloc, SlPjtReceiptRow, SlPjtTaxBill
from .FrmWPJProject import CCY_OPTIONS

HEAD = [
    F("rcpt_seq", "입금", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("rcpt_date", "입금일", "date", required=True, default="today"),
    F("rcpt_no", "입금번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("slip_no", "전표행번호", readonly=True),
    F("payer_cust_seq", "수금처", "help", help="cust", required=True),
    F("dept_seq", "부서", "help", help="dept", required=True, default="my_dept"),
    F("emp_seq", "담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("is_advance", "선수금", "check"),
    F("contra_account_seq", "상대계정", "help", help="account", readonly=True),
    F("note", "특이사항", "textarea", width=6),
    F("curr_cd", "통화", "select", options=CCY_OPTIONS, required=True, default="KRW"),
    F("exch_rate", "환율", "price", required=True, default="1"),
    F("rcpt_amt", "입금액", "price", readonly=True, amount=True),
    F("krw_rcpt_amt", "원화입금액", "amount", readonly=True, amount=True),
    F("diff_amt", "차액", "price", readonly=True, amount=True),
    F("krw_diff_amt", "원화차액", "amount", readonly=True, amount=True),
    F("bill_amt", "세금계산서금액", "price", readonly=True, amount=True),
    F("krw_bill_amt", "세금계산서원화금액", "amount", readonly=True, amount=True),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ROW_COLS = [
    F("rcpt_seq", "입금", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("rcpt_kind_cd", "입금구분", "code", major="3005", required=True, width=100),
    F("amt", "입금액", "price", required=True, amount=True, width=110),
    F("krw_amt", "원화입금액", "amount", readonly=True, amount=True, width=110),
    F("bank_branch", "금융기관지점", width=130),
    F("account_no", "계좌번호", width=120),
    F("note_no", "어음번호", width=110),
    F("note_bank", "받을어음금융기관지점", width=140),
    F("due_date", "만기일", "date", width=90),
    F("issue_date", "발행일", "date", width=90),
    F("issuer", "발행인", width=90),
    F("endorser", "배서인", width=90),
    F("remark", "비고", width=140),
    F("notice", "입금통보", width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
BILL_COLS = [
    F("rcpt_seq", "입금", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True, width=130),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("bill_seq", "세금계산서", "int", hidden=True, key_edit=True),
    F("bill_no", "세금계산서번호", readonly=True, width=120),
    F("bill_date", "발행일", "date", readonly=True, width=90),
    F("bill_type_cd", "세금계산서종류", "code", major="3006", readonly=True, width=110),
    F("dept_seq", "부서", "help", help="dept", readonly=True, width=110),
    F("emp_seq", "담당자", "help", help="emp", readonly=True, width=90),
    F("collect_plan_date", "수금예정일", "date", readonly=True, width=90),
    F("bill_total", "세금계산서금액", "price", readonly=True, amount=True, width=110),
    F("krw_bill_total", "세금계산서원화금액", "amount", readonly=True, amount=True, width=110),
    F("unreceived", "미수액", "price", readonly=True, amount=True, width=110),
    F("krw_unreceived", "원화미수액", "amount", readonly=True, amount=True, width=110),
    F("this_amt", "금회입금액", "price", required=True, amount=True, width=110),
    F("this_krw_amt", "금회원화입금액", "amount", readonly=True, amount=True, width=110),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
COND = [
    F("rcpt_no", "입금번호"),
    F("bill_date_from", "세금계산서일(시작)", "date"),
    F("bill_date_to", "세금계산서일(끝)", "date"),
    F("pjt_name", "프로젝트명"),
    F("pjt_no", "프로젝트번호"),
]


def _krw(amt, rate, base: bool) -> int:
    return int((ss.dec(amt) * (1 if base else ss.dec(rate))).quantize(Decimal(1), ROUND_HALF_UP))


def _mask(no: str | None) -> str | None:
    return None if not no else ("*" * max(len(no) - 4, 0) + no[-4:])


@screen("FrmWPJReceipt")
class ReceiptScreen(Screen):
    name = "프로젝트입금입력"
    kind = "입력"
    cond = COND
    head = Head(key=["rcpt_seq"], fields=HEAD)
    sheets = [
        Sheet(id="rows", label="입금내역", key=["rcpt_seq", "serl"], columns=ROW_COLS),
        Sheet(id="bills", label="세금계산서내역", key=["rcpt_seq", "serl"], columns=BILL_COLS),  # 행은 세금계산서 조회로 채워 넣는다(A 행). 공용 틀이 row_add=False를 강제하므로 플래그를 실제 동작에 맞춘다
    ]
    actions = [
        Action(id="bill_query", label="세금계산서 내역조회", need="rw", scope="doc", send=["cond", "head"]),
        Action(id="slip", label="전표처리", need="rw", scope="doc"),
        Action(id="slip_cancel", label="전표취소", need="rw", scope="doc", ask="이 입금의 전표를 지우시겠습니까?"),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        empty = {"head": None, "sheets": {"rows": {"rows": []}, "bills": {"rows": []}}}
        if key and key.get("rcpt_seq"):
            o = s.get(SlPjtReceipt, int(key["rcpt_seq"]))
        else:
            q = select(SlPjtReceipt).order_by(SlPjtReceipt.rcpt_date.desc(), SlPjtReceipt.rcpt_seq.desc())
            if cond.get("rcpt_no"):
                q = q.where(SlPjtReceipt.rcpt_no == cond["rcpt_no"].strip())
            o = next((x for x in s.scalars(q.limit(200)) if ss.can_open(ss.assert_receipt_access, s, ctx.user, x.rcpt_seq)), None)
        if o is None:
            return empty
        ss.assert_receipt_access(s, ctx.user, o.rcpt_seq)  # 권한 없는 프로젝트의 배분이 하나라도 있으면 머리(총액)도 막는다
        head = {f.name: getattr(o, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("emp_seq", "emp"), ("dept_seq", "dept"), ("payer_cust_seq", "cust"),
                     ("contra_account_seq", "account")):
            fill_help(s, [head], f, k)
        rows = [{c.name: getattr(x, c.name, None) for c in ROW_COLS}
                for x in s.scalars(select(SlPjtReceiptRow).where(SlPjtReceiptRow.rcpt_seq == o.rcpt_seq).order_by(SlPjtReceiptRow.serl))]
        for r in rows:
            r["account_no"] = _mask(r["account_no"])
        vis = pj.accessible_pjt_seqs(s, ctx.user)
        bills = []
        for a in s.scalars(select(SlPjtReceiptAlloc).where(SlPjtReceiptAlloc.rcpt_seq == o.rcpt_seq).order_by(SlPjtReceiptAlloc.serl)):
            if vis is not None and a.pjt_seq is not None and a.pjt_seq not in vis:
                continue
            b = s.get(SlPjtTaxBill, a.bill_seq)
            bills.append({**ss.bill_sheet_row(s, b, exclude_rcpt=o.rcpt_seq), "rcpt_seq": o.rcpt_seq, "serl": a.serl, "pjt_seq": a.pjt_seq,
                          "this_amt": a.this_amt, "this_krw_amt": a.this_krw_amt, "updated_at": a.updated_at})
        ss.decorate_bill_rows(s, bills)
        return {"head": head, "sheets": {"rows": {"rows": rows}, "bills": {"rows": bills}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        pays = [dict(r) for r in sheets.get("rows", [])]
        bills = [dict(r) for r in sheets.get("bills", [])]
        if not ctx.auth.can_amount:
            for r in pays + bills:
                r.pop("amt", None)
                r.pop("this_amt", None)
        is_new = not head.get("rcpt_seq")
        o = SlPjtReceipt() if is_new else s.get(SlPjtReceipt, int(head["rcpt_seq"]))
        if o is None:
            raise NotFound("입금이 없습니다. 다시 조회하십시오.")
        if not is_new:
            ss.assert_receipt_access(s, ctx.user, o.rcpt_seq)
        check_updated_at(o, head.get("updated_at"))
        if not is_new and (why := ss.receipt_edit_reason(s, o)):
            raise Conflict(why)
        old_date = None if is_new else o.rcpt_date
        old_bills = set() if is_new else set(s.scalars(select(SlPjtReceiptAlloc.bill_seq).where(SlPjtReceiptAlloc.rcpt_seq == o.rcpt_seq)))
        apply(o, head, HEAD, is_new=is_new)
        errs = Errors()
        rate, base = ss.money_ctx(s, o.curr_cd, o.exch_rate)
        if base:
            o.exch_rate = Decimal(1)
        elif not o.exch_rate or Decimal(o.exch_rate) <= 0:
            errs.add("head", None, "exch_rate", "원화가 아닌 통화는 환율이 필요합니다.")
        errs.raise_if_any()
        ss.assert_sales_open(s, old_date, o.biz_unit_seq)  # 영업매출마감
        ss.assert_sales_open(s, o.rcpt_date, o.biz_unit_seq)
        if is_new:
            no = next_no("SL_PJT_RCPT", o.rcpt_date, session=s)
            if no is None:
                no = (head.get("rcpt_no") or "").strip()
                if not no:
                    errs.add("head", None, "rcpt_no", "입금번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(SlPjtReceipt).where(SlPjtReceipt.rcpt_no == no)).first():
                    errs.add("head", None, "rcpt_no", f"입금번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            o.rcpt_no = no
            s.add(o)
        s.flush()
        acct = ss.default_accounts(s, o.biz_unit_seq)
        o.contra_account_seq = acct["advance"] if o.is_advance else acct["ar"]
        for r in pays:  # 계좌번호는 화면에 가려서 오므로, 가린 채로 온 값은 저장된 값을 그대로 둔다
            if str(r.get("account_no") or "").startswith("*"):
                r.pop("account_no")

        def validate_pay(row: dict, i: int, errs: Errors) -> None:
            if row.get("amt") is not None and Decimal(row["amt"]) <= 0:
                errs.add("rows", i, "amt", "입금액은 0보다 커야 합니다.")

        def after_pay(obj: SlPjtReceiptRow, row: dict, i: int) -> None:
            obj.krw_amt = _krw(obj.amt, rate, base)

        save_rows(s, SlPjtReceiptRow, pays, parent={"rcpt_seq": o.rcpt_seq}, fields=ROW_COLS, block="rows", validate=validate_pay,
                  after_apply=after_pay)

        def validate_bill(row: dict, i: int, errs: Errors) -> None:
            self._validate_bill(ctx, o, row, i, errs)

        def after_bill(obj: SlPjtReceiptAlloc, row: dict, i: int) -> None:
            obj.pjt_seq = ss.bill_rep_project(s, obj.bill_seq)
            obj.this_krw_amt = _krw(obj.this_amt, rate, base)

        save_rows(s, SlPjtReceiptAlloc, bills, parent={"rcpt_seq": o.rcpt_seq}, fields=BILL_COLS, block="bills", validate=validate_bill,
                  after_apply=after_bill)
        s.flush()
        self._finish(o, errs, old_bills, s)
        return {"key": {"rcpt_seq": o.rcpt_seq}, "message": f"저장했습니다. 입금번호 {o.rcpt_no}"}

    def _validate_bill(self, ctx: ScreenContext, o: SlPjtReceipt, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        if o.is_advance:
            errs.add("bills", i, "bill_seq", "선수금 입금에는 세금계산서를 배분할 수 없습니다. 선수금을 끄거나 세금계산서내역을 지우십시오.")
            return
        if row.get("this_amt") is not None and Decimal(row["this_amt"]) <= 0:
            errs.add("bills", i, "this_amt", "금회입금액은 0보다 커야 합니다.")
        if state == "A":
            bill_seq = row.get("bill_seq")
        else:
            old = s.get(SlPjtReceiptAlloc, (o.rcpt_seq, row.get("serl")))
            if old is None:
                return
            bill_seq = old.bill_seq
        b = s.get(SlPjtTaxBill, int(bill_seq)) if bill_seq else None
        if b is None:
            errs.add("bills", i, "bill_seq", "없는 세금계산서입니다.")
            return
        if b.bill_cust_seq != o.payer_cust_seq:
            errs.add("bills", i, "bill_seq", f"세금계산서 {b.bill_no}의 수금처가 입금의 수금처와 다릅니다.")
        if b.curr_cd != o.curr_cd:
            errs.add("bills", i, "bill_seq", f"세금계산서 {b.bill_no}의 통화({b.curr_cd})가 입금의 통화({o.curr_cd})와 다릅니다.")
        try:
            ss.assert_bill_access(s, ctx.user, b.bill_seq)  # 세금계산서의 행 프로젝트 전부
            pjt = ss.bill_rep_project(s, b.bill_seq)
            if pjt:
                pj.validate_project_ref(s, pjt, user=ctx.user, ref_date=o.rcpt_date, new_input=False, check_close=True)
        except (Forbidden, Conflict):
            raise  # 권한(403)·확정 전·마감(409)은 행 오류가 아니라 문서를 거절하는 오류다
        except AppError as e:
            errs.add("bills", i, "bill_seq", e.message)
        if row.get("this_amt") is not None:
            left, _krw_left = ss.bill_unreceived(s, b, exclude_rcpt=o.rcpt_seq)
            if Decimal(row["this_amt"]) > left:
                errs.add("bills", i, "this_amt", f"금회입금액이 세금계산서 {b.bill_no}의 미수액({left.normalize():f})을 넘습니다.")  # 7.10절

    def _finish(self, o: SlPjtReceipt, errs: Errors, old_bills: set[int], s) -> None:
        rows = list(s.scalars(select(SlPjtReceiptRow).where(SlPjtReceiptRow.rcpt_seq == o.rcpt_seq).order_by(SlPjtReceiptRow.serl)))
        allocs = list(s.scalars(select(SlPjtReceiptAlloc).where(SlPjtReceiptAlloc.rcpt_seq == o.rcpt_seq).order_by(SlPjtReceiptAlloc.serl)))
        if not rows:
            errs.add("rows", None, "amt", "입금내역이 없습니다.")
        seen: set[int] = set()
        for a in allocs:
            if a.bill_seq in seen:
                errs.add("bills", None, "bill_seq", "같은 세금계산서를 두 번 넣을 수 없습니다. 금회입금액을 한 행에 합치십시오.")
            seen.add(a.bill_seq)
        if o.is_advance and allocs:
            errs.add("bills", None, "bill_seq", "선수금 입금에는 세금계산서를 배분할 수 없습니다.")
        for a in allocs:  # 머리를 고쳐 이미 저장한 배분과 어긋나지 않게 한다(수금처·통화)
            b = s.get(SlPjtTaxBill, a.bill_seq)
            if b is not None and (b.bill_cust_seq != o.payer_cust_seq or b.curr_cd != o.curr_cd):
                errs.add("head", None, "payer_cust_seq", f"세금계산서 {b.bill_no}의 수금처·통화가 입금과 다릅니다.")
        errs.raise_if_any()
        o.rcpt_amt = sum((ss.dec(r.amt) for r in rows), Decimal(0))
        o.krw_rcpt_amt = sum((int(r.krw_amt or 0) for r in rows), 0)
        o.bill_amt = sum((ss.dec(a.this_amt) for a in allocs), Decimal(0))
        o.diff_amt = Decimal(0) if o.is_advance else o.rcpt_amt - o.bill_amt
        if not o.is_advance and o.diff_amt == 0 and allocs:  # 원 미만 반올림 차이는 마지막 배분 행이 받는다
            delta = o.krw_rcpt_amt - sum((int(a.this_krw_amt or 0) for a in allocs), 0)
            allocs[-1].this_krw_amt = int(allocs[-1].this_krw_amt or 0) + delta
        o.krw_bill_amt = sum((int(a.this_krw_amt or 0) for a in allocs), 0)
        o.krw_diff_amt = 0 if o.is_advance else o.krw_rcpt_amt - o.krw_bill_amt
        if o.diff_amt != 0 or o.krw_diff_amt != 0:  # 처리액과 입금액의 차액이 있으면 저장하지 않는다(S50 규칙)
            raise Invalid(f"입금액({o.rcpt_amt.normalize():f})과 금회입금액 합계({o.bill_amt.normalize():f})의 차액이 있어 저장할 수 없습니다. "
                          "선수금이면 선수금을 켜고, 아니면 세금계산서내역의 금회입금액을 맞추십시오.", [])
        s.flush()
        for b in old_bills | seen:
            ss.refresh_bill_received(s, b)

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        o = s.get(SlPjtReceipt, int(key["rcpt_seq"]))
        if o is None:
            raise NotFound("입금이 없습니다.")
        ss.assert_receipt_access(s, ctx.user, o.rcpt_seq)
        if why := ss.receipt_edit_reason(s, o):
            raise Conflict(why)
        ss.assert_sales_open(s, o.rcpt_date, o.biz_unit_seq)
        allocs = list(s.scalars(select(SlPjtReceiptAlloc).where(SlPjtReceiptAlloc.rcpt_seq == o.rcpt_seq)))
        bill_seqs = {a.bill_seq for a in allocs}
        for a in allocs:
            s.delete(a)
        for r in s.scalars(select(SlPjtReceiptRow).where(SlPjtReceiptRow.rcpt_seq == o.rcpt_seq)):
            s.delete(r)
        s.flush()
        for b in bill_seqs:
            ss.refresh_bill_received(s, b)
        s.delete(o)
        s.flush()
        return {"message": f"입금 {o.rcpt_no}을(를) 지웠습니다."}

    # ------------------------------------------------------------ 처리
    def _doc(self, ctx: ScreenContext, key: dict | None) -> SlPjtReceipt:
        if not key or not key.get("rcpt_seq"):
            raise Invalid("입금을 먼저 저장하십시오.")
        o = ctx.session.get(SlPjtReceipt, int(key["rcpt_seq"]))
        if o is None:
            raise NotFound("입금이 없습니다. 다시 조회하십시오.")
        ss.assert_receipt_access(ctx.session, ctx.user, o.rcpt_seq)
        return o

    def action_bill_query(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """조건(세금계산서일·프로젝트명·프로젝트번호)과 입금 머리의 수금처·통화에 맞는 미수 세금계산서를 세금계산서내역 시트에 새 행으로 붙인다."""
        s = ctx.session
        cond, head = ctx.cond or {}, ctx.head or {}
        if not head.get("payer_cust_seq"):
            raise Invalid("수금처를 먼저 넣으십시오.")
        if head.get("is_advance"):
            raise Conflict("선수금 입금에는 세금계산서를 배분할 수 없습니다.")
        rcpt_seq = int(head["rcpt_seq"]) if head.get("rcpt_seq") else None
        have = set(s.scalars(select(SlPjtReceiptAlloc.bill_seq).where(SlPjtReceiptAlloc.rcpt_seq == rcpt_seq))) if rcpt_seq else set()
        have |= {int(r["bill_seq"]) for r in (ctx.sheets or {}).get("bills", []) if r.get("bill_seq")}
        q = select(SlPjtTaxBill).where(SlPjtTaxBill.bill_cust_seq == head["payer_cust_seq"], SlPjtTaxBill.curr_cd == (head.get("curr_cd") or "KRW"))
        if head.get("biz_unit_seq"):
            q = q.where(SlPjtTaxBill.biz_unit_seq == head["biz_unit_seq"])
        if cond.get("bill_date_from"):
            q = q.where(SlPjtTaxBill.bill_date >= cond["bill_date_from"])
        if cond.get("bill_date_to"):
            q = q.where(SlPjtTaxBill.bill_date <= cond["bill_date_to"])
        vis = pj.accessible_pjt_seqs(s, ctx.user)
        out = []
        for b in s.scalars(q.order_by(SlPjtTaxBill.bill_date, SlPjtTaxBill.bill_seq)):
            if b.bill_seq in have:
                continue
            pjt = ss.bill_rep_project(s, b.bill_seq)
            if vis is not None and pjt is not None and pjt not in vis:
                continue
            p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt, PjProject.is_current == True)).first() if pjt else None  # noqa: E712
            if cond.get("pjt_name") and (p is None or cond["pjt_name"].strip() not in (p.pjt_name or "")):
                continue
            if cond.get("pjt_no") and (p is None or not (p.pjt_no or "").startswith(cond["pjt_no"].strip())):
                continue
            r = ss.bill_sheet_row(s, b, exclude_rcpt=rcpt_seq)
            if ss.dec(r["unreceived"]) <= 0:
                continue
            rate, base = ss.money_ctx(s, head.get("curr_cd"), head.get("exch_rate"))
            r.update(_state="A", this_amt=r["unreceived"], this_krw_amt=_krw(r["unreceived"], rate, base))
            out.append(r)
        ss.decorate_bill_rows(s, out)
        return {"message": f"세금계산서 {len(out)}건을 가져왔습니다. 금회입금액을 고쳐 부분 입금을 할 수 있습니다.", "rows": {"bills": out}}

    def action_slip(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        o = self._doc(ctx, key)
        return ss.open_slip_window(s, ctx.user, ss.build_receipt_request(s, o.rcpt_seq), o)

    def action_slip_cancel(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        o = self._doc(ctx, key)
        no = ss.cancel_slip(ctx.session, ctx.user, o, ss.ORIGIN_RCPT, o.rcpt_seq)
        return {"message": f"전표 {no}을(를) 지웠습니다."}

