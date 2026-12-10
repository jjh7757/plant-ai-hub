"""자재단가계산처리(프로젝트개별법) (ERP 06 5.11절, 7.1·7.2절) — 프로세스 메뉴 `COS-002`, 처리 화면. 결산 단계 2-2)의 처리화면이다.

- 조회조건: 회계단위*, 원가연월*. 머리: 평가법(회색, 원가계산체계의 자재재고자산평가법).
- [단가계산]은 결산 단계 2-2)를 결산 실행 틀로 돌리고(앞 단계 완료가 필요하다), [계산취소]는 그 단계부터 마지막 단계까지 지운다(5.10절 취소 규칙).
- 시트: 품목자산분류, 품명, 품번, 규격, 단위, 프로젝트번호(공용은 빈칸), 기초수량·금액, 입고수량·금액, 대체입고수량·금액, 출고수량, 출고단가, 출고금액,
  대체출고수량·금액, 기말수량·금액, 처리결과. 사내제작 품목(수량관리) 행은 금액 칸이 비고 처리결과에 "수량관리"를 적는다(금액 칸에 글자를 넣을 수 없어서).
  자재 마감구분의 풀만 보인다. 프로젝트 데이터 권한이 없는 프로젝트의 풀은 빠진다(공용은 보인다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors
from plant_common.screen import Action, F, Head, Screen, ScreenContext, Sheet, screen
from plant_common.screen.save import required_errors

from ...da.models import DaItem, DaItemAsset
from ...lg import services as lg
from ...lg import stock_services as ss
from .. import close_engine as ce
from ..master_services import get_env
from ..models import CoPjtStockPrice

STEP = "T1_2_2_PRICE_MAT"
AMTS = ["begin_amt", "in_amt", "trans_in_amt", "out_amt", "trans_out_amt", "end_amt"]
QTYS = ["begin_qty", "in_qty", "trans_in_qty", "out_qty", "trans_out_qty", "end_qty"]

COLS = [
    F("asset_nm", "품목자산분류", readonly=True, width=110),
    F("item_name", "품명", readonly=True, width=170),
    F("item_no", "품번", readonly=True, width=130),
    F("spec", "규격", readonly=True, width=120),
    F("base_unit_nm", "단위", readonly=True, width=60),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("begin_qty", "기초수량", "qty", readonly=True),
    F("begin_amt", "기초금액", "amount", amount=True, readonly=True),
    F("in_qty", "입고수량", "qty", readonly=True),
    F("in_amt", "입고금액", "amount", amount=True, readonly=True),
    F("trans_in_qty", "대체입고수량", "qty", readonly=True),
    F("trans_in_amt", "대체입고금액", "amount", amount=True, readonly=True),
    F("out_qty", "출고수량", "qty", readonly=True),
    F("unit_price", "출고단가", "price", amount=True, readonly=True),
    F("out_amt", "출고금액", "amount", amount=True, readonly=True),
    F("trans_out_qty", "대체출고수량", "qty", readonly=True),
    F("trans_out_amt", "대체출고금액", "amount", amount=True, readonly=True),
    F("end_qty", "기말수량", "qty", readonly=True),
    F("end_amt", "기말금액", "amount", amount=True, readonly=True),
    F("proc_result", "처리결과", readonly=True, width=160),
    F("item_seq", "품목", "int", hidden=True),
    F("pjt_seq", "프로젝트", "int", hidden=True),
]


def stock_rows(s, user, acc: int, ym: str) -> list[dict]:
    run = ce.get_run(s, acc, ym)
    if run is None:
        return []
    q = select(CoPjtStockPrice).where(CoPjtStockPrice.run_seq == run.run_seq)
    vis = ss.project_visible(s, user, CoPjtStockPrice.pool_pjt_seq)
    if vis is not None:
        q = q.where(vis)
    rows = []
    for r in s.scalars(q):
        if lg.item_close_kind(s, r.item_seq) != lg.CLOSE_KIND_MATERIAL:
            continue
        d = {c: getattr(r, c) for c in QTYS + AMTS + ["unit_price"]}
        d.update(item_seq=r.item_seq, pjt_seq=r.pool_pjt_seq or None)
        if r.is_qty_only:
            d.update({c: None for c in AMTS + ["unit_price"]}, proc_result="수량관리")
        elif r.unit_price is None and int(r.out_amt or 0) == 0:
            d["proc_result"] = "단가계산 전"
        else:
            # 처리결과는 금액 권한이 없어도 보이는 문구라 끝전 금액은 싣지 않는다(8절)
            d["proc_result"] = "단가계산 완료" + ("(끝전 조정)" if r.rounding_amt else "")
        rows.append(d)
    items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({r["item_seq"] for r in rows} or [-1])))}
    assets = {a.asset_seq: a.asset_name for a in s.scalars(select(DaItemAsset))}
    for r in rows:
        it = items.get(r["item_seq"])
        r["asset_nm"] = assets.get(it.asset_seq) if it else None
    ss.fill_items(s, rows)
    ss.fill_projects(s, rows)
    rows.sort(key=lambda r: (r.get("asset_nm") or "", r.get("item_no") or "", r.get("pjt_no") or ""))
    return rows


@screen("FrmWCOPjtMatPrice")
class PjtMatPriceScreen(Screen):
    name = "자재단가계산처리(프로젝트개별법)"
    kind = "처리"
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True, default="this_month"),
    ]
    head = Head(key=["acc_unit_seq", "yyyymm"], fields=[
        F("acc_unit_seq", "회계단위", "int", hidden=True),
        F("yyyymm", "원가연월", "yyyymm", hidden=True),
        F("eval_method", "평가법", readonly=True, width=160),
    ])
    actions = [
        Action(id="calc", label="단가계산", need="rw", scope="none", send=["cond"], action_cd="CO.CLOSE.RUN", ask="자재 단가를 계산하시겠습니까?"),
        Action(id="cancel", label="계산취소", need="rw", scope="none", send=["cond"], action_cd="CO.CLOSE.CANCEL",
               ask="단가계산과 그 뒤 결산 단계의 결과를 지웁니다. 계속하시겠습니까?"),
    ]
    sheets = [Sheet(id="list", label="프로젝트개별법 단가", key=["item_seq", "pjt_seq"], columns=COLS, editable=False, row_add=False, row_delete=False,
                    total_row=True)]

    @staticmethod
    def _cond(cond: dict | None) -> tuple[int, str]:
        c = cond or {}
        errs = Errors()
        required_errors(PjtMatPriceScreen.cond, c, "cond", None, errs)
        errs.raise_if_any()
        return int(c["acc_unit_seq"]), ce.check_month(c["yyyymm"])

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        acc, ym = self._cond(cond)
        s = ctx.session
        env = get_env(s, ctx.user.company_seq, "MAT_EVAL_METHOD")
        rows = stock_rows(s, ctx.user, acc, ym)
        total = {c: sum((r[c] or 0 for r in rows), 0) for c in QTYS + AMTS} if rows else None
        return {"head": {"acc_unit_seq": acc, "yyyymm": ym, "eval_method": env.env_value if env else None},
                "sheets": {"list": {"rows": rows, "total": total}}}

    def action_calc(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        r = ce.execute(ctx.session, acc_unit_seq=acc, yyyymm=ym, codes=[STEP], user_seq=ctx.user.user_seq, company_seq=ctx.user.company_seq)
        return {"message": r["message"], "result": {"done": r["done"], "error": r["error"]}}

    def action_cancel(self, ctx: ScreenContext, key, rows, params) -> dict:
        acc, ym = self._cond(ctx.cond)
        r = ce.cancel(ctx.session, acc_unit_seq=acc, yyyymm=ym, from_code=STEP, user_seq=ctx.user.user_seq, company_seq=ctx.user.company_seq)
        return {"message": r["message"], "result": {"cleared": r["cleared"], "error": r["error"]}}
