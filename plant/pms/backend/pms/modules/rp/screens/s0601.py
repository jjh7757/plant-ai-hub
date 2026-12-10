"""06-01 종합 대시보드 (설계서 06 5.1절, 5.0절, 7.2·7.3·7.12절, 8.1절) — 메뉴 `DSH01`(SYSADMIN·EXEC·PMO·PM·GENERAL). 스냅샷과 04·05 집계를 읽는다.

대시보드는 공용 틀로 못 그린다 → `kind="custom"`, `component="PmsDashboard"`(06-01·02·03이 같은 컴포넌트, 화면 정의의 `program_id`로 구분). 화면 앱이 이 응답을 구역마다 그린다.
조건(`POST …/query` `{cond}`): `biz_unit_seq`(사업부), `dept_seq`(부서, 하위 포함, 책임부서 기준), `org_basis`(`현재 조직` 기본·`당시 조직`), `donut_date`(구역 E 기준일, 기본 최근 집계일).
조건을 바꾸면 모든 구역이 다시 온다. 버튼 `인쇄`·`Excel`(구역 K를 내려받음)은 화면 앱이 단다. 집계가 아직 없으면 `head.has_snapshot`이 false이고 모든 시트가 빈 목록이다.
모든 숫자는 01 `visible_projects`에 든 프로젝트만 센다. 경보 6001006(예산 초과)은 그 프로젝트의 `CT_VIEW`가 있는 사람에게만 나온다.

## 응답 `{head, sheets: {시트id: {rows}}}`

`head` 공통: `base_text`(`집계 기준 2027-01-18 06:42`), `base_date`, `base_at`, `has_snapshot`, `fail_text`(`오늘 집계 실패` 또는 null), `stale_note`(`일부 어제 값` 또는 null), `drill`(아래 표의 대상 모음).

| 구역 | 이름 | 자료가 있는 곳 | 줄·칸 |
|---|---|---|---|
| A | 조기 경보 띠 | 시트 `a_warn`, `head.warn_total`·`warn_more`·`warn_empty_text` | 등급(`level` 상·중·하)·`target_text`(`프로젝트명 · 호기·작업`)·`message`·`d_text`(`D-72`)·`ref_text`(근거)·`action_dept_name`·`days_text`(`28일째`). `RP_DASH_WARN_ROWS`줄만 오고 `warn_more` > 0이면 `더보기 n건` |
| B | 상태 카드 4 | `head.st_running`·`st_delay`·`st_ready`·`st_closed`, 아래 줄 `*_text`(`지난달 대비 n건 증가`), `st_delay_urgent`(`납기 긴급 n건`) | 증감은 7.2절: 비교 기준일(`head.compare_date`) 스냅샷과의 차. 종료 카드는 올해 종료 수, 증감은 이번 달 종료 수 |
| C | 제조 카드 3 | `head.gr_wait`·`gr_week_text`, `issue_open`·`issue_urgent_text`, `otd_rate`·`otd_target`·`otd_text` | 04 `gate_summary`·`issue_summary`, 05 `otd_rate`(최근 12개월) |
| D | 월별 프로젝트 | 시트 `d_month`(상태별), `d_month_type`(유형별 탭) | `d_month`: 달마다 `ym`·`ym_text`·`wait`·`running`·`delay`·`done`·`delay_pct`(선, 분모 0이면 null). `d_month_type`: `ym`·`type_name`·`cnt` |
| E | 전체 프로젝트 상태 | 시트 `e_donut`(범례 5), `e_donut_type`(유형별 탭), `head.donut_date`·`donut_total`·`donut_note` | `e_donut`: `key`·`label`(시작전·정상진행·지연진행·완료·홀드)·`cnt`. `e_donut_type`: `type_name`·`wait`·`running`·`delay`·`done`·`hold` |
| F | 전사 리스크 | 시트 `f_matrix`(9칸 `prob`·`impact`·`count`), `f_risk`(주의 필요 5줄), `head.risk_attn`·`risk_managing`·`risk_to_issue` | 04 `risk_summary` |
| G | 게이트 리뷰 현황 | 시트 `g_gate`(상태별 `name`·`count`), `g_list`(`심사 임박·지연` 줄), `head.gate_delay` | 04 `gate_summary` |
| H | GR 단계별 현황 | 시트 `h_gr`(GR1~GR7 `gate_code`·`normal`·`delay`·`total`), `h_check`(`GR Pass / Fail` 도넛 `label`·`cnt`) | 현재 향하는 게이트 기준, 지연은 프로젝트 상태 지연 |
| I | 납기 준수율 | 시트 `i_otd`(달마다 `ym`·`rate`·`target`·`target_cnt`·`ok_cnt`) | 05 `otd_rate(monthly)` |
| J | 부서별 이슈 현황 | 시트 `j_dept_issue`(`dept_name`·`urgent`·`other`·`total`) | 04 `issue_summary.open_by_action_dept` |
| K | 전체 프로젝트 현황 | 시트 `k_projects`(10줄), `head.k_total`(`More` → 02-01) | 열은 설계서 5.1 구역 K 그대로(`pjt_name`·`pjt_no`·`dept_name`·`pm_name`·`cust_name`(+`overseas`)·`stage_name`·`gr_text`·`plan_from`~`plan_to`·`due_text`·`status`·`plan_rate`/`act_rate`(`act_red`)·`module_text`·`act_mh`(+`mh_prov`·`plan_mh`)·`issue_cnt`·`ncr_cnt`). 행을 누르면 06-02 |

## Drill-Through (설계서 5.5절). `head.drill`이 같은 내용을 준다 — `{program_id, cond}`

| 누르는 곳 | `drill` 키 | `program_id` | `cond` |
|---|---|---|---|
| 구역 A 줄의 `상세 분석` | 줄의 `pjt_seq`·`ew_seq` | 06-02 | `{pjt_seq}` (구역 H가 그 경보를 보인다) |
| 구역 A `더보기 n건` | `warn_more` | 06-12 | `{view: "warn"}` |
| 구역 B 카드 | `st_running`·`st_delay`·`st_ready`·`st_closed` | 02-01 | `{status_cd, biz_unit_seq, resp_dept_seq, active_only: false}` |
| `납기 긴급 n건` | `st_delay_urgent` | 06-12 | `{view: "urgent"}` |
| GR 대기 카드 | `gr_wait` | 04-04 | `{late_soon: false, view: "wait"}` (대기·진행, 이번 주는 `plan_from`~`plan_to`) |
| 미결 이슈 카드 | `issue_open` | 04-07 | `{severity_cd: 긴급}`(긴급만) / 카드 전체는 `{}` (미결이 기본) |
| 납기 준수율 카드·구역 I 점 | `otd` | 05-10 | 점은 `{ym}`(해당 월) |
| 구역 D 막대 조각 | 줄의 `ym` | 06-12 | `{view: "all", base_date: 그 달 말, status_cd}` |
| 구역 E 도넛 조각 | 줄의 `status` | 02-01 | `{status_cd}` (실시간이라 숫자가 다를 수 있음을 안내) |
| 구역 F 칸 | — | 1차에는 누를 수 없다(04-12가 2차). 목록 줄 | 04-10 `{pjt_seq}` |
| 구역 G 목록 줄 | 줄의 `gate_seq`·`pjt_seq` | 04-01 | `{pjt_seq}` |
| 구역 H 막대 | 줄의 `gate_code` | 02-01 | `{}` + 안내(현재 게이트 조건은 02에 없다: 화면 앱이 `gate_code`를 표시만 한다) |
| 구역 J 막대 | 줄의 `dept_seq` | 04-07 | `{action_user_dept: dept_seq}` 대신 조치자 부서 조건이 없어 `{}`(보고 참고) |
| 구역 K 행 | 줄의 `pjt_seq` | 06-02 | `{pjt_seq}` |
"""

