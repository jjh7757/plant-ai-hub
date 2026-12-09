"""04-05 연동작성건조회 (그룹웨어 04 5.5절, 8.1·8.3절) — 설정 탭의 처리 화면. 작성 건과 작성 화면 주소를 연 기록, IF-GW-02 받기 거절 기록을 본다.

- 조회조건: 받은 기간★, 문서 종류, ERP 문서 번호, 작성 건 번호, 기안자(사번), 작성건상태(4501), ☐거부 기록이 있는 건만.
- 탭 [작성 건]·[주소 열기 기록](`ex_open_log`)·[받기 거절](`ex_draft_reject`). 작성 건을 고르면(`select_query`) 그 작성 건의 열기 기록만 다시 받는다.
- [작성 건 취소](기능 `EX.DRAFT.CANCEL`, `작성중`만, 사유 필수 200자): 결재관리자 2단계 인증 세션을 처리 안에서 다시 본다. 처리 뒤 `EX-DRAFT-CANCELED`(기안자, 보안감사).
- 규칙: 결재관리자(RW)·보안감사(R)·시스템관리자(r, **접속 IP 열 없음**)가 본다. 본문·첨부 내용은 없다(첨부는 수와 상태만). **토큰·토큰 해시는 어느 열에도 없다.**
- 엑셀은 `EX.EXPORT`(결재관리자·보안감사)이고 시트 [작성 건]만 낸다. 5.5절의 [작성 건 취소] 창이 보이는 작성 건 번호·기안자·유효 시각은 고른 행의 값이다.
"""

from __future__ import annotations

from datetime import datetime

from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, Tab, screen

from gw.core import has_func, in_group

from ..drafts import draft_cancel
from ..history import open_log_rows, search_drafts
from ..models import ExDraft

DRAFT_COLS = [
    F("draft_seq", "작성 건", "int", hidden=True),
    F("draft_no", "작성 건 번호", readonly=True, width=140),
    F("doc_kind_cd", "문서 종류", readonly=True, width=120),
    F("erp_doc_no", "ERP 문서 번호", readonly=True, width=150),
    F("appr_round", "회차", "int", readonly=True, width=45),
    F("drafter", "기안자", readonly=True, width=190),
    F("draft_dept_cd", "기안 부서", readonly=True, width=80),
    F("received_at", "받은 일시", "datetime", readonly=True, width=140),
    F("expires_at", "유효 시각", "datetime", readonly=True, width=140),
    F("status", "상태", "code", major="4501", readonly=True, width=70),
    F("token_issue_cnt", "주소 발급 횟수", "int", readonly=True, width=90),
    F("first_open_at", "처음 연 일시", "datetime", readonly=True, width=140),
    F("submitted_at", "상신 일시", "datetime", readonly=True, width=140),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("attach_count", "첨부 수", "int", readonly=True, width=60),
    F("attach_state", "가져오기 상태", readonly=True, width=90),
    F("suggest_block_cnt", "추천 결재선 막음 수", "int", readonly=True, width=110),
    F("open_deny_cnt", "다른 사람이 연 횟수", "int", readonly=True, width=120),
    F("close_reason", "닫힌 사유", readonly=True, width=220),
]
OPEN_COLS = [
    F("open_seq", "기록", "int", hidden=True),
    F("opened_at", "일시", "datetime", readonly=True, width=150),
    F("req_draft_no", "작성 건 번호(요청한 값)", readonly=True, width=160),
    F("result", "결과", "code", major="4502", readonly=True, width=90),
    F("who", "로그인한 사람", readonly=True, width=140),
    F("client_ip", "접속 IP", readonly=True, width=120),
    F("session_hash", "세션 해시", readonly=True, width=110),
]
REJECT_COLS = [
    F("rej_seq", "기록", "int", hidden=True),
    F("received_at", "받은 일시", "datetime", readonly=True, width=140),
    F("doc_kind_cd", "문서 종류", readonly=True, width=120),
    F("erp_doc_no", "ERP 문서 번호", readonly=True, width=150),
    F("appr_round", "회차", "int", readonly=True, width=45),
    F("drafter_emp_no", "기안자 사번", readonly=True, width=90),
    F("http_status", "HTTP 상태", "int", readonly=True, width=70),
    F("reason_cd", "사유", "code", major="4509", readonly=True, width=100),
    F("message", "메시지", readonly=True, width=300),
    F("if_request_id", "요청 ID", readonly=True, width=250),
]


