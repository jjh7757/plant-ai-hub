"""연동내역조회 (ERP 01 5.60절) — 조회 화면 + [본문보기].

- 기록 항목은 연동 계약 6절(`if_log`). 업무경고는 받은 호출을 반영은 했지만 받는 처리가 돌려준 경고로, 연동 오류와 따로 보인다.
  경고가 있으면 ERP 결과는 `경고`다(받는 쪽 공통 처리가 기록할 때 정한다).
- [본문보기](7.11절): 등급이 대외비 이상이면 요약(인터페이스, 연동 키, 항목 수, 해시)만 보인다. 기록 때 이미 요약만 남지만,
  본문이 요약이 아닌데 원천 건(대기열)의 등급이 대외비 이상이면 여기서도 요약으로 바꿔 보인다. 휴대전화·비밀번호·인증키·
  일회용 주소 칸은 요약이 아닌 본문에서도 가린다.
- 작업처리결과모니터링의 Jump가 키(`job_run_seq`·`log_seq`)를 조회조건으로 넣어 연다(머리가 없는 조회 화면의 약속).
  그때는 일자 조건을 보지 않는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Screen, ScreenContext, Sheet, screen

from ..models import IfLog, IfOutbox
from ..services import day_range, view_body

LIMIT = 2000

COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("started_at", "일시", "datetime", readonly=True, width=150),
    F("direction", "방향", "code", major="1025", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("peer_system", "상대시스템", "code", major="1024", readonly=True, width=80),
    F("if_key", "연동키", readonly=True, width=170),
    F("request_id", "요청ID", readonly=True, width=250),
    F("elapsed_ms", "소요시간(ms)", "int", readonly=True, width=80),
    F("http_status", "HTTP상태", "int", readonly=True, width=70),
    F("agent_result", "Agent 결과", readonly=True, width=80),
    F("erp_result", "ERP 결과", readonly=True, width=80),
    F("error_text", "오류내용", readonly=True, width=260),
    F("warn_detail", "업무경고", readonly=True, width=260),
    F("body_is_summary", "본문요약여부", "check", readonly=True, width=80),
]


def _error_text(lg: IfLog) -> str | None:
    parts = []
    if lg.agent_result == "실패" and lg.agent_detail:
        parts.append(f"Agent: {lg.agent_detail}")
    if lg.erp_result == "실패" and lg.erp_detail:
        parts.append(f"ERP: {lg.erp_detail}")
    return " / ".join(parts) or None


@screen("FrmWIFLogList")
class LogListScreen(Screen):
    name = "연동내역조회"
    kind = "조회"
    cond = [
        F("log_from", "일자(부터)", "date", required=True, default="today"),
        F("log_to", "일자(까지)", "date", required=True, default="today"),
        F("direction", "방향", "code", major="1025"),
        F("if_no", "인터페이스"),
        F("peer_system", "상대시스템", "code", major="1024"),
        F("if_key", "연동키"),
        F("result", "결과", "code", major="1028"),
        F("warn_only", "업무경고만", "check"),
        # 작업처리결과모니터링의 Jump(응답 ③ cond)가 채우는 숨은 조건: 한 실행·한 건
        F("job_run_seq", "실행 번호", "int", hidden=True),
        F("log_seq", "기록 번호", "int", hidden=True),
    ]
    sheets = [Sheet(id="sheet1", label="연동 기록", key=["log_seq"], columns=COLS, editable=False,
                    row_add=False, row_delete=False)]
    actions = [Action(id="body", label="본문보기", need="read", scope="rows")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        c = dict(cond)
        q = select(IfLog).order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()).limit(LIMIT)
        if c.get("log_seq"):
            q = q.where(IfLog.log_seq == int(c["log_seq"]))
        if c.get("job_run_seq"):
            q = q.where(IfLog.job_run_seq == int(c["job_run_seq"]))
        lo, hi = day_range(c.get("log_from"), c.get("log_to"))
        if lo:
            q = q.where(IfLog.started_at >= lo)
        if hi:
            q = q.where(IfLog.started_at < hi)
        for f in ("direction", "peer_system"):
            if c.get(f):
                q = q.where(getattr(IfLog, f) == c[f])
        if c.get("if_no"):
            q = q.where(IfLog.if_no == c["if_no"].strip())
        if c.get("if_key"):
            q = q.where(IfLog.if_key.contains(c["if_key"]))
        if c.get("result"):
            name = code_name(c["result"])
            q = q.where(or_(IfLog.agent_result == name, IfLog.erp_result == name))
        if c.get("warn_only"):
            q = q.where(IfLog.warn_detail.is_not(None), IfLog.warn_detail != "")
        rows = []
        for lg in ctx.session.scalars(q):
            d = {f.name: getattr(lg, f.name, None) for f in COLS if f.name != "error_text"}
            d["error_text"] = _error_text(lg)
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def action_body(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        if len(rows) != 1:
            raise Invalid("기록 한 행을 고르십시오.")
        lg = ctx.session.get(IfLog, int(rows[0].get("log_seq") or 0))
        if lg is None:
            raise NotFound("이미 없는 기록입니다. 다시 조회하십시오.")
        grade = None
        if lg.outbox_seq:
            ob = ctx.session.get(IfOutbox, lg.outbox_seq)
            grade = ob.sec_grade if ob is not None else None
        body, summary = view_body(lg.body, bool(lg.body_is_summary), if_no=lg.if_no, if_key=lg.if_key, sec_grade=grade)
        msg = "대외비 이상이라 요약만 보입니다." if summary else "본문"
        return {"message": msg, "result": {"body": body, "summary": summary}}
