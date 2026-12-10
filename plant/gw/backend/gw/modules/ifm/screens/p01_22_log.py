"""01-22 연동내역조회 (그룹웨어 01 5.22절) — 조회 화면 + [본문보기].

- 기록 항목은 연동 계약 6절(`if_log`). 업무경고는 받은 호출을 반영했지만 받는 처리가 돌려준 경고로, 연동 오류와 따로 보인다.
- [본문보기](7.13절 "본문 기록"): 등급이 대외비 이상이면 요약(인터페이스, 연동 키, 항목 수, 해시)만 보인다. 기록 때 이미 요약만 남지만
  본문이 요약이 아니고 원천 대기열 건의 등급이 대외비 이상이면 여기서도 요약으로 바꾼다. 비밀번호·인증키·토큰·작성 화면 주소 칸은 가린다.
- 기록은 고치거나 지우는 화면이 없다. `SYSADMIN`·`AUDIT`가 본다(권한 seed).
- 작업처리결과모니터링의 Jump가 `job_run_seq`·`log_seq`를 조회조건으로 넣어 연다. 그때는 일자 조건을 보지 않는다.
"""

from __future__ import annotations

from sqlalchemy import or_, select

from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen

from ..models import IfLog, IfOutbox
from ..services import INTERFACE_NAMES, day_range, view_body

LIMIT = 2000

COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("started_at", "일시", "datetime", readonly=True, width=150),
    F("direction", "방향", "code", major="1515", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("call_kind", "호출방식", "code", major="1518", readonly=True, width=70),
    F("if_key", "연동키", readonly=True, width=170),
    F("request_id", "요청ID", readonly=True, width=250),
    F("account_id", "연동 계정", readonly=True, width=100),
    F("elapsed_ms", "소요(ms)", "int", readonly=True, width=70),
    F("http_status", "HTTP 상태", "int", readonly=True, width=70),
    F("agent_result", "Agent 결과", "code", major="1517", readonly=True, width=80),
    F("gw_result", "GW 결과", "code", major="1517", readonly=True, width=80),
    F("processed_count", "처리", "int", readonly=True, width=50),
    F("skipped_count", "건너뜀", "int", readonly=True, width=60),
    F("held_count", "보류", "int", readonly=True, width=50),
    F("error_count", "오류", "int", readonly=True, width=50),
    F("error_text", "오류 내용", readonly=True, width=260),
    F("warn_detail", "업무경고", readonly=True, width=260),
    F("body_is_summary", "본문 요약 여부", "check", readonly=True, width=80),
]


def _error_text(lg: IfLog) -> str | None:
    from plant_common.codes import code_name

    parts = []
    if code_name(lg.agent_result) == "실패" and lg.agent_detail:
        parts.append(f"Agent: {lg.agent_detail}")
    if code_name(lg.gw_result) == "실패" and lg.gw_detail:
        parts.append(f"GW: {lg.gw_detail}")
    return " / ".join(parts) or None


@screen("01-22")
class LogScreen(Screen):
    module = "if"
    name = "연동내역조회"
    kind = "조회"
    cond = [
        F("log_date_from", "일자(부터)", "date", required=True, default="today"),
        F("log_date_to", "일자(까지)", "date", required=True, default="today"),
        F("direction", "방향", "code", major="1515"),
        F("if_no", "인터페이스", "select", options=[Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]),
        F("call_kind", "호출방식", "code", major="1518"),
        F("if_key", "연동키"),
        F("result", "결과", "code", major="1517"),
        F("warn_only", "업무경고만", "check"),
        # 작업처리결과모니터링의 Jump가 채우는 숨은 조건: 한 실행·한 건
        F("job_run_seq", "실행 번호", "int", hidden=True),
        F("log_seq", "기록 번호", "int", hidden=True),
    ]
    sheets = [Sheet(id="sheet1", label="연동 기록", key=["log_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]
    actions = [Action(id="body", label="본문보기", need="read", scope="rows")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(IfLog).order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()).limit(LIMIT)
        if cond.get("log_seq"):
            q = q.where(IfLog.log_seq == int(cond["log_seq"]))
        elif cond.get("job_run_seq"):
            q = q.where(IfLog.job_run_seq == int(cond["job_run_seq"]))
        else:
            lo, hi = day_range(cond.get("log_date_from"), cond.get("log_date_to"))
            if lo:
                q = q.where(IfLog.started_at >= lo)
            if hi:
                q = q.where(IfLog.started_at < hi)
        for f in ("direction", "call_kind"):
            if cond.get(f):
                q = q.where(getattr(IfLog, f) == cond[f])
        if cond.get("if_no"):
            q = q.where(IfLog.if_no == cond["if_no"].strip())
        if cond.get("if_key"):
            q = q.where(IfLog.if_key.contains(cond["if_key"]))
        if cond.get("result"):
            q = q.where(or_(IfLog.agent_result == cond["result"], IfLog.gw_result == cond["result"]))
        if cond.get("warn_only"):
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
        return {"message": "대외비 이상이라 요약만 보입니다." if summary else "본문",
                "result": {"body": body, "summary": summary}}
