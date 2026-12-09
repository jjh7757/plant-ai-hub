"""06-02 프로젝트 대시보드 (설계서 06 5.1절, 7.7·7.12절, 8.1·8.2절) — 메뉴 `DSH02`(SYSADMIN·EXEC·PMO·PM·GENERAL). 프로젝트 한 건을 실시간으로 읽는다(S-Curve의 지난 실적선만 스냅샷 값이 섞인다).

`kind="custom"`, `component="PmsDashboard"`(06-01·03과 같다). 조건 `{pjt_seq(필수), baseline}`: 프로젝트는 `visible_projects` 안에서 고르고(`require_project(PJ_VIEW)`가 못 보는 프로젝트를 403으로 거절),
`baseline`은 S-Curve의 기준선(`BL00` 초기계획 기본, `BL01`…). 신호등 5지표(구역 J)는 2차라 없다. 구역 I(비용 요약)는 `can(user, pjt, CT_VIEW)`가 거짓이면 시트가 비고 `head.cost_visible`이 false다.

## 응답 `{head, sheets: {시트id: {rows}}}`

`head`: 프로젝트 머리 — `pjt_name`·`pjt_no`·`cust_name`·`pm_name`·`pmo_name`·`status`·`plan_from`~`plan_to`·`plan_rate`(위 %, 03 판정 기준선 계획)·`act_rate`(아래 %, `act_red`면 빨강)·
`stage_name`·`act_mh`(+`mh_prov`)·`sec_grade`(등급 배지)·`base_text`(스냅샷 집계 기준)·`today`. S-Curve 머리: `baseline`·`scurve_text`(`계획 58.0% · 실적 47.5% · -10.5%p · 42일 뒤짐`)·
`plan_now`·`act_now`·`gap_pp`·`gap_days`(양수 = 뒤짐)·`forecast_end`. `key_stage_name`(구역 B 제목 `(단계명) STAGE 주요, KEY TASK 현황`), `task_total`, `warn_total`, `cost_visible`, `drill`.

| 구역 | 시트 | 줄·칸 |
|---|---|---|
| A STAGE 흐름 | `a_stage` | 02 `stage_cards`의 카드 그대로: `stage_order`·`stage_name`·`done_rate`·`is_current`·`phase`(완료·진행·예정)·`done_date`·`plan_to`·`fc_to`·`late_days`·`gate_code`·`gate_status` |
| B 주요·KEY TASK | `b_key` | 02 `key_task_table`의 줄 그대로(`task_name`·`status`·`task_flag`·`assignee`·`plan_from`~`plan_to`·`act_days`·`done_rate`·`is_gate`) |
| C 프로젝트 상태 | `c_task` | 작업 상태 도넛: `key`·`label`(시작전·진행중·지연·완료)·`cnt`(말단 TASK, 03 `wk_task_counts`) |
| D 이슈 현황 | `d_issue_status`, `d_issue_type` | 도넛 두 탭: `code_cd`·`label`·`cnt` (04 `issue_summary`) |
| E 작업배정 현황 | `e_assign` | 06-08과 같은 트리 줄(`assign.py` 머리 주석), 이번 달과 다음 달만. `head.assign_from`·`assign_to` |
| F S-Curve | `f_points`(`date`·`plan`·`actual`·`forecast`), `f_baselines`(`bl_no`·`bl_name`·`saved_at`·`reason_text`·`catchup_seq`·`selected`), `f_markers`(변경계획 저장일 표식) | 가로축 주(월요일) 점 + 오늘. 예상선은 오늘부터(오늘 점 = 실적). Today 세로선은 `head.today` |
| G 호기별 납기 | `g_unit` | `unit_name`·`due_date`·`exp_ship_date`·`float_days`·`judge`·`d_text`·`deliv_date`·`ncr_cnt`(납품한 호기는 예상·여유·D-n이 null) |
| H 조기 경보 | `h_warn` | 06-01 구역 A와 같은 칸 + `resolved_date`·`status`(발생중·해소). 발생중 + 최근 30일 해소 |
| I 비용 요약 | `i_cost` | 한 줄 `budget_total`·`appro_cum`·`cost_cum`·`appro_rate`·`cost_rate`·`balance`·`low_bal_cnt`·`over_budget_cnt`·`last_confirmed_ym`·`has_provisional`. 권한이 없으면 빈 시트 |

## Drill-Through (5.5절)

| 누르는 곳 | `program_id` | `cond` |
|---|---|---|
| 구역 C 도넛 조각 | 02-06 | `{pjt_seq, status_cd(3010 코드)}` — 줄의 `label`을 코드로(시작전·진행중·지연·완료) |
| 구역 D 도넛 조각 | 04-08 | `{pjt_seq, status_cd}` 또는 `{pjt_seq, type_cd}` (줄의 `code_cd`) |
| 구역 E 작업 막대 | 02-07 | key `{task_seq, mode: "view"}` (줄의 `task_seq`) |
| 구역 G 호기 줄 | 05-02 | `{unit_seq}` (+ 프로젝트) |
| 구역 F 점 | 02-11 | `{pjt_seq, compare_snap_seq}` — 점의 `date`에 가장 가까운 보관 시점을 02가 찾는다(`date`를 넘김) |
| 구역 H 줄·06-01의 `상세 분석` | (이 화면) | `{pjt_seq}` |
| 구역 I | 06-07 | `{pjt_seq}` |
"""

