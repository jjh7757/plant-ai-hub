"""03-04 관리자호출현황 (MES 03 5.16절, 7.11절, 8.1·8.2절) — 처리 화면. 호출 목록을 보고 [접수]·[조치완료]한다.

- 조회조건: 공장★, 기간(호출 시각, 기본 오늘), 작업반, 호출구분(`3505`), 상태(`3507`, 기본 호출·접수), ☐상향된 것만.
- 버튼: [접수]·[조치완료](기능 `PP.CALL.RESPOND`, 조치 내용★), Jump [검사요청현황](05-04, 품질 호출에서 만든 검사 요청 — 호출 번호로 연다).
- 누가 접수·조치하나(7.11절)는 처리 본문(`call_services.can_answer`)이 판정한다: 반장은 자기 작업반의 작업·기타 호출과 모든 품질 호출, 검사원은 품질 호출,
  상향된 호출은 생산관리도. 거절은 403이다. 이미 접수·완료·취소된 호출은 409.
- 데이터 권한: 읽기 공장으로 조회, 쓰기 공장만 처리. 등급으로는 거르지 않는다(호출에는 도면·성적서 내용이 없다).
- 응답 시간: 접수까지(분)는 호출 시각부터 접수 시각까지, 접수하지 않았으면 비어 있다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, screen

from .. import call_services as cs
from ..models import PpCall
from ._common import codes_of, day_range, flag, need_read_plant, need_rows, need_write_plant, pctx, plant_cond, run, to_date

LIMIT = 2000
DEFAULT_STATUS = "3507001,3507002"  # 호출·접수

COLS = [
    F("call_seq", "호출", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("called_at", "호출 시각", "datetime", readonly=True, width=140),
    F("crew_cd", "작업반", readonly=True, width=80),
    F("term_no", "단말", readonly=True, width=90),
    F("call_kind", "호출구분", "code", major="3505", readonly=True, width=70),
    F("call_reason", "호출 사유", "code", major="3506", readonly=True, width=120),
    F("memo", "메모", readonly=True, width=160),
    F("called_by_name", "호출한 사람", readonly=True, width=90),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("result_no", "실적번호", readonly=True, width=130),
    F("status", "상태", "code", major="3507", readonly=True, width=60),
    F("recv_name", "접수한 사람", readonly=True, width=90),
    F("recv_at", "접수 시각", "datetime", readonly=True, width=140),
    F("recv_min", "접수까지(분)", "int", readonly=True, width=90),
    F("done_at", "조치완료 시각", "datetime", readonly=True, width=140),
    F("action_note", "조치 내용", readonly=True, width=240),
    F("escalated_at", "상향 시각", "datetime", readonly=True, width=140),
]


@screen("03-04")
class CallStatusScreen(Screen):
    module = "pp"
    name = "관리자호출현황"
    kind = "처리"
    cond = [
        plant_cond(required=True),
        F("call_from", "기간(부터)", "date", default="today"), F("call_to", "기간(까지)", "date", default="today"),
        F("crew_seq", "작업반", "help", help="crew"),
        F("call_kind", "호출구분", "code", major="3505"),
        F("status", "상태", "multi", major="3507", default=DEFAULT_STATUS),
        F("escalated_only", "상향된 것만", "check"),
    ]
    sheets = [Sheet(id="calls", label="호출", key=["call_seq"], columns=COLS, editable=False, row_add=False, row_delete=False)]
    actions = [
        Action(id="receive", label="접수", need="rw", scope="rows", action_cd="PP.CALL.RESPOND", ask="고른 호출을 접수하시겠습니까?"),
        Action(id="done", label="조치완료", need="rw", scope="rows", action_cd="PP.CALL.RESPOND",
               params=[F("action_note", "조치 내용", "textarea", required=True)]),
    ]
    jumps = [Jump(id="to_requests", label="검사요청현황", target="05-04", from_="calls")]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        d0, d1 = to_date(cond.get("call_from")), to_date(cond.get("call_to"))
        if d0 is None and d1 is None:
            d0 = d1 = clock.today()  # 기간 기본 오늘
        t0, t1 = day_range(d0, d1)
        q = select(PpCall).where(PpCall.plant_seq == plant)
        if t0:
            q = q.where(PpCall.called_at >= t0)
        if t1:
            q = q.where(PpCall.called_at < t1)
        if cond.get("crew_seq"):
            q = q.where(PpCall.crew_seq == cond["crew_seq"])
        if cond.get("call_kind"):
            q = q.where(PpCall.call_kind == cond["call_kind"])
        q = q.where(PpCall.status.in_(codes_of(cond.get("status")) or DEFAULT_STATUS.split(",")))
        if flag(cond, "escalated_only"):
            q = q.where(PpCall.escalated_at.is_not(None))
        now = clock.now()
        rows = []
        for c in s.scalars(q.order_by(PpCall.called_at.desc(), PpCall.call_seq.desc()).limit(LIMIT)):
            rows.append({**cs.call_row(s, c, now), "plant_seq": c.plant_seq})
        return {"head": None, "sheets": {"calls": {"rows": rows}}}

    # ------------------------------------------------------------ 버튼
    def _calls(self, ctx: ScreenContext, rows: list[dict]) -> list[int]:
        seqs = need_rows(rows, "call_seq", "호출")
        for seq in seqs:
            c = ctx.session.get(PpCall, seq)
            if c is None:
                raise NotFound("없는 호출입니다. 다시 조회하십시오.")
            need_write_plant(ctx, c.plant_seq)
        return seqs

    def action_receive(self, ctx, key, rows, params) -> dict:
        seqs = self._calls(ctx, rows)
        for seq in seqs:
            run(cs.call_receive, seq, ctx.user, ctx=pctx(ctx), session=ctx.session)
        return {"message": f"{len(seqs)}건을 접수했습니다."}

    def action_done(self, ctx, key, rows, params) -> dict:
        seqs = self._calls(ctx, rows)
        for seq in seqs:
            run(cs.call_done, seq, ctx.user, params.get("action_note"), ctx=pctx(ctx), session=ctx.session)
        return {"message": f"{len(seqs)}건을 조치완료했습니다."}

    # ------------------------------------------------------------ Jump
    def jump_to_requests(self, ctx, rows):
        r = next((x for x in rows if x.get("call_seq")), None)
        if r is None:
            raise Invalid("호출을 먼저 고르십시오.")
        return {"program_id": "05-04", "cond": {"plant_seq": r.get("plant_seq"), "call_seq": r["call_seq"]}}
