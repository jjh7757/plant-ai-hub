"""06-12 지연 프로젝트 (설계서 06 5.4절, 7.11·7.12절, 8.1절) — 메뉴 `RPT01`(SYSADMIN·EXEC·PMO·PM). 기준일의 스냅샷을 읽는 목록 화면이다(공용 틀, 건수 배지).

조회조건: 사업부, 부서(책임부서, 하위 포함), 조직 기준, PM, 기준일(기본 최근 집계일. 그날 스냅샷이 없으면 그날 이후 가장 가까운 스냅샷, `head.snap_date`), 숨은 조건 `view`(배지)·`status_cd`.
배지(= 설계서 탭): `지연`(03이 지연으로 판정, 기본) · `조기 경보`(발생중 경보가 있는 프로젝트, 지연이 아니어도) · `납기 긴급`(05 납기 판정 위험·지연 호기가 있는 프로젝트) · `전체`(진행 중 전체). 배지를 누르면 `view`가 덮인다(`delay`·`warn`·`urgent`·`all`).
대상은 판정 상태 시작전·진행중·지연인 프로젝트다(종료·홀드는 뺀다). 정렬: 납기 위험(경보 최고 등급) → 일정 차이 큰 순. 행을 두 번 누르면 06-02, `지연 작업 수`는 06-13(그 프로젝트).
열은 설계서 5.4절 표 그대로이고, 값은 스냅샷에서 온다(03 판정 값은 `rp_pjt_daily` 칸, 05 가까운 납기의 여유·판정은 `rp_unit_daily`).

응답 `{head, sheets: {sheet1: {rows}}, badges}`. `head`: `base_date`·`snap_date`·`base_text`(`집계 기준 …`)·`failed_today`. 줄(`sheet1`)의 칸은 아래 열 정의의 이름과 같고 `trend`(최근 8주 실적−계획 %p의 목록, 오래된 것부터, 값 없으면 null)가 더 있다.
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, screen

from ....screenbase import Badge, PmsScreen
from .. import report
from ..dashcols import cols, sheet
from ..uikit import org_basis_cond


@screen("06-12")
class DelayedProjectsReport(PmsScreen):
    module = "rp"
    menu_cd = "RPT01"
    in_menu = True
    name = "지연 프로젝트"
    kind = "조회"
    buttons = ["query"]
    badges = [Badge("delay", "지연", {"view": "delay"}), Badge("warn", "조기 경보", {"view": "warn"}), Badge("urgent", "납기 긴급", {"view": "urgent"}),
              Badge("all", "전체", {"view": "all"})]
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("dept_seq", "부서", "help", help="dept"), org_basis_cond(), F("pm_user_seq", "PM", "help", help="user"),
            F("base_date", "기준일", "date"), F("view", "보기", hidden=True), F("status_cd", "상태", "code", major="2001", hidden=True)]
    head = Head(key=[], fields=cols(("base_text", "집계 기준"), ("base_date", "기준일", "date"), ("snap_date", "집계일", "date"), ("failed_today", "오늘 집계 실패", "check")))
    jumps = [Jump(id="open_project", label="프로젝트 대시보드", target="06-02", from_="sheet1"), Jump(id="open_tasks", label="지연 작업", target="06-13", from_="sheet1")]
    sheets = [sheet(
        "sheet1", "지연 프로젝트", ["pjt_seq"], ("pjt_seq", ".프로젝트", "int"), ("pjt_name", "프로젝트"), ("pjt_no", "프로젝트번호"), ("pm_name", "PM"), ("dept_name", "부서"),
        ("stage_name", "현재 STAGE"), ("gr_text", "GR 단계"), ("status", "상태"), ("plan_rate", "계획 진척", "rate"), ("act_rate", "실적 진척", "rate"), ("gap_pp", "차이(%p)", "rate"),
        ("sched_gap_days", "일정 차이(일)", "int"), ("task_delay", "지연 작업 수", "int"), ("max_delay_days", "최대 지연 일수", "int"), ("overrun_text", "Over-run"),
        ("catchup_text", "Catch-Up Plan"), ("due_unit", "납기 호기"), ("due_date", "납품예정일", "date"), ("d_text", "D-n"), ("float_days", "여유(일)", "int"),
        ("due_judge", "납기 판정"), ("ew_level", "납기 위험"), ("ncr_open", "미결 NCR", "int"), ("issue_open", "미결 이슈", "int"), dblclick="open_project")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows, badges, head = report.delay_projects(ctx.session, ctx.user.user_seq, cond)
        return {"head": head, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    def jump_open_project(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("프로젝트를 고르십시오.")
        return {"program_id": "06-02", "cond": {"pjt_seq": rows[0]["pjt_seq"]}}

    def jump_open_tasks(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("프로젝트를 고르십시오.")
        return {"program_id": "06-13", "cond": {"pjt_seq": rows[0]["pjt_seq"]}}
