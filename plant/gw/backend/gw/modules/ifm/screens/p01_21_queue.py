"""01-21 연동대기열조회 (그룹웨어 01 5.21절) — 처리 화면(조회 + 고른 행에 처리 버튼).

- 버튼: [재발송](실패·보류 → 대기, 시도횟수 0. 받음 행은 송신 작업이 받는 처리를 다시 부른다), [보류](대기 → 보류, 사유 `수동`),
  [취소](대기·보류·실패 → 취소), [본문보기](대외비 이상이면 요약만). 앞의 셋은 기능권한 `IF.RESEND`가 있어야 보이고 서버도 거절한다.
- IF-GW-03 건을 취소하면 같은 결재 문서의 뒤 순번도 함께 취소하고 `IF-FAILED`를 결재관리자에게도 보낸다(알림 자리 `_notify`).
  확인 창 문구의 "뒤 순번 n건"은 정해진 문구로 둘 수 없어 응답 메시지가 건수를 알려 준다.
- 재처리는 데이터 변경 기록(작업 `연동재처리`)에 남는다(변경내역 버튼).
- 건수 배지(대기·처리중·실패·보류·성공·취소)는 상태 조건을 뺀 조회 결과의 건수를 머리에 담아 보인다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, ChangeLog, F, Head, Option, Screen, ScreenContext, Sheet, screen

from ..models import IfOutbox
from ..outbound import cancel_item, hold_item, resend_item
from ..services import INTERFACE_NAMES, view_body

LIMIT = 2000
MANAGE = "IF.RESEND"

COLS = [
    F("outbox_seq", "번호", "int", hidden=True),
    F("direction", "방향", "code", major="1515", readonly=True, width=60),
    F("if_no", "인터페이스", readonly=True, width=90),
    F("if_key", "연동키", readonly=True, width=170),
    F("seq_no", "순번", "int", readonly=True, width=50),
    F("src", "원천", readonly=True, width=140),
    F("state", "상태", "code", major="1514", readonly=True, width=60),
    F("hold_reason", "보류사유", readonly=True, width=160),
    F("held_rows", "보류 행 수", "int", readonly=True, width=70),
    F("wait_prev_yn", "앞 순번 대기", "check", readonly=True, width=80),
    F("try_count", "시도횟수", "int", readonly=True, width=60),
    F("next_try_at", "다음시도일시", "datetime", readonly=True, width=140),
    F("last_error", "마지막오류", readonly=True, width=240),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("done_at", "완료일시", "datetime", readonly=True, width=140),
    F("sec_grade", "등급", "code", major="1508", readonly=True, width=60),
]

STATES = ["대기", "처리중", "실패", "보류", "성공", "취소"]
BADGES = [F(f"n_{i}", n, "int", readonly=True) for i, n in enumerate(STATES)]


@screen("01-21")
class QueueScreen(Screen):
    module = "if"
    name = "연동대기열조회"
    kind = "처리"
    cond = [
        F("created_from", "생성일자(부터)", "date", default="today"),
        F("created_to", "생성일자(까지)", "date", default="today"),
        F("direction", "방향", "code", major="1515"),
        F("if_no", "인터페이스", "select", options=[Option(value=k, label=f"{k} {v}") for k, v in INTERFACE_NAMES.items()]),
        F("state", "상태", "code", major="1514"),
        F("if_key", "연동키"),
        F("hold_reason", "보류사유"),
    ]
    head = Head(key=[], fields=BADGES)
    actions = [
        Action(id="resend", label="재발송", need="rw", scope="rows", ask="고른 건을 다시 보내시겠습니까?", action_cd=MANAGE),
        Action(id="hold", label="보류", need="rw", scope="rows", action_cd=MANAGE),
        Action(id="cancel", label="취소", need="rw", scope="rows", action_cd=MANAGE,
               ask="고른 건을 취소하시겠습니까? 결재 상태 통지(IF-GW-03) 건이면 같은 문서의 뒤 순번도 함께 취소되며, "
                   "ERP 결재 상태가 그룹웨어와 달라집니다."),
        Action(id="body", label="본문보기", need="read", scope="rows"),
    ]
    change_log = ChangeLog(tables=["if_outbox"], key="outbox_seq")
    sheets = [Sheet(id="sheet1", label="연동 대기열", key=["outbox_seq"], columns=COLS, editable=False, row_add=False,
                    row_delete=False)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(IfOutbox)
        if cond.get("created_from"):
            q = q.where(IfOutbox.created_at >= datetime.combine(cond["created_from"], time(0)))
        if cond.get("created_to"):
            q = q.where(IfOutbox.created_at < datetime.combine(cond["created_to"], time(0)) + timedelta(days=1))
        if cond.get("direction"):
            q = q.where(IfOutbox.direction == cond["direction"])
        if cond.get("if_no"):
            q = q.where(IfOutbox.if_no == cond["if_no"].strip())
        if cond.get("if_key"):
            q = q.where(IfOutbox.if_key.contains(cond["if_key"]))
        if cond.get("hold_reason"):
            q = q.where(IfOutbox.hold_reason.contains(cond["hold_reason"]))
        found = list(s.scalars(q.order_by(IfOutbox.outbox_seq.desc()).limit(LIMIT)))
        names = {st: code("1514", st) for st in STATES}
        head = {f"n_{i}": sum(1 for r in found if r.state == names[st]) for i, st in enumerate(STATES)}
        rows = []
        for r in found:
            if cond.get("state") and r.state != cond["state"]:
                continue
            d = {c.name: getattr(r, c.name, None) for c in COLS if c.name not in ("src", "wait_prev_yn")}
            d["src"] = f"{r.src_table} {r.src_seq}" if r.src_table else None
            d["wait_prev_yn"] = bool(r.wait_prev_yn) and r.state == names["대기"]
            rows.append(d)
        return {"head": head, "sheets": {"sheet1": {"rows": rows}}}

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

    def action_resend(self, ctx, key, rows, params):
        targets = self._rows(ctx, rows)
        for row in targets:
            resend_item(ctx.session, row)
        return {"message": f"재발송을 요청했습니다({len(targets)}건). 다음 송신 때 보냅니다."}

    def action_hold(self, ctx, key, rows, params):
        targets = self._rows(ctx, rows)
        for row in targets:
            hold_item(ctx.session, row)
        return {"message": f"보류했습니다({len(targets)}건)."}

    def action_cancel(self, ctx, key, rows, params):
        targets = self._rows(ctx, rows)
        rest = sum(cancel_item(ctx.session, row) for row in targets)
        msg = f"취소했습니다({len(targets)}건)."
        if rest:
            msg += f" 같은 문서의 뒤 순번 {rest}건도 함께 취소했습니다. ERP 결재 상태가 그룹웨어와 달라집니다."
        return {"message": msg, "result": {"cancelled": len(targets), "cancelled_rest": rest}}

    def action_body(self, ctx, key, rows, params):
        row = self._rows(ctx, rows[:1])[0]
        body, summary = view_body(row.payload, False, if_no=row.if_no, if_key=row.if_key, sec_grade=row.sec_grade)
        return {"message": "대외비 이상이라 요약만 보입니다." if summary else "본문", "result": {"body": body, "summary": summary}}
