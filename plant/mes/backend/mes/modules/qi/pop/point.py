"""P05-01 품질검사 패널 `QI_POINT` (⑦ 품질검사 자리, 모든 공정) — MES 05 5.1절, 7.10절, 9.3절 `GET /api/v1/pop/qi/point?wo=`.

## 패널 객체 (`@pop_panel('QI_POINT', '품질검사', '05')`, 03 5.2절 규약)

`state(ctx)`·`on_close(ctx)`·`linked_count(result_seq)` — 본문과 키는 `qi/panel_services.py` 머리말.

## POP 주소

| 주소 | 기능 | 응답 |
|---|---|---|
| `GET /api/v1/pop/qi/point?wo=` | — (조회, 프로그램 `P05-01`) | `panel_view`: `{head, grid, required_stages, points, items, std_docs, buttons, requests, state, now}` (`plant/mes/frontend/백엔드-약속.md` 5.1절) |

다른 공장의 작업지시는 403, 없는 작업지시는 404(`{code, message, detail}`).
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from plant_common import clock

from ...pp import services as pp_services
from ...pp.services import pop_panel
from ...sy.pop_services import PopCtx, pop_api
from .. import panel_services as pan
from ._common import j, wo_of

router = APIRouter(prefix="/api/v1/pop/qi", tags=["pop-qi"])


@pop_panel("QI_POINT", "품질검사", "05")
class QiPointPanel:
    """03 POP 틀(⑦ 자리)이 부르는 패널 객체."""

    @staticmethod
    def state(ctx: dict) -> dict:
        return pan.panel_state(ctx)

    @staticmethod
    def on_close(ctx: dict) -> dict | None:
        return pan.panel_on_close(ctx)

    @staticmethod
    def linked_count(result_seq: int) -> int:
        return pan.panel_linked_count(result_seq)


@router.get("/point", summary="품질검사 패널 (P05-01)")
@pop_api(program="P05-01")
def get_point(ctx: PopCtx, wo: int = Query(...)):
    w = wo_of(ctx, wo)
    try:
        result = pp_services.pp_open_result(w["wo_seq"], ctx.worker_seq, ctx.term_seq, session=ctx.session) if ctx.worker_seq else None
    except NotImplementedError:
        result = None
    pctx = {"plant_seq": ctx.plant_seq, "crew_seq": ctx.crew_seq, "term_seq": ctx.term_seq, "worker_seq": ctx.worker_seq, "wo": w,
            "result": result, "now": ctx.now or clock.now()}
    out = pan.panel_view(pctx, session=ctx.session)
    out["open_result"] = result
    return j(out)
