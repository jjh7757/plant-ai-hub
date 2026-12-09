"""01-33 연동내역조회 (MES 01 5.33절) — 조회 화면 + [본문보기].

- 기록 항목은 연동 계약 6절(`if_log`). 업무경고는 받은 호출을 반영했지만 받는 처리가 돌려준 경고로, 연동 오류와 따로 센다
  (☐업무경고만).
- [본문보기]: 기록 때 이미 요약만 남았으면 요약을, 요약이 아닌데 원천 대기열 건의 등급이 대외비 이상이면 요약으로 바꿔 보인다.
  비밀번호·인증키·토큰·휴대전화 칸은 어디서도 가린다. 기록을 고치거나 지우는 버튼은 없다.
- 01-31의 Jump가 숨은 조건(`job_run_seq`·`log_seq`)을 채워 연다. 그때는 일자 조건을 보지 않는다.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from sqlalchemy import or_, select

from plant_common.codes import code
from plant_common.errors import Invalid, NotFound
from plant_common.integration.iflog import scrub
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen
from plant_common.system import cfg

from ..models import IfLog, IfOutbox
from ..services import INTERFACE_NAMES
from .s01_32 import body_view

LIMIT = 2000

COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("started_at", "일시", "datetime", readonly=True, width=150),
    F("direction", "방향", "code", major="1517", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("if_key", "연동키", readonly=True, width=170),
    F("request_id", "요청ID", readonly=True, width=250),
    F("account_id", "연동 계정", readonly=True, width=100),
    F("elapsed_ms", "소요(ms)", "int", readonly=True, width=70),
    F("http_status", "HTTP 상태", "int", readonly=True, width=70),
    F("agent_result", "Agent 결과", "code", major="1519", readonly=True, width=70),
    F("mes_result", "MES 결과", "code", major="1519", readonly=True, width=70),
    F("processed_count", "처리", "int", readonly=True, width=50),
    F("skipped_count", "건너뜀", "int", readonly=True, width=50),
    F("held_count", "보류", "int", readonly=True, width=50),
    F("error_count", "오류", "int", readonly=True, width=50),
    F("error_text", "오류 내용", readonly=True, width=260),
    F("warn_detail", "업무경고", readonly=True, width=260),
    F("body_is_summary", "본문 요약 여부", "check", readonly=True, width=80),
]


def _error_text(lg: IfLog, fail: str) -> str | None:
    parts = []
    if lg.agent_result == fail and lg.agent_detail:
        parts.append(f"Agent: {lg.agent_detail}")
    if lg.mes_result == fail and lg.mes_detail:
        parts.append(f"MES: {lg.mes_detail}")
    return " / ".join(parts) or None


@screen("01-33")
class IfLogScreen(Screen):
    module = "if"
    name = "연동내역조회"
    kind = "조회"
    cond = [
        F("log_from", "일자(부터)", "date", required=True, default="today"),
        F("log_to", "일자(까지)", "date", required=True, default="today"),
        F("direction", "방향", "code", major="1517"),
        F("if_no", "인터페이스", "select", options=[Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]),
        F("if_key", "연동키"),
        F("result", "결과", "code", major="1519"),
        F("warn_only", "업무경고만", "check"),
        F("job_run_seq", "실행 번호", "int", hidden=True),
        F("log_seq", "기록 번호", "int", hidden=True),
    ]
    sheets = [Sheet(id="sheet1", label="연동 기록", key=["log_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]
    actions = [Action(id="body", label="본문보기", need="read", scope="rows")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        c = cond
        q = select(IfLog).order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()).limit(LIMIT)
        if c.get("log_seq"):
            q = q.where(IfLog.log_seq == int(c["log_seq"]))
        elif c.get("job_run_seq"):
            q = q.where(IfLog.job_run_seq == int(c["job_run_seq"]))
        else:
            if c.get("log_from"):
                q = q.where(IfLog.started_at >= datetime.combine(c["log_from"], time(0)))
            if c.get("log_to"):
                q = q.where(IfLog.started_at < datetime.combine(c["log_to"], time(0)) + timedelta(days=1))
        if c.get("direction"):
            q = q.where(IfLog.direction == c["direction"])
        if c.get("if_no"):
            q = q.where(IfLog.if_no == str(c["if_no"]).strip())
        if c.get("if_key"):
            q = q.where(IfLog.if_key.contains(c["if_key"].strip()))
        if c.get("result"):
            q = q.where(or_(IfLog.agent_result == c["result"], IfLog.mes_result == c["result"]))
        if c.get("warn_only"):
            q = q.where(IfLog.warn_detail.is_not(None), IfLog.warn_detail != "")
        fail = code("1519", "실패")
        rows = []
        for lg in ctx.session.scalars(q):
            d = {f.name: getattr(lg, f.name, None) for f in COLS if f.name != "error_text"}
            d["error_text"] = _error_text(lg, fail)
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
        if lg.body_is_summary:
            body, summary = (json.loads(lg.body) if lg.body else None), True
        elif cfg().is_secret(grade):
            body, summary = body_view(lg.body, grade, if_no=lg.if_no, if_key=lg.if_key)
        else:
            try:
                parsed = json.loads(lg.body) if lg.body else None
            except ValueError:
                parsed = lg.body
            body, summary = scrub(parsed), False
        return {"message": "대외비 이상이라 요약만 보입니다." if summary else "본문",
                "result": {"body": body, "summary": summary}}
