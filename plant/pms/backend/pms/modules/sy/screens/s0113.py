"""01-13 연동 기록 (설계서 01 5.13절, 7.9·7.10절). 설정 > 연동 관리, 메뉴 `SET11`. 조회 화면 + [본문 보기].

- 기록은 쓰기만 한다. 저장·삭제 API가 없다(화면이 `save`·`delete`를 지원하지 않는다, 5.13절 규칙).
- 업무경고는 받은 호출을 반영했지만 받는 처리가 돌려준 경고다. 연동 오류와 따로 센다.
- [본문 보기]: 기록 때 이미 요약만 남았으면 요약을 보인다. 요약이 아닌데 원천 건(대기열)의 등급이 대외비 이상이면(기록 뒤에 올랐거나
  잘못 쌓인 경우) 여기서도 요약으로 바꿔 보인다. 비밀 칸(`scrub`)은 요약이 아닌 본문에서도 가린다.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta
from typing import Any

from sqlalchemy import or_, select

from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.integration.iflog import body_for_log, scrub
from plant_common.screen import Action, F, ScreenContext, Sheet, screen
from plant_common.system import cfg

from ....screenbase import PmsScreen
from ..models import IfLog, IfOutbox

LIMIT = 2000
SYSADMIN_ONLY = "group:SYSADMIN"


def day_range(d_from, d_to) -> tuple[datetime | None, datetime | None]:
    """기간 조건 → [시작, 끝) 시각. 끝 날짜의 하루를 모두 포함한다."""
    lo = datetime.combine(d_from, time(0)) if d_from else None
    hi = datetime.combine(d_to, time(0)) + timedelta(days=1) if d_to else None
    return lo, hi


def view_body(body: str | None, is_summary: bool, *, if_no: str | None, if_key: str | None, sec_grade: Any = None) -> tuple[Any, bool]:
    """기록·대기열 본문을 화면에 낼 값으로 바꾼다. (보일 값, 요약인가)."""
    parsed: Any = None
    if body:
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            parsed = body
    if is_summary:
        return parsed, True
    if cfg().is_secret(sec_grade):
        text, _ = body_for_log(if_no or "", if_key, parsed if parsed is not None else "", sec_grade)
        return json.loads(text), True
    return scrub(parsed), False


COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("started_at", "일시", "datetime", readonly=True, width=150),
    F("direction_cd", "방향", "code", major="1202", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("if_key", "연동키", readonly=True, width=170),
    F("request_id", "요청ID", readonly=True, width=250),
    F("account_id", "연동 계정", readonly=True, width=110),
    F("elapsed_ms", "소요(ms)", "int", readonly=True, width=80),
    F("http_status", "HTTP 상태", "int", readonly=True, width=70),
    F("peer_result_cd", "상대 결과", "code", major="1205", readonly=True, width=80),
    F("pms_result_cd", "PMS 결과", "code", major="1205", readonly=True, width=80),
    F("error_text", "오류 내용", readonly=True, width=260),
    F("warn_detail", "업무경고", readonly=True, width=260),
    F("body_is_summary", "본문 요약 여부", "check", readonly=True, width=80),
]


def _error_text(lg: IfLog) -> str | None:
    parts = []
    if lg.peer_result_cd and code_name(lg.peer_result_cd) == "실패" and lg.peer_detail:
        parts.append(f"상대: {lg.peer_detail}")
    if lg.pms_result_cd and code_name(lg.pms_result_cd) == "실패" and lg.pms_detail:
        parts.append(f"PMS: {lg.pms_detail}")
    return " / ".join(parts) or None


@screen("01-13")
class IfLogScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET11"
    in_menu = True
    menu_label = "연동 기록"
    name = "연동 기록"
    kind = "조회"
    cond = [
        F("log_from", "일자(부터)", "date", required=True, default="today"),
        F("log_to", "일자(까지)", "date", required=True, default="today"),
        F("direction_cd", "방향", "code", major="1202"),
        F("if_no", "인터페이스"),
        F("if_key", "연동키"),
        F("result_cd", "결과", "code", major="1205"),
        F("warn_only", "업무경고만", "check"),
    ]
    sheets = [Sheet(id="sheet1", label="연동 기록", key=["log_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]
    actions = [Action(id="body", label="본문 보기", need="read", scope="rows", action_cd=SYSADMIN_ONLY)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(IfLog).order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()).limit(LIMIT)
        lo, hi = day_range(cond.get("log_from"), cond.get("log_to"))
        if lo:
            q = q.where(IfLog.started_at >= lo)
        if hi:
            q = q.where(IfLog.started_at < hi)
        if cond.get("direction_cd"):
            q = q.where(IfLog.direction_cd == cond["direction_cd"])
        if cond.get("if_no"):
            q = q.where(IfLog.if_no == cond["if_no"].strip())
        if cond.get("if_key"):
            q = q.where(IfLog.if_key.contains(cond["if_key"]))
        if cond.get("result_cd"):
            q = q.where(or_(IfLog.peer_result_cd == cond["result_cd"], IfLog.pms_result_cd == cond["result_cd"]))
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
            grade = ob.sec_grade_cd if ob is not None else None
        body, summary = view_body(lg.body, bool(lg.body_is_summary), if_no=lg.if_no, if_key=lg.if_key, sec_grade=grade)
        return {"message": "대외비 이상이라 요약만 보입니다." if summary else "본문", "result": {"body": body, "summary": summary}}
