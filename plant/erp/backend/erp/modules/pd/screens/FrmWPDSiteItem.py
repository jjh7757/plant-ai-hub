"""생산사업장별생산품목등록 (ERP 04 5.1.7절) — 시트만 있는 입력 화면.

- 조회조건: 생산사업장*(01에서 `생산여부`가 켜진 사업단위), 품목소분류, 품명, 품번. 시트: 품명, 품번, 공정흐름차수명*, 생산부서,
  생산입고기본창고*, 최종검사여부, 자동입고여부. 행의 생산사업장은 조회조건 값(기본값 `@cond.biz_unit_seq`)이다.
- 규칙: 생산사업장은 사업단위와 1:1이라 `생산여부`가 켜진 사업단위만 쓸 수 있다. 같은 생산사업장에 같은 품목은 한 번만 둔다.
  최종검사여부·자동입고여부의 기본값은 켜짐이다. 품목의 수입검사여부(01)와는 별개다. 사용하지 않는 공정흐름유형·차수와 사용하지 않는 창고는
  새로 고를 수 없다. 이 화면의 값은 MES로 보내지 않는다(9.1절 IF-MES-01 목록에 없다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaBizUnit, DaItem, DaWh
from ..models import PdRoutingType, PdSiteItem

COLS = [
    F("site_item_seq", "생산사업장별생산품목", "int", hidden=True),
    F("biz_unit_seq", "생산사업장", "int", hidden=True, key_edit=True, default="@cond.biz_unit_seq"),
    F("item_seq", "품번", "help", help="item", required=True, key_edit=True, width=130),
    F("item_nm", "품명", readonly=True, width=200),
    F("routing_seq", "공정흐름차수명", "help", help="routing", required=True, width=170),
    F("rev_name", "차수명", readonly=True, width=140),
    F("prod_dept_seq", "생산부서", "help", help="dept", help_ctx=["biz_unit_seq"], width=140),
    F("in_wh_seq", "생산입고기본창고", "help", help="pd_wh", required=True, help_ctx=["biz_unit_seq"], width=150),
    F("is_final_insp", "최종검사여부", "check", default=True, width=80),
    F("is_auto_in", "자동입고여부", "check", default=True, width=80),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPDSiteItem")
class SiteItemScreen(Screen):
    name = "생산사업장별생산품목등록"
    kind = "입력"
    cond = [F("biz_unit_seq", "생산사업장", "help", help="biz_unit", required=True, default="my_biz_unit"),
            F("class_s_seq", "품목소분류", "help", help="item_class_s"), F("item_name", "품명"), F("item_no", "품번")]
    sheets = [Sheet(id="sheet1", label="생산품목", key=["site_item_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pd_site_item"], key="site_item_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = (select(PdSiteItem, DaItem).join(DaItem, DaItem.item_seq == PdSiteItem.item_seq)
             .where(PdSiteItem.biz_unit_seq == cond["biz_unit_seq"]).order_by(DaItem.item_no))
        if cond.get("class_s_seq"):
            q = q.where(DaItem.class_s_seq == cond["class_s_seq"])
        if cond.get("item_name"):
            q = q.where(DaItem.item_name.contains(cond["item_name"]))
        if cond.get("item_no"):
            q = q.where(DaItem.item_no.contains(cond["item_no"]))
        rows = [{c.name: getattr(si, c.name, None) for c in COLS if c.name not in ("item_nm", "rev_name")} for si, _ in s.execute(q)]
        fill_help(s, rows, "item_seq", "item")
        fill_help(s, rows, "routing_seq", "routing")
        fill_help(s, rows, "prod_dept_seq", "dept")
        fill_help(s, rows, "in_wh_seq", "pd_wh")
        revs = {r.routing_seq: r.rev_name for r in s.scalars(select(PdRoutingType))}
        for r in rows:
            r["rev_name"] = revs.get(r["routing_seq"])
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen: set[tuple[int, int]] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            st = row.get("_state")
            cur = s.get(PdSiteItem, row["site_item_seq"]) if st == "U" and row.get("site_item_seq") else None
            if st == "A":
                bu = s.get(DaBizUnit, row.get("biz_unit_seq")) if row.get("biz_unit_seq") else None
                if bu is None or not bu.is_factory:
                    errs.add("sheet1", i, "biz_unit_seq", "생산사업장은 생산여부가 켜진 사업단위여야 합니다.")
                elif row.get("item_seq"):
                    pair = (bu.biz_unit_seq, row["item_seq"])
                    if pair in seen or s.scalars(select(PdSiteItem.site_item_seq).where(
                            PdSiteItem.biz_unit_seq == pair[0], PdSiteItem.item_seq == pair[1])).first() is not None:
                        errs.add("sheet1", i, "item_seq", "이 생산사업장에 같은 품목이 이미 등록되어 있습니다.")
                    seen.add(pair)
                if row.get("item_seq") and s.get(DaItem, row["item_seq"]) is None:
                    errs.add("sheet1", i, "item_seq", "없는 품목입니다.")
            if row.get("routing_seq"):
                r = s.get(PdRoutingType, row["routing_seq"])
                if r is None:
                    errs.add("sheet1", i, "routing_seq", "없는 공정흐름유형·차수입니다.")
                elif not r.use_yn and (cur is None or cur.routing_seq != r.routing_seq):
                    errs.add("sheet1", i, "routing_seq", f"사용하지 않는 공정흐름유형·차수입니다({r.routing_cd} {r.routing_rev}).")
            if row.get("in_wh_seq"):
                w = s.get(DaWh, row["in_wh_seq"])
                if w is None:
                    errs.add("sheet1", i, "in_wh_seq", "없는 창고입니다.")
                elif not w.use_yn and (cur is None or cur.in_wh_seq != w.wh_seq):
                    errs.add("sheet1", i, "in_wh_seq", f"사용하지 않는 창고입니다({w.wh_cd}).")

        saved = save_rows(s, PdSiteItem, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["site_item_seq"],
                          validate=validate)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
