"""01-12 연동 대기열 (설계서 01 5.12절, 4.8절, 7.9절). 설정 > 연동 관리, 메뉴 `SET11`. 처리 화면.

- 버튼 `재전송`(실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다), `보류`(대기 → 보류, 사유 `수동`),
  `취소`, `본문 보기`(등급이 대외비 이상이면 요약만). 상태 바꾸기는 공용 `plant_common.integration.outbox`의 `resend`·`hold`·`cancel`을 쓴다.
- 버튼은 `SYSADMIN`만 보이고(`action_cd="group:SYSADMIN"`), 서버도 같은 검사를 한 번 더 한다. 재전송·보류·취소는 감사 기록(`연동재처리`)에 남는다.
- 건수 배지: 대기 / 처리중 / 실패 / 보류 / 성공 / 취소 — 상태 조건을 뺀 나머지 조건에 맞는 건수.
"""

from __future__ import annotations

import json
from collections import Counter

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.integration import outbox as ob
from plant_common.integration.iflog import body_for_log, scrub
from plant_common.screen import Action, F, ScreenContext, Sheet, screen
from plant_common.system import cfg

from ....screenbase import Badge, PmsScreen
from ..access import in_group
from ..models import IfOutbox
from ..services import audit
from .s0113 import SYSADMIN_ONLY, day_range

LIMIT = 2000
STATES = ["대기", "처리중", "실패", "보류", "성공", "취소"]

COLS = [
    F("outbox_seq", "번호", "int", hidden=True),
    F("direction_cd", "방향", "code", major="1202", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("if_key", "연동키", readonly=True, width=160),
    F("src", "원천(테이블·번호)", readonly=True, width=150),
    F("state_cd", "상태", "code", major="1203", readonly=True, width=60),
    F("hold_reason", "보류사유", readonly=True, width=160),
    F("try_count", "시도횟수", "int", readonly=True, width=60),
    F("next_try_at", "다음 시도", "datetime", readonly=True, width=140),
    F("last_error", "마지막 오류", readonly=True, width=240),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("done_at", "완료일시", "datetime", readonly=True, width=140),
    F("sec_grade_cd", "등급", "code", major="1008", readonly=True, width=60),
]


@screen("01-12")
class OutboxScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET11"
    in_menu = True
    menu_label = "연동 대기열"
    name = "연동 대기열"
    kind = "처리"
    badges = [Badge(s, s, {"state_cd": f"@code:1203:{s}"}) for s in STATES]
    cond = [
        F("created_from", "생성일자(부터)", "date"),
        F("created_to", "생성일자(까지)", "date"),
        F("direction_cd", "방향", "code", major="1202"),
        F("if_no", "인터페이스"),
        F("state_cd", "상태", "code", major="1203"),
        F("if_key", "연동키"),
    ]
    actions = [
        Action(id="resend", label="재전송", need="rw", scope="rows", ask="고른 건을 다시 보내시겠습니까?", action_cd=SYSADMIN_ONLY),
        Action(id="hold", label="보류", need="rw", scope="rows", action_cd=SYSADMIN_ONLY),
        Action(id="cancel", label="취소", need="rw", scope="rows", ask="고른 건을 취소하시겠습니까?", action_cd=SYSADMIN_ONLY),
        Action(id="body", label="본문 보기", need="read", scope="rows", action_cd=SYSADMIN_ONLY),
    ]
    sheets = [Sheet(id="sheet1", label="연동 대기열", key=["outbox_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def _filters(self, cond: dict) -> list:
        lo, hi = day_range(cond.get("created_from"), cond.get("created_to"))
        out = []
        if lo:
            out.append(IfOutbox.created_at >= lo)
        if hi:
            out.append(IfOutbox.created_at < hi)
        if cond.get("direction_cd"):
            out.append(IfOutbox.direction_cd == cond["direction_cd"])
        if cond.get("if_no"):
            out.append(IfOutbox.if_no == cond["if_no"].strip())
        if cond.get("if_key"):
            out.append(IfOutbox.if_key.contains(cond["if_key"]))
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        base = self._filters(cond)
        q = select(IfOutbox).where(*base).order_by(IfOutbox.outbox_seq.desc()).limit(LIMIT)
        if cond.get("state_cd"):
            q = q.where(IfOutbox.state_cd == cond["state_cd"])
        rows = []
        for r in s.scalars(q):
            d = {c.name: getattr(r, c.name, None) for c in COLS if c.name != "src"}
            d["src"] = f"{r.src_table}:{r.src_seq}" if r.src_table else None
            rows.append(d)
        counts = Counter(s.scalars(select(IfOutbox.state_cd).where(*base)))
        badges = {st: counts.get(code("1203", st, session=s), 0) for st in STATES}
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    # ---- 버튼 ----
    def _guard(self, ctx: ScreenContext) -> None:
        if not in_group(ctx.session, ctx.user.user_seq, "SYSADMIN"):
            raise Forbidden("시스템 관리자만 할 수 있습니다.")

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

    def _do(self, ctx: ScreenContext, rows: list[dict], fn, work: str) -> dict:
        self._guard(ctx)
        targets = self._rows(ctx, rows)
        for row in targets:
            before = code_name(row.state_cd)
            fn(row)  # 상태가 맞지 않으면 Conflict(전체가 되돌려진다)
            ctx.session.flush()
            audit("연동재처리", "if_outbox", row.outbox_seq, f"{row.if_no} {row.if_key}",
                  before={"state": before}, after={"state": code_name(row.state_cd), "work": work}, session=ctx.session)
        return {"message": f"{work}했습니다({len(targets)}건)."}

    def action_resend(self, ctx, key, rows, params):
        return self._do(ctx, rows, ob.resend, "재전송")

    def action_hold(self, ctx, key, rows, params):
        return self._do(ctx, rows, ob.hold, "보류")

    def action_cancel(self, ctx, key, rows, params):
        return self._do(ctx, rows, ob.cancel, "취소")

    def action_body(self, ctx, key, rows, params):
        self._guard(ctx)
        if len(rows) != 1:
            raise Invalid("건 한 행을 고르십시오.")
        row = self._rows(ctx, rows)[0]
        payload = json.loads(row.payload) if row.payload else None
        if cfg().is_secret(row.sec_grade_cd):
            text, _ = body_for_log(row.if_no, row.if_key, payload, row.sec_grade_cd)
            return {"message": "대외비 이상이라 요약만 보입니다.", "result": {"body": json.loads(text), "summary": True}}
        return {"message": "본문", "result": {"body": scrub(payload), "summary": False}}

