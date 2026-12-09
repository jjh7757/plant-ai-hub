"""04-13 프로젝트 산출물 (설계서 04 5.12절, 8.1·8.2절) — 전 프로젝트의 산출물 목록. 메뉴 `PRJ03`(협력업체는 받지 않는다).

- 조회조건: 프로젝트, STAGE, 산출물 종류, 필수산출물(Y/N), 등록자, 등록일 기간, 등급, 평가. 목록은 `visible_projects`로 한 번에 거른다(행마다 판정하지 않는다).
- 열: 프로젝트 명 · 작업 · 필수산출물 · 산출물 종류 · 제목 · 파일 수 · 최신 버전 · 평가 · 등급 · 등록자 · 생성일 · 수정일. 숨은 `locked`가 참이면 목록만 보이고 파일을 열 수 없다
  (자물쇠: 통제기술 열람 권한 없음, 01 `DV_OPEN` 없음).
- 건수 배지 `required`(필수산출물 Y 글)·`eval_wait`(평가 대기). 누르면 `required_yn`·`eval_cd` 조건이 덮인다.
- [산출물 등록] Jump `new`는 04-15 새 문서(프로젝트는 04-15에서 고른다), 행을 두 번 누르면 `open`. 엑셀은 PMS 공통 검사(01 7.4절)를 거친다.
- [일괄 다운로드] 액션 `bulk_download`(rows = 고른 행, params `reason`): 고른 글의 파일 최신 버전을 압축 한 개로 돌려준다. 응답 `result`:
  `{file_name, content_type, size_bytes, data_b64, file_count, skipped_controlled}`. 통제기술 글은 빼고 메시지로 알린다. 대외비 이상이 있으면 사유가 필요하다(409 `reason_required`).
  파일 수·크기 제한은 409 `bulk_limit`. 파일마다 내려받기 기록(`BULK`)을 남긴다.
- 이 파일은 통합 검색의 `산출물` 제공 처리(`deliv_search`)도 불러와 등록한다(autodiscover가 `screens/`만 훑는다).
"""

from __future__ import annotations

import base64

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from .. import deliv, deliv_search  # noqa: F401  등록만 한다(검색 `산출물`, 내려받기 기록 정리 `purge`)
from ..deliv_view import badge_counts, build_rows, list_columns, list_conditions, list_docs, new_init

BADGES = [Badge("required", "필수산출물", {"required_yn": "Y"}), Badge("eval_wait", "평가 대기", {"eval_cd": "@code:4031:미평가"})]
BULK = Action(id="bulk_download", label="일괄 다운로드", need="read", scope="rows",
              params=[F("reason", "다운로드 사유", "textarea")])


def first_doc(rows: list[dict]) -> dict:
    if not rows or rows[0].get("doc_seq") is None:
        raise Invalid("산출물을 고르십시오.")
    return rows[0]


def bulk_response(ctx: ScreenContext, rows: list[dict], params: dict) -> dict:
    """[일괄 다운로드] 처리(04-13·04-14 공용)."""
    ids = [r["doc_seq"] for r in rows if r.get("doc_seq") is not None]
    res = deliv.bulk_download(ctx.session, user_seq=ctx.user.user_seq, doc_seqs=ids, reason=params.get("reason"))
    msg = f"파일 {res['file_count']}건을 압축했습니다."
    if res["skipped_controlled"]:
        msg += f" 통제기술 산출물 {res['skipped_controlled']}건은 개별로 내려받으세요."
    return {"message": msg, "result": {"file_name": res["file_name"], "content_type": "application/zip", "size_bytes": len(res["data"]),
                                       "data_b64": base64.b64encode(res["data"]).decode("ascii"), "file_count": res["file_count"],
                                       "skipped_controlled": res["skipped_controlled"]}}


@screen("04-13")
class DelivListScreen(PmsScreen):
    module = "gr"
    menu_cd = "PRJ03"
    in_menu = True
    name = "프로젝트 산출물"
    kind = "처리"
    buttons = ["query"]
    badges = BADGES
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt"), *list_conditions()]
    jumps = [Jump(id="open", label="산출물 상세", target="04-15", from_="sheet1"), Jump(id="new", label="산출물 등록", target="04-15", from_="sheet1")]
    actions = [BULK]
    sheets = [Sheet(id="sheet1", label="산출물", key=["doc_seq"], columns=list_columns(True), editable=False, row_add=False, row_delete=False, dblclick_jump="open")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        viewer = deliv.Viewer(s, ctx.user.user_seq)
        rows = build_rows(s, viewer, list_docs(s, ctx.user.user_seq, cond), show_project=True)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badge_counts(s, viewer, cond)}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "04-15", "key": {"doc_seq": first_doc(rows)["doc_seq"]}}

    def jump_new(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[산출물 등록]: 프로젝트는 04-15에서 고른다(이 목록은 여러 프로젝트다)."""
        return {"program_id": "04-15", "init": new_init(ctx.session, ctx.user.user_seq, None)}

    def action_bulk_download(self, ctx: ScreenContext, key, rows, params) -> dict:
        return bulk_response(ctx, rows, params)
