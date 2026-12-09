"""연동대기열조회 (ERP 01 5.59절) — 견본: 처리 화면(조회 + 고른 행에 처리 버튼).

- 버튼: [재전송](실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다), [보류](대기 → 보류, 사유 `수동`),
  [취소](대기·보류·실패 → 취소), [본문보기](대외비 이상이면 요약만).
- 재전송·보류·취소는 읽고쓰기 권한 + Action권한 `IF.OUTBOX.RESEND`(3.7절)가 있어야 보이고 불린다.
  누가 언제 했는지 변경 기록(`sy_data_change_log`)에 남긴다.
- 조회조건의 기간은 규격에 기간 형식이 없어 `created_from`·`created_to` 두 칸으로 둔다.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.audit import log_change
from plant_common.codes import code_name
from plant_common.errors import Invalid, NotFound
from plant_common.integration import outbox as ob
from plant_common.integration.iflog import body_for_log
from plant_common.screen import Action, ChangeLog, F, Screen, ScreenContext, Sheet, screen
from plant_common.system import cfg

from ..models import IfOutbox

COLS = [
    F("outbox_seq", "번호", "int", hidden=True),
    F("direction", "방향", "code", major="1025", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("peer_system", "상대시스템", "code", major="1024", readonly=True, width=80),
    F("if_key", "연동키", readonly=True, width=160),
    F("src", "원천 문서", readonly=True, width=140),
    F("state", "상태", "code", major="1010", readonly=True, width=60),
    F("hold_reason", "보류사유", readonly=True),
    F("try_count", "시도횟수", "int", readonly=True, width=60),
    F("next_try_at", "다음시도일시", "datetime", readonly=True),
    F("last_error", "마지막오류", readonly=True, width=240),
    F("created_at", "생성일시", "datetime", readonly=True),
    F("done_at", "완료일시", "datetime", readonly=True),
    F("sec_grade", "등급", "int", readonly=True, width=50),
]

MANAGE = "IF.OUTBOX.RESEND"


@screen("FrmWIFOutbox")
class OutboxScreen(Screen):
    name = "연동대기열조회"
    kind = "처리"
    actions = [
        Action(id="resend", label="재전송", need="rw", scope="rows", ask="고른 건을 다시 보내시겠습니까?", action_cd=MANAGE),
        Action(id="hold", label="보류", need="rw", scope="rows", action_cd=MANAGE),
        Action(id="cancel", label="취소", need="rw", scope="rows", ask="고른 건을 취소하시겠습니까?", action_cd=MANAGE),
        Action(id="body", label="본문보기", need="read", scope="rows"),
    ]
    cond = [
        F("created_from", "생성일자(부터)", "date", default="today"),
        F("created_to", "생성일자(까지)", "date", default="today"),
        F("direction", "방향", "code", major="1025"),
        F("if_no", "인터페이스"),
        F("peer_system", "상대시스템", "code", major="1024"),
        F("state", "상태", "code", major="1010"),
    ]
    cond_more = [F("if_key", "연동키")]
    change_log = ChangeLog(tables=["if_outbox"], key="outbox_seq")  # 재전송·보류·취소 기록(5.59절)
    sheets = [Sheet(id="sheet1", label="연동 대기열", key=["outbox_seq"], columns=COLS, editable=False,
                    row_add=False, row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = select(IfOutbox).order_by(IfOutbox.outbox_seq.desc()).limit(2000)
        if cond.get("created_from"):
            q = q.where(IfOutbox.created_at >= datetime.combine(cond["created_from"], time(0)))
        if cond.get("created_to"):
            q = q.where(IfOutbox.created_at < datetime.combine(cond["created_to"], time(0)) + timedelta(days=1))
        for f in ("direction", "peer_system", "state"):
            if cond.get(f):
                q = q.where(getattr(IfOutbox, f) == cond[f])
        if cond.get("if_no"):
            q = q.where(IfOutbox.if_no == cond["if_no"].strip())
        if cond.get("if_key"):
            q = q.where(IfOutbox.if_key.contains(cond["if_key"]))
        rows = []
        for r in ctx.session.scalars(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            d["src"] = f"{r.src_table}:{r.src_seq}" if r.src_table else None
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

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

    def _do(self, ctx: ScreenContext, rows: list[dict], fn, kind: str) -> dict:
        targets = self._rows(ctx, rows)
        for row in targets:
            before = code_name(row.state)
            fn(row)
            log_change("if_outbox", row.outbox_seq, kind, {"state": [before, code_name(row.state)]}, session=ctx.session)
        return {"message": f"{kind}했습니다({len(targets)}건)."}

    def action_resend(self, ctx, key, rows, params):
        return self._do(ctx, rows, ob.resend, "재전송")

    def action_hold(self, ctx, key, rows, params):
        return self._do(ctx, rows, ob.hold, "보류")

    def action_cancel(self, ctx, key, rows, params):
        return self._do(ctx, rows, ob.cancel, "취소")

    def action_body(self, ctx, key, rows, params):
        row = self._rows(ctx, rows[:1])[0]
        payload = json.loads(row.payload) if row.payload else None
        if cfg().is_secret(row.sec_grade):
            text, _ = body_for_log(row.if_no, row.if_key, payload, row.sec_grade)
            return {"message": "대외비 이상이라 요약만 보입니다.", "result": {"body": json.loads(text), "summary": True}}
        return {"message": "본문", "result": {"body": payload, "summary": False}}


_ = clock
