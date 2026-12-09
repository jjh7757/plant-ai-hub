"""04-04 연동문서이력조회 (그룹웨어 04 5.4절, 7.9절, 8.1·8.3절) — 설정 탭의 조회 화면. 결재 문서와 ERP 문서·전표의 연결을 한 줄씩 본다. **본문은 보이지 않는다.**

- 조회조건: 상신 기간★, 문서 종류, ERP 문서 번호, 결재 문서 ID, 문서번호, 연동문서상태(4508), ERP 처리 결과(회신 없음·확정성공·확정실패·확정취소), 통지상태(4507),
  ☐어긋난 건만, 어긋남 종류(5.4절 다섯). 머리에 건수 배지(전체·진행·완료·반려·회수·어긋남과 종류별).
- 시트 [연동 문서]를 고르면(`select_query`) 그 문서의 탭 [이벤트]·[회신]·[회차]만 다시 받는다. 이벤트 탭에 의견 내용은 없고 "의견 실음"만 있다.
- 규칙: ① 03-04로 가는 링크가 없다. ② 제목 열은 결재관리자·보안감사에게 보이고(통제기술이며 등급 자격이 없으면 `***`), **시스템관리자에게는 열이 없다**(응답에 싣지 않는다).
  ③ 의견·본문·첨부는 어느 탭에도 없다. ④ 조회·엑셀은 01 프로그램 사용 기록에 남고 03 열람 이력에는 남지 않는다(본문을 열지 않는다). ⑤ 재발송·취소 버튼은 없고 01-21에서만 한다.
- 엑셀은 기능 권한 `EX.EXPORT`(결재관리자·보안감사)가 있어야 하고 시트 [연동 문서]만 낸다.
- Jump: [연동대기열조회](01-21, 고른 문서의 IF-GW-03 연동 키), [연동내역조회](01-22, 같은 키), [연동작성건조회](04-05, 같은 ERP 문서).
"""

from __future__ import annotations

from datetime import timedelta

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import F, Head, Jump, Option, Screen, ScreenContext, Sheet, Tab, screen

from gw.core import has_func

from ..history import GAPS, REPLY_NONE, link_events, link_of, link_replies, link_rounds, search_links

LINK_COLS = [
    F("link_seq", "연동 문서", "int", hidden=True),
    F("doc_kind_cd", "문서 종류", readonly=True, width=120),
    F("erp_doc_no", "ERP 문서 번호", readonly=True, width=150),
    F("appr_round", "회차", "int", readonly=True, width=45),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("doc_no", "문서번호", readonly=True, width=110),
    F("form_name_snap", "양식", readonly=True, width=150),
    F("title", "제목", readonly=True, width=240),
    F("sec_grade", "등급", "code", major="1508", readonly=True, width=65),
    F("drafter", "기안자", readonly=True, width=190),
    F("submitted_at", "상신 일시", "datetime", readonly=True, width=140),
    F("link_state", "연동문서상태", "code", major="4508", readonly=True, width=90),
    F("badge", "결재 상태", readonly=True, width=80),
    F("events", "이벤트(보낸 수 / 성공 수)", readonly=True, width=120),
    F("last_notified_at", "마지막 통지 일시", "datetime", readonly=True, width=140),
    F("notify_state", "통지상태", "code", major="4507", readonly=True, width=70),
    F("last_reply_kind", "ERP 처리 결과", "code", major="4506", readonly=True, width=90),
    F("slip_no", "전표번호", readonly=True, width=110),
    F("acct_slip_no", "회계전표번호", readonly=True, width=110),
    F("confirmed_at", "확정일", "date", readonly=True, width=90),
    F("last_reply_at", "마지막 회신 일시", "datetime", readonly=True, width=140),
    F("gaps", "어긋남", readonly=True, width=240),
]
EVENT_COLS = [
    F("event_serl", "순번", "int", readonly=True, width=50),
    F("event_kind", "이벤트", "code", major="4505", readonly=True, width=70),
    F("actor", "처리자", readonly=True, width=110),
    F("line_no", "칸 순번", "int", readonly=True, width=60),
    F("line_kind", "구분", "code", major="2506", readonly=True, width=60),
    F("acting", "대결", readonly=True, width=170),
    F("comment_sent_yn", "의견 실음", "check", readonly=True, width=70),
    F("event_at", "처리 일시", "datetime", readonly=True, width=140),
    F("send_state", "통지상태", "code", major="4507", readonly=True, width=70),
    F("http_status", "HTTP 상태", "int", readonly=True, width=70),
    F("acked_at", "ERP 수신 일시", "datetime", readonly=True, width=140),
    F("last_error", "마지막 오류", readonly=True, width=240),
]
REPLY_COLS = [
    F("reply_serl", "회신 순번", "int", readonly=True, width=70),
    F("recv_no", "받은 차례", "int", readonly=True, width=70),
    F("reply_kind", "구분", "code", major="4506", readonly=True, width=80),
    F("applied_yn", "반영", "check", readonly=True, width=50),
    F("reason", "사유", readonly=True, width=240),
    F("result_text", "처리결과 필드", readonly=True, width=320),
    F("received_at", "받은 일시", "datetime", readonly=True, width=140),
    F("if_request_id", "요청 ID", readonly=True, width=250),
]
ROUND_COLS = [
    F("appr_round", "회차", "int", readonly=True, width=50),
    F("draft_no", "작성 건 번호", readonly=True, width=140),
    F("draft_status", "작성 건 상태", "code", major="4501", readonly=True, width=90),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("link_state", "연동문서상태", "code", major="4508", readonly=True, width=90),
    F("last_reply_kind", "마지막 회신", "code", major="4506", readonly=True, width=90),
]
BADGES = [F("n_all", "전체", "int", readonly=True), F("n_run", "진행", "int", readonly=True), F("n_done", "완료", "int", readonly=True),
          F("n_closed", "반려·회수", "int", readonly=True), F("n_gap", "어긋남", "int", readonly=True),
          *[F(f"n_gap{i + 1}", g, "int", readonly=True) for i, g in enumerate(GAPS)]]


