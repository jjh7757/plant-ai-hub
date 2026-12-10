"""P05-03 자주·순회검사 입력 — MES 05 5.3절, 7.5·7.6절, 9.3절 `POST /api/v1/pop/qi/inspections`(작성), `POST …/inspections/{검사}/confirm`.

| 주소 (`/api/v1/pop/qi`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET inspections/form?wo=&mode=&stage=` (더함) | — | 창을 열 때 | `{wo, mode, stage, open_result, can_save, block_code, block_message, items[], weld_vt, draft, worker}` |
| `GET inspections/{검사}` (더함) | — | | `insp_get` + `logs[]` |
| `POST inspections` | 자주 `QI.SELF`(그 실적에 든 사람)·순회 `QI.INSPECT` | `{insp_seq?(고칠 때), wo_seq★, mode★(자주·순회), stage★(초물·중물·종물), items[{insp_item_seq★, result_value, item_judge, note}], gauges[{gauge_no, use_role}], remark, files[{name, data_b64}]}` | 검사 기록 행(`insp_row`) + `warnings[]` |
| `POST inspections/{검사}/confirm` | 그 기록의 입력 기능(자주 `QI.SELF`, 순회 `QI.INSPECT`, 수압 `QI.HYDRO`, 비파괴 `QI.NDE.READ`) | `{insp_seq?, …저장 본문}`(있으면 저장하고 확정) | 검사 기록 행 + `warnings[]`, `ncr_drafts[]`, `seq_no`, `open_ncr`(불합격이면 P05-07 자동 열기 맥락) |

- 자주검사는 03 `pp_require_open`의 열린 실적이 있어야 하고(없으면 409 `no_open_result`, 정지 중 409 `paused`), 로그인 작업자가 그 실적에 든 사람이어야 한다(403 `not_in_result`).
  순회검사는 실적 없이 저장한다(7.6절 "실적"). 실적이 있으면 묶는다.
- 계측기가 만료면 409 `QI_GAUGE_INVALID`(이때 `CL-BLOCKED` 알림은 남긴다 — `keep_writes`).
- 항목 하나라도 불합격으로 확정하면 응답의 `open_ncr`(03 `selected.ncr_ctx`와 같은 모양)로 화면이 P05-07을 연다(5.3절 규칙 ②).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common.errors import AppError, Conflict, Forbidden, Invalid

from ...pp import services as pp_services
from ...sy.pop_services import PopCtx, pop_api
from ...wo.models import WoWorkorder
from .. import insp_services as ins
from ..common import actor_of_pop, cd, nm
from ..models import QiInsp
from ..services import insp_get
from ._common import j, run, wo_of

router = APIRouter(prefix="/api/v1/pop/qi", tags=["pop-qi"])
PROGRAM = "P05-03"


def open_result(ctx: PopCtx, wo_seq: int, *, required: bool = True) -> dict | None:
    """03 열린 실적(`pp_require_open`). 거절은 409 `{code: no_open_result | paused}`."""
    try:
        if required:
            return pp_services.pp_require_open(wo_seq, ctx.worker_seq, ctx.term_seq, session=ctx.session)
        return pp_services.pp_open_result(wo_seq, ctx.worker_seq, ctx.term_seq, session=ctx.session) if ctx.worker_seq else None
    except pp_services.PpReject as e:
        raise Conflict(e.message or e.code, code=e.code, detail=e.detail or {}) from None


def in_result(ctx: PopCtx, result_seq: int) -> bool:
    from ...pp.models import PpResultWorker

    return ctx.session.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == result_seq, PpResultWorker.worker_seq == ctx.worker_seq,
                                                            PpResultWorker.to_at.is_(None))).first() is not None


def guarded(ctx: PopCtx, fn, *a, **kw):
    """계측기 막음(`QI_GAUGE_INVALID`)이면 `CL-BLOCKED` 알림을 남기고(keep_writes) 오류를 올린다."""
    try:
        return run(fn, *a, **kw)
    except AppError as e:
        if e.code == "QI_GAUGE_INVALID":
            ctx.keep_writes()
        raise


def insp_of(ctx: PopCtx, insp_seq: int) -> QiInsp:
    i = ins.load(insp_seq, ctx.session)
    if i.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.", detail={})
    return i


def ncr_ctx(ctx: PopCtx, i: QiInsp, targets: list[dict] | None = None) -> dict:
    """P05-07에 넘길 맥락(03 `selected.ncr_ctx`와 같은 모양, `ncr_create`의 ctx)."""
    return {"channel": "POP", "wo_seq": i.wo_seq, "result_seq": i.result_seq, "worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq,
            "targets": targets or [], "found_insp_seq": i.insp_seq, "src": "QI"}


@router.get("/inspections/form", summary="자주·순회검사 입력 창 (P05-03)")
@pop_api(program=PROGRAM)
def insp_form(ctx: PopCtx, wo: int = Query(...), mode: str = Query("자주"), stage: str = Query("종물")):
    w = wo_of(ctx, wo)
    s = ctx.session
    wo_ = s.get(WoWorkorder, w["wo_seq"])
    res, code_, msg = None, None, None
    try:
        res = open_result(ctx, wo_.wo_seq, required=mode == "자주")
    except Conflict as e:
        code_, msg = e.code, e.message
    if res is None and mode != "자주":
        res = open_result(ctx, wo_.wo_seq, required=False)
    from ...md.models import MdInspItem

    items = []
    for x in ins.default_self_items(wo_, s):
        it = s.get(MdInspItem, x["insp_item_seq"])
        items.append({**x, "insp_item_cd": it.insp_item_cd, "insp_item_name": it.insp_item_name, "judge_kind": it.judge_kind,
                      "std_value": it.std_value, "lower_limit": it.lower_limit, "upper_limit": it.upper_limit, "unit_name": it.unit_name})
    draft = s.scalars(select(QiInsp).where(QiInsp.wo_seq == wo_.wo_seq, QiInsp.mode == cd("5511", mode, s), QiInsp.stage == cd("5510", stage, s),
                                           QiInsp.status.in_([cd("5509", "작성", s), cd("5509", "정정중", s)]))
                      .order_by(QiInsp.insp_seq.desc())).first() if mode in ("자주", "순회") and stage in ins.STAGE3 else None
    func = ins.FUNC_SELF if mode == "자주" else ins.FUNC_INSPECT
    from ...sy.services import has_func

    can = bool(ctx.worker_seq) and has_func(ctx.worker_seq, func, session=s) and (mode != "자주" or (res is not None and in_result(ctx, res["result_seq"])))
    return j({"wo": w, "mode": mode, "stage": stage, "open_result": res, "can_save": can, "block_code": code_, "block_message": msg,
              "items": items, "weld_vt": ins.weld_vt_summary(wo_.wo_seq, s), "draft": insp_get(draft.insp_seq, session=s) if draft else None,
              "worker": {"worker_seq": ctx.worker_seq, "emp_no": ctx.emp_no, "name": ctx.worker_name}, "func_cd": func})


@router.get("/inspections/{insp_seq}", summary="검사 기록 한 건")
@pop_api(program=PROGRAM)
def insp_one(insp_seq: int, ctx: PopCtx):
    i = insp_of(ctx, insp_seq)
    return j({**insp_get(i.insp_seq, session=ctx.session), "logs": ins.insp_logs(i.insp_seq, session=ctx.session)})


def _save(ctx: PopCtx, body: dict) -> dict:
    s = ctx.session
    if body.get("insp_seq"):
        i = insp_of(ctx, int(body["insp_seq"]))
        wo_seq, mode = i.wo_seq, nm(i.mode, s)
    else:
        wo_seq = wo_of(ctx, body.get("wo_seq"))["wo_seq"]
        mode = str(body.get("mode") or "").strip()
        if mode not in ("자주", "순회"):
            raise Invalid("검사방식(자주·순회)을 고르십시오.", code="bad_value", detail={"field": "mode"})
    data = {k: v for k, v in body.items() if k not in ("result_seq", "inspector_seq", "insp_party", "insp_form")}
    if mode == "자주":
        r = open_result(ctx, wo_seq)
        if not in_result(ctx, r["result_seq"]):
            raise Forbidden("그 실적에 든 사람만 자주검사를 넣습니다(8.2절 QI.SELF 행 조건).", code="not_in_result", detail={})
        if not body.get("insp_seq"):
            data["result_seq"] = r["result_seq"]
    elif not body.get("insp_seq"):
        r = open_result(ctx, wo_seq, required=False)
        if r is not None and not r.get("paused"):
            data["result_seq"] = r["result_seq"]
    data["inspector_seq"] = ctx.worker_seq
    return guarded(ctx, ins.self_check_save, data, actor=actor_of_pop(ctx), session=s)


@router.post("/inspections", summary="자주·순회검사 저장(작성)")
@pop_api(program=PROGRAM, action="저장")
def save_insp(ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    return j(_save(ctx, body))


@router.post("/inspections/{insp_seq}/confirm", summary="검사 기록 확정")
@pop_api(program=PROGRAM, action="처리")
def confirm_insp(insp_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    ctx.require_worker()
    i = insp_of(ctx, insp_seq)
    s = ctx.session
    if nm(i.mode, s) in ("자주", "순회") and any(k in body for k in ("items", "gauges", "remark", "files", "stage")):
        _save(ctx, {**body, "insp_seq": i.insp_seq})
    elif nm(i.mode, s) == "자주":
        r = open_result(ctx, i.wo_seq)
        if not in_result(ctx, r["result_seq"]):
            raise Forbidden("그 실적에 든 사람만 자주검사를 확정합니다.", code="not_in_result", detail={})
    out = guarded(ctx, ins.insp_confirm, i.insp_seq, actor=actor_of_pop(ctx), judge=body.get("judge"), session=s)
    if out["judge_name"] == "불합격":
        from ..models import QiNdeJoint

        fails = [{"target_kind": "이음", "joint_seq": x.joint_seq, "target_no": x.joint_no, "defect_rev": x.repair_rev, "qty": 1}
                 for x in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq, QiNdeJoint.judge == cd("5514", "불합격", s)))]
        out["open_ncr"] = ncr_ctx(ctx, i, fails)
    else:
        out["open_ncr"] = None
    return j(out)
