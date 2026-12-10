"""P03-05 관리자호출 POP API (MES 03 5.6절, 7.11절, 9.10절). 응답의 키는 `백엔드-약속.md` 4절.

| 주소 (`/api/v1/pop/pp`) | 기능 | 화면 |
|---|---|---|
| `GET calls` | — | 내 단말의 열린 호출(`mine`) + 내가 받는 열린 호출(`answer`, 받는 사람일 때만) + 호출구분·사유 목록 |
| `POST calls` | `PP.CALL` | [호출] `{call_kind, call_reason, memo?, wo_seq?}` |
| `POST calls/{호출}/receive` | `PP.CALL.RESPOND` | [접수] |
| `POST calls/{호출}/done` | `PP.CALL.RESPOND` | [조치완료] `{action_note★}` |
| `POST calls/{호출}/cancel` | `PP.CALL` | [취소](호출한 사람·그 작업반 반장) |
"""

from __future__ import annotations

from fastapi import APIRouter, Body

from plant_common.errors import Forbidden, NotFound

from ...sy import services as _sy
from ...sy.pop_services import PopCtx, pop_api
from .. import call_services as cs
from ..models import PpCall
from ._common import j, pctx, run

router = APIRouter(prefix="/api/v1/pop/pp", tags=["pop-pp"])


def _call(ctx: PopCtx, call_seq: int) -> PpCall:
    c = ctx.session.get(PpCall, call_seq)
    if c is None:
        raise NotFound("없는 호출입니다.")
    if c.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return c


@router.get("/calls", summary="관리자호출 목록")
@pop_api(program="P03-05")
def calls(ctx: PopCtx):
    s = ctx.session
    reasons = [{"code": r["code"], "name": r["name"], "call_kind": r.get("attr1"), "call_kind_name": _sy.code_name(r.get("attr1"), session=s)}
               for r in _sy.code_list("3506", session=s)]
    kinds = [{"code": r["code"], "name": r["name"]} for r in _sy.code_list("3505", session=s)]
    return j({"mine": cs.calls_of_term(ctx.term_seq, session=s),
              "answer": cs.calls_to_answer(ctx.worker_seq, ctx.plant_seq, session=s) if ctx.worker_seq else [],
              "kinds": kinds, "reasons": reasons})


@router.post("/calls", summary="관리자호출")
@pop_api("PP.CALL", program="P03-05", action="저장")
def call_create(ctx: PopCtx, body: dict = Body(...)):
    return j(run(cs.call_create, pctx(ctx), body, session=ctx.session))


@router.post("/calls/{call_seq}/receive", summary="호출 접수")
@pop_api("PP.CALL.RESPOND", program="P03-05", action="처리")
def call_receive(call_seq: int, ctx: PopCtx):
    _call(ctx, call_seq)
    return j(run(cs.call_receive, call_seq, ctx.require_worker(), ctx=pctx(ctx), session=ctx.session))


@router.post("/calls/{call_seq}/done", summary="호출 조치완료")
@pop_api("PP.CALL.RESPOND", program="P03-05", action="처리")
def call_done(call_seq: int, ctx: PopCtx, body: dict = Body(...)):
    _call(ctx, call_seq)
    return j(run(cs.call_done, call_seq, ctx.require_worker(), body.get("action_note") or "", ctx=pctx(ctx), session=ctx.session))


@router.post("/calls/{call_seq}/cancel", summary="호출 취소")
@pop_api("PP.CALL", program="P03-05", action="처리")
def call_cancel(call_seq: int, ctx: PopCtx):
    _call(ctx, call_seq)
    return j(run(cs.call_cancel, call_seq, ctx.require_worker(), ctx=pctx(ctx), session=ctx.session))
