"""06-09 데이터북현황 (MES 06 5.9절, 7.15절, 8.1·8.3절).

- 조회 화면. 시트 하나(`units`): 02 `wo_plan`에 생산계획이 있는 호기마다 한 행(데이터북이 없으면 데이터북 칸이 "없음"). 생산관리와 PM(`VIEWER`)이 납품 전에 본다.
- 조회조건: 공장★, 프로젝트, 호기, 상태, ☐납품예정일 임박만(`db.due_warn_days`), ☐막음 있는 것만, ☐발행 뒤 원본 변경만, ☐데이터북 없는 호기 포함(기본 켬). 06-08 링크용 숨은 칸 `book_no`.
- **막음 수·미결 부적합·막는 항목 요약은 마지막 점검의 값이다**(규칙 ③, `status_services`). 화면을 열 때 다시 점검하지 않는다.
- 행은 등급으로 거르지 않는다(번호·상태·수만 있다, 8.3절). 공장은 읽기 공장으로 건다. 엑셀은 화면 틀이 `query`와 같은 조건으로 만든다.
- Jump [데이터북조립](06-08)·[호기별제작진행](06-14).
"""

from __future__ import annotations

from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, screen

from plant_common.errors import Invalid

from ..models import DbBook
from ..status_services import status_rows
from ._common import cond_plant, need_read_plant, plant_cond

PID = "06-09"

COLS = [
    F("plant_seq", "공장", "int", hidden=True),
    F("book_seq", "데이터북", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=110),
    F("unit_no", "호기번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=190),
    F("cust_name", "매출처명", readonly=True, width=130),
    F("book_no", "데이터북번호", readonly=True, width=160),
    F("status", "상태", "code", major="6510", readonly=True, width=70),
    F("status_name", "상태 이름", readonly=True, hidden=True),
    F("cur_rev", "Rev", "int", readonly=True, width=45),
    F("issued_at", "발행일", "datetime", readonly=True, width=110),
    F("deliv_plan_date", "납품예정일", "date", readonly=True, width=90),
    F("days_left", "남은 일수", "int", readonly=True, width=70),
    F("req_text", "필수 목차(수록/전체)", readonly=True, width=110),
    F("missing_cnt", "누락 수", "int", readonly=True, width=60),
    F("pending_cnt", "판단대기 수", "int", readonly=True, width=80),
    F("check_text", "마지막 점검", readonly=True, width=170),
    F("block_summary", "막는 항목 요약", readonly=True, width=240),
    F("open_ncr_cnt", "미결 부적합 수", "int", readonly=True, width=90),
    F("changed_after_issue", "발행 뒤 원본 변경", "check", readonly=True, width=100),
    F("last_submit_text", "마지막 제출", readonly=True, width=190),
    F("plan_text", "생산계획(완료/전체)", readonly=True, width=110),
]


@screen(PID)
class BookStatusScreen(Screen):
    module = "db"
    name = "데이터북현황"
    kind = "조회"
    buttons = ["query"]
    cond = [
        plant_cond(required=True),
        F("pjt_no", "프로젝트"),
        F("unit_no", "호기"),
        F("status", "상태", "code", major="6510"),
        F("due_soon", "납품예정일 임박만", "check"),
        F("block_only", "막음 있는 것만", "check"),
        F("changed_only", "발행 뒤 원본 변경만", "check"),
        F("include_none", "데이터북 없는 호기 포함", "check", default=True),
        F("book_no", "데이터북번호", hidden=True),
    ]
    sheets = [Sheet(id="units", label="데이터북현황", key=["plant_seq", "unit_no"], columns=COLS, editable=False, row_add=False, row_delete=False, dblclick_jump="to_assemble")]
    jumps = [Jump(id="to_assemble", label="데이터북조립", target="06-08", from_="units"),
             Jump(id="to_unit", label="호기별제작진행", target="06-14", from_="units")]

    @staticmethod
    def _flag(v) -> bool:
        return v in (True, 1, "1", "true", "True", "Y", "y")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        plant = cond_plant(ctx, cond)
        inc = cond.get("include_none")
        rows = status_rows(ctx.session, [plant], pjt_no=cond.get("pjt_no"), unit_no=cond.get("unit_no"), status=cond.get("status") or None,
                           due_soon=self._flag(cond.get("due_soon")), block_only=self._flag(cond.get("block_only")), changed_only=self._flag(cond.get("changed_only")),
                           include_none=True if inc in (None, "") else self._flag(inc), book_no=cond.get("book_no"))
        return {"head": None, "sheets": {"units": {"rows": rows}}}

    def _row(self, rows) -> dict:
        r = (rows or [{}])[0]
        if not r.get("unit_no") or not r.get("plant_seq"):
            raise Invalid("호기를 먼저 고르십시오.")
        return r

    def jump_to_assemble(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        need_read_plant(ctx, int(r["plant_seq"]))
        if r.get("book_seq"):  # 있는 문서는 키로 연다(그 공장의 데이터북인지 대조)
            b = ctx.session.get(DbBook, int(r["book_seq"]))
            if b is not None and b.plant_seq == int(r["plant_seq"]):
                return {"program_id": "06-08", "key": {"book_seq": b.book_seq}}
        return {"program_id": "06-08", "cond": {"plant_seq": r["plant_seq"], "unit_no": r["unit_no"]}}

    def jump_to_unit(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._row(rows)
        need_read_plant(ctx, int(r["plant_seq"]))
        return {"program_id": "06-14", "cond": {"plant_seq": r["plant_seq"], "pjt_no": r.get("pjt_no"), "unit_no": r["unit_no"]}}