@screen("04-04")
class HistoryScreen(Screen):
    module = "ex"
    name = "연동문서이력조회"
    kind = "조회"
    buttons = ["query"]
    cond = [
        F("submitted_from", "상신 기간(부터)", "date", required=True, default="today"),
        F("submitted_to", "상신 기간(까지)", "date", required=True, default="today"),
        F("map_seq", "문서 종류", "help", help="ex_map"),
        F("erp_doc_no", "ERP 문서 번호"),
        F("doc_id", "결재 문서 ID"),
        F("doc_no", "문서번호"),
        F("link_state", "연동문서상태", "code", major="4508"),
        F("reply_result", "ERP 처리 결과", "select", options=[Option(value=v, label=v) for v in (REPLY_NONE, "확정성공", "확정실패", "확정취소")]),
        F("notify_state", "통지상태", "code", major="4507"),
        F("gap_only", "어긋난 건만", "check"),
        F("gap_kind", "어긋남 종류", "select", options=[Option(value=g, label=g) for g in GAPS]),
    ]
    head = Head(key=[], fields=BADGES)
    tabs = [Tab(id="t_links", label="연동 문서", blocks=["links"]), Tab(id="t_events", label="이벤트", blocks=["events"]),
            Tab(id="t_replies", label="회신", blocks=["replies"]), Tab(id="t_rounds", label="회차", blocks=["rounds"])]
    sheets = [
        Sheet(id="links", label="연동 문서", key=["link_seq"], columns=LINK_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="events", label="이벤트", key=["event_serl"], columns=EVENT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="replies", label="회신", key=["reply_serl", "recv_no"], columns=REPLY_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="rounds", label="회차", key=["appr_round", "draft_no"], columns=ROUND_COLS, editable=False, row_add=False, row_delete=False),
    ]
    jumps = [Jump(id="to_queue", label="연동대기열조회", target="01-21", **{"from": "links"}),
             Jump(id="to_log", label="연동내역조회", target="01-22", **{"from": "links"}),
             Jump(id="to_drafts", label="연동작성건조회", target="04-05", **{"from": "links"})]

    def _links(self, ctx: ScreenContext, cond: dict) -> dict:
        res = search_links(ctx.session, ctx.user, cond)
        c = res["counts"]
        head = {"n_all": c["all"], "n_run": c["run"], "n_done": c["done"], "n_closed": c["closed"], "n_gap": c["gap"],
                **{f"n_gap{i + 1}": c[f"gap{i + 1}"] for i in range(len(GAPS))}}
        block: dict = {"rows": res["rows"]}
        if not res["show_title"]:  # 시스템관리자에게는 제목 열이 없다(8.1절 화면 예외)
            block["columns"] = [col for col in LINK_COLS if col.name != "title"]
        return {"head": head, "sheets": {"links": block}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        if key and ctx.query_from == "links":  # 위 시트에서 문서를 골랐다: 이벤트·회신·회차만
            s = ctx.session
            l = link_of(s, key.get("link_seq"))
            return {"head": None, "sheets": {"events": {"rows": link_events(s, l.link_seq)}, "replies": {"rows": link_replies(s, l)},
                                             "rounds": {"rows": link_rounds(s, l)}}}
        return self._links(ctx, cond)

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        if not has_func(ctx.user, "EX.EXPORT", session=ctx.session):
            raise Forbidden("연동문서이력조회 엑셀 권한(EX.EXPORT)이 없습니다.")
        res = self._links(ctx, cond)
        return {"head": None, "sheets": {"links": res["sheets"]["links"]}}

    def _one(self, ctx: ScreenContext, rows: list[dict]):
        if len(rows) != 1:
            raise Invalid("연동 문서 한 줄을 고르십시오.")
        return link_of(ctx.session, rows[0].get("link_seq"))

    def jump_to_queue(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        l = self._one(ctx, rows)
        day = l.submitted_at.date()
        return {"program_id": "01-21", "cond": {"created_from": day.isoformat(), "created_to": clock.today().isoformat(),
                                                "direction": code("1515", "보냄", session=ctx.session), "if_no": "IF-GW-03", "if_key": l.doc_id}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        l = self._one(ctx, rows)
        return {"program_id": "01-22", "cond": {"log_date_from": l.submitted_at.date().isoformat(), "log_date_to": clock.today().isoformat(),
                                                "if_key": l.doc_id}}

    def jump_to_drafts(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        l = self._one(ctx, rows)
        return {"program_id": "04-05", "cond": {"received_from": (l.submitted_at.date() - timedelta(days=30)).isoformat(),
                                                "received_to": clock.today().isoformat(), "erp_doc_no": l.erp_doc_no}}