from __future__ import annotations

from plant_common.codes import code
from plant_common.screen import F, Head, Jump, ScreenContext, screen

from ....screenbase import PmsScreen
from .. import dash
from ..dashcols import cols, respond, sheet
from ..uikit import org_basis_cond

HEAD = cols(
    ("base_text", "집계 기준"), ("base_date", "집계 기준일", "date"), ("base_at", "집계 완료", "datetime"), ("has_snapshot", "집계 있음", "check"),
    ("fail_text", "집계 실패 표시"), ("stale_note", "일부 어제 값"), ("compare_date", "비교 기준일", "date"),
    ("warn_total", "경보 수", "int"), ("warn_more", "더보기", "int"), ("warn_empty_text", "경보 없음 문구"),
    ("st_running", "진행중", "int"), ("st_running_text", "진행중 아래 줄"), ("st_delay", "지연", "int"), ("st_delay_text", "지연 아래 줄"),
    ("st_delay_urgent", "납기 긴급", "int"), ("st_ready", "시작전", "int"), ("st_ready_text", "시작전 아래 줄"), ("st_closed", "종료", "int"),
    ("st_closed_text", "종료 아래 줄"), ("gr_wait", "GR 대기", "int"), ("gr_week", "이번 주 예정", "int"), ("gr_week_text", "GR 대기 아래 줄"),
    ("issue_open", "미결 이슈", "int"), ("issue_urgent", "긴급 High", "int"), ("issue_urgent_text", "미결 이슈 아래 줄"),
    ("otd_rate", "납기 준수율", "rate"), ("otd_target", "목표", "rate"), ("otd_diff", "목표 대비", "rate"), ("otd_text", "납기 준수율 아래 줄"),
    ("donut_date", "도넛 기준일", "date"), ("donut_total", "총", "int"), ("donut_note", "도넛 안내"),
    ("risk_attn", "주의 필요", "int"), ("risk_managing", "관리중", "int"), ("risk_to_issue", "이슈 전환", "int"), ("gate_delay", "게이트 지연", "int"),
    ("k_total", "전체 프로젝트 수", "int"))


