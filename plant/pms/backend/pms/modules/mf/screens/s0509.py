"""05-09 납기·출하 일정 (설계서 05 5.9절, 8.1·8.2절) — 제조 > 납기·출하 일정(`MFG05`). 타임라인(간트 보기)이라 틀로 못 그린다: `kind="custom"`, `component="PmsDeliveryTimeline"`.
같은 응답에 시트(왼쪽 표와 타임라인 자료)를 함께 준다 — 화면 앱의 컴포넌트가 없어도 표로 읽을 수 있다. 편집하지 않는다(규칙 ①). 일정을 바꾸려면 02의 작업 화면에서 고친다.

## 조회  요청 `{cond}`

조건: 사업부(01 사업부), 프로젝트, 납품예정일(`due_from`·`due_to`, 비우면 오늘 −1개월 ~ +12개월), 납기 판정, ☐미납품만(기본 켬), ☐내 프로젝트만(참여 중인 프로젝트), 숨은 `card`
(`month` 이번 달 납품 예정 · `done` 납품 완료). 프로젝트를 정하면 그 프로젝트의 `MF_VIEW`를 판정하고 비우면 보이는 프로젝트(`visible_projects`) 전체다. 협력업체는 이 메뉴가 없다.

| 응답 | 뜻 |
|---|---|
| `head` | `{today, range_from, range_to, forecast_at(02 예상 일정 마지막 계산 시각), judged_at(납기 판정 시각 중 가장 늦은 것)}` — 규칙 ③: 화면 오른쪽 위에 두 계산 시각을 적는다 |
| `badges` | `{plan, caution, risk, delay, month, done}` 예정 / 주의 / 위험 / 지연 / 이번 달 납품 예정 / 납품 완료(기간 안). 판정별 건수는 미납품 호기만 센다 |
| 시트 `units` | 왼쪽 표. 호기 한 줄: `pjt_name`·`pjt_no`·`erp_unit_no`·`unit_text`·`deliv_plan_date`(납품예정일)·`fc_ship_date`(예상 출하일, 02 `unit_forecast`의 지금 값)·`float_text`(`+9일`)·`float_days`·`due_judge`(매일 배치 값)·`module_text`(`1/3`)·`stage_name`(현재 STAGE, 02)·`ship_ms_text`(출하 마일스톤 없음 표시) |
| 시트 `timeline` | 오른쪽 타임라인 자료. `unit_seq`별 `row_kind`: `bar`(계획 `plan_from`~`plan_to`와 예상 `fc_from`~`fc_to`, 빗금), `due`(`납기 MM-DD`), `orig_due`(최초 납기, 흐린 표식), `forecast`(◆ 예상 출하일, `tone` 주의 노랑·위험 빨강), `gate`(`GR4` 등과 04 게이트 상태 `state`), `deliv`(✔ 납품일). 표식은 `at`, 막대는 `plan_from`·`plan_to`, 색은 `tone`(gray·yellow·red·green·orange·faint) |

줄을 누르면 05-02(`open_unit`), 막대를 누르면 02의 작업 상세(`open_task`, 줄의 `task_seq`). 단위 버튼(주/월/분기/년)·`Today`·인쇄는 화면 앱이 그린다. 모든 행에 `pjt_seq`가 있다(엑셀 검사용).
"""

from __future__ import annotations

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Head, Jump, ScreenContext, Sheet, screen

from ....screenbase import Badge, PmsScreen
from .. import due_view as dv

UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("pjt_name", "프로젝트", readonly=True, width=150),
    F("pjt_no", "프로젝트번호", readonly=True, width=110), F("erp_unit_no", "호기번호", readonly=True, width=110, hidden=True), F("unit_text", "호기(설비)", readonly=True, width=80),
    F("deliv_plan_date", "납품예정일", "date", readonly=True, width=90), F("fc_ship_date", "예상 출하일", "date", readonly=True, width=90),
    F("float_text", "출하 여유", readonly=True, width=70), F("float_days", "출하 여유(일)", "int", hidden=True), F("due_judge", "납기 판정", readonly=True, width=70),
    F("module_text", "모듈", readonly=True, width=60), F("stage_name", "현재 STAGE", readonly=True, width=90), F("ship_ms_text", "출하 마일스톤", readonly=True, width=160),
]
TIMELINE_COLS = [
    F("unit_seq", "호기", "int", hidden=True), F("pjt_seq", "프로젝트", "int", hidden=True), F("task_seq", "작업", "int", hidden=True), F("task_key", "작업 키", hidden=True),
    F("row_kind", "표식 종류", readonly=True, width=70), F("label", "표식", readonly=True, width=200), F("at", "날짜", "date", readonly=True, width=90),
    F("plan_from", "계획 시작", "date", readonly=True, width=90), F("plan_to", "계획 완료", "date", readonly=True, width=90), F("fc_from", "예상 시작", "date", readonly=True, width=90),
    F("fc_to", "예상 완료", "date", readonly=True, width=90), F("state", "상태", readonly=True, width=80), F("tone", "색", readonly=True, width=60),
    F("is_milestone", "마일스톤", "check", hidden=True),
]
HEAD = [F("today", "Today", "date", readonly=True), F("range_from", "조회 시작", "date", readonly=True), F("range_to", "조회 끝", "date", readonly=True),
        F("forecast_at", "예상 일정 계산 시각(02)", "datetime", readonly=True), F("judged_at", "납기 판정 시각", "datetime", readonly=True)]


