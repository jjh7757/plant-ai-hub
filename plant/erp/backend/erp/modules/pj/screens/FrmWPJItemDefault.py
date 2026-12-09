"""품목생성기본값등록 (ERP 02 5.1절 S03, 3.2절) — 머리 없이 시트만 있는 입력 화면.

- 사업단위 + 품목자산분류 + 품목소분류는 한 줄만. 자산분류·소분류는 01의 테이블(`da_item_asset`, `da_item_class`의 소분류)이다.
- 이 화면은 값만 두고 아무 처리도 부르지 않는다. 자동 생성 품목(프로젝트·유형·호기·재료자원 비표준품)은 이 값을 01의 `create_item`에 넘긴다.
- 기본 공정흐름유형은 04의 공정흐름유형(`pd_routing_type`)을 고른다. S33이 조달구분 사내제작인 비표준품을 저장할 때 04에 넘긴다.
- 사업단위는 설계서의 시트 열 목록에 없지만 유일 키(사업단위 + 자산분류 + 소분류)의 일부라 첫 열로 둔다 [자체].
- 지우기 [자체]: 프로젝트유형이 품목을 자동 생성하는 데 쓰는 마지막 `프로젝트제품` 기본값은 지울 수 없다(미사용으로 바꾼다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from erp.lookups import fill_help
from erp.modules.da.models import DaBizUnit, DaItemAsset, DaItemClass, DaUnit
from erp.modules.pd.models import PdRoutingType

from ..models import PjItemDefault, PjType

COLS = [
    F("item_default_seq", "품목생성기본값", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, key_edit=True, default="@cond.biz_unit_seq", width=100),
    F("asset_seq", "품목자산분류", "help", help="item_asset", required=True, key_edit=True, default="@cond.asset_seq", width=130),
    F("class_s_seq", "품목소분류", "help", help="item_class_s", required=True, key_edit=True, default="@cond.class_s_seq", width=140),
    F("stock_unit_seq", "재고단위", "help", help="unit", required=True, width=80),
    F("item_status_cd", "품목상태", "code", major="1105", required=True, width=80),
    F("in_out_cd", "내외자구분", "code", major="1106", required=True, width=80),
    F("lot_yn", "Lot 관리여부", "check", width=80),  # [재고/창고정보]
    F("vat_kind_cd", "부가세종류", "code", major="1108", required=True, width=90),  # [영업정보]
    F("vat_type_cd", "부가세구분", "code", major="1109", required=True, width=80),
    F("sale_vat_incl_yn", "판매단가에 부가세포함", "check", width=120),
    F("pur_vat_incl_yn", "구매단가에 부가세포함", "check", width=120),  # [구매정보]
    F("routing_seq", "기본 공정흐름유형", "help", help="routing", width=130),  # [생산정보]
    F("is_unused", "미사용", "check", width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _fill(s, rows: list[dict]) -> list[dict]:
    fill_help(s, rows, "biz_unit_seq", "biz_unit")
    fill_help(s, rows, "asset_seq", "item_asset")
    fill_help(s, rows, "class_s_seq", "item_class")
    fill_help(s, rows, "stock_unit_seq", "unit")
    fill_help(s, rows, "routing_seq", "routing")
    return rows


@screen("FrmWPJItemDefault")
class ItemDefaultScreen(Screen):
    name = "품목생성기본값등록"
    kind = "입력"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit"),
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("class_s_seq", "품목소분류", "help", help="item_class_s"),
    ]
    sheets = [Sheet(id="sheet1", label="품목생성기본값", key=["item_default_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["pj_item_default"], key="item_default_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(PjItemDefault).order_by(PjItemDefault.biz_unit_seq, PjItemDefault.asset_seq, PjItemDefault.class_s_seq)
        for f in ("biz_unit_seq", "asset_seq", "class_s_seq"):
            if cond.get(f):
                q = q.where(getattr(PjItemDefault, f) == cond[f])
        rows = [{c.name: getattr(d, c.name) for c in COLS} for d in s.scalars(q)]
        return {"head": None, "sheets": {"sheet1": {"rows": _fill(s, rows)}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        seen: set[tuple] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row.get("_state") == "A":
                for f, model, what in (("biz_unit_seq", DaBizUnit, "사업단위"), ("asset_seq", DaItemAsset, "품목자산분류")):
                    if row.get(f) and s.get(model, row[f]) is None:
                        errs.add("sheet1", i, f, f"없는 {what}입니다.")
                cls = s.get(DaItemClass, row["class_s_seq"]) if row.get("class_s_seq") else None
                if row.get("class_s_seq") and (cls is None or cls.class_level != 3):
                    errs.add("sheet1", i, "class_s_seq", "품목소분류(소분류)만 고를 수 있습니다.")
                k = (row.get("biz_unit_seq"), row.get("asset_seq"), row.get("class_s_seq"))
                dup = s.scalars(select(PjItemDefault.item_default_seq).where(
                    PjItemDefault.biz_unit_seq == k[0], PjItemDefault.asset_seq == k[1], PjItemDefault.class_s_seq == k[2])).first()
                if dup is not None or k in seen:
                    errs.add("sheet1", i, "class_s_seq", "같은 사업단위·품목자산분류·품목소분류의 기본값이 이미 있습니다.")
                seen.add(k)
            if row.get("stock_unit_seq") and s.get(DaUnit, row["stock_unit_seq"]) is None:
                errs.add("sheet1", i, "stock_unit_seq", "없는 재고단위입니다.")
            if row.get("routing_seq") and s.get(PdRoutingType, row["routing_seq"]) is None:
                errs.add("sheet1", i, "routing_seq", "없는 공정흐름유형입니다.")

        def before_delete(d: PjItemDefault, i: int) -> None:
            asset = s.get(DaItemAsset, d.asset_seq)
            if asset is None or asset.asset_name != "프로젝트제품":
                return
            others = s.scalars(select(PjItemDefault.item_default_seq).where(
                PjItemDefault.asset_seq == d.asset_seq, PjItemDefault.class_s_seq == d.class_s_seq,
                PjItemDefault.item_default_seq != d.item_default_seq, PjItemDefault.is_unused == False)).first()  # noqa: E712
            if others is None:
                users = [t.type_name for t in s.scalars(select(PjType).where(PjType.class_s_seq == d.class_s_seq))
                         if code_name(t.item_gen_cd) in ("프로젝트유형별생성", "프로젝트별생성")]
                if users:
                    raise Conflict(f"프로젝트유형 '{users[0]}' 등이 이 품목소분류로 품목을 자동 생성합니다. 기본값을 지우지 말고 미사용으로 바꾸십시오.")

        saved = save_rows(s, PjItemDefault, rows, parent={}, fields=COLS, block="sheet1", serl=None, key=["item_default_seq"],
                          validate=validate, before_delete=before_delete)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
