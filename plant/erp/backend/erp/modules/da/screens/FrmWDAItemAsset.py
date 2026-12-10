"""품목자산분류 (ERP 01 5.44절, 3.4절 seed).

머리의 `품목자산분류설정구분`(라디오)이 `품목자산분류등록` / `처리계정등록` / `코드도움설정` 셋 중 하나를 고르고,
셋은 같은 행(`da_item_asset`)을 다른 열로 보는 시트다. 화면 틀은 설정구분 값에 맞는 탭을 보인다(탭 id가 값과 같다).
저장은 세 시트의 바뀐 행을 한꺼번에 받는다.

- 시스템 행(3.4절 `프로젝트제품`)은 지울 수 없다. 품목이 있는 자산분류는 지울 수 없다. 자산분류명은 유일하다(6.7절).
- 처리계정 열(재고자산·매출·매출원가·재료비 계정)은 05의 계정과목 코드도움(`account`)을 쓴다. 코드도움이 아직 없어도 값은 오간다.
- 코드도움설정은 품목 코드도움(`item`)이 `help_for`로 읽는다.
- 설계서 5.44절 시트 열에 없는 `평가구분`(1116)을 등록 시트에 더했다: 3.4절·6.7절이 이 칸을 자산분류의 속성으로 정하고 있어
  새 자산분류의 평가구분을 정할 곳이 필요하다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Head, Screen, ScreenContext, Sheet, Tab, save_rows, screen

from ....lookups import LOOKUPS, fill_help
from ..models import DaItem, DaItemAsset

HEAD = [F("setting_kind", "품목자산분류설정구분", "select", default="asset", options=[
    {"value": "asset", "label": "품목자산분류등록"}, {"value": "acct", "label": "처리계정등록"},
    {"value": "help", "label": "코드도움설정"}])]
ASSET_COLS = [
    F("asset_seq", "품목자산분류", "int", hidden=True),
    F("asset_name", "품목자산분류명", required=True, width=160),
    F("item_group", "제상품/자재구분", "code", major="1115", required=True),
    F("eval_group", "평가구분", "code", major="1116"),
    F("is_stock", "재고관리여부", "check", default=True),
    F("sort_order", "순서", "int", width=60),
    F("use_yn", "사용여부", "check", default=True),
    F("is_system", "시스템", "check", readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
ACCT_COLS = [
    F("asset_seq", "품목자산분류", "int", hidden=True),
    F("asset_name", "품목자산분류", readonly=True),
    F("inv_acc_seq", "재고자산계정", "help", help="account"),
    F("sales_acc_seq", "매출계정", "help", help="account"),
    F("cogs_acc_seq", "매출원가계정", "help", help="account"),
    F("material_acc_seq", "재료비계정", "help", help="account"),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
HELP_COLS = [
    F("asset_seq", "품목자산분류", "int", hidden=True),
    F("asset_name", "품목자산분류", readonly=True),
    F("help_purchase", "구매 품명", "check"), F("help_sales", "영업 품명", "check"), F("help_prod", "생산 품명", "check"),
    F("help_os", "외주 품명", "check"), F("help_logis", "물류 품명", "check"), F("help_mat", "자재 품명", "check"),
    F("help_bom", "BOM품명", "check"), F("help_input", "투입 품명", "check"), F("help_pjt", "프로젝트 품명", "check"),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWDAItemAsset")
class ItemAssetScreen(Screen):
    name = "품목자산분류"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]  # 시트 행을 더하고 지운다. 문서 단위 신규·삭제는 없다
    change_log = ChangeLog(tables=["da_item_asset"], key="asset_seq")
    head = Head(key=["setting_kind"], fields=HEAD)
    tabs = [Tab(id="asset", label="품목자산분류등록", blocks=["asset"]), Tab(id="acct", label="처리계정등록", blocks=["acct"]),
            Tab(id="help", label="코드도움설정", blocks=["help"])]
    sheets = [
        Sheet(id="asset", label="품목자산분류등록", key=["asset_seq"], columns=ASSET_COLS),
        Sheet(id="acct", label="처리계정등록", key=["asset_seq"], columns=ACCT_COLS, row_add=False, row_delete=False),
        Sheet(id="help", label="코드도움설정", key=["asset_seq"], columns=HELP_COLS, row_add=False, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        assets = list(s.scalars(select(DaItemAsset).order_by(DaItemAsset.sort_order, DaItemAsset.asset_seq)))
        out = {}
        for sid, cols in (("asset", ASSET_COLS), ("acct", ACCT_COLS), ("help", HELP_COLS)):
            out[sid] = {"rows": [{c.name: getattr(a, c.name, None) for c in cols} for a in assets]}
        if "account" in LOOKUPS:  # 05가 계정과목 코드도움을 등록한 뒤에만 이름을 채운다
            for f in ("inv_acc_seq", "sales_acc_seq", "cogs_acc_seq", "material_acc_seq"):
                fill_help(s, out["acct"]["rows"], f, "account")
        return {"head": {"setting_kind": "asset"}, "sheets": out}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        n = 0

        def only_update(block):
            def v(row, i, errs):
                if row.get("_state") in ("A", "D"):
                    errs.add(block, i, None, "이 시트에서는 행을 더하거나 지울 수 없습니다. 품목자산분류등록에서 합니다.")
            return v

        def validate_asset(row, i, errs):
            name = (row.get("asset_name") or "").strip()
            q = select(DaItemAsset).where(DaItemAsset.asset_name == name)
            if row.get("_state") == "U":
                q = q.where(DaItemAsset.asset_seq != row.get("asset_seq"))
            if name and s.scalars(q.limit(1)).first() is not None:
                errs.add("asset", i, "asset_name", f"품목자산분류명 {name}이(가) 이미 있습니다.")
            if row.get("_state") != "U":
                return
            cur = s.get(DaItemAsset, row.get("asset_seq"))
            if cur is None:
                return

            def changed(field: str) -> bool:
                if field not in row:
                    return False
                new, old = row.get(field), getattr(cur, field)
                if isinstance(new, str):
                    new = new.strip()
                return (new or None) != (old or None)

            # 시스템 행(3.4절 `프로젝트제품`)의 이름·구분은 `is_valued_for`(7.12절)가 기대고 있어 바꿀 수 없다.
            if cur.is_system:
                for f, label in (("asset_name", "품목자산분류명"), ("item_group", "제상품/자재구분"), ("eval_group", "평가구분")):
                    if changed(f):
                        errs.add("asset", i, f, f"{cur.asset_name}은(는) 시스템 행이라 {label}을(를) 바꿀 수 없습니다.")
            # 품목이 달린 분류는 구분을 바꾸지 않는다: 수불이 생긴 뒤 평가가 바뀌면 안 된다(7.12절).
            elif (changed("item_group") or changed("eval_group")) and s.scalar(
                    select(func.count()).select_from(DaItem).where(DaItem.asset_seq == cur.asset_seq)):
                f = "item_group" if changed("item_group") else "eval_group"
                errs.add("asset", i, f, f"{cur.asset_name}에 품목이 있어 제상품/자재구분·평가구분을 바꿀 수 없습니다. "
                                        "새 품목자산분류를 만들어 품목을 옮기십시오.")

        def before_delete(a: DaItemAsset, i: int) -> None:
            if a.is_system:
                raise Conflict(f"{a.asset_name}은(는) 시스템 행이라 지울 수 없습니다.")
            if s.scalar(select(func.count()).select_from(DaItem).where(DaItem.asset_seq == a.asset_seq)):
                raise Conflict(f"{a.asset_name}에 품목이 있어 지울 수 없습니다. 사용여부를 끄십시오.")

        errs = Errors()
        for sid, cols in (("acct", ACCT_COLS), ("help", HELP_COLS)):
            for i, r in enumerate(sheets.get(sid, [])):
                if r.get("_state") in ("A", "D"):
                    errs.add(sid, i, None, "이 시트에서는 행을 더하거나 지울 수 없습니다. 품목자산분류등록에서 합니다.")
        errs.raise_if_any()
        n += len(save_rows(s, DaItemAsset, sheets.get("asset", []), parent={}, fields=ASSET_COLS, block="asset",
                           serl=None, key=["asset_seq"], validate=validate_asset, before_delete=before_delete))
        for sid, cols in (("acct", ACCT_COLS), ("help", HELP_COLS)):
            n += len(save_rows(s, DaItemAsset, sheets.get(sid, []), parent={}, fields=cols, block=sid, serl=None,
                               key=["asset_seq"], validate=only_update(sid)))
        return {"key": {"setting_kind": (head or {}).get("setting_kind") or "asset"}, "message": f"저장했습니다({n}건)."}
