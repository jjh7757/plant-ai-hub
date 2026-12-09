"""프로젝트유형등록 (ERP 02 5.1절 S01, 3.1·3.2절) — 머리 + 시트 "탭 구성".

- 머리 한 건이 유형 하나다. 조회조건 `type_name`으로 거르거나, 조회 화면(S02)에서 행을 열면 `key={type_seq}`로 온다.
- 저장·삭제의 규칙은 `pj/master_services.py`(`save_type`·`delete_type`)에 있다: 이름 중복 불가, 청구기준 자동 지정,
  거래명세서매출시점 계산, 쓰는 프로젝트가 있으면 매출인식기준·청구기준·코스트센터분류·호기관리 변경 불가,
  유형별생성이면 유형 품목(01 `create_item`), 이니셜은 01의 코드별이니셜에 함께 저장.
- 탭 구성은 8행이 늘 있다. 매출인식기준·청구기준이 정한 탭은 자동 체크·잠금이고 사용자가 고르는 탭만 `use_yn`을 받는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import NotFound
from plant_common.screen import ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from ..master_services import delete_type, save_type
from ..models import PjType, PjTypeTab

HEAD_FIELDS = [
    F("type_seq", "프로젝트유형", "int", hidden=True),
    F("type_name", "프로젝트유형", required=True, width=240),
    F("sales_basis_cd", "매출인식기준", "code", major="7001", required=True),
    F("bill_basis_cd", "청구기준", "code", major="7002"),
    F("inv_sales_point_cd", "거래명세서매출시점", "code", major="7006", readonly=True),
    F("cogs_point_cd", "매출원가계상시점", "code", major="7007"),
    F("cc_class_cd", "코스트센터분류", "code", major="8001", required=True),
    F("cc_cost_kind_cd", "코스트센터비용구분", "code", major="3001", required=True),
    F("item_gen_cd", "품목생성여부", "code", major="7008"),
    F("class_s_seq", "품목소분류", "help", help="pj_type_class"),
    F("mh_unit_seq", "할당공수단위", "help", help="pj_mh_unit", required=True),
    F("auto_no_yn", "프로젝트번호 자동부여 여부", "check"),
    F("no_initial", "프로젝트번호 이니셜"),
    F("inspect_sales_yn", "검수기준 매출 사용 여부", "check"),
    F("cc_unused_yn", "코스트센터 미사용 여부", "check"),
    F("unit_mgmt_yn", "호기관리 여부", "check", default=True),
    F("is_unused", "미사용", "check"),
    F("summary", "개요", "textarea"),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
TAB_COLS = [
    F("tab_cd", "탭 구성명칭", readonly=True, key_edit=True, width=120),
    F("tab_desc", "탭 설명", readonly=True, width=280),
    F("use_yn", "탭사용여부", "check", width=80),
    F("is_locked", "잠금", "check", readonly=True, hidden=True),
]


def type_head(s, t: PjType) -> dict:
    """유형 한 건의 머리 값(S01·S02가 같이 쓴다)."""
    h = {f.name: getattr(t, f.name, None) for f in HEAD_FIELDS}
    fill_help(s, [h], "class_s_seq", "item_class")
    fill_help(s, [h], "mh_unit_seq", "pj_mh_unit")
    return h


@screen("FrmWPJType")
class TypeScreen(Screen):
    name = "프로젝트유형등록"
    kind = "입력"
    jumps = [Jump(id="to_list", label="프로젝트유형조회", target="FrmWPJTypeList", **{"from": "head"})]
    cond = [F("type_name", "프로젝트유형")]
    head = Head(key=["type_seq"], fields=HEAD_FIELDS)
    sheets = [Sheet(id="tab", label="탭 구성", key=["tab_cd"], columns=TAB_COLS, row_add=False, row_delete=False)]
    change_log = ChangeLog(tables=["pj_type"], key="type_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("type_seq"):
            t = s.get(PjType, int(key["type_seq"]))
            if t is None:
                raise NotFound("프로젝트유형이 없습니다.")
        else:
            q = select(PjType).order_by(PjType.type_name)
            if cond.get("type_name"):
                q = q.where(PjType.type_name.contains(cond["type_name"].strip()))
            t = s.scalars(q.limit(1)).first()
        if t is None:
            return {"head": None, "sheets": {"tab": {"rows": []}}}
        tabs = {x.tab_cd: x for x in s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == t.type_seq))}
        order = ["CONTRACT", "DELIVERY", "BILLING", "UNIT", "ATTACH", "NOTE", "MGMT", "PROGRESS"]
        rows = [{"tab_cd": c, "tab_desc": tabs[c].tab_desc, "use_yn": bool(tabs[c].use_yn), "is_locked": bool(tabs[c].is_locked)}
                for c in order if c in tabs]
        return {"head": type_head(s, t), "sheets": {"tab": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        t = save_type(ctx.session, head or {}, sheets.get("tab", []), biz_unit_seq=ctx.user.biz_unit_seq, head_fields=HEAD_FIELDS)
        return {"key": {"type_seq": t.type_seq}, "message": f"프로젝트유형 '{t.type_name}'을(를) 저장했습니다."}

    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        t = ctx.session.get(PjType, int(key.get("type_seq") or 0))
        name = t.type_name if t else ""
        delete_type(ctx.session, int(key.get("type_seq") or 0))
        return {"message": f"프로젝트유형 '{name}'을(를) 지웠습니다."}

    def jump_to_list(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """프로젝트유형조회를 그 유형 이름으로 조회해 연다(응답 ③)."""
        name = (rows[0].get("type_name") if rows else None) or None
        return {"cond": {"type_name": name} if name else {}}