@screen("04-05")
class DraftScreen(Screen):
    module = "ex"
    name = "연동작성건조회"
    kind = "처리"
    cond = [
        F("received_from", "받은 기간(부터)", "date", required=True, default="today"),
        F("received_to", "받은 기간(까지)", "date", required=True, default="today"),
        F("map_seq", "문서 종류", "help", help="ex_map"),
        F("erp_doc_no", "ERP 문서 번호"),
        F("draft_no", "작성 건 번호"),
        F("drafter_emp_no", "기안자(사번)"),
        F("status", "작성건상태", "code", major="4501"),
        F("reject_only", "거부 기록이 있는 건만", "check"),
    ]
    tabs = [Tab(id="t_draft", label="작성 건", blocks=["drafts"]), Tab(id="t_open", label="주소 열기 기록", blocks=["opens"]),
            Tab(id="t_reject", label="받기 거절", blocks=["rejects"])]
    sheets = [
        Sheet(id="drafts", label="작성 건", key=["draft_seq"], columns=DRAFT_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="opens", label="주소 열기 기록", key=["open_seq"], columns=OPEN_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="rejects", label="받기 거절", key=["rej_seq"], columns=REJECT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [Action(id="cancel", label="작성 건 취소", need="rw", scope="rows", action_cd="EX.DRAFT.CANCEL",
                      ask="취소하면 이 주소와 이 작성 건으로 만든 임시저장 문서는 쓸 수 없습니다. ERP 문서는 유효 시각까지 잠겨 있고, 기안자가 ERP에서 "
                          "[결재상신]을 다시 누르면 같은 회차로 새 작성 건이 생깁니다.",
                      params=[F("reason", "사유", "textarea", required=True)])]

    def _cols(self, show_ip: bool) -> list:
        return OPEN_COLS if show_ip else [c for c in OPEN_COLS if c.name != "client_ip"]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and ctx.query_from == "drafts":  # 작성 건을 골랐다: 그 작성 건의 열기 기록만
            show_ip = not in_group(ctx.user, "SYSADMIN", session=s)
            lo, hi = datetime(2000, 1, 1), datetime(2100, 1, 1)
            rows = open_log_rows(s, lo, hi, {}, show_ip, draft_seq=int(key["draft_seq"]))
            return {"head": None, "sheets": {"opens": {"rows": rows, "columns": self._cols(show_ip)}}}
        res = search_drafts(s, ctx.user, cond)
        opens: dict = {"rows": res["opens"]}
        if not res["show_ip"]:  # 시스템관리자에게는 접속 IP 열이 없다(8.1절 화면 예외)
            opens["columns"] = self._cols(False)
        return {"head": None, "sheets": {"drafts": {"rows": res["drafts"]}, "opens": opens, "rejects": {"rows": res["rejects"]}}}

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        if not has_func(ctx.user, "EX.EXPORT", session=ctx.session):
            raise Forbidden("연동작성건조회 엑셀 권한(EX.EXPORT)이 없습니다.")
        res = search_drafts(ctx.session, ctx.user, cond)
        return {"head": None, "sheets": {"drafts": {"rows": res["drafts"]}}}

    def action_cancel(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        if not has_func(ctx.user, "EX.DRAFT.CANCEL", session=s) or not in_group(ctx.user, "APPRADMIN", session=s):
            raise Forbidden("결재관리자(2단계 인증을 마친 세션)만 작성 건을 취소할 수 있습니다.")
        if len(rows) != 1:
            raise Invalid("취소할 작성 건 하나를 고르십시오.")
        d = s.get(ExDraft, int(rows[0].get("draft_seq") or 0))
        if d is None:
            raise NotFound("이미 없는 작성 건입니다. 다시 조회하십시오.")
        draft_cancel(d.draft_seq, params.get("reason") or "", ctx.user, session=s)
        return {"message": f"작성 건 {d.draft_no}를 취소했습니다.", "result": {"draft_no": d.draft_no}}


