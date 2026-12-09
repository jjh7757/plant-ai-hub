"""관리항목등록 (ERP 05 5.9절) — 프로세스 메뉴 `ACB-001` [회계] 기본정보. 견본: 왼쪽 목록 + 오른쪽 상세(`FrmWSYMinorCode`).

- 왼쪽 시트 `items`(`select_query`): 관리항목·값원천·사용여부. 행을 고르면 `key = {mgmt_item_seq}`로 다시 조회해 머리와 오른쪽 `values`만 준다.
- 오른쪽 시트 `values`: 값원천이 직접값일 때만 둔다. 관리항목값코드·관리항목값·상위값(관리항목하위, 같은 관리항목의 값)·사용여부·순서.
  새 관리항목은 먼저 저장한 뒤 골라서 값을 넣는다(값의 부모 키가 저장 뒤에 생긴다).
- 규칙: 전표가 쓴 관리항목은 삭제할 수 없고 값원천을 바꿀 수 없다. 계정이 관리항목으로 쓰는 항목은 삭제할 수 없다. 전표가 쓴 관리항목값은
  삭제할 수 없고 코드·이름을 바꿀 수 없다(전표에는 값의 이름이 글로 남는다). 상위값이 있는 값(하위 값이 매달린 값)은 지울 수 없다. [자체: 설계서는 규칙을 적지 않았다]
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ..constants import VALUE_SOURCES
from .. import master_services as ms
from ..models import AcMgmtItem, AcMgmtItemValue

ITEM_COLS = [
    F("mgmt_item_seq", "관리항목", "int", hidden=True),
    F("mgmt_name", "관리항목", required=True, width=140),
    F("value_source", "값원천", "select", required=True, width=100, options=ms.options(VALUE_SOURCES)),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
VALUE_COLS = [
    F("mgmt_item_seq", "관리항목", "int", hidden=True, default="@head.mgmt_item_seq"),
    F("value_seq", "값", "int", hidden=True),
    F("value_code", "관리항목값코드", required=True, width=110),
    F("value_name", "관리항목값", required=True, width=160),
    F("parent_value_seq", "상위값", "help", help="ac_mgmt_item_value", help_ctx=["mgmt_item_seq"], width=120),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("sort_no", "순서", "int", width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWACMgmtItem")
class MgmtItemScreen(Screen):
    name = "관리항목등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["items"], left_width=360)
    head = Head(key=["mgmt_item_seq"], fields=[
        F("mgmt_item_seq", "관리항목", "int", hidden=True),
        F("mgmt_name", "관리항목", readonly=True),
        F("value_source", "값원천", "select", readonly=True, options=ms.options(VALUE_SOURCES)),
    ])
    sheets = [
        Sheet(id="items", label="관리항목", key=["mgmt_item_seq"], columns=ITEM_COLS, select_query=True),
        Sheet(id="values", label="관리항목값", key=["mgmt_item_seq", "value_seq"], columns=VALUE_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            rows = [{f.name: getattr(i, f.name) for f in ITEM_COLS}
                    for i in s.scalars(select(AcMgmtItem).order_by(AcMgmtItem.mgmt_item_seq))]
            return {"head": None, "sheets": {"items": {"rows": rows}}}
        item = s.get(AcMgmtItem, int(key.get("mgmt_item_seq") or 0))
        if item is None:
            raise NotFound("관리항목이 없습니다.")
        vals = list(s.scalars(select(AcMgmtItemValue).where(AcMgmtItemValue.mgmt_item_seq == item.mgmt_item_seq)
                              .order_by(AcMgmtItemValue.sort_no, AcMgmtItemValue.value_seq)))
        names = {v.value_seq: (v.value_code, v.value_name) for v in vals}
        rows = []
        for v in vals:
            r = {f.name: getattr(v, f.name) for f in VALUE_COLS}
            r["parent_value_cd"], r["parent_value_nm"] = names.get(v.parent_value_seq, (None, None))
            rows.append(r)
        head = {"mgmt_item_seq": item.mgmt_item_seq, "mgmt_name": item.mgmt_name, "value_source": item.value_source}
        return {"head": head, "sheets": {"values": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        item_rows, value_rows = sheets.get("items", []), sheets.get("values", [])
        self._save_items(s, item_rows)
        key = None
        if any(r.get("_state") in ("A", "U", "D") for r in value_rows):
            item = s.get(AcMgmtItem, int((head or {}).get("mgmt_item_seq") or 0)) if head else None
            if item is None:
                raise NotFound("값을 넣을 관리항목을 왼쪽에서 고르십시오.")
            self._save_values(s, item, value_rows)
            key = {"mgmt_item_seq": item.mgmt_item_seq}
        return {"key": key, "message": "저장했습니다."}

    def _save_items(self, s, rows: list[dict]) -> None:
        names = {i.mgmt_name: i.mgmt_item_seq for i in s.scalars(select(AcMgmtItem))}

        def validate(row: dict, i: int, errs: Errors) -> None:
            me = row.get("mgmt_item_seq") or -(i + 1)
            other = names.get((row.get("mgmt_name") or "").strip())
            if other is not None and other != me:
                errs.add("items", i, "mgmt_name", f"같은 이름의 관리항목이 있습니다: {row['mgmt_name']}")
            if row.get("value_source") not in VALUE_SOURCES:
                errs.add("items", i, "value_source", "값원천을 목록에서 고르십시오.")
            if row.get("_state") == "U":
                it = s.get(AcMgmtItem, row.get("mgmt_item_seq"))
                if it is not None and not ms.same(row.get("value_source"), it.value_source) and ms.mgmt_item_slip_used(s, it.mgmt_item_seq):
                    errs.add("items", i, "value_source", "전표에 쓰인 관리항목은 값원천을 바꿀 수 없습니다. 사용여부만 끌 수 있습니다.")
            names[(row.get("mgmt_name") or "").strip()] = me

        def before_delete(it: AcMgmtItem, i: int) -> None:
            if ms.mgmt_item_slip_used(s, it.mgmt_item_seq):
                raise Conflict(f"관리항목 {it.mgmt_name}은(는) 전표에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            accts = ms.mgmt_item_accounts(s, it.mgmt_item_seq)
            if accts:
                raise Conflict(f"관리항목 {it.mgmt_name}은(는) 계정과목({', '.join(accts[:5])})이 쓰고 있어 지울 수 없습니다.")
            for v in ms.used_mgmt_values_of(s, it):
                s.delete(v)
            s.flush()  # 값을 먼저 지워야 관리항목 행을 지울 수 있다(외래 키)

        save_rows(s, AcMgmtItem, rows, parent={}, fields=ITEM_COLS, block="items", serl=None, key=["mgmt_item_seq"],
                  validate=validate, before_delete=before_delete)

    def _save_values(self, s, item: AcMgmtItem, rows: list[dict]) -> None:
        if item.value_source != "DIRECT":
            raise Conflict(f"값원천이 {VALUE_SOURCES.get(item.value_source, item.value_source)}인 관리항목은 값을 직접 넣지 않습니다.")
        existing = {v.value_seq: v for v in s.scalars(select(AcMgmtItemValue).where(AcMgmtItemValue.mgmt_item_seq == item.mgmt_item_seq))}
        codes_seen: dict[str, int] = {v.value_code: v.value_seq for v in existing.values()}

        def validate(row: dict, i: int, errs: Errors) -> None:
            cd = (row.get("value_code") or "").strip()
            me = row.get("value_seq") or -(i + 1)
            if cd in codes_seen and codes_seen[cd] != me:
                errs.add("values", i, "value_code", f"관리항목값코드 {cd}가 이미 있습니다.")
            codes_seen[cd] = me
            parent = row.get("parent_value_seq")
            if parent:
                if parent not in existing:
                    errs.add("values", i, "parent_value_seq", "상위값은 같은 관리항목의 값이어야 합니다.")
                elif parent == row.get("value_seq"):
                    errs.add("values", i, "parent_value_seq", "자기 자신을 상위값으로 둘 수 없습니다.")
                elif row.get("value_seq"):  # 순환: 상위값의 조상에 이 값이 있으면 안 된다
                    p = existing.get(parent)
                    seen = set()
                    while p is not None and p.value_seq not in seen:
                        if p.parent_value_seq == row["value_seq"]:
                            errs.add("values", i, "parent_value_seq", "상위값이 서로를 가리킵니다.")
                            break
                        seen.add(p.value_seq)
                        p = existing.get(p.parent_value_seq)
            if row.get("_state") == "U":
                v = existing.get(row.get("value_seq"))
                if v is not None and (not ms.same(row.get("value_code"), v.value_code) or not ms.same(row.get("value_name"), v.value_name)) \
                        and ms.mgmt_value_used(s, item.mgmt_item_seq, v.value_seq, v.value_name):
                    errs.add("values", i, "value_name", "전표에 쓰인 관리항목값은 코드·이름을 바꿀 수 없습니다. 사용여부만 끌 수 있습니다.")

        def before_delete(v: AcMgmtItemValue, i: int) -> None:
            if ms.mgmt_value_used(s, item.mgmt_item_seq, v.value_seq, v.value_name):
                raise Conflict(f"관리항목값 {v.value_name}은(는) 전표에 쓰여 지울 수 없습니다. 사용여부를 끄십시오.")
            if any(o.parent_value_seq == v.value_seq and o.value_seq != v.value_seq for o in existing.values()):
                raise Conflict(f"관리항목값 {v.value_name}은(는) 하위 값이 있어 지울 수 없습니다.")

        for r in rows:  # 같은 관리항목 안의 행만 다룬다(머리의 관리항목이 부모)
            r["mgmt_item_seq"] = item.mgmt_item_seq
        save_rows(s, AcMgmtItemValue, rows, parent={"mgmt_item_seq": item.mgmt_item_seq}, fields=VALUE_COLS, block="values",
                  serl="value_seq", validate=validate, before_delete=before_delete)
