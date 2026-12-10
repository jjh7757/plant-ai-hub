"""04-07 이슈 관리 (설계서 04 5.6절, 8.1·8.2절) — 전 프로젝트의 이슈 목록.

- 조회조건: 프로젝트, 이슈 구분, 심각도, 제기일자 기간, 조치자, `내가 조치자`, `내가 제기`, `GR 블로커만`, `시스템 등록만`. 상태는 건수 배지가 정한다
  (조건을 비우면 미결 = 오픈·진행·홀드·완료). 목록은 `visible_projects`로 한 번에 거른다(행마다 판정하지 않는다).
- 건수 배지: 오픈 · 진행 · 홀드 · 완료(조치완료) · 전체(미결 합계) | 취소 · 종료. 건수는 상태 조건을 뺀 나머지 조건에 맞는 이슈 전체를 센다.
- 열: 프로젝트 명, 작업, ID, 제목(`[구분]` 머리말), GR 블로커, 심각도(H·M·L), 제기자, 제기일자, 상태, 조치자, 조치희망일(지났고 미결이면 `overdue`),
  조치완료일, 지연일수(7.8절), 댓글. 응답 행의 `overdue`는 화면이 조치희망일을 빨갛게 칠 때 쓴다.
- 행을 두 번 누르면 04-09(`open` Jump), [이슈 등록]은 04-09 새 문서(`new` Jump). 엑셀은 PMS 공통 검사(01 7.4절)를 거친다.
- 이 파일은 이슈·리스크의 일일 알림 대상 추출(`extractors`)과 통합 검색 제공(`issue_search`)도 불러와 등록한다(autodiscover가 `screens/`만 훑는다).
"""

from __future__ import annotations

from plant_common.screen import F, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from .. import extractors, issue_search  # noqa: F401  등록만 한다(일일 알림 대상 추출 `is_overdue_targets`·`rk_overdue_targets`, 검색 `이슈`)
from ..uikit import issue_columns, issue_list, new_issue_init

ISSUE_BADGES = [
    Badge("open", "오픈", {"status_cd": "@code:4011:오픈"}), Badge("doing", "진행", {"status_cd": "@code:4011:진행"}),
    Badge("hold", "홀드", {"status_cd": "@code:4011:홀드"}), Badge("done", "완료", {"status_cd": "@code:4011:조치완료"}),
    Badge("all", "전체", {"status_cd": ""}), Badge("cancel", "취소", {"status_cd": "@code:4011:취소"}),
    Badge("closed", "종료", {"status_cd": "@code:4011:종료"}),
]
COMMON_COND = [
    F("type_cd", "이슈 구분", "code", major="4012"), F("severity_cd", "심각도", "code", major="4013"),
    F("raised_from", "제기일자", "date"), F("raised_to", "제기일자", "date"),
    F("action_user_seq", "조치자", "help", help="user"),
    F("mine_action", "내가 조치자", "check"), F("mine_raised", "내가 제기", "check"),
    F("gr_blocker_only", "GR 블로커만", "check"), F("system_only", "시스템 등록만", "check"),
    F("status_cd", "상태", "multi", major="4011", hidden=True),  # 배지가 덮어 쓴다. 비우면 미결
]


@screen("04-07")
class IssueManageScreen(PmsScreen):
    module = "gr"
    menu_cd = "PRJ06"
    in_menu = True
    name = "이슈 관리"
    kind = "처리"
    buttons = ["query"]
    badges = ISSUE_BADGES
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt"), *COMMON_COND]
    jumps = [Jump(id="open", label="이슈 상세", target="04-09", from_="sheet1"), Jump(id="new", label="이슈 등록", target="04-09", from_="sheet1")]
    sheets = [Sheet(id="sheet1", label="이슈", key=["issue_seq"], columns=issue_columns(True), editable=False, row_add=False, row_delete=False,
                    dblclick_jump="open")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows, badges = issue_list(ctx.session, ctx.user.user_seq, cond, show_project=True)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "04-09", "key": {"issue_seq": _first(rows)["issue_seq"]}}

    def jump_new(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """[이슈 등록]: 프로젝트는 04-09에서 고른다(이 목록은 여러 프로젝트다)."""
        return {"program_id": "04-09", "init": new_issue_init(ctx.session, ctx.user.user_seq, None)}


def _first(rows: list[dict]) -> dict:
    from plant_common.errors import Invalid

    if not rows or rows[0].get("issue_seq") is None:
        raise Invalid("이슈를 고르십시오.")
    return rows[0]
