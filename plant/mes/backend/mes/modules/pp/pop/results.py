"""P03-03 작업자·P03-04 작업정지·P03-06 실적등록·P03-08 작업이력·P03-11 정정·취소 POP API (MES 03 5.4~5.9·5.12절, 9.10절).
응답의 키는 `plant/mes/frontend/백엔드-약속.md` 4절. 오류 본문은 `{code, message, detail}`(코드는 `_common.py` 머리말).

| 주소 (`/api/v1/pop/pp`) | 기능 | 화면 |
|---|---|---|
| `POST results/start` | `PP.WORK` | P03-06 [시작] |
| `POST results/{실적}/close` | `PP.WORK` (공정완료를 켜면 서버가 `PP.PROC_DONE`도 본다) | P03-06 [종료] |
| `POST results/{실적}/start-cancel` | `PP.WORK` (30분 밖·남의 실적은 반장 확인 `PP.EDIT.CREW`) | P03-06 [시작취소] |
| `POST results/{실적}/edit` | `PP.EDIT.SELF` (확인 뒤·기간 지남·남의 실적은 반장 확인) | P03-11 [정정 저장] |
| `POST results/{실적}/cancel` | `PP.EDIT.SELF` (반장이 아니면 반장 확인) | P03-11 [실적 취소] |
| `POST results/{실적}/confirm` | `PP.CONFIRM` | P03-08 [반장 확인] |
| `GET results/{실적}` | — | P03-11 위·P03-08 [자세히] (주소를 더함) |
| `GET·POST results/{실적}/workers` | — / `PP.WORK` | P03-03 |
| `GET worker-candidates?wo=` | — | P03-03 시작 전 준비 목록의 후보(주소를 더함) |
| `POST results/{실적}/stops`, `POST stops/{정지}/end` | `PP.WORK` | P03-04 |
| `GET history?scope=&wo=` | — | P03-08 |
| `GET proc-done-check?wo=&result=` | — | P03-06 종료 확인 창 |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid, NotFound

from ...md.models import MdWorker
from ...md.services import crew_members, worker_active
from ...sy import services as _sy
from ...sy.pop_services import PopCtx, pop_api
from ...wo import services as wo_s
from ...wo.models import WoWorkorder
from .. import result_services as rs
from .. import services as pps
from .. import view
from ..models import PpEvent, PpResult, PpStop
from ._common import foreman_of, j, pctx, result_of, run, welder_info

router = APIRouter(prefix="/api/v1/pop/pp", tags=["pop-pp"])


def _wo_of(ctx: PopCtx, wo_seq: int) -> WoWorkorder:
    w = ctx.session.get(WoWorkorder, wo_seq)
    if w is None:
        raise NotFound("없는 작업지시입니다.")
    if w.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return w


# ---------------------------------------------------------------- 시작·종료·시작취소 (P03-06)


@router.post("/results/start", summary="실적 시작")
@pop_api("PP.WORK", program="P03-06", action="저장")
def start(ctx: PopCtx, body: dict = Body(...)):
    _wo_of(ctx, int(body.get("wo_seq") or 0))
    data = {k: body.get(k) for k in ("wo_seq", "workers", "rep_worker_seq", "prod_lot_seq", "confirm_overtime", "confirm_move")}
    out = run(pps.pp_save_result, "시작", pctx(ctx), data, session=ctx.session)
    r = ctx.session.get(PpResult, out["result_seq"])
    return j({**out, "result": view.card(ctx.session, r, worker_seq=ctx.worker_seq)})


@router.post("/results/{result_seq}/close", summary="실적 종료")
@pop_api("PP.WORK", program="P03-06", action="저장")
def close(result_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    result_of(ctx, result_seq)
    data = {k: body.get(k) for k in ("end_at", "good_qty", "bad_qty", "defect_type_seq", "defect_type_cd", "is_proc_done", "remark") if k in body}
    if "worked_break" in body:
        data["worked_break"] = body["worked_break"]
    out = run(pps.pp_save_result, "종료", pctx(ctx), {"result_seq": result_seq, **data}, session=ctx.session)
    return j({**out, "result": view.result_row(ctx.session, ctx.session.get(PpResult, result_seq))})


@router.post("/results/{result_seq}/start-cancel", summary="시작취소")
@pop_api("PP.WORK", program="P03-06", action="삭제")
def start_cancel(result_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    result_of(ctx, result_seq)
    f = foreman_of(ctx, body, "PP.EDIT.CREW", f"result:{result_seq}")
    out = run(pps.pp_save_result, "시작취소", pctx(ctx, confirm_worker_seq=f), {"result_seq": result_seq, "reason": body.get("reason")},
              session=ctx.session)
    return j(out)


# ---------------------------------------------------------------- 정정·취소 (P03-11), 반장 확인 (P03-08)


@router.get("/results/{result_seq}", summary="실적 자세히")
@pop_api(program="P03-11")
def detail(result_seq: int, ctx: PopCtx):
    r = result_of(ctx, result_seq, write=False)
    return j(view.result_detail(ctx.session, r))


@router.post("/results/{result_seq}/edit", summary="실적 정정")
@pop_api("PP.EDIT.SELF", program="P03-11", action="저장")
def edit(result_seq: int, ctx: PopCtx, body: dict = Body(...)):
    result_of(ctx, result_seq)
    f = foreman_of(ctx, body, "PP.EDIT.CREW", f"result:{result_seq}")
    keys = ("start_at", "end_at", "worked_break", "workers", "stops", "good_qty", "bad_qty", "defect_type_seq", "defect_type_cd", "is_proc_done",
            "remark", "reason")
    data = {k: body[k] for k in keys if k in body}
    out = run(pps.pp_save_result, "정정", pctx(ctx, confirm_worker_seq=f), {"result_seq": result_seq, **data}, session=ctx.session)
    return j({**out, "result": view.result_row(ctx.session, ctx.session.get(PpResult, result_seq))})


@router.post("/results/{result_seq}/cancel", summary="실적 취소")
@pop_api("PP.EDIT.SELF", program="P03-11", action="삭제")
def cancel(result_seq: int, ctx: PopCtx, body: dict = Body(...)):
    result_of(ctx, result_seq)
    f = foreman_of(ctx, body, "PP.EDIT.CREW", f"result:{result_seq}")
    out = run(pps.pp_save_result, "취소", pctx(ctx, confirm_worker_seq=f), {"result_seq": result_seq, "reason": body.get("reason")},
              session=ctx.session)
    return j(out)


@router.post("/results/{result_seq}/confirm", summary="반장 확인")
@pop_api("PP.CONFIRM", program="P03-08", action="처리")
def confirm(result_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    result_of(ctx, result_seq)
    seqs = [int(x) for x in (body.get("result_seqs") or [])] or [result_seq]
    for x in seqs:
        result_of(ctx, x)
    out = run(rs.confirm_results, seqs, pctx(ctx), undo=bool(body.get("undo")), session=ctx.session)
    return j(out)


# ---------------------------------------------------------------- 작업자 (P03-03)


def _candidates(ctx: PopCtx, wo_seq: int) -> list[dict]:
    """추가 후보: 배정 인원 먼저, 그 밖은 작업반 명단(7.3절). 각 행에 지금 든 다른 열린 실적을 싣는다."""
    s = ctx.session
    wd = rs.work_date_now(s, ctx.crew_seq)
    out, seen = [], set()
    for a in wo_s.wo_assignees(wo_seq, session=s):
        if a["worker_seq"] in seen:
            continue
        seen.add(a["worker_seq"])
        out.append({"source": "배정", "worker_seq": a["worker_seq"], "emp_no": a["emp_no"], "worker_name": a["worker_name"],
                    "role_name": a["role_name"], "check_result_name": a["check_result_name"]})
    for m in crew_members(ctx.crew_seq, wd, session=s):
        if m["worker_seq"] in seen:
            continue
        w = s.get(MdWorker, m["worker_seq"])
        if w is None or not w.pop_yn or not worker_active(w.worker_seq, wd, session=s):
            continue
        seen.add(w.worker_seq)
        out.append({"source": "명단", "worker_seq": w.worker_seq, "emp_no": w.emp_no, "worker_name": w.worker_name, "role_name": None,
                    "check_result_name": None})
    for c in out:
        c.update(welder_info(c["worker_seq"], s))  # 용접사면 stamp_no·quals(P03-03 5.4절)
        busy = rs.open_rows_of_worker(s, c["worker_seq"])
        c["busy"] = [{"result_seq": r.result_seq, "result_no": r.result_no, "term_no": rs.term_no(s, r.term_seq), "wo_seq": r.wo_seq} for _x, r in busy]
    return out


@router.get("/worker-candidates", summary="작업자 후보(시작 전 준비 목록)")
@pop_api(program="P03-03")
def worker_candidates(ctx: PopCtx, wo: int = Query(...)):
    _wo_of(ctx, wo)
    return j({"wo_seq": wo, "candidates": _candidates(ctx, wo)})


@router.get("/results/{result_seq}/workers", summary="실적 작업자")
@pop_api(program="P03-03")
def workers(result_seq: int, ctx: PopCtx):
    r = result_of(ctx, result_seq, write=False)
    return j({"result_seq": r.result_seq, "result_no": r.result_no, "status_name": _sy.code_name(r.status, session=ctx.session),
              "rows": [{**w, **welder_info(w["worker_seq"], ctx.session)} for w in view.worker_rows(ctx.session, r)], "candidates": _candidates(ctx, r.wo_seq)})


@router.post("/results/{result_seq}/workers", summary="작업자 추가·빼기·대표 지정")
@pop_api("PP.WORK", program="P03-03", action="저장")
def workers_post(result_seq: int, ctx: PopCtx, body: dict = Body(...)):
    r = result_of(ctx, result_seq)
    act = (body.get("action") or "add").strip()
    who = body.get("worker_seq") or body.get("emp_no")
    if who in (None, ""):
        raise Invalid("작업자를 고르십시오.", code="bad_value")
    if act == "add":
        out = run(rs.worker_add, r.result_seq, who, pctx(ctx), role=body.get("role"), confirm_move=bool(body.get("confirm_move")),
                  session=ctx.session)
    elif act == "remove":
        w = run(rs.resolve_worker, ctx.session, who)
        out = run(rs.worker_remove, r.result_seq, w.worker_seq, pctx(ctx), reason=body.get("reason"), session=ctx.session)
    elif act == "rep":
        w = run(rs.resolve_worker, ctx.session, who)
        out = run(rs.worker_set_rep, r.result_seq, w.worker_seq, pctx(ctx), session=ctx.session)
    else:
        raise Invalid("action은 add·remove·rep 중 하나입니다.", code="bad_value")
    return j({**out, "rows": view.worker_rows(ctx.session, r)})


# ---------------------------------------------------------------- 작업정지 (P03-04)


@router.post("/results/{result_seq}/stops", summary="작업정지 시작")
@pop_api("PP.WORK", program="P03-04", action="저장")
def stop_start(result_seq: int, ctx: PopCtx, body: dict = Body(...)):
    result_of(ctx, result_seq)
    return j(run(rs.stop_start, result_seq, body.get("stop_reason"), pctx(ctx), memo=body.get("memo"), session=ctx.session))


@router.post("/stops/{stop_seq}/end", summary="작업정지 해제")
@pop_api("PP.WORK", program="P03-04", action="저장")
def stop_end(stop_seq: int, ctx: PopCtx):
    p = ctx.session.get(PpStop, stop_seq)
    if p is None:
        raise NotFound("없는 정지입니다.")
    result_of(ctx, p.result_seq)
    return j(run(rs.stop_end, stop_seq, pctx(ctx), session=ctx.session))


# ---------------------------------------------------------------- 작업이력 (P03-08), 공정완료 판정


@router.get("/history", summary="작업이력")
@pop_api(program="P03-08")
def history(ctx: PopCtx, scope: str = "wo", wo: int | None = None):
    """`scope` = `wo`(이 작업지시, 기본)·`crew`(오늘 작업반)·`mine`(내 실적). 기간은 오늘 근무일(야간은 시작한 날)."""
    s = ctx.session
    wd = rs.work_date_now(s, ctx.crew_seq)
    q = select(PpResult).where(PpResult.crew_seq == ctx.crew_seq)
    if scope == "wo":
        if wo is None:
            return j({"scope": scope, "work_date": wd, "results": [], "events": []})
        _wo_of(ctx, wo)
        q = select(PpResult).where(PpResult.wo_seq == wo, PpResult.work_date == wd)
    else:
        q = q.where(PpResult.work_date == wd)
    results = list(s.scalars(q.order_by(PpResult.start_at)))
    if scope == "mine":
        results = [r for r in results if any(x.worker_seq == ctx.worker_seq for x in rs.rows_of(s, r.result_seq))]
    start, end = view.day_bounds(wd)
    eq = select(PpEvent).where(PpEvent.occurred_at >= start, PpEvent.occurred_at < end)
    if scope == "wo":
        eq = eq.where(PpEvent.wo_seq == wo)
    else:
        eq = eq.where(PpEvent.crew_seq == ctx.crew_seq)
    events = list(s.scalars(eq.order_by(PpEvent.occurred_at, PpEvent.event_seq)))
    if scope == "mine":
        mine_seqs = {r.result_seq for r in results}
        events = [e for e in events if e.worker_seq == ctx.worker_seq or e.result_seq in mine_seqs]
    is_leader = rs.crew_leader_seq(s, ctx.crew_seq) == ctx.worker_seq and _sy.has_func(ctx.worker_seq, "PP.CONFIRM", session=s)
    rows = []
    for r in results:
        row = view.result_row(s, r)
        row["row_kind"] = "실적"
        rows.append(row)
    return j({"scope": scope, "work_date": wd, "can_confirm": bool(is_leader), "results": rows,
              "events": [view.event_row(s, e) for e in events]})


@router.get("/proc-done-check", summary="공정완료 판정(종료 확인 창)")
@pop_api(program="P03-06")
def proc_done_check(ctx: PopCtx, wo: int = Query(...), result: int | None = None, good_qty: str | None = None, bad_qty: str | None = None,
                    defect_type_cd: str | None = None):
    s = ctx.session
    _wo_of(ctx, wo)
    r = result_of(ctx, result, write=False) if result else None
    qty = {}
    if good_qty not in (None, ""):
        qty["good_qty"] = good_qty
    if bad_qty not in (None, ""):
        qty["bad_qty"] = bad_qty
    if defect_type_cd:
        qty["defect_type_seq"] = run(rs._defect, s, {"defect_type_cd": defect_type_cd})
    chk = run(rs.pp_can_proc_done, wo, result, pctx(ctx), qty=qty or None, session=s)
    calc = None
    if r is not None and r.status == _sy.code("3501", "작업중", session=s):
        now = clock.now()
        c = rs.compute(s, r, now, save=False)
        calc = {"start_at": r.start_at, "end_at": now, "break_min": c["break_min"], "stop_min": c["stop_min"], "work_min": c["work_min"],
                "worker_cnt": c["worker_cnt"], "labor_hr": c["labor_hr"],
                "persons": [{"worker_seq": k, "worker_name": rs.worker_name(s, k), "work_min": v, "labor_hr": rs.q5(rs.Decimal(v) / 60)}
                            for k, v in c["persons"].items()],
                "lot_no": r.lot_no, "output_kind_name": rs.output_kind(s, r.crew_seq), "worked_break": bool(r.worked_break),
                "close_back_min": rs.CLOSE_BACK_MIN}
    return j({**chk, "calc": calc})