from __future__ import annotations

from plant_common.codes import code
from plant_common.errors import Invalid
from plant_common.screen import F, Head, ScreenContext, screen

from ....screenbase import PmsScreen
from .. import dash
from ..dashcols import cols, respond, sheet

HEAD = cols(
    ("pjt_seq", ".프로젝트", "int"), ("pjt_name", "프로젝트명"), ("pjt_no", "프로젝트번호"), ("cust_name", "매출처"), ("pm_name", "PM"), ("pmo_name", "PMO"), ("status", "상태"),
    ("plan_from", "계획 시작", "date"), ("plan_to", "계획 종료", "date"), ("plan_rate", "계획 진척", "rate"), ("act_rate", "실적 진척", "rate"), ("stage_name", "현재 STAGE"),
    ("act_mh", "실적공수(MH)", "qty"), ("mh_prov", "잠정 포함", "check"), ("sec_grade", "등급"), ("base_text", "집계 기준"), ("today", "Today", "date"),
    ("baseline", "기준선"), ("scurve_text", "S-Curve 요약"), ("plan_now", "기준일 계획", "rate"), ("act_now", "기준일 실적", "rate"), ("gap_pp", "차이(%p)", "rate"),
    ("gap_days", "일정 차이(일)", "int"), ("forecast_end", "예상 완료", "date"), ("key_stage_name", "주요 STAGE"), ("task_total", "말단 작업 수", "int"),
    ("warn_total", "경보 수", "int"), ("cost_visible", "비용 요약 보임", "check"), ("assign_from", "배정 시작", "date"), ("assign_to", "배정 끝", "date"))


