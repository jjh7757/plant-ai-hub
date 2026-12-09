"""단위관리 (ERP 01 5.47절, 7.7절).

- 탭 [단위등록]: 단위코드(유일, 새 행에서만 입력)·단위명·소수자리·사용여부. 품목·품목별단위가 쓰는 단위는 지울 수 없다.
- 탭 [품목별단위]: 조회조건의 품목을 먼저 고르면 그 품목의 단위 환산이 나온다. 기준단위 행은 품목을 저장할 때 1:1로 자동 생기고
  이 화면에서 고치거나 지울 수 없다. 환산 = 이 단위 1 = 기준단위 `conv_num / conv_den`(7.7절).
  문서가 쓴 단위의 환산값은 바꾸거나 지울 수 없다(`register_item_unit_use_check`로 문서를 가진 모듈이 알린다).
- 품목별단위 시트의 새 행은 품목을 가져야 한다(`item_seq`). 화면이 조회조건의 품목으로 채운다.
- 단위는 IF-MES-01 묶음이 아니다(9.4절). MES는 품목의 `기준단위` 코드만 받는다. 그래서 단위 저장은 대기열에 쌓지 않는다.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select

from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, Tab, save_rows, screen

from ....lookups import fill_help
from ..models import DaItem, DaItemUnit, DaUnit
from ..services import in_use_reason, item_unit_use_reason

UNIT_COLS = [
    F("unit_seq", "단위", "int", hidden=True),
    F("unit_cd", "단위코드", required=True, key_edit=True, width=100),
    F("unit_name", "단위명", required=True, width=120),
    F("dec_places", "소수자리", "int", default=0, width=80),
    F("use_yn", "사용여부", "check", default=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
IU_COLS = [
    F("item_seq", "품목", "int", hidden=True, default="@cond.item_seq"),  # 새 행에 조회한 품목(규격 2.6절)
    F("unit_seq", "단위", "help", help="unit", required=True, key_edit=True),
    F("conv_num", "환산분자", "qty", required=True, default="1"),
    F("conv_den", "환산분모", "qty", required=True, default="1"),
    F("use_purchase", "구매단위사용", "check"),
    F("use_sales", "판매단위사용", "check"),
    F("is_base", "기준단위", "check", readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWDAUnit")
class UnitScreen(Screen):
    name = "단위관리"
    kind = "입력"
    change_log = ChangeLog(tables=["da_item_unit"], key="item_seq")
    # 탭마다 조건이 다르다: 품목은 [품목별단위] 탭에서만 보인다(규격 2.5절). 필수 검사는 서버가 탭을 모르므로 query에서 한다.
    cond = [F("item_seq", "품목", "help", help="item", tab="item_unit")]
    tabs = [Tab(id="unit", label="단위등록", blocks=["unit"]), Tab(id="item_unit", label="품목별단위", blocks=["item_unit"])]
    sheets = [Sheet(id="unit", label="단위등록", key=["unit_seq"], columns=UNIT_COLS),
              Sheet(id="item_unit", label="품목별단위", key=["item_seq", "unit_seq"], columns=IU_COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        units = [{c.name: getattr(u, c.name) for c in UNIT_COLS} for u in s.scalars(select(DaUnit).order_by(DaUnit.unit_cd))]
        rows = []
        if cond.get("item_seq"):
            item = s.get(DaItem, int(cond["item_seq"]))
            if item is None:
                raise NotFound("품목이 없습니다.")
            for r in s.scalars(select(DaItemUnit).where(DaItemUnit.item_seq == item.item_seq).order_by(DaItemUnit.unit_seq)):
                d = {c.name: getattr(r, c.name, None) for c in IU_COLS}
                d["is_base"] = r.unit_seq == item.base_unit_seq
                rows.append(d)
            fill_help(s, rows, "unit_seq", "unit")
        return {"head": None, "sheets": {"unit": {"rows": units}, "item_unit": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = 0
        # ---- 단위등록 (7.6절 코드 유일)
        def validate_unit(row, i, errs):
            cd = (row.get("unit_cd") or "").strip()
            if row.get("_state") == "A" and cd and s.scalars(select(DaUnit).where(DaUnit.unit_cd == cd)).first():
                errs.add("unit", i, "unit_cd", f"단위코드 {cd}가 이미 있습니다.")
            dp = row.get("dec_places")
            if dp is not None and not (0 <= int(dp) <= 5):
                errs.add("unit", i, "dec_places", "소수자리는 0~5입니다(수량은 소수 5자리까지).")

        def unit_before_delete(u: DaUnit, i: int) -> None:
            used = s.scalar(select(func.count()).select_from(DaItem).where(or_(
                DaItem.base_unit_seq == u.unit_seq, DaItem.purchase_unit_seq == u.unit_seq,
                DaItem.sales_unit_seq == u.unit_seq))) or s.scalar(
                select(func.count()).select_from(DaItemUnit).where(DaItemUnit.unit_seq == u.unit_seq))
            reason = "품목이 쓰는 단위입니다" if used else in_use_reason(s, "da_unit", u.unit_seq)
            if reason:
                raise Conflict(f"단위 {u.unit_cd}는 지울 수 없습니다: {reason}. 사용여부를 끄십시오.")

        n += len(save_rows(s, DaUnit, sheets.get("unit", []), parent={}, fields=UNIT_COLS, block="unit", serl=None,
                           key=["unit_seq"], validate=validate_unit, before_delete=unit_before_delete))

        # ---- 품목별단위 (7.7절)
        rows = sheets.get("item_unit", [])
        errs = Errors()
        items: dict[int, DaItem] = {}
        for i, r in enumerate(rows):
            if r.get("_state") not in ("A", "U", "D"):
                continue
            seq = r.get("item_seq")
            if not seq:
                errs.add("item_unit", i, "item_seq", "품목을 먼저 조회하십시오.")
                continue
            item = items.get(seq) or s.get(DaItem, int(seq))
            if item is None:
                errs.add("item_unit", i, "item_seq", "품목이 없습니다.")
                continue
            items[seq] = item
            st = r["_state"]
            if st != "D":
                num, den = r.get("conv_num"), r.get("conv_den")
                if num is None or num <= 0:
                    errs.add("item_unit", i, "conv_num", "환산분자는 0보다 커야 합니다.")
                if den is None or den <= 0:
                    errs.add("item_unit", i, "conv_den", "환산분모는 0보다 커야 합니다.")
            unit_seq = r.get("unit_seq")
            if st == "A":
                if unit_seq == item.base_unit_seq:
                    errs.add("item_unit", i, "unit_seq", "기준단위 행은 품목을 저장할 때 자동으로 생깁니다.")
                elif s.get(DaItemUnit, (item.item_seq, unit_seq)) is not None:
                    errs.add("item_unit", i, "unit_seq", "이미 있는 단위입니다.")
                elif s.get(DaUnit, unit_seq) is None:
                    errs.add("item_unit", i, "unit_seq", "없는 단위입니다.")
            elif unit_seq == item.base_unit_seq:
                errs.add("item_unit", i, "unit_seq", "기준단위 행은 고치거나 지울 수 없습니다.")
        errs.raise_if_any()

        def iu_before_delete(obj: DaItemUnit, i: int) -> None:
            reason = item_unit_use_reason(s, obj.item_seq, obj.unit_seq)
            item = items[obj.item_seq]
            if reason is None and obj.unit_seq in (item.purchase_unit_seq, item.sales_unit_seq):
                reason = "품목의 구매단위·판매단위로 쓰고 있습니다"
            if reason:
                raise Conflict(f"이 품목의 단위 환산은 지울 수 없습니다: {reason}.")

        # 새 행의 부모 키는 행마다 다르므로 행 하나씩 save_rows에 넘긴다
        for r in rows:
            if r.get("_state") not in ("A", "U", "D"):
                continue
            seq = int(r["item_seq"])
            if r["_state"] == "U":
                cur = s.get(DaItemUnit, (seq, r["unit_seq"]))
                if cur is not None and (cur.conv_num, cur.conv_den) != (r["conv_num"], r["conv_den"]):
                    reason = item_unit_use_reason(s, seq, r["unit_seq"])
                    if reason:
                        raise Conflict(f"문서가 쓴 단위의 환산값은 바꿀 수 없습니다: {reason}.")
            n += len(save_rows(s, DaItemUnit, [r], parent={"item_seq": seq}, fields=IU_COLS, block="item_unit", serl=None,
                               key=["unit_seq"], before_delete=iu_before_delete))
        return {"key": None, "message": f"저장했습니다({n}건)."}