def drill(s, cond: dict) -> dict:
    """5.5절 카드의 Drill-Through 대상 `{키: {program_id, cond}}`."""
    base = {k: cond[k] for k in ("biz_unit_seq",) if cond.get(k)}
    if cond.get("dept_seq"):
        base["resp_dept_seq"] = cond["dept_seq"]
    st = lambda name: {"program_id": "02-01", "cond": {**base, "status_cd": code("2001", name, session=s), "active_only": False}}  # noqa: E731
    return {"st_running": st("진행중"), "st_delay": st("지연"), "st_ready": st("시작전"), "st_closed": st("종료"),
            "st_delay_urgent": {"program_id": "06-12", "cond": {"view": "urgent"}}, "warn_more": {"program_id": "06-12", "cond": {"view": "warn"}},
            "gr_wait": {"program_id": "04-04", "cond": {"view": "wait"}},
            "issue_open": {"program_id": "04-07", "cond": {}},
            "issue_urgent": {"program_id": "04-07", "cond": {"severity_cd": code("4013", "긴급", session=s)}},
            "otd": {"program_id": "05-10", "cond": {}}, "project": {"program_id": "06-02", "cond": {}}, "more": {"program_id": "02-01", "cond": base}}


@screen("06-01")
class OverviewDashboard(PmsScreen):
    module = "rp"
    menu_cd = "DSH01"
    in_menu = True
    name = "종합 대시보드"
    kind = "custom"
    component = "PmsDashboard"
    buttons = ["query"]
    excel_pjt_field = "pjt_seq"
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("dept_seq", "부서", "help", help="dept"), org_basis_cond(), F("donut_date", "기준일", "date")]
    head = Head(key=[], fields=HEAD)
    jumps = [Jump(id="open_project", label="프로젝트 대시보드", target="06-02", from_="k_projects")]
    sheets = [
        sheet("a_warn", "조기 경보", ["ew_seq"], ("ew_seq", ".경보", "int"), ("pjt_seq", ".프로젝트", "int"), ("level", "등급"), ("target_text", "대상"), ("message", "내용"),
              ("d_text", "납기"), ("ref_text", "근거"), ("action_dept_name", "조치 부서"), ("days_text", "경과")),
        sheet("d_month", "월별 프로젝트", ["ym"], ("ym", ".연월"), ("ym_text", "연월"), ("wait", "시작전", "int"), ("running", "진행중", "int"), ("delay", "지연", "int"),
              ("done", "완료", "int"), ("delay_pct", "지연 %", "rate")),
        sheet("d_month_type", "월별 프로젝트(유형별)", ["ym", "type_seq"], ("ym", ".연월"), ("type_seq", ".유형", "int"), ("type_name", "유형"), ("cnt", "건수", "int")),
        sheet("e_donut", "전체 프로젝트 상태", ["key"], ("key", ".키"), ("label", "상태"), ("cnt", "건수", "int")),
        sheet("e_donut_type", "전체 프로젝트 상태(유형별)", ["type_seq"], ("type_seq", ".유형", "int"), ("type_name", "유형"), ("wait", "시작전", "int"), ("running", "정상진행", "int"),
              ("delay", "지연진행", "int"), ("done", "완료", "int"), ("hold", "홀드", "int")),
        sheet("f_matrix", "리스크 매트릭스", ["prob", "impact"], ("prob", "발생가능성", "int"), ("impact", "영향정도", "int"), ("count", "건수", "int")),
        sheet("f_risk", "주의 필요 리스크", ["risk_seq"], ("risk_seq", ".리스크", "int"), ("pjt_seq", ".프로젝트", "int"), ("score", "위험도", "int"), ("title", "리스크"),
              ("pjt_name", "프로젝트"), ("due_date", "대응 기한", "date")),
        sheet("g_gate", "게이트 상태", ["name"], ("name", "상태"), ("count", "건수", "int")),
        sheet("g_list", "심사 임박·지연", ["gate_seq"], ("gate_seq", ".게이트", "int"), ("pjt_seq", ".프로젝트", "int"), ("gate_label", "게이트"), ("pjt_name", "프로젝트"),
              ("status_name", "상태"), ("plan_to", "날짜", "date"), ("delay_days", "지연(일)", "int")),
        sheet("h_gr", "GR 단계별 현황", ["gate_code"], ("gate_code", "게이트"), ("normal", "정상", "int"), ("delay", "지연", "int"), ("total", "합계", "int")),
        sheet("h_check", "GR Pass / Fail", ["key"], ("key", ".키"), ("label", "결과"), ("cnt", "건수", "int")),
        sheet("i_otd", "납기 준수율", ["ym"], ("ym", ".연월"), ("ym_text", "연월"), ("rate", "준수율", "rate"), ("target", "목표", "rate"), ("target_cnt", "대상", "int"),
              ("ok_cnt", "준수", "int")),
        sheet("j_dept_issue", "부서별 이슈 현황", ["dept_seq"], ("dept_seq", ".부서", "int"), ("dept_name", "부서"), ("urgent", "긴급", "int"), ("other", "그 밖", "int"),
              ("total", "미결", "int")),
        sheet("k_projects", "전체 프로젝트 현황", ["pjt_seq"], ("pjt_seq", ".프로젝트", "int"), ("pjt_name", "프로젝트명"), ("pjt_no", "프로젝트번호"), ("dept_name", "부서"),
              ("pm_name", "PM"), ("cust_name", "구분"), ("stage_name", "현재 단계"), ("gr_text", "GR 단계"), ("plan_from", "시작일", "date"), ("plan_to", "종료일", "date"),
              ("due_text", "납기일"), ("status", "상태"), ("plan_rate", "계획 진척", "rate"), ("act_rate", "실적 진척", "rate"), ("module_text", "모듈"),
              ("act_mh", "공수(MH)", "qty"), ("issue_cnt", "이슈", "int"), ("ncr_cnt", "NCR", "int"), dblclick="open_project"),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        res = dash.overview(ctx.session, ctx.user.user_seq, cond)
        return respond(res, {"drill": drill(ctx.session, cond)})

    def jump_open_project(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        from plant_common.errors import Invalid

        if not rows or rows[0].get("pjt_seq") is None:
            raise Invalid("프로젝트를 고르십시오.")
        return {"program_id": "06-02", "cond": {"pjt_seq": rows[0]["pjt_seq"]}}
