"""05-12 부적합보고서 (출력, MES 05 5.20절).

출력 양식 화면이다. 05-10·05-11의 [보고서]가 PDF 주소(`GET /api/v1/mes/nc/reports/{ncr_seq}/print`, `print_api.py`)를 바로 연다.
메뉴로 열면 조회조건(공장★·부적합번호)으로 발행된 부적합을 찾고 [출력]으로 같은 주소를 연다. PDF 주소가 05-12의 읽기·출력 권한, 공장, 등급(부적합 등급 >
열람 상한이면 403)을 본다.
"""

from __future__ import annotations

from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ..common import NcReject
from ..models import NcNcr
from ._common import base_cond, filter_ncrs, read_plant, report_url

PID = "05-12"
COLS = [F("ncr_seq", "부적합", "int", hidden=True), F("ncr_no", "부적합번호", readonly=True, width=110),
        F("issue_date", "발행일", "date", readonly=True, width=85), F("target_text", "대상", readonly=True, width=200),
        F("status", "상태", "code", major="6036", readonly=True, width=65), F("sec_grade", "등급", "code", major="1511", readonly=True, width=60)]


@screen(PID)
class NcrReportScreen(Screen):
    module = "nc"
    name = "부적합보고서"
    kind = "조회"
    buttons = ["query"]
    cond = base_cond() + [F("ncr_no", "부적합번호")]
    sheets = [Sheet(id="rows", label="부적합", key=["ncr_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [Action(id="print", label="출력", need="read", scope="rows")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        rows = [{"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "issue_date": n.issue_date, "target_text": n.target_text, "status": n.status,
                 "sec_grade": n.sec_grade} for n in filter_ncrs(ctx, cond) if n.ncr_no]
        return {"head": None, "sheets": {"rows": {"rows": rows}}}

    def action_print(self, ctx, key, rows, params) -> dict:
        r = (rows or [{}])[0]
        n = ctx.session.get(NcNcr, int(r.get("ncr_seq") or 0))
        if n is None or not n.ncr_no:
            raise NcReject("not_found", "발행된 부적합을 고르십시오.")
        read_plant(ctx, n.plant_seq)
        return {"message": "부적합보고서를 엽니다.", "open_url": report_url(n.ncr_seq)}