def _cards(prefix: str = "") -> list[Badge]:
    return [Badge("plan", "예정", {"judge_cd": "@code:5008:예정", "card": "", "only_open": True}),
            Badge("caution", "주의", {"judge_cd": "@code:5008:주의", "card": "", "only_open": True}),
            Badge("risk", "위험", {"judge_cd": "@code:5008:위험", "card": "", "only_open": True}),
            Badge("delay", "지연", {"judge_cd": "@code:5008:지연", "card": "", "only_open": True}),
            Badge("month", "이번 달 납품 예정", {"judge_cd": "", "card": "month", "only_open": True}),
            Badge("done", "납품 완료(기간 안)", {"judge_cd": "", "card": "done", "only_open": False})]


@screen("05-09")
class DeliveryScheduleScreen(PmsScreen):
    module = "mf"
    menu_cd = "MFG05"
    in_menu = True
    name = "납기·출하 일정"
    kind = "custom"
    component = "PmsDeliveryTimeline"
    buttons = ["query"]
    badges = _cards()
    cond = [F("biz_unit_seq", "사업부", "help", help="biz_unit"), F("pjt_seq", "프로젝트", "help", help="pjt"), F("due_from", "납품예정일", "date"), F("due_to", "납품예정일", "date"),
            F("judge_cd", "납기 판정", "code", major="5008"), F("only_open", "미납품만", "check", default=True), F("mine_only", "내 프로젝트만", "check"),
            F("card", "카드", hidden=True)]
    head = Head(key=[], fields=HEAD)
    jumps = [Jump(id="open_unit", label="호기 상세", target="05-02", from_="units"), Jump(id="open_task", label="작업 상세", target="02-07", from_="timeline")]
    sheets = [Sheet(id="units", label="호기별 일정", key=["unit_seq"], columns=UNIT_COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="open_unit"),
              Sheet(id="timeline", label="타임라인", key=[], columns=TIMELINE_COLS, editable=False, row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if cond.get("pjt_seq"):
            self.require_project(ctx, int(cond["pjt_seq"]), "MF_VIEW")
        today = clock.today()
        df, dt = dv.default_schedule_range(today)
        if cond.get("due_from") or cond.get("due_to"):
            df, dt = cond.get("due_from"), cond.get("due_to")
            if df and dt and df > dt:
                raise Invalid("납품예정일 기간이 거꾸로입니다.")
        pairs = dv.scope_units(s, ctx.user.user_seq, cond)
        rows = dv.unit_rows(s, pairs, date_from=df or today, date_to=dt or today)
        rows = [r for r in rows if r["deliv_plan_date"] and (df is None or r["deliv_plan_date"] >= df) and (dt is None or r["deliv_plan_date"] <= dt)]
        badges = dv.card_counts(rows, today=today)
        rows = dv.filter_units(rows, cond, today=today)
        fc = [r["forecast_at"] for r in rows if r["forecast_at"]]
        jd = [r["judged_at"] for r in rows if r["judged_at"]]
        head = {"today": today, "range_from": df, "range_to": dt, "forecast_at": max(fc, default=None), "judged_at": max(jd, default=None)}
        return {"head": head, "sheets": {"units": {"rows": rows}, "timeline": {"rows": dv.timeline_rows(s, rows)}}, "badges": badges}

    def jump_open_unit(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("unit_seq"):
            raise Invalid("호기 줄을 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "MF_VIEW")
        return {"program_id": "05-02", "key": {"unit_seq": rows[0]["unit_seq"]}}

    def jump_open_task(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if not rows or not rows[0].get("task_seq"):
            raise Invalid("작업 막대를 고르십시오.")
        self.require_project(ctx, int(rows[0]["pjt_seq"]), "MF_VIEW")
        return {"program_id": "02-07", "key": {"task_seq": rows[0]["task_seq"]}}
