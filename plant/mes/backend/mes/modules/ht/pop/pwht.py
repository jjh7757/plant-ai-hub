"""P04-07 PWHT 패널 `HT_PWHT`와 POP API (MES 04 5.7절, 7.13·7.14절, 9.2절 `/api/v1/pop/ht/…`).

## 패널 객체 (`@pop_panel('HT_PWHT', '작업조건', '04')`, 03 5.2절 규약)

| 처리 | 입력 → 출력 |
|---|---|
| `state(ctx)` | `ctx` = {plant_seq, crew_seq, term_seq, worker_seq, wo(`wo_get`), result(열린 실적), now …} → {`can_save`, `can_proc_done`, `block_codes[]`(`HT_NO_CHARGE`·`HT_JUDGE_PENDING`·`HT_GAUGE_INVALID`), `messages[]`, `progress`{done,total,"출로"}, `pending_input`(거짓), `selection`{targets[{target_kind "차지", target_no, charge_no, erp_wo_no …}], insp_seq None} 또는 None} + 더한 키 `charge`(고른 차지 전부)·`charges`(이 작업지시가 실린 차지, 최근 순)·`gauges_ok`·`proc_done_message` |
| `on_close(ctx)` | 장입만 하고 가열 시작이 없으면 경고(`{"block": False, "warnings": ["가열 시작 미기록"]}`). 공정완료를 켜는 실적(`ctx["proc_done"]` 또는 `ctx["result"]["is_proc_done"]`)인데 차지가 `합격`이 아니면 `{"block": True, "messages": [...]}` |
| `linked_count(result_seq)` | 그 실적의 장입·출로 행 수 + 그 실적의 차지 기록 수 |

본문은 `ht/charge_services.py`의 `panel_state`·`panel_on_close`·`panel_linked_count`다.

## POP 주소 (`/api/v1/pop/ht`)

| 주소 | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET panel?wo=&charge=` | — (조회) | `wo` = 작업지시 키, `charge` = 고른 차지(없으면 열린 최근 차지) | 패널 `state` 그대로(`charge`·`charges` 포함) |
| `GET charges/{차지}` | — | | 차지 한 건 전부(`charge_view`) |
| `POST charges/{차지}/items/{행}/load` | `HT.LOAD` | `{position?, load_temp_c}` | `{ci_seq, status_name, load_over, message}` |
| `POST charges/{차지}/heat-start` | `HT.LOAD` | `{wo_seq?}` | `{status_name, heat_start_at, message}` |
| `POST charges/{차지}/items/{행}/unload` | `HT.LOAD` | `{unload_temp_c}` | `{ci_seq, status_name, unload_over, message}` |
| `POST charges/{차지}/attach` | `HT.LOAD` | `{files: [{name, data_b64}]}` (사진 base64) | `{attach_group_seq, count, message}` |

- 장입·가열 시작·출로는 그 작업지시의 **열린 실적**에 묶인다(03 5.2절): 없으면 409 `no_open_result`, 정지 중이면 409 `paused`.
- 교정 만료 계측기로 장입하면 409 `HT_GAUGE_INVALID`(`ht.gauge_check`)이고 `HT-GAUGE-INVALID` 알림이 남는다(오류인데도 그 쓰기는 커밋).
- 다른 공장 단말의 차지는 403. 차지 만들기·열전대·차트 판독·판정은 04-14(관리 화면)에서 한다(5.7절 "차지가 없을 때" 안내).
- 오류 본문은 `{code, message}`: `no_open_result`·`paused`·`already_loaded`·`already_unloaded`·`not_loaded`·`not_all_loaded`·`tc_short`·`bad_state`·`ht_locked`(409),
  `missing_field`·`invalid_field`(422).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query

from plant_common import clock
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen.values import to_json_value

from ...sy.pop_services import PopCtx, pop_api
from ...pp import services as pp_services
from ...pp.services import pop_panel
from ...wo.services import wo_get
from .. import charge_services as cs
from ..models import HtCharge, HtChargeItem

router = APIRouter(prefix="/api/v1/pop/ht", tags=["pop-ht"])

PROGRAM = "P04-07"


@pop_panel("HT_PWHT", "작업조건", "04")
class PwhtPanel:
    """03 POP 틀(P60 ⑥ 자리)이 부르는 패널 객체."""

    @staticmethod
    def state(ctx: dict) -> dict:
        return cs.panel_state(ctx)

    @staticmethod
    def on_close(ctx: dict) -> dict | None:
        return cs.panel_on_close(ctx)

    @staticmethod
    def linked_count(result_seq: int) -> int:
        return cs.panel_linked_count(result_seq)


def _charge(ctx: PopCtx, charge_seq: int) -> HtCharge:
    ch = ctx.session.get(HtCharge, charge_seq)
    if ch is None:
        raise NotFound("차지가 없습니다.")
    if ch.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return ch


def _item(ctx: PopCtx, charge_seq: int, ci_seq: int) -> HtChargeItem:
    ch = _charge(ctx, charge_seq)
    it = ctx.session.get(HtChargeItem, ci_seq)
    if it is None or it.charge_seq != ch.charge_seq:
        raise NotFound("이 차지의 장입 행이 아닙니다.")
    return it


@router.get("/panel", summary="PWHT 패널 상태")
@pop_api(program=PROGRAM)
def get_panel(ctx: PopCtx, wo: int = Query(...), charge: int | None = Query(None)):
    s = ctx.session
    w = wo_get(wo, session=s)
    if w is None:
        raise NotFound("작업지시가 없습니다.")
    if w["plant_seq"] != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    try:
        result = pp_services.pp_open_result(w["wo_seq"], ctx.worker_seq, ctx.term_seq, session=s) if ctx.worker_seq else None
    except NotImplementedError:
        result = None
    pctx = {"plant_seq": ctx.plant_seq, "crew_seq": ctx.crew_seq, "term_seq": ctx.term_seq, "worker_seq": ctx.worker_seq, "wo": w,
            "result": result, "now": ctx.now or clock.now()}
    return to_json_value(cs.panel_state(pctx, session=s, charge_seq=charge))


@router.get("/charges/{charge_seq}", summary="차지 한 건")
@pop_api(program=PROGRAM)
def get_charge(charge_seq: int, ctx: PopCtx):
    return to_json_value(cs.charge_view(_charge(ctx, charge_seq), session=ctx.session))


@router.post("/charges/{charge_seq}/items/{ci_seq}/load", summary="장입")
@pop_api(cs.FN_LOAD, program=PROGRAM, action="저장")
def load_item(charge_seq: int, ci_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    it = _item(ctx, charge_seq, ci_seq)
    try:
        return to_json_value(cs.charge_load(it.ci_seq, position=body.get("position"), load_temp_c=body.get("load_temp_c"),
                                            worker_seq=ctx.require_worker(), term_seq=ctx.term_seq, crew_seq=ctx.crew_seq, now=ctx.now,
                                            session=ctx.session))
    except cs.HtGaugeBlocked:
        ctx.keep_writes()  # 막았다는 알림(HT-GAUGE-INVALID)은 남긴다
        raise


@router.post("/charges/{charge_seq}/heat-start", summary="가열 시작")
@pop_api(cs.FN_LOAD, program=PROGRAM, action="저장")
def heat_start(charge_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    ch = _charge(ctx, charge_seq)
    wo = body.get("wo_seq")
    return to_json_value(cs.charge_heat_start(ch.charge_seq, wo_seq=int(wo) if wo else None, worker_seq=ctx.require_worker(),
                                              term_seq=ctx.term_seq, now=ctx.now, session=ctx.session))


@router.post("/charges/{charge_seq}/items/{ci_seq}/unload", summary="출로")
@pop_api(cs.FN_LOAD, program=PROGRAM, action="저장")
def unload_item(charge_seq: int, ci_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    it = _item(ctx, charge_seq, ci_seq)
    return to_json_value(cs.charge_unload(it.ci_seq, unload_temp_c=body.get("unload_temp_c"), worker_seq=ctx.require_worker(),
                                          term_seq=ctx.term_seq, now=ctx.now, session=ctx.session))


@router.post("/charges/{charge_seq}/attach", summary="차트 첨부")
@pop_api(cs.FN_LOAD, program=PROGRAM, action="저장")
def attach_chart(charge_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    ch = _charge(ctx, charge_seq)
    files = body.get("files")
    if files is None and body.get("data_b64"):
        files = [{"name": body.get("name"), "data_b64": body["data_b64"]}]
    if not isinstance(files, list):
        raise Invalid("올릴 파일이 없습니다.", code="missing_field")
    return to_json_value(cs.charge_attach_files(ch.charge_seq, files, worker_seq=ctx.require_worker(), term_seq=ctx.term_seq, now=ctx.now,
                                                session=ctx.session))
