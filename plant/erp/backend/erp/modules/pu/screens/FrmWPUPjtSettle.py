"""프로젝트구매입고정산처리 (ERP 03 5.15절) — 처리 화면. [분개전표처리]·[정산취소].

- 조회조건: 사업단위*, 입고일*(기간), 입고번호, 입고부서, 입고담당자, 구매거래처, 전표처리여부(기본 `미처리`), 구매담당자(발주 담당자), 내외자구분, 제조사,
  프로젝트명, 프로젝트번호. 프로젝트 구매입고(`PJT`)만 나오고 권한 없는 프로젝트의 행은 뺀다(8.1절). 첫 행은 합계.
- 전표정보(머리): 회계일*, 세금계산서일*, 증빙*, 지급예정일, 출납방법, 정산단위(건별·구매처별), 원화금액 합계, 원화부가세계, 적요.
  원화 합계는 조회된 행의 합이다. 세금계산서일은 행마다 고칠 수 있고 비우면 머리의 값을 쓴다.
- [분개전표처리]: 고른 미정산 입고 행을 정산단위로 묶어 한 묶음(건별 = 같은 입고번호, 구매처별 = 같은 구매거래처)을 입고정산(`pu_settle`)으로 만들고
  05 자동전표(전표유형 `구매매입정산처리`) 창(`FrmWACSlipAuto`)을 연다. 묶음이 여럿이면 첫 묶음만 처리하고 나머지는 전표를 저장한 뒤 다시 누른다
  (전표 한 장씩이다). 전표를 저장하면 정산에 전표번호가 남고 입고 행이 `정산`이 된다. 회계일이 05 구매/외주마감·전표입력 월마감이 끝난 달이거나
  프로젝트 행이 있고 그 달이 프로젝트마감이면 처리하지 않는다. 전표를 저장하지 않고 창을 닫아 남은 처리 중 정산은 다시 [분개전표처리]하면 지우고 새로 만든다.
- [정산취소]: 고른 행이 속한 정산을 통째로 취소한다. 전표가 05에서 삭제된 정산만 되고(전표가 있으면 막는다), 입고 행이 `미정산`으로 돌아간다.
- 만들지 않은 것: [전체선택](화면 틀의 행 선택으로 한다).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import exists, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Head, Option, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ...pj import services as pj
from ...pj.models import PjProject
from .. import settle_services as ss
from ..models import PuDelv, PuDelvRow, PuIn, PuInRow, PuPo, PuSettle
from ..req_services import fill_item_rows, project_visible

STATES = [Option(value="미처리", label="미처리"), Option(value="처리", label="처리"), Option(value="전체", label="전체")]
HEAD = [
    F("acc_date", "회계일", "date", required=True, default="today"),
    F("tax_inv_date", "세금계산서일", "date", required=True, default="today"),
    F("evid_code", "증빙", "code", major="3007", required=True),
    F("pay_due_date", "지급예정일", "date"),
    F("pay_method", "출납방법", "code", major="5013"),
    F("settle_unit", "정산단위", "code", major="5014", required=True),
    F("krw_amt_sum", "원화금액 합계", "amount", readonly=True, amount=True),
    F("krw_vat_sum", "원화부가세계", "amount", readonly=True, amount=True),
    F("summary", "적요", width=6),
]
COLS = [
    F("in_seq", "구매입고", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("in_date", "입고일", "date", readonly=True, width=100),
    F("in_no", "입고번호", readonly=True, width=170),
    F("cust_seq", "구매거래처", "help", help="cust", readonly=True, width=150),
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", readonly=True, width=130),
    F("item_seq", "품명", "help", help="item", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("in_out_kind", "내외자구분", "code", major="5003", readonly=True, width=80),
    F("cur_code", "통화", readonly=True, width=60),
    F("ex_rate", "환율", "price", readonly=True, width=80),
    F("in_price", "입고단가", "price", readonly=True, amount=True, width=110),
    F("in_qty", "입고수량", "qty", readonly=True, width=100),
    F("in_amt", "입고금액", "price", readonly=True, amount=True, width=120),
    F("vat_amt", "부가세", "price", readonly=True, amount=True, width=110),
    F("tot_amt", "금액계", "price", readonly=True, amount=True, width=120),
    F("tax_inv_date", "세금계산서일", "date", width=110),
    F("slip_no", "전표번호", readonly=True, width=130),
    F("krw_amt", "원화금액", "amount", readonly=True, amount=True, hidden=True),
    F("krw_vat", "원화부가세", "amount", readonly=True, amount=True, hidden=True),
    F("settle_status", "정산여부", "code", major="5008", readonly=True, hidden=True),
    F("settle_seq", "정산", "int", hidden=True, readonly=True),
]


def _key(r: dict) -> tuple[int, int] | None:
    return (int(r["in_seq"]), int(r["serl"])) if r.get("in_seq") and r.get("serl") else None


@screen("FrmWPUPjtSettle")
class PjtSettleScreen(Screen):
    name = "프로젝트구매입고정산처리"
    kind = "처리"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("in_date_from", "입고일(부터)", "date", required=True, default="this_month"),
        F("in_date_to", "입고일(까지)", "date", required=True, default="this_month"),
        F("in_no", "입고번호"),
        F("dept_seq", "입고부서", "help", help="dept"),
        F("emp_seq", "입고담당자", "help", help="emp"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("settle_state", "전표처리여부", "select", options=STATES, default="미처리"),
        F("buyer_emp_seq", "구매담당자", "help", help="emp"),
        F("in_out_kind", "내외자구분", "code", major="5003"),
        F("maker", "제조사"),
        F("pjt_name", "프로젝트명"),
        F("pjt_no", "프로젝트번호"),
    ]
    head = Head(key=[], fields=HEAD)
    actions = [
        Action(id="settle", label="분개전표처리", need="rw", scope="rows", send=["head", "sheets"],
               ask="고른 입고 행을 정산하고 전표를 만드시겠습니까?"),
        Action(id="cancel", label="정산취소", need="rw", scope="rows", ask="고른 행이 속한 정산을 취소하시겠습니까?",
               action_cd="PU.SETTLE.CANCEL"),  # 8.1절 Action권한(seed: 그룹 회계)
    ]
    sheets = [Sheet(id="list", label="입고 정산 대상", key=["in_seq", "serl"], columns=COLS, row_add=False, row_delete=False,
                    total_row=True)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PuInRow, PuIn).join(PuIn, PuIn.in_seq == PuInRow.in_seq).join(DaItem, DaItem.item_seq == PuInRow.item_seq)
             .where(PuIn.doc_kind == "PJT", PuIn.biz_unit_seq == cond["biz_unit_seq"], PuIn.in_date >= cond["in_date_from"],
                    PuIn.in_date <= cond["in_date_to"])
             .order_by(PuIn.in_date, PuIn.in_no, PuInRow.serl))
        for f, col in (("dept_seq", PuIn.dept_seq), ("emp_seq", PuIn.emp_seq), ("cust_seq", PuIn.cust_seq), ("in_out_kind", PuIn.in_out_kind)):
            if cond.get(f):
                q = q.where(col == cond[f])
        if cond.get("in_no"):
            q = q.where(PuIn.in_no.contains(cond["in_no"]))
        if cond.get("pjt_name") or cond.get("pjt_no"):
            sub = select(PjProject.pjt_seq).where(PjProject.is_current == True)  # noqa: E712
            if cond.get("pjt_name"):
                sub = sub.where(PjProject.pjt_name.contains(cond["pjt_name"]))
            if cond.get("pjt_no"):
                sub = sub.where(PjProject.pjt_no.contains(cond["pjt_no"]))
            q = q.where(PuInRow.pjt_seq.in_(sub))
        if cond.get("buyer_emp_seq"):  # 구매담당자 = 그 입고의 원천 발주의 담당자
            q = q.where(exists(select(PuDelvRow.delv_seq).join(PuPo, PuPo.po_seq == PuDelvRow.from_seq).where(
                PuDelvRow.delv_seq == PuInRow.delv_seq, PuDelvRow.serl == PuInRow.delv_serl, PuDelvRow.from_kind == "PUPO",
                PuPo.emp_seq == cond["buyer_emp_seq"])))
        if cond.get("maker"):
            q = q.where(exists(select(PuDelvRow.delv_seq).where(
                PuDelvRow.delv_seq == PuInRow.delv_seq, PuDelvRow.serl == PuInRow.delv_serl, PuDelvRow.maker.contains(cond["maker"]))))
        st = cond.get("settle_state") or "미처리"
        if st == "미처리":
            q = q.where(PuInRow.settle_status == code("5008", "미정산", session=s))
        elif st == "처리":
            q = q.where(PuInRow.settle_status == code("5008", "정산", session=s))
        if (vis := project_visible(s, ctx.user, PuInRow.pjt_seq)) is not None:
            q = q.where(vis)
        found = list(s.execute(q))
        settles = {x.settle_seq: x for x in s.scalars(select(PuSettle).where(PuSettle.settle_seq.in_(
            {r.settle_seq for r, _ in found if r.settle_seq} or [-1])))}
        rows = []
        for r, pin in found:
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            sr = settles.get(r.settle_seq)
            d.update({"in_date": pin.in_date, "in_no": pin.in_no, "cust_seq": pin.cust_seq, "in_out_kind": pin.in_out_kind,
                      "cur_code": pin.cur_code, "ex_rate": pin.ex_rate, "slip_no": sr.slip_no if sr else None,
                      "tax_inv_date": None})
            if sr is not None:
                srow = next((x for x in ss.settle_rows(s, sr.settle_seq) if x.serl == r.settle_serl), None)
                d["tax_inv_date"] = srow.tax_inv_date if srow else sr.tax_inv_date
            rows.append(d)
        fill_item_rows(s, rows)
        total = {k: sum((Decimal(x[k] or 0) for x in rows), Decimal(0)) for k in ("in_qty", "in_amt", "vat_amt", "tot_amt")}
        head = {"acc_date": clock.today(), "tax_inv_date": clock.today(), "settle_unit": code("5014", "건별", session=s),
                "krw_amt_sum": sum(int(x["krw_amt"] or 0) for x in rows), "krw_vat_sum": sum(int(x["krw_vat"] or 0) for x in rows)}
        return {"head": head, "sheets": {"list": {"rows": rows, "total": total}}}

    # ---------- 처리 ----------
    def _picked(self, ctx: ScreenContext, rows: list[dict]) -> list[tuple[PuInRow, PuIn]]:
        s = ctx.session
        out = []
        for k in dict.fromkeys(k for k in (_key(r) for r in rows) if k):
            r = s.get(PuInRow, k)
            pin = s.get(PuIn, k[0]) if r else None
            if r is None or pin is None:
                raise NotFound("입고 행이 없습니다. 다시 조회하십시오.")
            if r.pjt_seq and not pj.has_project_access(s, r.pjt_seq, ctx.user):
                raise Forbidden("권한이 없는 프로젝트의 행입니다.")
            out.append((r, pin))
        if not out:
            raise Invalid("처리할 입고 행을 고르십시오.")
        out.sort(key=lambda x: (x[1].in_date, x[1].in_no, x[0].serl))
        return out

    def action_settle(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        h = dict(ctx.head or {})
        errs = Errors()
        for f, label in (("acc_date", "회계일"), ("tax_inv_date", "세금계산서일"), ("evid_code", "증빙"), ("settle_unit", "정산단위")):
            if not h.get(f):
                errs.add("head", None, f, f"{label}은(는) 필수 항목입니다.")
        errs.raise_if_any()
        unit = h["settle_unit"]
        from plant_common.codes import code_name

        unit_name = code_name(unit, session=s)
        if unit_name not in (ss.UNIT_PER_DOC, ss.UNIT_PER_CUST):
            raise Invalid("정산단위는 건별 또는 구매처별입니다.")
        picked = self._picked(ctx, rows)
        done = code("5008", "정산", session=s)
        for r, pin in picked:
            if r.settle_status == done:
                raise Conflict(f"{pin.in_no}-{r.serl}: 이미 정산된 입고 행입니다(정산취소를 먼저 하십시오).")
        if len({pin.biz_unit_seq for _, pin in picked}) > 1:
            raise Conflict("사업단위가 다른 입고 행은 함께 정산할 수 없습니다.")
        # 묶음: 건별 = 입고 문서, 구매처별 = 구매거래처. 첫 묶음만 처리한다(전표 한 장씩).
        groups: dict[int, list[tuple[PuInRow, PuIn]]] = {}
        for r, pin in picked:
            groups.setdefault(pin.in_seq if unit_name == ss.UNIT_PER_DOC else pin.cust_seq, []).append((r, pin))
        first_key = next(iter(groups))
        members = [r for r, _ in groups[first_key]]
        biz = groups[first_key][0][1].biz_unit_seq
        ss.check_acc_open(s, biz, h["acc_date"], members)
        for r in members:  # 전표를 저장하지 못한 옛 처리 중 정산은 지우고 새로 만든다
            if r.settle_seq is not None and (old := s.get(PuSettle, r.settle_seq)) is not None:
                if old.slip_seq is not None:
                    raise Conflict(f"{old.settle_no}: 전표가 있는 정산입니다.")
                ss.discard_draft(s, old)
        tax: dict[tuple[int, int], date] = {}
        for r in rows:  # 행별 세금계산서일: 화면에서 고친 값(시트의 바뀐 행) > 고른 행의 값 > 머리의 값
            if (k := _key(r)) and r.get("tax_inv_date"):
                tax[k] = r["tax_inv_date"]
        for r in (ctx.sheets or {}).get("list", []):
            if (k := _key(r)) and r.get("tax_inv_date"):
                tax[k] = r["tax_inv_date"]
        st = ss.create_settle(s, rows=members, acc_date=h["acc_date"], tax_inv_date=h["tax_inv_date"], evid_code=h["evid_code"],
                              settle_unit=unit, pay_due_date=h.get("pay_due_date"), pay_method=h.get("pay_method") or None,
                              summary=h.get("summary") or None, row_tax_dates=tax)
        rest = len(groups) - 1
        msg = f"입고정산 {st.settle_no}을(를) 만들었습니다({len(members)}행). 전표를 저장하면 정산됩니다."
        if rest:
            msg += f" 나머지 {rest}개 묶음은 전표를 저장한 뒤 다시 처리하십시오."
        from ...ac import services as ac

        if ac.journal_method_of(s, ss.SLIP_TYPE) == "시스템분개":  # 창 없이 바로 저장
            req = ss.build_request(s, st.settle_seq)
            res = ac.create_auto_slip(s, req, user_seq=ctx.user.user_seq)
            return {"message": f"{msg} 전표 {res.slip_no}를 저장했습니다.", "result": {"settle_seq": st.settle_seq, "slip_no": res.slip_no}}
        return {"message": msg, "result": {"settle_seq": st.settle_seq},
                "open": {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": ss.SRC_SETTLE, "origin_seq": st.settle_seq}}}

    def action_cancel(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        picked = self._picked(ctx, rows)
        seqs = list(dict.fromkeys(r.settle_seq for r, _ in picked if r.settle_seq))
        if not seqs:
            raise Conflict("정산된 행이 아닙니다. 정산된 입고 행을 고르십시오.")
        for q in seqs:  # 정산 전체가 취소되므로 그 정산의 모든 입고 행에 프로젝트 데이터 권한이 있어야 한다(8.1절)
            for x in s.scalars(select(PuInRow).where(PuInRow.settle_seq == q)):
                if x.pjt_seq and not pj.has_project_access(s, x.pjt_seq, ctx.user):
                    raise Forbidden("권한이 없는 프로젝트의 행이 든 정산이라 취소할 수 없습니다.")
        msgs = [ss.cancel_settle(s, s.get(PuSettle, q)) for q in seqs]
        return {"message": " ".join(msgs), "result": {"canceled": len(seqs)}}


_ = fill_help
