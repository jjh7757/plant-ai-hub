"""P05-08 입회 기록 — MES 05 5.8절, 7.4절, 9.3절 `POST /api/v1/pop/qi/witness`.

| 주소 (`/api/v1/pop/qi`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET witness/form?wo=&act=` (더함) | `QI.WITNESS.PROXY` | 창을 열 때 | `witness_form` |
| `POST witness` | `QI.WITNESS.PROXY` | `{link_insp_seq, insp_party, witness_seq | witness_name+witness_org, witness_way, witness_at, items[{insp_item_seq, item_judge, note}], opinion, condition, files[{name, data_b64}] | attach_group_seq, confirm, notice_seq?}` | `{notice_seq, run_seq, run_status_name, insp_seq, insp_no, insp_status, confirmed, warnings[]}` |

대리 기록자 = 로그인 작업자. 서명본은 POP 촬영(01 첨부 출처 `POP촬영`). 입회확인 검사 기록은 검사 기록 에이전트의 훅(`register_witness_confirm`)이 만든다 —
훅이 없으면 입회 기록만 남기고 `warnings`에 적는다. 오류: 422 `need_link`·`bad_link`·`need_signed_copy`·`invalid`, 409 `self_not_confirmed`·`no_request`·`no_run`·`bad_state`.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query

from plant_common.errors import Forbidden

from ...sy.pop_services import PopCtx, pop_api
from .. import request_services as rs
from ..common import actor_of_pop
from ..models import QiInsp
from ._common import j, run, wo_of

router = APIRouter(prefix="/api/v1/pop/qi", tags=["pop-qi"])
PROGRAM = "P05-08"


@router.get("/witness/form", summary="입회 기록 창 (P05-08)")
@pop_api("QI.WITNESS.PROXY", program=PROGRAM)
def witness_form(ctx: PopCtx, wo: int = Query(...), act: int | None = Query(None)):
    w = wo_of(ctx, wo)
    return j(rs.witness_form(w["wo_seq"], act, session=ctx.session))


@router.post("/witness", summary="입회 기록(대리)")
@pop_api("QI.WITNESS.PROXY", program=PROGRAM, action="저장")
def save_witness(ctx: PopCtx, body: dict = Body(...)):
    me = ctx.session.get(QiInsp, int(body["link_insp_seq"])) if body.get("link_insp_seq") else None
    if me is not None and me.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.", detail={})
    return j(run(rs.witness_save, body, actor=actor_of_pop(ctx), session=ctx.session))
