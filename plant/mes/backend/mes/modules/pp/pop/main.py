"""P03-01 POP 메인·P03-02 생산품목 선택 (MES 03 5.1~5.3절, 9.10절). 응답의 키는 `plant/mes/frontend/백엔드-약속.md` 4절.

| 주소 (`/api/v1/pop/pp`) | 기능 | 화면 |
|---|---|---|
| `GET main?wo=` | — | P03-01 한 번에: 머리 띠, ① 작업반 ② 조업시간 ③ 작업자 ④ 열린 작업, ⑤ 고른 작업지시·수량·버튼 상태, ⑥⑦ 패널코드와 `state`, 아래 탭 요약 |
| `GET work-orders?startable=` | — | P03-02 목록(02 `wo_list_for_pop` + LOT NO·열린 작업 수) |
| `POST select` | — | P03-02 [선택]: `pp_term_wo`를 바꾸고 작업이력 `생산품목선택` |
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Body
from sqlalchemy import func, select

from plant_common import clock
from plant_common.errors import Forbidden, NotFound

from ...md.doc_services import doc_for_pop, doc_open_url
from ...md.models import MdCrew, MdPlant, MdWorker, MdWorkcenter
from ...md.services import shift_of
from ...mt.models import MtInput
from ...mt.services import prod_lot_of
from ...nt.services import nt_crew_unread
from ...sy import services as _sy
from ...sy.models import SyPopTerminal
from ...sy.pop_services import PopCtx, funcs_of, pop_api
from ...wo import services as wo_s
from ...wo.models import WoWorkorder
from .. import call_services as cs
from .. import result_services as rs
from .. import view
from ..models import PpEvent, PpResult, PpTermWo
from ._common import j

log = logging.getLogger("mes.pp")

router = APIRouter(prefix="/api/v1/pop/pp", tags=["pop-pp"])

WEEKDAYS = "월화수목금토일"


def _shift(s, crew_seq: int, now) -> dict:
    try:
        sh = shift_of(crew_seq, now, session=s)
    except Exception:  # noqa: BLE001
        return {"kind": "조업외", "label": "잔업", "start_time": None, "end_time": None, "elapsed_min": 0, "on_break": False,
                "break_label": None, "pattern": None, "work_date": now.date()}
    on_break, label = False, None
    for b in sh.get("breaks") or []:
        if b["start_at"] <= now < b["end_at"]:
            on_break, label = True, f"휴게 {b['start_at']:%H:%M}~{b['end_at']:%H:%M}"
    kind = sh["shift_kind"]
    return {"kind": kind, "label": "잔업" if kind == "조업외" else kind, "start_time": sh["start_at"].strftime("%H:%M") if sh["start_at"] else None,
            "end_time": sh["end_at"].strftime("%H:%M") if sh["end_at"] else None, "elapsed_min": sh["elapsed_min"], "on_break": on_break,
            "break_label": label, "pattern": sh.get("pattern"), "work_date": sh["work_date"]}


def _qty(s, wo: WoWorkorder) -> dict:
    done = _sy.code("3501", "종료", session=s)
    g, b = s.execute(select(func.coalesce(func.sum(PpResult.good_qty), 0), func.coalesce(func.sum(PpResult.bad_qty), 0))
                     .where(PpResult.wo_seq == wo.wo_seq, PpResult.status == done)).one()
    from decimal import Decimal

    g, b = Decimal(str(g)), Decimal(str(b))
    pct = int((g / wo.wo_qty * 100).to_integral_value()) if wo.wo_qty else 0
    return {"plan_qty": wo.wo_qty, "good_qty": g, "bad_qty": b, "progress_pct": min(pct, 100)}


def _docs(s, wo: WoWorkorder) -> list[dict]:
    try:
        rows = doc_for_pop(wo.item_seq, wo.proc_seq, wo.disp_wc_seq, "작업표준서", wo.routing_seq, session=s)
    except Exception:  # noqa: BLE001  문서가 없거나 기준이 없어도 메인은 그린다
        log.warning("작업표준서 찾기 실패", exc_info=True)
        return []
    out = []
    for d in rows:
        try:
            url = doc_open_url("작업표준서", d["rev_seq"], wo.erp_wo_no, session=s)
        except Exception:  # noqa: BLE001
            url = None
        out.append({"rev_seq": d["rev_seq"], "doc_no": d.get("doc_no"), "title": d.get("title"), "rev_no": d.get("rev_no"), "url": url})
    return out


def _btn(enabled: bool, reason: str | None = None, **extra) -> dict:
    return {"enabled": bool(enabled), "reason": None if enabled else reason, **extra}


def selected_view(ctx: PopCtx, wo_row: dict, funcs: set[str]) -> dict:
    """⑤ 생산품목·버튼 상태·⑥⑦ 패널."""
    s = ctx.session
    now = clock.now()
    wo = s.get(WoWorkorder, wo_row["wo_seq"])
    lot = prod_lot_of(wo.plan_seq, session=s)
    mine = rs.open_result(wo.wo_seq, ctx.worker_seq, None, session=s) if ctx.worker_seq else None
    res = s.get(PpResult, mine["result_seq"]) if mine else None
    paused = bool(mine and mine["paused"])
    has = lambda f: f in funcs  # noqa: E731
    frame_block = None if res and not paused and wo_row["start_ok"] else ("PP_NO_OPEN" if res is None else ("PP_PAUSED" if paused else "PP_CANNOT_START"))
    pctx = rs.panel_ctx(s, wo.wo_seq, worker_seq=ctx.worker_seq, term_seq=ctx.term_seq, crew_seq=ctx.crew_seq, result=res, now=now)
    if frame_block == "PP_CANNOT_START" and res is not None and wo_row["start_code"] == "proc_done":
        frame_block = None
    panels = rs.panel_states(s, wo.wo_seq, pctx, frame_block=frame_block)
    progress = next((p["state"].get("progress") for p in panels if p["slot_name"] == "작업조건" and p["state"]), None)
    lim = _sy.env_int("pp.start_cancel_min", 30, session=s)
    can_cancel = res is not None and (now <= res.start_at + timedelta_min(lim) or ctx.worker_seq == rs.crew_leader_seq(s, res.crew_seq))
    selection = next((p["state"].get("selection") for p in panels if p["slot_name"] == "작업조건" and p["state"]), None) or {}
    wo_view = {k: wo_row.get(k) for k in (
        "wo_seq", "erp_wo_no", "status", "status_name", "is_stopped", "plan_start", "plan_end", "late_name", "late_days", "item_no", "spec",
        "drawing_no", "item_group", "route_name", "disp_name", "remark_text", "proc_cd", "proc_name", "wo_qty", "unit_cd", "start_ok",
        "start_code", "start_message", "start_warn", "hold_wait", "hold_message", "is_rework", "ncr_no", "erp_plan_no", "plan_seq")}
    wo_view.update(lot_no=lot["lot_no"], lot_pending=lot["pending"])
    return {
        "wo": wo_view,
        "qty": {**_qty(s, wo), "panel_progress": progress},
        "result": view.card(s, res, worker_seq=ctx.worker_seq, now=now) if res else None,
        "buttons": {
            "start": _btn(has("PP.WORK") and res is None and wo_row["start_ok"],
                          "기능 권한이 없습니다" if not has("PP.WORK") else ("이미 열린 작업이 있습니다" if res else wo_row["start_message"]),
                          confirm=wo_row["start_warn"]),
            "close": _btn(has("PP.WORK") and res is not None, "열린 작업이 없습니다"),
            "start_cancel": _btn(has("PP.WORK") and can_cancel, "열린 작업이 없거나 시작취소 시간이 지났습니다(반장 확인)"),
            "stop": _btn(has("PP.WORK") and res is not None and not paused, "열린 작업이 없습니다" if res is None else "이미 정지 중입니다"),
            "resume": _btn(res is not None and paused, "정지 중이 아닙니다"),
            "proc_done": _btn(has("PP.PROC_DONE"), "공정완료는 반장·검사원이 합니다 — 관리자호출"),
            "input": _btn(has("MT.INPUT") and res is not None and not paused, "열린 작업이 없거나 정지 중입니다"),
            "ncr": _btn(True),
            "std_doc": _btn(True),
            "select": _btn(True),
        },
        "ncr_ctx": {"channel": "POP", "wo_seq": wo.wo_seq, "result_seq": res.result_seq if res else None, "worker_seq": ctx.worker_seq,
                    "term_seq": ctx.term_seq, "targets": selection.get("targets") or [], "found_insp_seq": selection.get("insp_seq"),
                    "src": "MANUAL"},
        "std_docs": _docs(s, wo),
        "panels": panels,
    }


def timedelta_min(n: int):
    from datetime import timedelta

    return timedelta(minutes=n)


@router.get("/main", summary="POP 메인(P03-01)")
@pop_api(program="P03-01")
def main(ctx: PopCtx, wo: int | None = None):
    s = ctx.session
    now = clock.now()
    crew = s.get(MdCrew, ctx.crew_seq)
    plant = s.get(MdPlant, ctx.plant_seq)
    wc = s.get(MdWorkcenter, crew.wc_seq) if crew else None
    leader = s.get(MdWorker, crew.leader_worker_seq) if crew and crew.leader_worker_seq else None
    sh = _shift(s, ctx.crew_seq, now)
    funcs = set(funcs_of(s, ctx.worker_seq)) if ctx.worker_seq else set()
    # ⑤ 고른 작업지시: 요청의 `wo` → 단말이 마지막으로 고른 것(pp_term_wo). 목록에서 빠졌으면 비운다(5.1절 규칙 ①)
    tw = s.get(PpTermWo, ctx.term_seq)
    pick = wo if wo is not None else (tw.wo_seq if tw else None)
    rows = {r["wo_seq"]: r for r in wo_s.wo_list_for_pop(ctx.crew_seq, sh["work_date"], session=s)}
    if pick is not None and pick not in rows:
        if wo is not None:
            raise NotFound("이 작업반의 작업 목록에 없는 작업지시입니다.")
        pick = None
        if tw is not None and tw.wo_seq is not None:
            tw.wo_seq = None
    try:
        u = nt_crew_unread(ctx.crew_seq, session=s)
        notice = {"unread": int(u.get("unread_cnt") or 0), "latest": (u.get("latest") or {}).get("text")}
    except Exception:  # noqa: BLE001
        notice = {"unread": 0, "latest": None}
    term_calls = cs.calls_of_term(ctx.term_seq, session=s)
    answer = cs.calls_to_answer(ctx.worker_seq, ctx.plant_seq, session=s) if ctx.worker_seq else []
    my_open = [view.card(s, res, worker_seq=ctx.worker_seq, now=now) for _row, res in rs.open_rows_of_worker(s, ctx.worker_seq)] if ctx.worker_seq else []
    working = _sy.code("3501", "작업중", session=s)
    open_cards = [view.card(s, r, worker_seq=ctx.worker_seq, now=now) for r in s.scalars(
        select(PpResult).where(PpResult.crew_seq == ctx.crew_seq, PpResult.status == working).order_by(PpResult.start_at))]
    open_cards.sort(key=lambda c: not c["mine"])
    sel = selected_view(ctx, rows[pick], funcs) if pick is not None else None
    me = s.get(MdWorker, ctx.worker_seq) if ctx.worker_seq else None
    if sel and sel["result"]:
        wk = {"target": "result", "result_seq": sel["result"]["result_seq"], "rep_name": sel["result"]["rep_name"],
              "count": sel["result"]["worker_cnt"], "others": sel["result"]["others"], "rows": sel["result"]["workers"]}
    else:
        wk = {"target": "ready", "result_seq": None, "rep_name": me.worker_name if me else None, "count": 1 if me else 0, "others": 0,
              "rows": [{"worker_seq": me.worker_seq, "name": me.worker_name, "role_name": None, "is_rep": True, "from_at": None}] if me else []}
    in_cnt = s.scalar(select(func.count()).select_from(MtInput).where(MtInput.wo_seq == pick, MtInput.status == _sy.code("3516", "투입", session=s))) if pick else 0
    start, end = view.day_bounds(sh["work_date"])
    ev_cnt = s.scalar(select(func.count()).select_from(PpEvent).where(PpEvent.crew_seq == ctx.crew_seq, PpEvent.occurred_at >= start,
                                                                       PpEvent.occurred_at < end)) or 0
    term = s.get(SyPopTerminal, ctx.term_seq)
    out = {
        "head": {"plant": {"plant_seq": plant.plant_seq, "plant_cd": plant.biz_unit_cd, "name": plant.plant_name} if plant else None,
                 "crew_cd": crew.crew_cd if crew else None, "term_no": term.term_no if term else None, "today": sh["work_date"],
                 "weekday": WEEKDAYS[sh["work_date"].weekday()], "now": now,
                 "worker": {"worker_seq": me.worker_seq, "emp_no": me.emp_no, "name": me.worker_name, "funcs": sorted(funcs),
                            "is_leader": crew is not None and crew.leader_worker_seq == me.worker_seq} if me else None,
                 "notice": notice, "calls": term_calls, "call_blink": bool(term_calls), "answer_count": len(answer),
                 "my_open": my_open, "can_lot_trace": "TR.POP.LOOKUP" in funcs},
        "crew": {"crew_seq": crew.crew_seq, "crew_cd": crew.crew_cd, "name": crew.crew_name, "input_kind_name": _sy.code_name(crew.input_kind, session=s),
                 "output_kind_name": _sy.code_name(crew.output_kind, session=s), "wc_cd": wc.wc_cd if wc else None,
                 "wc_name": wc.wc_name if wc else None, "leader_name": leader.worker_name if leader else None} if crew else None,
        "shift": sh,
        "workers": wk,
        "open_cards": open_cards,
        "selected": sel,
        "tabs": {"results": {"open_count": sum(1 for c in open_cards if sel and c["wo_seq"] == pick)}, "inputs": {"count": int(in_cnt or 0)},
                 "history": {"today_events": int(ev_cnt)}},
        "refresh_sec": _sy.env_int("pp.refresh_sec", 30, session=s),
    }
    return j(out)


@router.get("/work-orders", summary="생산품목 선택 목록(P03-02)")
@pop_api(program="P03-02")
def work_orders(ctx: PopCtx, startable: bool = False):
    s = ctx.session
    sh = _shift(s, ctx.crew_seq, clock.now())
    working = _sy.code("3501", "작업중", session=s)
    rows = []
    for r in wo_s.wo_list_for_pop(ctx.crew_seq, sh["work_date"], session=s):
        if startable and not r["start_ok"]:
            continue
        lot = prod_lot_of(r["plan_seq"], session=s)
        n_open = s.scalar(select(func.count()).select_from(PpResult).where(PpResult.wo_seq == r["wo_seq"], PpResult.status == working)) or 0
        a = r["assignees"] or []
        rows.append({**{k: v for k, v in r.items() if k != "assignees"}, "lot_no": lot["lot_no"], "lot_pending": lot["pending"],
                     "open_count": int(n_open), "assignee_rep": a[0]["worker_name"] if a else None, "assignee_others": max(0, len(a) - 1),
                     "assignees": a, "gray": r["status_name"] == "공정완료"})
    return j({"crew_seq": ctx.crew_seq, "today": sh["work_date"], "rows": rows})


@router.post("/select", summary="생산품목 선택(P03-02 [선택])")
@pop_api(program="P03-02", action="처리")
def select_wo(ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    wo_seq = body.get("wo_seq")
    if wo_seq in (None, ""):
        rs.set_term_wo(s, ctx.term_seq, None, ctx.worker_seq)
        return {"wo_seq": None}
    w = s.get(WoWorkorder, int(wo_seq))
    if w is None:
        raise NotFound("없는 작업지시입니다.")
    if w.crew_seq != ctx.crew_seq:
        raise Forbidden("다른 작업반의 작업지시입니다.")
    rs.set_term_wo(s, ctx.term_seq, w.wo_seq, ctx.worker_seq)
    rs.add_event(s, "생산품목선택", rs.actor({"src_kind": "POP", "worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq}),
                 plant_seq=w.plant_seq, crew_seq=ctx.crew_seq, wo_seq=w.wo_seq, detail=w.erp_wo_no)
    s.flush()
    return {"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no}
