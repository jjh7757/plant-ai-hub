"""03-02 작업이력조회 (MES 03 5.14절, 6.3절 `pp_event`·`pp_stop`·`pp_call`, 7.10절, 8.3절) — 조회 화면. 기록은 고칠 수 없다(저장 없음).

- 조회조건: 공장★, 기간★(사건 일시, 비우면 오늘), 작업반, 단말(단말번호 일부), 작업자, 작업지시번호, 실적번호, 구분(`3503`, 여럿), 경로(POP·관리화면·배치·수신).
- 탭 [작업 이력] `pp_event` / [작업자별 공수] 작업일 × 작업자(실적 수, 작업시간, 정지, 작업공수, 그날 조업시간, 비율, 겹침, 이상) /
  [작업정지] 사유별 합계와 명세 / [관리자호출] 구분·사유별 합계(건수, 평균 접수까지 분, 평균 완료까지 분)와 명세. 네 탭 모두 한 번의 조회로 채운다.
- 작업자별 공수는 기간 안의 근무일(`work_date`)의 취소 아닌 실적에서 센다(열린 실적은 지금까지). 이상 표시는 7.10절(`pp.labor_over_ratio`·`pp.labor_under_ratio`,
  시각 겹침, 다른 반 작업자).
- 데이터 권한: 읽기 공장. 등급으로는 거르지 않는다(이력에 도면·성적서 내용이 없다).
- 조회·엑셀도 01 프로그램 사용 기록에 남는다(화면 틀이 한다).
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Invalid
from plant_common.screen import F, Jump, Option, Screen, ScreenContext, Sheet, Tab, screen

from ...md.models import MdCrew
from ...sy import services as _sy
from ...sy.admin_services import user_names
from ...sy.models import SyPopTerminal
from ...wo.models import WoWorkorder
from .. import call_services as cs
from .. import view as pv
from ..models import PpCall, PpEvent, PpResult, PpStop
from ._common import codes_of, day_range, like, need_read_plant, person_days, plant_cond, to_date

LIMIT = 3000
SOURCES = ["POP", "관리화면", "배치", "수신"]

EVENT_COLS = [
    F("event_seq", "이력", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("occurred_at", "일시", "datetime", readonly=True, width=140),
    F("crew_cd", "작업반", readonly=True, width=80),
    F("term_no", "단말", readonly=True, width=90),
    F("worker_text", "작업자", readonly=True, width=120),
    F("user_nm", "관리 화면 사용자", readonly=True, width=110),
    F("event_kind_name", "구분", readonly=True, width=80),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("result_no", "실적번호", readonly=True, width=130),
    F("qty_text", "수량", readonly=True, width=90),
    F("detail", "내용", readonly=True, width=300),
    F("src_kind", "경로", readonly=True, width=70),
]
LABOR_COLS = [
    F("work_date", "작업일", "date", readonly=True, width=90),
    F("emp_no", "사번", readonly=True, width=80),
    F("worker_name", "성명", readonly=True, width=90),
    F("results", "실적 수", "int", readonly=True, width=60),
    F("work_min", "작업시간(분)", "int", readonly=True, width=90),
    F("stop_min", "정지(분)", "int", readonly=True, width=70),
    F("labor_hr", "작업공수", "qty", readonly=True, width=80),
    F("day_hours", "그날 조업시간", "qty", readonly=True, width=90),
    F("ratio", "비율", "rate", readonly=True, width=60),
    F("overlap", "겹침", "check", readonly=True, width=50),
    F("flag_text", "이상", readonly=True, width=240),
]
STOP_SUM_COLS = [
    F("stop_reason", "사유", "code", major="3504", readonly=True, width=120),
    F("count", "건수", "int", readonly=True, width=60),
    F("minutes", "분", "int", readonly=True, width=70),
]
STOP_COLS = [
    F("stop_seq", "정지", "int", hidden=True),
    F("crew_cd", "작업반", readonly=True, width=80),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("result_no", "실적번호", readonly=True, width=130),
    F("stop_reason", "사유", "code", major="3504", readonly=True, width=110),
    F("from_at", "시작", "datetime", readonly=True, width=140),
    F("to_at", "해제", "datetime", readonly=True, width=140),
    F("stop_min", "분", "int", readonly=True, width=60),
    F("memo", "메모", readonly=True, width=200),
]
CALL_SUM_COLS = [
    F("call_kind", "호출구분", "code", major="3505", readonly=True, width=80),
    F("call_reason", "호출 사유", "code", major="3506", readonly=True, width=120),
    F("count", "건수", "int", readonly=True, width=60),
    F("avg_recv_min", "평균 접수까지 분", "qty", readonly=True, width=110),
    F("avg_done_min", "평균 완료까지 분", "qty", readonly=True, width=110),
]
CALL_COLS = [
    F("call_seq", "호출", "int", hidden=True),
    F("called_at", "호출 시각", "datetime", readonly=True, width=140),
    F("crew_cd", "작업반", readonly=True, width=80),
    F("term_no", "단말", readonly=True, width=90),
    F("call_kind", "호출구분", "code", major="3505", readonly=True, width=70),
    F("call_reason", "호출 사유", "code", major="3506", readonly=True, width=110),
    F("called_by_name", "호출한 사람", readonly=True, width=90),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("status", "상태", "code", major="3507", readonly=True, width=60),
    F("recv_name", "접수한 사람", readonly=True, width=90),
    F("recv_min", "접수까지(분)", "int", readonly=True, width=90),
    F("done_min", "완료까지(분)", "int", readonly=True, width=90),
]


def _avg(xs: list[int]) -> str | None:
    return None if not xs else str(round(sum(xs) / len(xs), 1))


@screen("03-02")
class EventQueryScreen(Screen):
    module = "pp"
    name = "작업이력조회"
    kind = "조회"
    cond = [
        plant_cond(required=True),
        F("event_from", "기간(부터)", "date", required=True), F("event_to", "기간(까지)", "date", required=True),
        F("crew_seq", "작업반", "help", help="crew"),
        F("term_no", "단말"),
        F("worker_seq", "작업자", "help", help="worker"),
        F("erp_wo_no", "작업지시번호"), F("result_no", "실적번호"),
        F("event_kind", "구분", "multi", major="3503"),
        F("src_kind", "경로", "select", options=[Option(value=x, label=x) for x in SOURCES]),
    ]
    sheets = [
        Sheet(id="events", label="작업 이력", key=["event_seq"], columns=EVENT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="labor", label="작업자별 공수", key=["work_date", "emp_no"], columns=LABOR_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="stop_sum", label="사유별 합계", key=["stop_reason"], columns=STOP_SUM_COLS, editable=False, row_add=False, row_delete=False,
              total_row=True),
        Sheet(id="stops", label="작업정지 명세", key=["stop_seq"], columns=STOP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="call_sum", label="구분·사유별 합계", key=["call_kind", "call_reason"], columns=CALL_SUM_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="calls", label="관리자호출 명세", key=["call_seq"], columns=CALL_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [
        Tab(id="events", label="작업 이력", blocks=["events"]),
        Tab(id="labor", label="작업자별 공수", blocks=["labor"]),
        Tab(id="stop", label="작업정지", blocks=["stop_sum", "stops"]),
        Tab(id="call", label="관리자호출", blocks=["call_sum", "calls"]),
    ]
    jumps = [Jump(id="to_results", label="공정실적조회", target="03-01", from_="events")]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        d0, d1 = to_date(cond.get("event_from")), to_date(cond.get("event_to"))
        if d0 is None and d1 is None:
            d0 = d1 = clock.today()  # 기간 기본 오늘
        t0, t1 = day_range(d0, d1)
        if t0 is not None and t1 is not None and t1 <= t0:
            raise Invalid("기간의 끝이 시작보다 빠릅니다.")
        crews = {c.crew_seq: c.crew_cd for c in s.scalars(select(MdCrew).where(MdCrew.plant_seq == plant))}
        terms = {t.term_seq: t.term_no for t in s.scalars(select(SyPopTerminal).where(SyPopTerminal.plant_seq == plant))}
        term_seqs = [k for k, v in terms.items() if like(cond["term_no"]).strip("%").lower() in v.lower()] if cond.get("term_no") else None
        wo_seqs = None
        if cond.get("erp_wo_no"):
            wo_seqs = list(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.plant_seq == plant,
                                                                     WoWorkorder.erp_wo_no.like(like(cond["erp_wo_no"])))))
        res_seqs = None
        if cond.get("result_no"):
            res_seqs = list(s.scalars(select(PpResult.result_seq).where(PpResult.plant_seq == plant, PpResult.result_no.like(like(cond["result_no"])))))
        return {"head": None, "sheets": {
            "events": {"rows": self._events(ctx, cond, plant, t0, t1, crews, term_seqs, wo_seqs, res_seqs)},
            **self._labor(ctx, cond, plant, d0, d1, crews, term_seqs, wo_seqs, res_seqs),
            **self._stops(ctx, cond, plant, t0, t1, crews, term_seqs, wo_seqs, res_seqs),
            **self._calls(ctx, cond, plant, t0, t1, crews, term_seqs, wo_seqs, res_seqs)}}

    def _events(self, ctx, cond, plant, t0, t1, crews, term_seqs, wo_seqs, res_seqs) -> list[dict]:
        s = ctx.session
        q = select(PpEvent).where(PpEvent.plant_seq == plant)
        if t0:
            q = q.where(PpEvent.occurred_at >= t0)
        if t1:
            q = q.where(PpEvent.occurred_at < t1)
        if cond.get("crew_seq"):
            q = q.where(PpEvent.crew_seq == cond["crew_seq"])
        if term_seqs is not None:
            q = q.where(PpEvent.term_seq.in_(term_seqs or [-1]))
        if cond.get("worker_seq"):
            q = q.where(PpEvent.worker_seq == cond["worker_seq"])
        if wo_seqs is not None:
            q = q.where(PpEvent.wo_seq.in_(wo_seqs or [-1]))
        if res_seqs is not None:
            q = q.where(PpEvent.result_seq.in_(res_seqs or [-1]))
        if cond.get("event_kind"):
            q = q.where(PpEvent.event_kind.in_(codes_of(cond["event_kind"])))
        if cond.get("src_kind"):
            q = q.where(PpEvent.src_kind == cond["src_kind"])
        evs = list(s.scalars(q.order_by(PpEvent.occurred_at.desc(), PpEvent.event_seq.desc()).limit(LIMIT)))
        users = user_names(s, {e.user_seq for e in evs})
        from ...md.models import MdWorker

        ws = {w.worker_seq: w for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_({e.worker_seq for e in evs if e.worker_seq} or {-1})))}
        out = []
        for e in evs:
            row = pv.event_row(s, e)
            w = ws.get(e.worker_seq)
            qty = None if e.good_qty is None and e.bad_qty is None else f"양품 {e.good_qty or 0:f} 불량 {e.bad_qty or 0:f}".replace(".00000", "")
            row.update(plant_seq=e.plant_seq, crew_cd=crews.get(e.crew_seq), worker_text=f"{w.emp_no} {w.worker_name}" if w else None, user_nm=users.get(e.user_seq),
                       qty_text=qty)
            out.append(row)
        return out

    def _results(self, s, cond, plant, d0, d1, crews, term_seqs, wo_seqs, res_seqs) -> list[PpResult]:
        q = select(PpResult).where(PpResult.plant_seq == plant)
        if d0:
            q = q.where(PpResult.work_date >= d0)
        if d1:
            q = q.where(PpResult.work_date <= d1)
        if cond.get("crew_seq"):
            q = q.where(PpResult.crew_seq == cond["crew_seq"])
        if term_seqs is not None:
            q = q.where(PpResult.term_seq.in_(term_seqs or [-1]))
        if wo_seqs is not None:
            q = q.where(PpResult.wo_seq.in_(wo_seqs or [-1]))
        if res_seqs is not None:
            q = q.where(PpResult.result_seq.in_(res_seqs or [-1]))
        return list(s.scalars(q.order_by(PpResult.work_date, PpResult.result_seq).limit(LIMIT)))

    def _labor(self, ctx, cond, plant, d0, d1, crews, term_seqs, wo_seqs, res_seqs) -> dict:
        s = ctx.session
        results = self._results(s, cond, plant, d0, d1, crews, term_seqs, wo_seqs, res_seqs)
        days = person_days(s, results)
        if cond.get("worker_seq"):
            days = [d for d in days if d["worker_seq"] == cond["worker_seq"]]
        from ...md.models import MdWorker

        ws = {w.worker_seq: w for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_({d["worker_seq"] for d in days} or {-1})))}
        rows = [{"work_date": d["work_date"], "emp_no": ws[d["worker_seq"]].emp_no if d["worker_seq"] in ws else None,
                 "worker_name": ws[d["worker_seq"]].worker_name if d["worker_seq"] in ws else None, "results": d["results"],
                 "work_min": d["work_min"], "stop_min": d["stop_min"], "labor_hr": d["labor_hr"], "day_hours": d["day_hours"], "ratio": d["ratio"],
                 "overlap": d["overlap"], "flag_text": ", ".join(d["flags"]) or None} for d in days]
        return {"labor": {"rows": rows}}

    def _stops(self, ctx, cond, plant, t0, t1, crews, term_seqs, wo_seqs, res_seqs) -> dict:
        s = ctx.session
        q = select(PpStop).where(PpStop.wo_seq.in_(select(WoWorkorder.wo_seq).where(WoWorkorder.plant_seq == plant)))
        if t0:
            q = q.where(PpStop.from_at >= t0)
        if t1:
            q = q.where(PpStop.from_at < t1)
        if cond.get("crew_seq"):
            q = q.where(PpStop.crew_seq == cond["crew_seq"])
        if term_seqs is not None:
            q = q.where(PpStop.term_seq.in_(term_seqs or [-1]))
        if cond.get("worker_seq"):
            q = q.where(PpStop.started_by == cond["worker_seq"])
        if wo_seqs is not None:
            q = q.where(PpStop.wo_seq.in_(wo_seqs or [-1]))
        if res_seqs is not None:
            q = q.where(PpStop.result_seq.in_(res_seqs or [-1]))
        stops = list(s.scalars(q.order_by(PpStop.from_at, PpStop.stop_seq).limit(LIMIT)))
        wos = {w.wo_seq: w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.wo_seq.in_({p.wo_seq for p in stops} or {-1})))}
        rnos = {r.result_seq: r.result_no for r in s.scalars(select(PpResult).where(PpResult.result_seq.in_({p.result_seq for p in stops} or {-1})))}
        now = clock.now()
        rows, agg = [], defaultdict(lambda: [0, 0])
        for p in stops:
            mins = p.stop_min if p.to_at else int((now - p.from_at).total_seconds() // 60)
            rows.append({"stop_seq": p.stop_seq, "crew_cd": crews.get(p.crew_seq), "erp_wo_no": wos.get(p.wo_seq), "result_no": rnos.get(p.result_seq),
                         "stop_reason": p.stop_reason, "from_at": p.from_at, "to_at": p.to_at, "stop_min": mins, "memo": p.memo})
            agg[p.stop_reason][0] += 1
            agg[p.stop_reason][1] += mins
        summ = [{"stop_reason": k, "count": v[0], "minutes": v[1]} for k, v in sorted(agg.items())]
        total = {"count": sum(v[0] for v in agg.values()), "minutes": sum(v[1] for v in agg.values())}
        return {"stop_sum": {"rows": summ, "total": total}, "stops": {"rows": rows}}

    def _calls(self, ctx, cond, plant, t0, t1, crews, term_seqs, wo_seqs, res_seqs) -> dict:
        s = ctx.session
        q = select(PpCall).where(PpCall.plant_seq == plant)
        if t0:
            q = q.where(PpCall.called_at >= t0)
        if t1:
            q = q.where(PpCall.called_at < t1)
        if cond.get("crew_seq"):
            q = q.where(PpCall.crew_seq == cond["crew_seq"])
        if term_seqs is not None:
            q = q.where(PpCall.term_seq.in_(term_seqs or [-1]))
        if cond.get("worker_seq"):
            q = q.where(PpCall.called_by == cond["worker_seq"])
        if wo_seqs is not None:
            q = q.where(PpCall.wo_seq.in_(wo_seqs or [-1]))
        if res_seqs is not None:
            q = q.where(PpCall.result_seq.in_(res_seqs or [-1]))
        calls = list(s.scalars(q.order_by(PpCall.called_at, PpCall.call_seq).limit(LIMIT)))
        rows, grp = [], defaultdict(lambda: {"n": 0, "recv": [], "done": []})
        for c in calls:
            d = cs.call_row(s, c)
            done_min = int((c.done_at - c.called_at).total_seconds() // 60) if c.done_at else None
            rows.append({"call_seq": c.call_seq, "called_at": c.called_at, "crew_cd": d["crew_cd"], "term_no": d["term_no"], "call_kind": c.call_kind,
                         "call_reason": c.call_reason, "called_by_name": d["called_by_name"], "erp_wo_no": d["erp_wo_no"], "status": c.status,
                         "recv_name": d["recv_name"], "recv_min": d["recv_min"], "done_min": done_min})
            g = grp[(c.call_kind, c.call_reason)]
            g["n"] += 1
            if d["recv_min"] is not None:
                g["recv"].append(d["recv_min"])
            if done_min is not None:
                g["done"].append(done_min)
        summ = [{"call_kind": k[0], "call_reason": k[1], "count": g["n"], "avg_recv_min": _avg(g["recv"]), "avg_done_min": _avg(g["done"])}
                for k, g in sorted(grp.items())]
        return {"call_sum": {"rows": summ}, "calls": {"rows": rows}}

    # ------------------------------------------------------------ Jump
    def jump_to_results(self, ctx, rows):
        r = next((x for x in rows if x.get("result_no")), None)
        if r is None:
            raise Invalid("실적번호가 있는 이력을 먼저 고르십시오.")
        return {"program_id": "03-01", "cond": {"plant_seq": r.get("plant_seq"), "erp_wo_no": r.get("erp_wo_no")}}