@screen("06-02")
class ProjectDashboard(PmsScreen):
    module = "rp"
    menu_cd = "DSH02"
    in_menu = True
    name = "프로젝트 대시보드"
    kind = "custom"
    component = "PmsDashboard"
    buttons = ["query"]
    cond = [F("pjt_seq", "프로젝트", "help", help="pjt", required=True), F("baseline", "기준선")]
    head = Head(key=["pjt_seq"], fields=HEAD)
    sheets = [
        sheet("a_stage", "STAGE 흐름", ["stage_seq"], ("stage_seq", ".STAGE", "int"), ("stage_order", "STAGE", "int"), ("stage_name", "단계명"), ("done_rate", "진도율", "rate"),
              ("is_current", "진행중", "check"), ("phase", "단계"), ("done_date", "완료일", "date"), ("plan_to", "계획일", "date"), ("fc_to", "예상일", "date"),
              ("late_days", "지연(일)", "int"), ("gate_code", "게이트"), ("gate_status", "게이트 상태")),
        sheet("b_key", "이번 STAGE 주요·KEY TASK", ["task_key"], ("task_key", ".작업 키"), ("task_name", "작업"), ("status", "상태"), ("task_flag", "유형"), ("assignee", "담당자"),
              ("plan_from", "계획시작", "date"), ("plan_to", "계획완료", "date"), ("act_from", "실적시작", "date"), ("act_to", "실적완료", "date"), ("act_days", "실적(일)", "int"),
              ("done_rate", "완료율", "rate")),
        sheet("c_task", "프로젝트 상태", ["key"], ("key", ".키"), ("label", "상태"), ("cnt", "건수", "int")),
        sheet("d_issue_status", "이슈 현황(상태별)", ["code_cd"], ("code_cd", ".코드"), ("label", "상태"), ("cnt", "건수", "int")),
        sheet("d_issue_type", "이슈 현황(구분별)", ["code_cd"], ("code_cd", ".코드"), ("label", "구분"), ("cnt", "건수", "int")),
        sheet("e_assign", "작업배정 현황", ["row_id"], ("row_id", ".줄"), ("name", "이름"), ("plan_from", "시작", "date"), ("plan_to", "완료", "date"), ("done_rate", "완료율", "rate"),
              ("unit_pct", "단위(%)", "int"), ("mh", "실적공수(MH)", "qty")),
        sheet("f_points", "S-Curve", ["date"], ("date", "날짜", "date"), ("plan", "계획", "rate"), ("actual", "실적", "rate"), ("forecast", "예상", "rate")),
        sheet("f_baselines", "기준선", ["bl_no"], ("bl_no", "번호"), ("bl_name", "이름"), ("saved_at", "저장일", "datetime"), ("reason_text", "사유"), ("catchup_seq", "Catch-Up", "int"),
              ("selected", "선택", "check")),
        sheet("f_markers", "변경계획 표식", ["bl_no"], ("date", "저장일", "date"), ("bl_no", "번호"), ("bl_name", "이름"), ("reason_text", "사유"), ("catchup_seq", "Catch-Up", "int")),
        sheet("g_unit", "호기별 납기", ["unit_seq"], ("unit_seq", ".호기", "int"), ("unit_name", "호기"), ("due_date", "납품예정일", "date"), ("exp_ship_date", "예상 출하일", "date"),
              ("float_days", "여유(일)", "int"), ("judge", "납기 판정"), ("d_text", "D-n"), ("deliv_date", "납품일", "date"), ("ncr_cnt", "미결 NCR", "int")),
        sheet("h_warn", "조기 경보", ["ew_seq"], ("ew_seq", ".경보", "int"), ("level", "등급"), ("target_text", "대상"), ("message", "내용"), ("d_text", "납기"), ("ref_text", "근거"),
              ("action_dept_name", "조치 부서"), ("days_text", "경과"), ("resolved_date", "해소일", "date"), ("status", "상태")),
        sheet("i_cost", "비용 요약", ["budget_total"], ("budget_total", "총 예산", "amount"), ("appro_cum", "품의 누계", "amount"), ("cost_cum", "원가 누계", "amount"),
              ("appro_rate", "품의 집행률", "rate"), ("cost_rate", "원가 집행률", "rate"), ("balance", "잔액", "amount"), ("low_bal_cnt", "잔액 10% 미만", "int"),
              ("over_budget_cnt", "예산 초과", "int"), ("last_confirmed_ym", "마지막 확정", "yyyymm"), ("has_provisional", "잠정", "check")),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        pjt = cond.get("pjt_seq") or (key or {}).get("pjt_seq")
        if not pjt:
            raise Invalid("프로젝트를 고르십시오.")
        pjt = int(pjt)
        self.require_project(ctx, pjt, "PJ_VIEW")
        res = dash.project_dashboard(ctx.session, ctx.user.user_seq, pjt, cond)
        s = ctx.session
        drill = {"task_status": {n: {"program_id": "02-06", "cond": {"pjt_seq": pjt, "status_cd": code("3010", n, session=s)}} for n in ("시작전", "진행중", "지연", "완료")},
                 "issue": {"program_id": "04-08", "cond": {"pjt_seq": pjt}}, "unit": {"program_id": "05-02", "cond": {}}, "cost": {"program_id": "06-07", "cond": {"pjt_seq": pjt}},
                 "task_detail": {"program_id": "02-07", "key": {"mode": "view"}}, "scurve": {"program_id": "02-11", "cond": {"pjt_seq": pjt}}}
        return respond(res, {"drill": drill})
