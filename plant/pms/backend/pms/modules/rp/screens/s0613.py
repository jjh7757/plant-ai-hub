"""06-13 지연 작업 (설계서 06 5.4절, 7.11·7.12절, 8.1절) — 메뉴 `RPT02`(SYSADMIN·EXEC·PMO·PM·GENERAL(자기 작업)). 03 `wk_delay_tasks`를 실시간으로 읽는 목록 화면이다(공용 틀, 건수 배지).

조회조건: 사업부, 부서(담당자의 소속 부서, 하위 포함), 조직 기준, 프로젝트, 담당자, 호기(번호), 작업 종류(`proc_cd` 2006: 설계·구매·조립·용접·검사·출하·기타), 지연 구분(`delay_type` 완료지연·착수지연), 숨은 조건 `view`(배지).
배지: `지연`(상태 지연인 말단) · `착수지연` · `Over-run 2주 이상`(**상태와 무관하게** Over-run 기준 — 지연이 아니어도 열린 Over-run이 있으면 나온다, 7.11절) · `Catch-Up 없음`(Over-run 2주 이상인데 Catch-Up Plan이 없는 작업) · `전체`(03이 준 모든 줄).
기본 `view`는 `delay`다(= 지연만). 배지를 누르면 `view`(`delay`·`start`·`ov2w`·`nocu`·`all`)가 덮인다. 일반(GENERAL) 그룹뿐인 사람은 자기 작업만 본다(담당자 조건을 서버가 본인으로 고정한다).
정렬: 크리티컬 → 지연 일수 큰 순. 작업을 두 번 누르면 02-07 작업 상세 창(읽기), Over-run·원인 번호는 03·04·05의 화면이다(줄의 `overrun_*`·`cause_text`·`ncr_nos`·`issue_seq`).
게이트 작업은 지연이어도 나오되 `cause_text`가 `게이트 지연`이다.

응답 `{head: null, sheets: {sheet1: {rows}}, badges}`. 줄의 칸은 아래 열 정의의 이름과 같다(`delay_days`는 상태 지연일 때만, `overrun_red`면 Over-run을 빨갛게, `critical_mark` `●`).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Jump, ScreenContext, screen

from ....screenbase import Badge, PmsScreen
from .. import report
from ..dashcols import sheet
from ..uikit import org_basis_cond

DELAY_TYPES = [{"value": "완료지연", "label": "완료지연"}, {"value": "착수지연", "label": "착수지연"}]


@screen("06-13")
class DelayedTasksReport(PmsScreen):
    module = "rp"
    menu_cd = "RPT02"
    in_menu = True
    name = "지연 작업"
    kind = "조회"
    buttons = ["query"]
    badges = [Badge("delay", "지연", {"view": "delay"}), Badge("start", "착수지연", {"view": "start"}), Badge("ov2w", "Over-run 2주 이상", {"view": "ov2w"}),
              Badge("nocu", "Catch-Up 없음", {"view": "nocu"}), Badge("all", "전체", {"view": "all"})]
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("dept_seq", "부서", "help", help="dept"), org_basis_cond(), F("pjt_seq", "프로젝트", "help", help="pjt"),
            F("user_seq", "담당자", "help", help="user"), F("unit_seq", "호기", "int"), F("proc_cd", "작업 종류", "code", major="2006"),
            F("delay_type", "지연 구분", "select", options=DELAY_TYPES), F("view", "보기", hidden=True)]
    jumps = [Jump(id="open_task", label="작업 상세", target="02-07", from_="sheet1")]
    sheets = [sheet(
        "sheet1", "지연 작업", ["task_seq"], ("task_seq", ".작업", "int"), ("pjt_seq", ".프로젝트", "int"), ("task_key", ".작업 키"), ("pjt_name", "프로젝트"),
        ("disp_id", "작업ID"), ("task_name", "작업"), ("unit_text", "호기"), ("proc", "작업 종류"), ("assignee_name", "담당자"), ("approver_name", "승인자"),
        ("plan_from", "계획시작", "date"), ("plan_to", "계획완료", "date"), ("act_from", "실적시작", "date"), ("fc_to", "예상완료", "date"), ("done_rate", "완료율", "rate"),
        ("status", "상태"), ("work_status", "작업 진행"), ("delay_type", "지연 구분"), ("delay_days", "지연 일수", "int"), ("overrun_text", "Over-run"), ("catchup_text", "Catch-Up"),
        ("critical_mark", "크리티컬"), ("cause_text", "원인·연결"), dblclick="open_task")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows, badges = report.delay_tasks(ctx.session, ctx.user.user_seq, cond)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("task_seq") is None:
            raise Invalid("작업을 고르십시오.")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"], "mode": "view"}}
