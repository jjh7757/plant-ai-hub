"""구매단가등록 (ERP 03 5.1절, 3.1·7.5절) — 머리 없이 시트만 있는 입력 화면.

- 조회: 조회조건(사업단위*, 적용기준일, 품목자산분류, 품명, 품번, 구매거래처, 통화, 미사용포함)에 맞는 단가를 낸다.
  적용기준일을 주면 그 날짜가 적용 기간 안인 단가만. `미사용포함`을 켜지 않으면 미사용 단가는 뺀다.
- 저장(5.1절 규칙): ① 같은 품목·거래처·통화에서 적용 기간이 겹치는 행은 저장하지 않는다 ② 품목마다 기본거래처는 적용 기간 안에
  하나다 ③ 확정되지 않은 단가는 품의·발주의 기본값으로 쓰지 않는다(`pu.services.lookup_purchase_price`가 같은 칸·같은 규칙을 읽는다).
  미사용으로 둔 단가는 ①②에서 뺀다(퇴역한 단가가 새 단가를 막지 않게)[자체]. 같은 (품목, 거래처, 통화, 적용시작일)은 DB 유일 제약이라 늘 막는다.
- 단가의 사업단위는 행의 `biz_unit_seq`(조회조건의 사업단위를 새 행에 채운다)다. 구매단가 조회 처리(7.5절)는 사업단위를 받지 않으므로
  겹침 검사는 사업단위와 상관없이 전체에서 본다(DB 유일 제약이 사업단위를 보지 않는 것과 맞춘다).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.errors import Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaCust, DaItem, DaUnit
from ..models import PuPrice

FAR = date.max

COLS = [
    F("price_seq", "단가", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "int", hidden=True, default="@cond.biz_unit_seq"),
    F("item_seq", "품명", "help", help="item", required=True, width=180,
      help_map={"item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec"}),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("pu_unit", "구매단위", "help", help="unit", required=True, width=90,
      help_map={"unit_seq": "pu_unit", "unit_cd": "pu_unit_cd", "unit_nm": "pu_unit_nm"}),
    F("cust_seq", "구매거래처", "help", help="cust", required=True, width=160),
    F("cur_code", "통화", required=True, width=60, default="KRW"),
    F("price", "단가", "price", required=True, amount=True, width=110),
    F("is_vat_incl", "부가세포함여부", "check"),
    F("valid_from", "적용시작일", "date", required=True, width=110),
    F("valid_to", "적용종료일", "date", width=110),
    F("is_default", "기본거래처", "check"),
    F("maker", "제조사", width=120),
    F("is_confirmed", "확정", "check"),
    F("is_unused", "미사용", "check"),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _span(valid_from: date, valid_to: date | None) -> tuple[date, date]:
    return valid_from, valid_to or FAR


def _overlap(a: tuple[date, date], b: tuple[date, date]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


@screen("FrmWPUPrice")
class PriceScreen(Screen):
    name = "구매단가등록"
    kind = "입력"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
        F("base_date", "적용기준일", "date"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("cust_seq", "구매거래처", "help", help="cust"),
        F("cur_code", "통화"),
        F("include_unused", "미사용포함", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="구매단가", key=["price_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pu_price"], key="price_seq")

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PuPrice, DaItem).join(DaItem, DaItem.item_seq == PuPrice.item_seq)
             .where(PuPrice.biz_unit_seq == cond["biz_unit_seq"]).order_by(DaItem.item_no, PuPrice.cust_seq, PuPrice.valid_from))
        if cond.get("base_date"):
            q = q.where(PuPrice.valid_from <= cond["base_date"])
            q = q.where((PuPrice.valid_to.is_(None)) | (PuPrice.valid_to >= cond["base_date"]))
        if cond.get("asset_seq"):
            q = q.where(DaItem.asset_seq == cond["asset_seq"])
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("item_no"):
            q = q.where(DaItem.item_no.contains(cond["item_no"]))
        if cond.get("cust_seq"):
            q = q.where(PuPrice.cust_seq == cond["cust_seq"])
        if cond.get("cur_code"):
            q = q.where(PuPrice.cur_code == cond["cur_code"].strip().upper())
        if not cond.get("include_unused"):
            q = q.where(PuPrice.is_unused == False)  # noqa: E712
        rows = []
        for p, it in s.execute(q):
            r = {c.name: getattr(p, c.name, None) for c in COLS}
            r["item_no"], r["spec"] = it.item_no, it.spec
            rows.append(r)
        fill_help(s, rows, "item_seq", "item")
        fill_help(s, rows, "pu_unit", "unit")
        fill_help(s, rows, "cust_seq", "cust")
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        errs = Errors()
        live: list[tuple[int, dict]] = []  # 겹침을 볼 행(추가·수정)
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U"):
                continue
            if r.get("cur_code"):
                r["cur_code"] = str(r["cur_code"]).strip().upper()
                if len(r["cur_code"]) != 3 or not r["cur_code"].isalpha():
                    errs.add("sheet1", i, "cur_code", "통화는 영문 3자리 코드입니다(예: KRW).")
            if r.get("price") is not None and r["price"] < 0:
                errs.add("sheet1", i, "price", "단가는 0 이상입니다.")
            if r.get("valid_to") and r.get("valid_from") and r["valid_to"] < r["valid_from"]:
                errs.add("sheet1", i, "valid_to", "적용종료일은 적용시작일보다 빠를 수 없습니다.")
            if st == "A" and not r.get("biz_unit_seq"):
                if ctx.user.biz_unit_seq:
                    r["biz_unit_seq"] = ctx.user.biz_unit_seq
                else:
                    errs.add("sheet1", i, "biz_unit_seq", "사업단위를 조회조건에서 고르십시오.")
            if r.get("item_seq") and s.get(DaItem, int(r["item_seq"])) is None:
                errs.add("sheet1", i, "item_seq", "없는 품목입니다.")
            if r.get("cust_seq") and s.get(DaCust, int(r["cust_seq"])) is None:
                errs.add("sheet1", i, "cust_seq", "없는 거래처입니다.")
            if r.get("pu_unit") and s.get(DaUnit, int(r["pu_unit"])) is None:
                errs.add("sheet1", i, "pu_unit", "없는 단위입니다.")
            live.append((i, r))
        errs.raise_if_any("입력값을 확인하십시오.")
        self._check_periods(s, rows, live)
        saved = save_rows(s, PuPrice, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["price_seq"])
        s.flush()
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}

    @staticmethod
    def _check_periods(s, rows: list[dict], live: list[tuple[int, dict]]) -> None:
        """5.1절 규칙 ①②. 바뀌는 행(U·D)의 옛 값은 DB에서 빼고 새 값을 대신 넣어 겹침을 본다."""
        touched = {r.get("price_seq") for r in rows if r.get("_state") in ("U", "D") and r.get("price_seq")}
        items = {int(r["item_seq"]) for _, r in live if r.get("item_seq")}
        existing = [p for p in s.scalars(select(PuPrice).where(PuPrice.item_seq.in_(items or [-1])))
                    if p.price_seq not in touched]
        pool: list[tuple[int | None, dict]] = [
            (None, {"item_seq": p.item_seq, "cust_seq": p.cust_seq, "cur_code": p.cur_code, "valid_from": p.valid_from,
                    "valid_to": p.valid_to, "is_default": p.is_default, "is_unused": p.is_unused}) for p in existing]
        errs = Errors()
        for n, (i, r) in enumerate(live):
            if not (r.get("item_seq") and r.get("cust_seq") and r.get("cur_code") and r.get("valid_from")):
                continue
            mine = _span(r["valid_from"], r.get("valid_to"))
            others = pool + [(j, x) for j, x in live[:n] if x.get("item_seq")]
            for j, o in others:
                same_key = (o["item_seq"], o["cust_seq"], o["cur_code"]) == (r["item_seq"], r["cust_seq"], r["cur_code"])
                if same_key and o["valid_from"] == r["valid_from"]:
                    errs.add("sheet1", i, "valid_from", "같은 품목·거래처·통화에 같은 적용시작일의 단가가 이미 있습니다.")
                    break
                if r.get("is_unused") or o.get("is_unused"):
                    continue
                theirs = _span(o["valid_from"], o.get("valid_to"))
                if not _overlap(mine, theirs):
                    continue
                if same_key:
                    errs.add("sheet1", i, "valid_from", "같은 품목·거래처·통화의 적용 기간이 겹칩니다.")
                    break
                if r.get("is_default") and o.get("is_default") and o["item_seq"] == r["item_seq"]:
                    errs.add("sheet1", i, "is_default", "이 품목의 기본거래처가 같은 기간에 이미 있습니다.")
                    break
        errs.raise_if_any("입력값을 확인하십시오.")

