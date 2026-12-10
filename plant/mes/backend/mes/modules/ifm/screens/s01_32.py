"""01-32 연동대기열조회 (MES 01 5.32절) — 처리 화면(조회 + 고른 행에 처리 버튼).

- 조회조건: 생성일자(기간), 방향, 인터페이스, 상태, 연동키, 보류사유. 건수 배지(대기/처리중/실패/보류/성공/취소)는 시트
  `badge` 한 줄로 준다(화면 틀에 배지 부품이 없다, 01 12절).
- 버튼: [재전송](실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다), [보류](대기 → 보류, 사유
  `수동`), [취소](대기·보류·실패 → 취소. 받음 보류를 취소하면 ERP가 다시 보내야 반영된다), [본문보기](등급 대외비 이상이면
  요약만). 처리 버튼은 기능권한 `IF.RESEND`가 있어야 보이고 불린다. 재처리는 데이터 변경 기록(작업 `연동재처리`)에 남는다.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, time, timedelta

from sqlalchemy import func, select

from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.errors import Invalid, NotFound
from plant_common.integration.iflog import scrub
from plant_common.screen import Action, F, Option, Screen, ScreenContext, Sheet, screen
from plant_common.system import cfg

from ..models import IfOutbox
from ..services import INTERFACE_NAMES, cancel, hold, resend

MANAGE = "IF.RESEND"
LIMIT = 2000
STATES = ("대기", "처리중", "실패", "보류", "성공", "취소")
IF_OPTIONS = [Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]

COLS = [
    F("outbox_seq", "번호", "int", hidden=True),
    F("direction", "방향", "code", major="1517", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("if_key", "연동키", readonly=True, width=170),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("src", "원천", readonly=True, width=150),
    F("state", "상태", "code", major="1516", readonly=True, width=60),
    F("hold_reason", "보류사유", readonly=True, width=200),
    F("held_rows", "보류 행 수", "int", readonly=True, width=70),
    F("try_count", "시도횟수", "int", readonly=True, width=60),
    F("next_try_at", "다음시도일시", "datetime", readonly=True, width=140),
    F("last_error", "마지막오류", readonly=True, width=240),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("done_at", "완료일시", "datetime", readonly=True, width=140),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
]
BADGE = [F(n, n, "int", readonly=True, width=70) for n in STATES]


def body_view(payload_text: str | None, sec_grade, *, if_no: str, if_key: str) -> tuple[object, bool]:
    """[본문보기]: 등급 대외비 이상이면 요약(인터페이스, 연동 키, 항목 수, SHA-256)만. 아니어도 비밀 칸은 가린다."""
    payload = json.loads(payload_text) if payload_text else None
    if cfg().is_secret(sec_grade):
        text = payload_text or ""
        count = len(payload["rows"]) if isinstance(payload, dict) and isinstance(payload.get("rows"), list) else (
            len(payload) if isinstance(payload, list) else 1)
        return {"if_no": if_no, "if_key": if_key, "items": count,
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}, True
    return scrub(payload), False


@screen("01-32")
class OutboxScreen(Screen):
    module = "if"
    name = "연동대기열조회"
    kind = "처리"
    actions = [
        Action(id="resend", label="재전송", need="rw", scope="rows", ask="고른 건을 다시 보내시겠습니까?", action_cd=MANAGE),
        Action(id="hold", label="보류", need="rw", scope="rows", action_cd=MANAGE),
        Action(id="cancel", label="취소", need="rw", scope="rows", action_cd=MANAGE,
               ask="고른 건을 취소하시겠습니까? 받음 보류를 취소하면 ERP에서 다시 보내야 반영됩니다."),
        Action(id="body", label="본문보기", need="read", scope="rows"),
    ]
    cond = [
        F("created_from", "생성일자(부터)", "date", default="today"),
        F("created_to", "생성일자(까지)", "date", default="today"),
        F("direction", "방향", "code", major="1517"),
        F("if_no", "인터페이스", "select", options=IF_OPTIONS),
        F("state", "상태", "code", major="1516"),
        F("if_key", "연동키"),
        F("hold_reason", "보류사유"),
    ]
    sheets = [
        Sheet(id="badge", label="건수", key=[], columns=BADGE, editable=False, row_add=False, row_delete=False),
        Sheet(id="sheet1", label="연동 대기열", key=["outbox_seq"], columns=COLS, editable=False, row_add=False,
              row_delete=False),
    ]

    def _filtered(self, cond: dict):
        q = select(IfOutbox)
        if cond.get("created_from"):
            q = q.where(IfOutbox.created_at >= datetime.combine(cond["created_from"], time(0)))
        if cond.get("created_to"):
            q = q.where(IfOutbox.created_at < datetime.combine(cond["created_to"], time(0)) + timedelta(days=1))
        if cond.get("direction"):
            q = q.where(IfOutbox.direction == cond["direction"])
        if cond.get("if_no"):
            q = q.where(IfOutbox.if_no == str(cond["if_no"]).strip())
        if cond.get("if_key"):
            q = q.where(IfOutbox.if_key.contains(cond["if_key"].strip()))
        if cond.get("hold_reason"):
            q = q.where(IfOutbox.hold_reason.contains(cond["hold_reason"].strip()))
        return q

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        base = self._filtered(cond)
        counts: dict[str, int] = {}
        sub = base.subquery()
        for st, n in s.execute(select(sub.c.state, func.count()).group_by(sub.c.state)):
            counts[code_name(st)] = n
        q = base
        if cond.get("state"):
            q = q.where(IfOutbox.state == cond["state"])
        rows = []
        for r in s.scalars(q.order_by(IfOutbox.outbox_seq.desc()).limit(LIMIT)):
            d = {c.name: getattr(r, c.name, None) for c in COLS if c.name != "src"}
            d["src"] = f"{r.src_table}:{r.src_seq}" if r.src_table else None
            rows.append(d)
        badge = {st: counts.get(st, 0) for st in STATES}
        return {"head": None, "sheets": {"badge": {"rows": [badge]}, "sheet1": {"rows": rows}}}

    # ------------------------------------------------------------ 처리
    def _rows(self, ctx: ScreenContext, rows: list[dict]) -> list[IfOutbox]:
        if not rows:
            raise Invalid("처리할 행을 고르십시오.")
        out = []
        for r in rows:
            row = ctx.session.get(IfOutbox, int(r.get("outbox_seq") or 0))
            if row is None:
                raise NotFound("이미 지워진 건입니다. 다시 조회하십시오.")
            out.append(row)
        return out

    def _do(self, ctx: ScreenContext, rows: list[dict], fn, label: str) -> dict:
        targets = self._rows(ctx, rows)
        for row in targets:
            before = code_name(row.state)
            fn(row)
            log_change("if_outbox", row.outbox_seq, "연동재처리",
                       {"처리": [None, label], "state": [before, code_name(row.state)], "if_no": [None, row.if_no],
                        "if_key": [None, row.if_key]}, session=ctx.session)
        return {"message": f"{label}했습니다({len(targets)}건)."}

    def action_resend(self, ctx, key, rows, params):
        return self._do(ctx, rows, resend, "재전송")

    def action_hold(self, ctx, key, rows, params):
        return self._do(ctx, rows, hold, "보류")

    def action_cancel(self, ctx, key, rows, params):
        targets = self._rows(ctx, rows)
        recv = code("1517", "받음")
        out = self._do(ctx, rows, cancel, "취소")
        if any(r.direction == recv for r in targets):
            out["message"] += " 받음 건은 ERP에서 다시 보내야 반영됩니다."
        return out

    def action_body(self, ctx, key, rows, params):
        if len(rows) != 1:
            raise Invalid("한 행을 고르십시오.")
        row = self._rows(ctx, rows)[0]
        body, summary = body_view(row.payload, row.sec_grade, if_no=row.if_no, if_key=row.if_key)
        msg = "대외비 이상이라 요약만 보입니다." if summary else "본문"
        if row.payload is None:
            msg = "본문이 없습니다(성공 뒤 보관 기간이 지나 비웠습니다)."
        return {"message": msg, "result": {"body": body, "summary": summary}}
