"""P05-06 수압시험 패널 `QI_HYDRO`(⑥ 작업조건, 공정 P80) — MES 05 5.6절, 7.9·7.10절, 9.3절.

## 패널 객체 (`@pop_panel('QI_HYDRO', '작업조건', '05')`)

`state(ctx)`·`on_close(ctx)`·`linked_count(result_seq)` — 본문과 키는 `qi/hydro_panel.py` 머리말.

## POP 주소 (`/api/v1/pop/qi`, 9.3절 글자 그대로 + "(더함)")

| 주소 | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET hydro?wo=` | — | | `{head{wo_seq, erp_wo_no, proc_cd, item_no, item_name, unit_no, act{act_seq, act_name, hydro_factor, hold_min, points[{insp_party_name, point_kind_name, status_name, insp_no}]}}, record(hydro_view 또는 null), defaults{factor, gauge_count, range_min_pct, range_max_pct}, state, open_result, buttons}` |
| `POST hydro` | `QI.HYDRO` | `{insp_seq?, wo_seq★, mawp_mpa★, factor?, test_mpa?, test_mpa_reason?, medium★, water_temp_c★, gauges[{gauge_no, use_role}], prod_lot_no?, target_item_seq?, remark?}` | `hydro_view` + `warnings[]`(눈금 범위) |
| `POST hydro/{검사}/steps` | `QI.HYDRO` | `{at?, pressure_mpa★, gauge1_mpa?, gauge2_mpa?, note?}` | `hydro_view` + `warnings[]` |
| `POST hydro/{검사}/hold` | `QI.HYDRO` | `{action★: "start" 또는 "end", at?, drop_mpa?}` | `hydro_view` |
| `POST hydro/{검사}/leak` (더함, [누설 확인]) | `QI.HYDRO` | `{leak_yn★, leak_location?, visual_ok?, drop_mpa?}` | `hydro_view` |
| `POST hydro/{검사}/attach` (더함, [기록지 첨부]) | `QI.HYDRO` | `{files[{name, data_b64}]}` | `{attach_group_seq, count}` |
| `POST hydro/{검사}/confirm` | `QI.HYDRO` | `{judge?}`(없으면 누설 없음·육안 이상 없음 → 합격) | 검사 기록 행 + `warnings[]`, `seq_no` |

- 저장·단계·유지는 03 열린 실적이 있어야 한다(409 `no_open_result`·`paused`).
- 오류: 409 `QI_GAUGE_INVALID`(압력계 무효 — 단계 기록부터 막음)·`QI_GAUGE_COUNT`(압력계 수 부족)·`QI_HOLD_SHORT`(유지 짧음)·`QI_HOLD_OPEN`·`QI_LEAK_UNCHECKED`,
  422 `need_reason`(계산값과 다른 시험 압력)·`invalid`. [입회 기록]은 P05-08(`POST witness`, 연결 자체 기록 = `record.head.insp_seq`).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query

from plant_common import clock
from plant_common.errors import Forbidden

from ...md.models import MdItem
from ...pp.services import pop_panel
from ...sy.pop_services import PopCtx, pop_api
from ...sy.services import env, env_int, has_func
from ...wo.models import WoWorkorder
from .. import hydro_panel as pan
from .. import hydro_services as hy
from .. import insp_services as ins
from .. import point_services as ps
from ..common import actor_of_pop, claim, files_in, nm, put_files
from ._common import j, run, wo_of
from .insp import guarded, insp_of, open_result

router = APIRouter(prefix="/api/v1/pop/qi", tags=["pop-qi"])
PROGRAM = "P05-06"


@pop_panel("QI_HYDRO", "작업조건", "05")
class QiHydroPanel:
    """03 POP 틀(⑥ 자리, P80)이 부르는 패널 객체."""

    @staticmethod
    def state(ctx: dict) -> dict:
        return pan.panel_state(ctx)

    @staticmethod
    def on_close(ctx: dict) -> dict | None:
        return pan.panel_on_close(ctx)

    @staticmethod
    def linked_count(result_seq: int) -> int:
        return pan.panel_linked_count(result_seq)


def _rec_of(ctx: PopCtx, insp_seq: int):
    i = insp_of(ctx, insp_seq)
    if nm(i.insp_form, ctx.session) != "수압시험":
        raise Forbidden("수압시험 기록이 아닙니다.", detail={})
    return i


@router.get("/hydro", summary="수압시험 패널 (P05-06)")
@pop_api(program=PROGRAM)
def hydro_panel(ctx: PopCtx, wo: int = Query(...)):
    w = wo_of(ctx, wo)
    s = ctx.session
    wo_ = s.get(WoWorkorder, w["wo_seq"])
    res = open_result(ctx, wo_.wo_seq, required=False)
    act = hy.hydro_act(wo_, s)
    act_d = None
    if act is not None:
        pts = next((p["points"] for p in ps.insp_points_impl(wo_.wo_seq, s) if p["act_seq"] == act.act_seq), [])
        act_d = {"act_seq": act.act_seq, "act_name": act.act_name, "hydro_factor": act.hydro_factor, "hold_min": act.hold_min,
                 "points": [{k: p.get(k) for k in ("insp_party_name", "point_kind_name", "status_name", "insp_no")} for p in pts]}
    it = s.get(MdItem, wo_.item_seq)
    rec = hy.hydro_of_wo(wo_.wo_seq, s)
    pctx = {"plant_seq": ctx.plant_seq, "crew_seq": ctx.crew_seq, "term_seq": ctx.term_seq, "worker_seq": ctx.worker_seq, "wo": w,
            "result": res, "now": ctx.now or clock.now()}
    st = pan.panel_state(pctx, session=s)
    me = ctx.worker_seq
    can = bool(me) and has_func(me, ins.FUNC_HYDRO, session=s)
    has_res = res is not None and not res.get("paused")
    editable = rec is not None and nm(rec.status, s) in ins.EDITABLE
    buttons = {k: {"enabled": can and has_res and (editable or k == "save"), "reason": None if has_res else "작업 시작 먼저"}
               for k in ("save", "step", "hold_start", "hold_end", "leak", "attach")}
    buttons["confirm"] = {"enabled": can and editable}
    buttons["witness"] = {"visible": bool(me) and has_func(me, "QI.WITNESS.PROXY", session=s), "enabled": rec is not None, "program_id": "P05-08"}
    return j({"head": {"wo_seq": wo_.wo_seq, "erp_wo_no": wo_.erp_wo_no, "proc_cd": w.get("proc_cd"), "proc_name": w.get("proc_name"),
                       "item_no": it.item_no if it else None, "item_name": it.item_name if it else None, "unit_no": wo_.unit_no, "act": act_d},
              "record": hy.hydro_view(rec.insp_seq, session=s) if rec else None,
              "defaults": {"factor": (act.hydro_factor if act and act.hydro_factor else env("qi.hydro_factor_default", "1.5", session=s)),
                           "gauge_count": env_int("qi.hydro_gauge_count", 2, session=s),
                           "range_min_pct": env("qi.gauge_range_min_pct", "25", session=s), "range_max_pct": env("qi.gauge_range_max_pct", "67", session=s)},
              "state": st, "open_result": res, "buttons": buttons, "refresh_sec": 30})


@router.post("/hydro", summary="수압시험 저장")
@pop_api(ins.FUNC_HYDRO, program=PROGRAM, action="저장")
def save_hydro(ctx: PopCtx, body: dict = Body(...)):
    if body.get("insp_seq"):
        i = _rec_of(ctx, int(body["insp_seq"]))
        wo_seq = i.wo_seq
        data = {k: v for k, v in body.items() if k != "result_seq"}
        open_result(ctx, wo_seq)
    else:
        wo_seq = wo_of(ctx, body.get("wo_seq"))["wo_seq"]
        r = open_result(ctx, wo_seq)
        data = {**body, "result_seq": r["result_seq"], "inspector_seq": ctx.worker_seq}
    return j(guarded(ctx, hy.hydro_save, data, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/hydro/{insp_seq}/steps", summary="승압 단계 기록")
@pop_api(ins.FUNC_HYDRO, program=PROGRAM, action="저장")
def save_step(insp_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _rec_of(ctx, insp_seq)
    open_result(ctx, i.wo_seq)
    return j(guarded(ctx, hy.hydro_step, insp_seq, body, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/hydro/{insp_seq}/hold", summary="유지 시작·끝")
@pop_api(ins.FUNC_HYDRO, program=PROGRAM, action="저장")
def save_hold(insp_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _rec_of(ctx, insp_seq)
    open_result(ctx, i.wo_seq)
    return j(guarded(ctx, hy.hydro_hold, insp_seq, body, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/hydro/{insp_seq}/leak", summary="누설 확인")
@pop_api(ins.FUNC_HYDRO, program=PROGRAM, action="저장")
def save_leak(insp_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _rec_of(ctx, insp_seq)
    open_result(ctx, i.wo_seq)
    return j(run(hy.hydro_leak, insp_seq, body, actor=actor_of_pop(ctx), session=ctx.session))


@router.post("/hydro/{insp_seq}/attach", summary="기록지 첨부")
@pop_api(ins.FUNC_HYDRO, program=PROGRAM, action="저장")
def save_attach(insp_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _rec_of(ctx, insp_seq)
    s = ctx.session
    g = put_files(body.get("files"), group=i.attach_group_seq, grade=i.sec_grade, table="qi_insp", seq=i.insp_seq, s=s)
    if g and g != i.attach_group_seq:
        claim(g, "qi_insp", i.insp_seq, s)
        i.attach_group_seq = g
        s.flush()
    return j({"attach_group_seq": i.attach_group_seq, "count": files_in(i.attach_group_seq, s)})


@router.post("/hydro/{insp_seq}/confirm", summary="수압시험 확정")
@pop_api(ins.FUNC_HYDRO, program=PROGRAM, action="처리")
def confirm_hydro(insp_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    _rec_of(ctx, insp_seq)
    return j(guarded(ctx, ins.insp_confirm, insp_seq, actor=actor_of_pop(ctx), judge=body.get("judge"), session=ctx.session))
