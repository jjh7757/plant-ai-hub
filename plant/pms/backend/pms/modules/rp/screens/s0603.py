"""06-03 개인 대시보드 (설계서 06 5.1절, 8.1절) — 메뉴 `DSH03`(7개 그룹 모두. 협력업체는 이 대시보드만 본다). 로그인 직후의 첫 화면(01 5.1절). 로그인 사용자 기준, 실시간.

`kind="custom"`, `component="PmsDashboard"`(06-01·02와 같다). 조건이 없다. 볼 수 있는 프로젝트(`visible_projects`)의 것만 센다.
카드 6개의 글자는 전신 개인 대시보드를 따르고(`승인요청`), 세는 대상은 03의 정의를 따른다(설계서 5.1 06-03).

## 응답 `{head, sheets: {시트id: {rows}}}`

`head` 카드(각각 `View More`): `my_task`(내 작업: 내가 담당인 말단 작업의 진행중 + 지연, 03 `wk_task_counts`), `my_issue`(조치자가 나인 미결 이슈), `my_req`(승인요청: 내가 승인자인
진행중 `wk_actual_req`), `my_gate`(게이트리뷰 승인요청: 심사 진행 중 게이트 중 내가 승인자 — 게이트의 지정 승인자, 없으면 프로젝트 PMO), `my_deliv`(산출물: 내 미완료 작업 중 필수 산출물이 아직 없는 것, 04 `deliv_required_check`),
`my_project`(내가 팀원인 종료 전 프로젝트 수), `today`, `drill`.

| 구역 | 시트 | 줄·칸 |
|---|---|---|
| 작업 진행상태 도넛 | `task_donut` | `key`·`label`(시작전·진행중·지연·완료)·`cnt` |
| 이슈 현황 도넛 | `issue_status`, `issue_type` | 탭 상태별/구분별: `code_cd`·`label`·`cnt` (내가 조치자인 이슈 전체) |
| 예정작업 | `plan_tasks` | `week`(`this` 금주 / `next` 차주 — 탭)·`pjt_name`·`task_name`·`approver_name`·`plan_from`·`plan_to`·`rate`(완료율)·`task_key`·`pjt_seq`. 조건 = 03 `wk_plan_targets`(그 주에 계획 시작 또는 완료가 있는 미완료 말단, 게이트 작업 제외) |
| 내 지연 작업 | `my_delay` | `pjt_name`·`task_name`·`plan_to`·`delay_type`·`delay_days`·`has_overrun`·`overrun_text`·`can_overrun`(버튼 `Over-run 등록` 보임)·`task_key`·`pjt_seq`·`task_seq` |

## View More / Drill-Through (`head.drill`이 같은 내용을 준다. 5.1 06-03 표, 5.5절)

| 누르는 곳 | `program_id` | `cond` |
|---|---|---|
| 내 작업 | 03-01 | `{}` |
| 이슈 | 04-07 | `{mine_action: true}` |
| 승인요청 | 03-04 | `{}` (내가 승인자인 요청이 기본) |
| 게이트리뷰 승인요청 | 04-04 | `{mine: true}` |
| 산출물 | 03-01 | `{}` (산출물 X로 거르는 조건은 03-01에 따로 없어 목록만 연다) |
| 프로젝트 | 02-01 | `{mine: true}` |
| `Over-run 등록` 버튼 | 03-01 | 줄의 `pjt_seq`·`task_key`로 그 작업을 고르고 03-03 Over-run 등록 창(03-01의 `Over-run 등록` 액션)을 연다 |
"""

from __future__ import annotations

from plant_common.screen import Head, ScreenContext, screen

from ....screenbase import PmsScreen
from .. import dash
from ..dashcols import cols, respond, sheet

HEAD = cols(("user_seq", ".사용자", "int"), ("today", "오늘", "date"), ("my_task", "내 작업", "int"), ("my_issue", "이슈", "int"), ("my_req", "승인요청", "int"),
            ("my_gate", "게이트리뷰 승인요청", "int"), ("my_deliv", "산출물", "int"), ("my_project", "프로젝트", "int"))

DRILL = {"my_task": {"program_id": "03-01", "cond": {}}, "my_issue": {"program_id": "04-07", "cond": {"mine_action": True}},
         "my_req": {"program_id": "03-04", "cond": {}}, "my_gate": {"program_id": "04-04", "cond": {"mine": True}},
         "my_deliv": {"program_id": "03-01", "cond": {}}, "my_project": {"program_id": "02-01", "cond": {"mine": True}},
         "overrun": {"program_id": "03-01", "cond": {}}}


@screen("06-03")
class PersonalDashboard(PmsScreen):
    module = "rp"
    menu_cd = "DSH03"
    in_menu = True
    name = "개인 대시보드"
    kind = "custom"
    component = "PmsDashboard"
    buttons = ["query"]
    excel_pjt_field = None
    cond = []
    head = Head(key=[], fields=HEAD)
    sheets = [
        sheet("task_donut", "작업 진행상태", ["key"], ("key", ".키"), ("label", "상태"), ("cnt", "건수", "int")),
        sheet("issue_status", "이슈 현황(상태별)", ["code_cd"], ("code_cd", ".코드"), ("label", "상태"), ("cnt", "건수", "int")),
        sheet("issue_type", "이슈 현황(구분별)", ["code_cd"], ("code_cd", ".코드"), ("label", "구분"), ("cnt", "건수", "int")),
        sheet("plan_tasks", "예정작업", ["task_seq", "week"], ("task_seq", ".작업", "int"), ("week", ".탭"), ("pjt_name", "프로젝트명"), ("task_name", "작업명"), ("approver_name", "승인자"),
              ("plan_from", "시작일", "date"), ("plan_to", "완료일", "date"), ("rate", "완료율", "rate")),
        sheet("my_delay", "내 지연 작업", ["task_seq"], ("task_seq", ".작업", "int"), ("pjt_name", "프로젝트명"), ("task_name", "작업명"), ("plan_to", "계획완료", "date"),
              ("delay_type", "지연 구분"), ("delay_days", "지연 일수", "int"), ("overrun_text", "Over-run"), ("can_overrun", "Over-run 등록", "check")),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return respond(dash.personal(ctx.session, ctx.user.user_seq), {"drill": DRILL})
