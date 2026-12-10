"""02-14 WBS 템플릿 관리 (설계서 02 5.5절, 8.1절 `SET07`) — 설정 화면(목록). 메뉴 `SET07`. 고치는 것은 `SYSADMIN`·`PMO` 권한그룹, `PM`은 읽기만.

조회조건: 프로젝트유형 · 상태(코드 2011) · 템플릿명. 표(시트 `templates`): 템플릿명 · 프로젝트유형 · 버전 · 상태 · 작업 수 · 호기 펼침 행 수 · 수정자 · 수정일 · 쓴 프로젝트 수. 행을 두 번 누르면(Jump `open`) 02-15를 연다 `{key: {tmpl_seq}}`.
버튼(처리, `SYSADMIN`·`PMO`만 — 권한이 없으면 def에서 빠지고 부르면 403):

| id | scope | params | 뜻 |
|---|---|---|---|
| `create` 신규 | none | `tmpl_name`·`type_seq`·`description` | 버전 1 `작성중`, 작업 없음. 응답 `open: {program_id: "02-15", key: {tmpl_seq}}` |
| `copy` 복사 | rows | `new_name`(비우면 같은 이름의 새 버전) | 작업·선행관계를 복사한 `작성중` 템플릿. 응답 `open` |
| `activate` 사용 | rows | — | 02-15의 점검(`check_template`) 통과 필요(409 `template_check_failed`, `items`). 같은 이름의 앞 `사용` 버전은 `사용중지` |
| `deactivate` 사용중지 | rows | — | `사용`만 |

한 프로젝트유형에 `사용` 템플릿이 여럿일 수 있다(기본 템플릿은 02-13에서 고른다). `사용` 템플릿을 고치려면 02-15의 `고치기`(`edit_new_version`)가 같은 이름의 `작성중` 새 버전을 만든다.
엑셀 다운로드는 틀의 것(프로젝트 행이 아니므로 `pjt_seq` 검사는 하지 않는다).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import Action, F, Jump, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ...sy.services import audit
from ..tmpl_edit import copy_template, create_template, list_templates, set_status

GROUP = "group:SYSADMIN,PMO"
COLS = [
    F("tmpl_seq", "템플릿", "int", hidden=True),
    F("tmpl_name", "템플릿명", readonly=True, width=220),
    F("type_nm", "프로젝트유형", readonly=True, width=170),
    F("ver", "버전", "int", readonly=True, width=50),
    F("status_cd", "상태", "code", major="2011", readonly=True, width=70),
    F("task_count", "작업 수", "int", readonly=True, width=70),
    F("expand_count", "호기 펼침 행 수", "int", readonly=True, width=100),
    F("updated_by_name", "수정자", readonly=True, width=90),
    F("updated_at", "수정일", "datetime", readonly=True, width=140),
    F("project_cnt", "쓴 프로젝트 수", "int", readonly=True, width=100),
    F("is_default", "기본 템플릿", "check", readonly=True, hidden=True),
    F("type_seq", "프로젝트유형", "int", hidden=True),
]


@screen("02-14")
class TemplateListScreen(PmsScreen):
    module = "pj"
    menu_cd = "SET07"
    in_menu = True
    name = "WBS 템플릿 관리"
    kind = "처리"
    buttons = ["query"]
    excel_pjt_field = None
    cond = [F("type_seq", "프로젝트유형", "help", help="pj_type"), F("status_cd", "상태", "code", major="2011"), F("tmpl_name", "템플릿명")]
    jumps = [Jump(id="open", label="템플릿 편집", target="02-15", from_="templates")]
    sheets = [Sheet(id="templates", label="템플릿", key=["tmpl_seq"], columns=COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open")]
    actions = [
        Action(id="create", label="신규", need="rw", scope="none", action_cd=GROUP,
               params=[F("tmpl_name", "템플릿명", required=True), F("type_seq", "프로젝트유형", "help", help="pj_type", required=True), F("description", "설명")]),
        Action(id="copy", label="복사", need="rw", scope="rows", action_cd=GROUP, params=[F("new_name", "새 템플릿명(비우면 새 버전)")]),
        Action(id="activate", label="사용", need="rw", scope="rows", action_cd=GROUP, ask="`사용`으로 바꿉니다. 점검을 통과해야 하고 앞 버전은 사용중지됩니다. 계속하시겠습니까?"),
        Action(id="deactivate", label="사용중지", need="rw", scope="rows", action_cd=GROUP, ask="사용중지로 바꿉니다. 이미 만든 프로젝트는 바뀌지 않습니다."),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = list_templates(ctx.session, type_seq=cond.get("type_seq"), status_cd=cond.get("status_cd"), name=cond.get("tmpl_name"))
        return {"head": None, "sheets": {"templates": {"rows": rows}}}

    @staticmethod
    def _one(rows: list[dict]) -> int:
        if not rows or not rows[0].get("tmpl_seq"):
            raise Invalid("템플릿을 고르십시오.")
        return int(rows[0]["tmpl_seq"])

    def action_create(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t = create_template(s, name=params["tmpl_name"], type_seq=int(params["type_seq"]), description=params.get("description"), user_seq=ctx.user.user_seq)
        audit("시스템설정변경", "wb_template", t.tmpl_seq, f"템플릿 신규: {t.tmpl_name}", session=s)
        return {"message": f"템플릿 '{t.tmpl_name}'을 만들었습니다.", "open": {"program_id": "02-15", "key": {"tmpl_seq": t.tmpl_seq}}}

    def action_copy(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t = copy_template(s, tmpl_seq=self._one(rows), user_seq=ctx.user.user_seq, new_name=params.get("new_name") or None)
        audit("시스템설정변경", "wb_template", t.tmpl_seq, f"템플릿 복사: {t.tmpl_name} v{t.ver}", session=s)
        return {"message": f"'{t.tmpl_name}' v{t.ver}(작성중)을 만들었습니다.", "open": {"program_id": "02-15", "key": {"tmpl_seq": t.tmpl_seq}}}

    def action_activate(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t = set_status(s, tmpl_seq=self._one(rows), to="사용", user_seq=ctx.user.user_seq)
        audit("시스템설정변경", "wb_template", t.tmpl_seq, f"템플릿 사용: {t.tmpl_name} v{t.ver}", session=s)
        return {"message": f"'{t.tmpl_name}' v{t.ver}을 사용으로 바꿨습니다."}

    def action_deactivate(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        t = set_status(s, tmpl_seq=self._one(rows), to="사용중지", user_seq=ctx.user.user_seq)
        audit("시스템설정변경", "wb_template", t.tmpl_seq, f"템플릿 사용중지: {t.tmpl_name} v{t.ver}", session=s)
        return {"message": f"'{t.tmpl_name}' v{t.ver}을 사용중지했습니다."}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "02-15", "key": {"tmpl_seq": self._one(rows)}}
