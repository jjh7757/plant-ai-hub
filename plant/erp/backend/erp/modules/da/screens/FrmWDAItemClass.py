"""품목대중소분류 (ERP 01 5.45절).

왼쪽에 분류 트리(대 > 중 > 소를 들여쓴 목록), 오른쪽에 그 분류와 아래 분류들의 시트(고칠 수 있다).
왼쪽 첫 행 `(전체)`를 고르면 오른쪽에 모든 분류가 나온다. 새 대분류는 `(전체)`를 고른 채 상위분류 없이 더한다.

- 분류구분(대·중·소)은 새 행에서만 정하고(key_edit), 상위분류는 중·소일 때 필수·바로 위 층이어야 하고 대분류는 비운다.
  (설계서 5.45절은 분류구분을 회색으로 두었지만 새 행에서 층을 정할 다른 수단이 없어 새 행에서만 고치게 했다.)
- 품목은 소분류를 고르면 중·대분류가 따라 정해진다(`da_item`의 세 칸). 그래서 품목이 쓰는 분류는 지울 수 없고,
  품목이 쓰는 분류의 상위분류는 바꿀 수 없다(품목에 저장된 중·대분류가 어긋나므로). 아래 분류가 있는 분류도 지울 수 없다.
- 분류코드는 분류 전체에서 유일하게 했다(설계서가 유일 범위를 적지 않았다).
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Conflict, Errors
from plant_common.screen import ChangeLog, F, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ..models import DaItem, DaItemClass

LEVELS = [{"value": 1, "label": "대"}, {"value": 2, "label": "중"}, {"value": 3, "label": "소"}]
TREE_COLS = [
    F("class_seq", "분류", "int", hidden=True),
    F("tree_name", "분류", readonly=True, width=240),
    F("class_level", "분류구분", "int", hidden=True),
]
CLASS_COLS = [
    F("class_seq", "분류", "int", hidden=True),
    F("class_level", "분류구분", "select", required=True, key_edit=True, options=LEVELS, width=70),
    F("class_cd", "분류코드", required=True, width=100),
    F("class_name", "분류명", required=True, width=180),
    F("up_class_seq", "상위분류", "help", help="item_class", help_ctx=["class_level"]),
    F("sort_order", "순서", "int", width=60),
    F("use_yn", "사용여부", "check", default=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _tree(s, root: int | None) -> list[DaItemClass]:
    """root가 없거나 0이면 전부, 있으면 그 분류와 아래 분류(트리 순서)."""
    allc = list(s.scalars(select(DaItemClass).order_by(DaItemClass.sort_order, DaItemClass.class_cd)))
    kids: dict[int | None, list[DaItemClass]] = {}
    for c in allc:
        kids.setdefault(c.up_class_seq, []).append(c)
    out: list[DaItemClass] = []

    def walk(c: DaItemClass):
        out.append(c)
        for k in kids.get(c.class_seq, []):
            walk(k)

    if root:
        r = next((c for c in allc if c.class_seq == root), None)
        if r is not None:
            walk(r)
    else:
        for c in kids.get(None, []):
            walk(c)
    return out


@screen("FrmWDAItemClass")
class ItemClassScreen(Screen):
    name = "품목대중소분류"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["tree"], left_width=300)
    change_log = ChangeLog(tables=["da_item_class"], key="class_seq")
    sheets = [
        Sheet(id="tree", label="분류 트리", key=["class_seq"], columns=TREE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="class", label="분류", key=["class_seq"], columns=CLASS_COLS),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            rows = [{"class_seq": 0, "tree_name": "(전체)", "class_level": 0}]
            rows += [{"class_seq": c.class_seq, "class_level": c.class_level,
                      "tree_name": "　" * (c.class_level - 1) + c.class_name} for c in _tree(s, None)]
            return {"head": None, "sheets": {"tree": {"rows": rows}}}
        root = int(key.get("class_seq") or 0)
        rows = [{c.name: getattr(x, c.name) for c in CLASS_COLS} for x in _tree(s, root)]
        fill_help(s, rows, "up_class_seq", "item_class")
        return {"head": None, "sheets": {"class": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("class", [])

        def validate(row, i, errs: Errors) -> None:
            st = row.get("_state")
            lv = row.get("class_level")
            up = row.get("up_class_seq")
            cur = s.get(DaItemClass, row.get("class_seq")) if st == "U" else None
            if cur is not None:
                lv = cur.class_level  # 층은 새 행에서만 정한다
            if lv not in (1, 2, 3):
                errs.add("class", i, "class_level", "분류구분은 대·중·소 중 하나입니다.")
                return
            if lv == 1 and up:
                errs.add("class", i, "up_class_seq", "대분류는 상위분류를 비웁니다.")
            if lv > 1:
                u = s.get(DaItemClass, up) if up else None
                if u is None:
                    errs.add("class", i, "up_class_seq", "중·소분류는 상위분류가 필수입니다.")
                elif u.class_level != lv - 1:
                    errs.add("class", i, "up_class_seq", f"{'중' if lv == 2 else '소'}분류의 상위분류는 {'대' if lv == 2 else '중'}분류여야 합니다.")
            if cur is not None and (cur.up_class_seq or None) != (up or None) and _item_uses(s, cur):
                errs.add("class", i, "up_class_seq", "품목이 쓰는 분류의 상위분류는 바꿀 수 없습니다.")
            cd = (row.get("class_cd") or "").strip()
            q = select(DaItemClass).where(DaItemClass.class_cd == cd)
            if cur is not None:
                q = q.where(DaItemClass.class_seq != cur.class_seq)
            if cd and s.scalars(q.limit(1)).first() is not None:
                errs.add("class", i, "class_cd", f"분류코드 {cd}가 이미 있습니다.")

        def before_delete(c: DaItemClass, i: int) -> None:
            if s.scalar(select(func.count()).select_from(DaItemClass).where(DaItemClass.up_class_seq == c.class_seq)):
                raise Conflict(f"분류 {c.class_name} 아래에 분류가 있어 지울 수 없습니다.")
            if _item_uses(s, c):
                raise Conflict(f"분류 {c.class_name}을(를) 품목이 쓰고 있어 지울 수 없습니다. 사용여부를 끄십시오.")

        saved = save_rows(s, DaItemClass, rows, parent={}, fields=CLASS_COLS, block="class", serl=None,
                          key=["class_seq"], validate=validate, before_delete=before_delete)
        return {"key": {"class_seq": 0}, "message": f"저장했습니다({len(saved)}건)."}


def _item_uses(s, c: DaItemClass) -> bool:
    col = {1: DaItem.class_l_seq, 2: DaItem.class_m_seq, 3: DaItem.class_s_seq}[c.class_level]
    return bool(s.scalar(select(func.count()).select_from(DaItem).where(col == c.class_seq)))
