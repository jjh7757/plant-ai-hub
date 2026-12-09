"""프로젝트유형조회 (ERP 02 5.1절 S02) — 조회 화면. 행을 두 번 누르면 프로젝트유형등록(S01)에서 그 유형을 연다.

설계서의 "2단 머리"([프로젝트유형] [프로젝트통제구분] [기타정보])는 화면 틀이 열 묶음을 지원하지 않아 열 이름 앞에 묶음을 붙이지 않고 같은 순서로 늘어놓는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import NotFound
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from ..models import PjType

COLS = [
    F("type_seq", "프로젝트유형", "int", hidden=True),
    F("type_name", "프로젝트유형명", readonly=True, width=220),
    F("item_gen_cd", "프로젝트품목생성여부", "code", major="7008", readonly=True, width=120),
    F("class_s_seq", "프로젝트품목분류", "help", help="item_class", readonly=True, width=120),
    F("sales_basis_cd", "매출인식기준", "code", major="7001", readonly=True, width=140),
    F("bill_basis_cd", "청구기준", "code", major="7002", readonly=True, width=90),
    F("inv_sales_point_cd", "거래명세서매출시점", "code", major="7006", readonly=True, width=120),
    F("cogs_point_cd", "매출원가계상시점", "code", major="7007", readonly=True, width=110),
    F("cc_class_cd", "코스트센터분류", "code", major="8001", readonly=True, width=110),
    F("cc_cost_kind_cd", "코스트센터비용구분", "code", major="3001", readonly=True, width=110),
    F("mh_unit_seq", "할당공수단위", "help", help="pj_mh_unit", readonly=True, width=100),
    F("auto_no_yn", "자동번호", "check", readonly=True, width=70),
    F("unit_mgmt_yn", "호기관리", "check", readonly=True, width=70),
    F("is_unused", "미사용", "check", readonly=True, width=60),
    F("summary", "개요", readonly=True, width=240),
]


@screen("FrmWPJTypeList")
class TypeListScreen(Screen):
    name = "프로젝트유형조회"
    kind = "조회"
    cond = [
        F("type_name", "프로젝트유형"),
        F("sales_basis_cd", "매출인식기준", "code", major="7001"),
        F("bill_basis_cd", "청구기준", "code", major="7002"),
    ]
    jumps = [Jump(id="to_type", label="프로젝트유형등록", target="FrmWPJType", **{"from": "list"})]
    sheets = [Sheet(id="list", label="프로젝트유형", key=["type_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, dblclick_jump="to_type")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(PjType).order_by(PjType.type_name)
        if cond.get("type_name"):
            q = q.where(PjType.type_name.contains(cond["type_name"].strip()))
        for f in ("sales_basis_cd", "bill_basis_cd"):
            if cond.get(f):
                q = q.where(getattr(PjType, f) == cond[f])
        rows = [{c.name: getattr(t, c.name, None) for c in COLS} for t in s.scalars(q)]
        fill_help(s, rows, "class_s_seq", "item_class")
        fill_help(s, rows, "mh_unit_seq", "pj_mh_unit")
        return {"head": None, "sheets": {"list": {"rows": rows}}}

    def jump_to_type(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """고른 유형을 프로젝트유형등록에서 연다(응답 ②)."""
        if not rows or not rows[0].get("type_seq"):
            raise NotFound("열 프로젝트유형을 고르십시오.")
        if ctx.session.get(PjType, int(rows[0]["type_seq"])) is None:
            raise NotFound("프로젝트유형이 없습니다. 다시 조회하십시오.")
        return {"key": {"type_seq": int(rows[0]["type_seq"])}}
