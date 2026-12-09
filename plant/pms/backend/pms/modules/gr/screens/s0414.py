"""04-14 산출물 (프로젝트 안) (설계서 04 5.13절) — 한 프로젝트의 산출물 + WBS 트리. 메뉴 `PIN11`(협력업체도 받는다).

- 프로젝트가 필수 조회조건이고 첫 줄에서 `require_project(…, "PJ_VIEW")`로 01 7.2절·8.3절을 판정한다. 조건·열은 04-13과 같고 프로젝트 열이 없다.
- 머리: 프로젝트 한 건(`pjt_seq`·`pjt_no`·`pjt_nm`)과 위 요약 `summary_text`(`필수 산출물 n건 중 등록 m건 · 평가 대기 k건`, 필수 대상 작업 기준).
  요약을 누르면 걸러진다: 건수 배지 `required`·`eval_wait`(04-13과 같은 조건 덮어쓰기).
- 시트 `tree`: WBS 트리(STAGE > 모듈 > 작업, 깊이 우선 순서·들여쓴 이름·`level`). 행을 고르면(`select_query`) 그 키(`task_seq`)로 다시 조회하고 응답의 `sheet1`만 바뀐다:
  고른 행과 하위 작업의 산출물만(프로젝트 행이면 프로젝트 공통 글도). 키 없는 조회는 프로젝트 전체의 산출물이다.
- [산출물 등록] Jump `new`는 04-15 새 문서(프로젝트가 채워짐, `DV_UPLOAD`가 없으면 거절). [일괄 다운로드]는 04-13과 같다.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from .. import deliv
from ..deliv_view import badge_counts, build_rows, list_columns, list_conditions, list_docs, new_init, summary, tree_rows
from ..uikit import project_head
from .s0413 import BADGES, BULK, bulk_response, first_doc

TREE_COLS = [F("task_seq", "작업", "int", hidden=True), F("level", "깊이", "int", hidden=True), F("wbs_no", "WBS", readonly=True, width=70),
             F("task_name", "작업", readonly=True, width=260)]


@screen("04-14")
class DelivProjectScreen(PmsScreen):
    module = "gr"
    menu_cd = "PIN11"
    in_menu = True
    menu_label = "산출물"
    name = "산출물 (프로젝트 안)"
    kind = "처리"
    buttons = ["query"]
    badges = BADGES
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), *list_conditions()]
    head = Head(key=["pjt_seq"], fields=[F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True), F("summary_text", "요약", readonly=True)])
    jumps = [Jump(id="open", label="산출물 상세", target="04-15", from_="sheet1"), Jump(id="new", label="산출물 등록", target="04-15", from_="head")]
    actions = [BULK]
    sheets = [
        Sheet(id="tree", label="WBS", key=["task_seq"], columns=TREE_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="sheet1", label="산출물", key=["doc_seq"], columns=list_columns(False), editable=False, row_add=False, row_delete=False, dblclick_jump="open"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt = int(cond["pjt_seq"])
        self.require_project(ctx, pjt, "PJ_VIEW")
        viewer = deliv.Viewer(s, ctx.user.user_seq)
        task_seq = (key or {}).get("task_seq")
        docs = list_docs(s, ctx.user.user_seq, {**cond, "pjt_seq": pjt}, task_seq=int(task_seq) if task_seq else None)
        sheets = {"sheet1": {"rows": build_rows(s, viewer, docs, show_project=False)}}
        if self_query_from(ctx) != "tree":  # 트리에서 행을 골라 다시 부른 조회는 문서 시트만 바꾼다
            sheets["tree"] = {"rows": tree_rows(s, pjt)}
        head = project_head(s, pjt)
        head["summary_text"] = summary(s, pjt)["text"]
        return {"head": head, "badges": badge_counts(s, viewer, {**cond, "pjt_seq": pjt}), "sheets": sheets}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "04-15", "key": {"doc_seq": first_doc(rows)["doc_seq"]}}

    def jump_new(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[산출물 등록]: 프로젝트가 채워진 채로 04-15를 연다. 산출물을 올릴 수 없는 프로젝트면 거절한다(`DV_UPLOAD`)."""
        pjt = rows[0].get("pjt_seq") if rows else None
        if not pjt:
            raise Invalid("프로젝트를 먼저 조회하십시오.")
        self.require_project(ctx, int(pjt), "DV_UPLOAD")
        return {"program_id": "04-15", "init": new_init(ctx.session, ctx.user.user_seq, int(pjt))}

    def action_bulk_download(self, ctx: ScreenContext, key, rows, params) -> dict:
        return bulk_response(ctx, rows, params)


def self_query_from(ctx: ScreenContext) -> str | None:
    return getattr(ctx, "query_from", None)
