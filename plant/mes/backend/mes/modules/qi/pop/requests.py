"""P05-02 검사 요청 — MES 05 5.2절, 7.3절, 9.3절 `POST /api/v1/pop/qi/requests`, `POST …/requests/{요청}/accept`.

| 주소 (`/api/v1/pop/qi`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET requests/form?wo=&call=` (더함) | — | 창을 열 때 | `req_form` |
| `GET requests?wo=` (더함) | — | | `{rows: [요청 행]}` 이 작업지시·다음 공정 작업지시의 요청(최근 순) |
| `POST requests` | `QI.REQ` | `{wo_seq, act_seq, target_kind, joints[], want_at, note, call_seq, files[{name, data_b64}]}` | `{req_seq, req_no, status_name, wo_seq, warnings[]}` |
| `POST requests/{요청}/accept` | `QI.REQ.ACCEPT` | `{}` | `{req_seq, req_no, status_name, notices[], overdue}` |
| `POST requests/{요청}/cancel` (더함) | `QI.REQ` | `{}` | `{req_seq, req_no, status_name}` |
| `POST requests/{요청}/reject` (더함) | `QI.REQ.ACCEPT` | `{reason}` | `{req_seq, req_no, status_name}` |

오류 본문은 `{code, message, detail}`: 409 `itp_not_confirmed`·`duplicate`(`detail.req_no`)·`bad_state`, 403 `forbidden`·`other_crew`·`not_requester`,
422 `invalid`(`errors[]`)·`need_reason`, 404 `not_found`.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common.errors import Forbidden

from ...sy.pop_services import PopCtx, pop_api
from .. import request_services as rs
from ..common import actor_of_pop
from ..models import QiReq
from ._common import j, run, wo_of

router = APIRouter(prefix="/api/v1/pop/qi", tags=["pop-qi"])
PROGRAM = "P05-02"


def _req_of(ctx: PopCtx, req_seq: int) -> QiReq:
    rq = rs._req(req_seq, ctx.session)
    if rq.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.", detail={})
    return rq


@router.get("/requests/form", summary="검사 요청 창 (P05-02)")
@pop_api(program=PROGRAM)
def request_form(ctx: PopCtx, wo: int = Query(...), call: int | None = Query(None)):
    w = wo_of(ctx, wo)
    return j(rs.req_form(w["wo_seq"], call_seq=call, session=ctx.session))


@router.get("/requests", summary="작업지시의 검사 요청")
@pop_api(program=PROGRAM)
def list_requests(ctx: PopCtx, wo: int = Query(...)):
    w = wo_of(ctx, wo)
    from ...wo.models import WoWorkorder

    wos = {w["wo_seq"]} | {a["wo_seq"] for a in rs.requestable_acts(ctx.session.get(WoWorkorder, w["wo_seq"]), ctx.session)}
    rows = [rs.req_row(r, ctx.session) for r in ctx.session.scalars(select(QiReq).where(QiReq.wo_seq.in_(wos)).order_by(QiReq.req_seq.desc()).limit(50))]
    return j({"rows": rows})


@router.post("/requests", summary="검사 요청")
@pop_api("QI.REQ", program=PROGRAM, action="저장")
def create_request(ctx: PopCtx, body: dict = Body(...)):
    wo_of(ctx, body.get("wo_seq"))
    return j(run(rs.req_create, body, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/requests/{req_seq}/accept", summary="검사 요청 접수")
@pop_api("QI.REQ.ACCEPT", program=PROGRAM, action="처리")
def accept_request(req_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    _req_of(ctx, req_seq)
    return j(run(rs.req_accept, req_seq, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/requests/{req_seq}/cancel", summary="검사 요청 취소")
@pop_api("QI.REQ", program=PROGRAM, action="처리")
def cancel_request(req_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    _req_of(ctx, req_seq)
    return j(run(rs.req_cancel, req_seq, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/requests/{req_seq}/reject", summary="검사 요청 반려")
@pop_api("QI.REQ.ACCEPT", program=PROGRAM, action="처리")
def reject_request(req_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    _req_of(ctx, req_seq)
    return j(run(rs.req_reject, req_seq, body.get("reason") or "", actor=actor_of_pop(ctx), session=ctx.session))
