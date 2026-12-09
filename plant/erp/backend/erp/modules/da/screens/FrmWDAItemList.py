"""품목조회 (ERP 01 5.50절).

- 조건: 품목자산분류, 품목 대·중·소분류, 품명, 품번, 규격, 품목상태, 프로젝트, ☐프로젝트품목포함.
  프로젝트와 함께 만들어진 품목(프로젝트품목구분이 있는 품목)은 `프로젝트품목포함`을 켜거나 프로젝트를 고르면 나온다.
- Jump [품목등록]·[자재등록]은 고른 행 하나로 그 화면을 연다(`{key: {item_seq}}`). 행을 두 번 누르면 `열기`가 돌고
  자산분류의 제상품/자재에 맞는 화면을 연다(응답의 `program_id`).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ..models import DaItem, DaItemAsset
from ..services import DATA_ORIGINS, SEC_GRADES, PJT_NO_RESOLVERS

COLS = [
    F("item_seq", "품목", "int", hidden=True),
    F("item_name", "품명", width=200),
    F("item_no", "품번", width=140),
    F("spec", "규격", width=160),
    F("asset_seq", "품목자산분류", "help", help="item_asset"),
    F("base_unit_seq", "기준단위", "help", help="unit"),
    F("item_status", "품목상태", "code", major="1105"),
    F("dom_imp", "내외자구분", "code", major="1106"),
    F("class_l_seq", "품목대분류", "help", help="item_class_l"),
    F("class_m_seq", "품목중분류", "help", help="item_class_m"),
    F("class_s_seq", "품목소분류", "help", help="item_class_s"),
    F("proc_type", "조달구분", "code", major="1107"),
    F("in_insp_yn", "수입검사여부", "check"),
    F("is_valued", "평가대상", "check"),
    F("pjt_no", "프로젝트번호"),
    F("pjt_item_kind", "프로젝트품목구분", "code", major="1114"),
    F("sec_grade", "등급", "select",
      options=[{"value": k, "label": v} for k, v in SEC_GRADES.items()]),
    F("data_origin", "출처", "select",
      options=[{"value": k, "label": v} for k, v in DATA_ORIGINS.items()]),
]


@screen("FrmWDAItemList")
class ItemListScreen(Screen):
    name = "품목조회"
    kind = "조회"
    cond = [
        F("asset_seq", "품목자산분류", "help", help="item_asset"),
        F("class_l_seq", "품목대분류", "help", help="item_class_l"),
        F("class_m_seq", "품목중분류", "help", help="item_class_m", help_ctx=["class_l_seq"]),
        F("class_s_seq", "품목소분류", "help", help="item_class_s", help_ctx=["class_l_seq", "class_m_seq"]),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("spec", "규격"),
        F("item_status", "품목상태", "code", major="1105"),
        # 프로젝트 코드도움(`pjt`)은 02가 등록한다
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("include_pjt", "프로젝트품목포함", "check"),
    ]
    jumps = [
        Jump(id="to_item", label="품목등록", target="FrmWDAItem", **{"from": "list"}),
        Jump(id="to_material", label="자재등록", target="FrmWDAMaterial", **{"from": "list"}),
        Jump(id="open_item", label="열기", target="FrmWDAItem", **{"from": "list"}),
    ]
    sheets = [Sheet(id="list", label="품목", key=["item_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, dblclick_jump="open_item")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(DaItem).order_by(DaItem.item_no)
        for f in ("asset_seq", "class_l_seq", "class_m_seq", "class_s_seq", "item_status", "pjt_seq"):
            if cond.get(f):
                q = q.where(getattr(DaItem, f) == cond[f])
        for f in ("item_name", "item_no", "spec"):
            if cond.get(f):
                q = q.where(getattr(DaItem, f).contains(cond[f]))
        if not cond.get("include_pjt") and not cond.get("pjt_seq"):
            q = q.where(DaItem.pjt_item_kind.is_(None))
        rows = []
        pjt_nos: dict[int, str | None] = {}
        for it in s.scalars(q):
            r = {f.name: getattr(it, f.name, None) for f in COLS}
            if it.pjt_seq and it.pjt_seq not in pjt_nos:
                pjt_nos[it.pjt_seq] = next((n for fn in PJT_NO_RESOLVERS if (n := fn(s, it.pjt_seq))), None)
            r["pjt_no"] = pjt_nos.get(it.pjt_seq)
            rows.append(r)
        for f, kind in (("asset_seq", "item_asset"), ("base_unit_seq", "unit"), ("class_l_seq", "item_class"),
                        ("class_m_seq", "item_class"), ("class_s_seq", "item_class")):
            fill_help(s, rows, f, kind)
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def _open(self, ctx: ScreenContext, rows: list[dict], want: str | None) -> dict:
        s = ctx.session
        if not rows or not rows[0].get("item_seq"):
            raise NotFound("열 품목을 고르십시오.")
        it = s.get(DaItem, int(rows[0]["item_seq"]))
        if it is None:
            raise NotFound("품목이 없습니다. 다시 조회하십시오.")
        a = s.get(DaItemAsset, it.asset_seq)
        is_material = a is not None and a.item_group == code("1115", "자재", session=s)
        target = "FrmWDAMaterial" if is_material else "FrmWDAItem"
        if want and want != target:
            raise Conflict("자재 품목은 자재등록, 제상품 품목은 품목등록에서 엽니다."
                           if not is_material else "이 품목은 자재입니다. 자재등록으로 여십시오.")
        return {"program_id": target, "key": {"item_seq": it.item_seq}}

    def jump_to_item(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(ctx, rows, "FrmWDAItem")

    def jump_to_material(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return self._open(ctx, rows, "FrmWDAMaterial")

    def jump_open_item(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """두 번 누름: 제상품이면 품목등록, 자재면 자재등록."""
        return self._open(ctx, rows, None)
