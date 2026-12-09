"""P03-07 자재투입 POP API (MES 03 5.8절, 7.16절, 9.10절). 응답의 키는 `plant/mes/frontend/백엔드-약속.md` 4절.

| 주소 (`/api/v1/pop/mt`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET inputs?wo=` | — | — | `{wo_seq, open_result, targets[], candidates[], inputs[]}` |
| `GET inputs/scan?wo=&code=` | — | QR 글 | `{kind, seq, no, src, can_input, block_code, block_message, confirmable}` (주소를 더함) |
| `POST inputs` | `MT.INPUT` | `{wo_seq, result_seq?, src: {piece_seq\\|tag_seq\\|prod_lot_seq}? \\| code?, qty?, confirm_other_wo?}` | `{input_seq, input}` |
| `POST inputs/{투입}/cancel` | `MT.INPUT` | `{reason★, confirm_token?}` (그 밖의 사람이면 반장 확인 `PP.EDIT.CREW`, ref `input:{투입}`) | `{input_seq, status_name, seq_no}` |

투입 대상 실적: `result_seq`를 주지 않으면 로그인한 작업자가 든(없으면 이 단말의) 열린 실적(03 `pp_open_result`). 정지 중이면 409 `paused`.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common.errors import Conflict, Forbidden, NotFound

from ...pp import view as pview
from ...pp.models import PpResult
from ...pp.pop._common import foreman_of, j, result_of, run
from ...pp.result_services import rows_of, work_date_now
from ...pp.services import pp_open_result
from ...sy import services as _sy
from ...sy.pop_services import PopCtx, pop_api
from ...wo.models import WoWorkorder
from .. import input_services as mi
from ..models import MtInput
from ..services import mt_input_add

router = APIRouter(prefix="/api/v1/pop/mt", tags=["pop-mt"])


def _wo(ctx: PopCtx, wo_seq: int) -> WoWorkorder:
    w = ctx.session.get(WoWorkorder, wo_seq)
    if w is None:
        raise NotFound("없는 작업지시입니다.")
    if w.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return w


def _targets(ctx: PopCtx, w: WoWorkorder) -> tuple[dict | None, list[dict]]:
    s = ctx.session
    o = pp_open_result(w.wo_seq, ctx.worker_seq, ctx.term_seq, session=s)
    wd = work_date_now(s, ctx.crew_seq)
    done = _sy.code("3501", "종료", session=s)
    closed = list(s.scalars(select(PpResult).where(PpResult.wo_seq == w.wo_seq, PpResult.status == done, PpResult.work_date == wd)
                            .order_by(PpResult.start_at.desc())))
    targets = []
    if o is not None:
        targets.append({**pview.card(s, s.get(PpResult, o["result_seq"]), worker_seq=ctx.worker_seq), "status_name": "작업중", "default": True})
    for r in closed:
        targets.append({"result_seq": r.result_seq, "result_no": r.result_no, "start_at": r.start_at, "end_at": r.end_at, "status_name": "종료",
                        "paused": False, "default": o is None and not targets})
    return o, targets


def _result_for_input(ctx: PopCtx, result_seq: int) -> PpResult:
    """본문의 실적: 이 단말 작업반의 실적이거나 로그인한 작업자가 든 열린 실적(7.16절 "실적", 8.2절). 그 밖은 403.
    열린 실적·정지 중·오늘 종료 여부는 처리(`target_result`)가 본다."""
    try:
        return result_of(ctx, result_seq)
    except Forbidden:
        r = ctx.session.get(PpResult, result_seq)
        if r is not None and r.plant_seq == ctx.plant_seq and any(row.result_seq == r.result_seq and row.worker_seq == ctx.worker_seq
                                                                  for row in rows_of(ctx.session, r.result_seq) if row.to_at is None):
            return r
        raise


@router.get("/inputs", summary="자재투입 탭")
@pop_api(program="P03-07")
def inputs(ctx: PopCtx, wo: int = Query(...)):
    w = _wo(ctx, wo)
    o, targets = _targets(ctx, w)
    return j({"wo_seq": w.wo_seq, "open_result": o, "targets": targets, "candidates": mi.candidates(w.wo_seq, session=ctx.session),
              "inputs": mi.inputs_of_wo(w.wo_seq, session=ctx.session)})


@router.get("/inputs/scan", summary="투입 QR 읽기")
@pop_api(program="P03-07")
def scan(ctx: PopCtx, wo: int = Query(...), code: str = Query(...)):
    w = _wo(ctx, wo)
    hit = mi.scan_block(code, w.wo_seq, session=ctx.session)
    if hit is None:
        raise NotFound("읽은 코드에 맞는 식별표·피스·생산 Lot이 없습니다(ERP에서 출고되지 않은 자재).")
    return j(hit)


@router.post("/inputs", summary="자재투입")
@pop_api("MT.INPUT", program="P03-07", action="저장")
def add(ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    w = _wo(ctx, int(body.get("wo_seq") or 0))
    src = body.get("src") or {}
    if not src and body.get("code"):
        hit = mi.scan_block(str(body["code"]), w.wo_seq, session=s)
        if hit is None:
            raise NotFound("읽은 코드에 맞는 식별표·피스·생산 Lot이 없습니다(ERP에서 출고되지 않은 자재).")
        src = hit["src"]
    rseq = body.get("result_seq")
    if not rseq:
        o = pp_open_result(w.wo_seq, ctx.worker_seq, ctx.term_seq, session=s)
        if o is None:
            raise Conflict("열린 작업이 없습니다. 작업을 시작하거나 오늘 종료한 실적을 고르십시오.", code="no_open_result")
        rseq = o["result_seq"]
    r = _result_for_input(ctx, int(rseq))
    if r.wo_seq != w.wo_seq:
        raise NotFound("이 작업지시의 실적이 아닙니다.")
    seq = run(mt_input_add, r.result_seq, src, body.get("qty"),
              {"worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq, "confirm_other_wo": bool(body.get("confirm_other_wo"))}, session=s)
    row = mi.input_rows(s, select(MtInput).where(MtInput.input_seq == seq))[0]
    return j({"input_seq": seq, "input": row})


@router.post("/inputs/{input_seq}/cancel", summary="투입 취소")
@pop_api("MT.INPUT", program="P03-07", action="처리")
def cancel(input_seq: int, ctx: PopCtx, body: dict = Body(...)):
    inp = ctx.session.get(MtInput, input_seq)
    if inp is None:
        raise NotFound("없는 투입입니다.")
    if inp.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    f = foreman_of(ctx, body, "PP.EDIT.CREW", f"input:{input_seq}")
    return j(run(mi.input_cancel, input_seq, body.get("reason") or "",
                 {"worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq, "foreman_worker_seq": f}, session=ctx.session))
