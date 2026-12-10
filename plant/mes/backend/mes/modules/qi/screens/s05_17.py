"""05-17 검사성적서 (출력, MES 05 5.25절). 메뉴에 없고 05-06~05-09의 [성적서]가 연다(2절).

- 출력 자체는 `GET /api/v1/mes/qi/reports/{insp_seq}/print`(PDF, `qi/print_api.py`): 05-17의 읽기·출력 권한, 공장 데이터 권한, 검사 기록 등급이 열람 상한을
  넘으면 403, 확정된 기록만(409), 사용 기록 `출력`. 양식은 `report_services.render_report_pdf`(공정검사 성적서·NDE 보고서·수압시험 성적서).
- 이 화면 정의는 검사번호로 찾아 [출력]을 누르는 조회 화면이다(정함 — 다른 화면에서 열 때는 `open_url`로 PDF를 바로 연다).
"""

from __future__ import annotations

from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ..report_services import report_kind
from ._insp_common import filter_insps, list_row, load_doc, report_url
from ._common import plant_cond

PID = "05-17"

COLS = [
    F("insp_seq", "검사", "int", hidden=True), F("insp_no", "검사번호", readonly=True, width=110), F("insp_date", "검사일", "date", readonly=True, width=85),
    F("wo_no", "작업지시", readonly=True, width=100), F("report_kind", "양식", readonly=True, width=110),
    F("correct_cnt", "정정 차수", "int", readonly=True, width=60), F("last_seq_no", "통지 순번", "int", readonly=True, width=60),
    F("judge", "판정", "code", major="6034", readonly=True, width=55), F("sec_grade", "등급", "code", major="1511", readonly=True, width=60),
]


@screen(PID)
class InspReportScreen(Screen):
    module = "qi"
    name = "검사성적서"
    kind = "조회"
    buttons = ["query"]
    cond = [plant_cond(), F("insp_no", "검사번호"), F("insp_date_from", "검사일", "date"), F("insp_date_to", "검사일", "date"), F("wo_no", "작업지시")]
    head = None
    tabs = []
    sheets = [Sheet(id="reports", label="확정된 검사 기록", key=["insp_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="print", label="출력", need="read", scope="rows")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        from ..common import cd

        s = ctx.session
        rows = []
        for i in filter_insps(ctx, {**cond, "status": cd("5509", "확정", s)}):
            rows.append({**list_row(i, s), "report_kind": report_kind(i, s), "correct_cnt": i.correct_cnt, "last_seq_no": i.last_seq_no,
                         "sec_grade": i.sec_grade})
        return {"head": None, "sheets": {"reports": {"rows": rows}}}

    def action_print(self, ctx, key, rows, params) -> dict:
        r = (rows or [key or {}])[0]
        i = load_doc(ctx, {"insp_seq": r.get("insp_seq")})
        return {"message": "성적서를 엽니다.", "open_url": report_url(i.insp_seq)}
