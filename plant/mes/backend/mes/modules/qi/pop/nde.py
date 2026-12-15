"""P05-04 비파괴검사 패널 `QI_NDE`(⑥ 작업조건, 공정 P70)·P05-05 이음 판독 — MES 05 5.4·5.5절, 7.7·7.8·7.10절, 9.3절.

## 패널 객체 (`@pop_panel('QI_NDE', '작업조건', '05')`)

`state(ctx)`·`on_close(ctx)`·`linked_count(result_seq)` — 본문과 키는 `qi/nde_panel.py` 머리말.

## POP 주소 (`/api/v1/pop/qi`, 9.3절 글자 그대로 + "(더함)")

| 주소 | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET nde?wo=&batch=&joints=` | — | `batch` = 고른 묶음, `joints` = 고른 이음 키(쉼표) | `{head, methods[], targets[], batches[], batch, state, open_result, std_docs[], buttons, refresh_sec}` |
| `POST nde/batches` | `QI.NDE.READ` 또는 `QI.NDE.SHOOT` | `{wo_seq★, insp_item_seq★, joints[{joint_seq, repair_rev?}] 또는 all: true, req_seq?, std_doc_rev_seq?, std_text?, technique?, gauge_no?, media_kind?, extent_pct?, shoot_cust_seq?}` | 묶음(`nde_batch_view`: `{head, joints[]}`) + `warnings[]` |
| `GET nde/batches/{검사}` (더함) | — | | 묶음 |
| `POST nde/batches/{검사}/shots` | `QI.NDE.SHOOT` | `{rows[{joint_seq, repair_rev?, media_no★, media_cnt?, shot_at?, files[{name, data_b64}]}]}` | 묶음 + `warnings[]` |
| `POST nde/batches/{검사}/reads` | `QI.NDE.READ` | `{rows[{joint_seq, repair_rev?, judge★, defect_type_seq | defect_type_cd, ind_location, ind_size_mm, ind_cnt, note}]}` | 묶음 |
| `POST nde/batches/{검사}/confirm` | `QI.NDE.READ` | `{}` | 검사 기록 행 + `warnings[]`, `ncr_drafts[]`, `seq_no`, `open_ncr`(불합격 이음 → P05-07 맥락) |
| `GET nde/joints/{이음}?batch=` (더함, P05-05) | — | | `{joint(04 joint_get), row(그 묶음의 이음 행), images[{serl, file_name, url}], prev[](앞 차수 결과), reader{ok, level_name, cert_no, valid_to, eye_next_date, message}}` |
| `POST nde/ai/{ai_seq}/seen` (더함, AI 09) | — | `{zoom?: true}` | `{ok}`. 다른 영상을 열었을 때·확대 보기를 열었을 때 부른다 |

AI 선판독(AI 09): 이음 판독 응답에 `ai[{ai_seq, serl, file_name, status, reason, film_score, marks[{x,y,w,h,score,kind}], img_w, img_h, first_view, …}]`가 더해지고
(`marks` 좌표는 원본 영상 화소, `img_w`·`img_h`가 원본 크기), 묶음의 이음 행에 `ai_status`·`ai_text`·`ai_rank`·`ai_cnt`가 더해진다. `reads`는 무작위 확인에 뽑힌 영상의 확대 보기를 열지 않았으면 422.

- 촬영·판독 저장은 03 열린 실적이 있어야 한다(409 `no_open_result`·`paused`). 촬영 실적과 판독 실적은 다른 사람의 다른 실적이어도 된다(5.4절 규칙 ①).
- 오류: 403 `QI_READER_NOT_QUALIFIED`("판독 자격 없음 — 사유"), 409 `QI_GAUGE_INVALID`·`unread`·`joint_rejected`(`detail.rejected[]`)·`duplicate`·`not_editable`,
  422 `not_target`·`QI_NO_TARGET`·`invalid`(`errors[]`: `media_no`·`defect_type_seq`·`judge` …).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden

from ...pp.services import pop_panel
from ...sy.pop_services import PopCtx, pop_api
from ...sy.services import has_func
from ...wo.models import WoWorkorder
from .. import insp_services as ins
from .. import nde_ai
from .. import nde_panel as pan
from .. import nde_services as nde
from ..common import actor_of_pop, cd, nm
from ..models import QiNdeAi, QiNdeJoint
from ._common import j, run, wo_of
from .insp import guarded, insp_of, ncr_ctx, open_result

router = APIRouter(prefix="/api/v1/pop/qi", tags=["pop-qi"])
PROGRAM, READ_PROGRAM = "P05-04", "P05-05"


@pop_panel("QI_NDE", "작업조건", "05")
class QiNdePanel:
    """03 POP 틀(⑥ 자리, P70)이 부르는 패널 객체."""

    @staticmethod
    def state(ctx: dict) -> dict:
        return pan.panel_state(ctx)

    @staticmethod
    def on_close(ctx: dict) -> dict | None:
        return pan.panel_on_close(ctx)

    @staticmethod
    def linked_count(result_seq: int) -> int:
        return pan.panel_linked_count(result_seq)


def _batch_of(ctx: PopCtx, insp_seq: int):
    i = insp_of(ctx, insp_seq)
    if nm(i.insp_form, ctx.session) != "비파괴검사":
        raise Forbidden("비파괴검사 묶음이 아닙니다.", detail={})
    return i


@router.get("/nde", summary="비파괴검사 패널 (P05-04)")
@pop_api(program=PROGRAM)
def nde_panel(ctx: PopCtx, wo: int = Query(...), batch: int | None = Query(None), joints: str | None = Query(None)):
    w = wo_of(ctx, wo)
    s = ctx.session
    wo_ = s.get(WoWorkorder, w["wo_seq"])
    res = open_result(ctx, wo_.wo_seq, required=False)
    sel = [int(x) for x in (joints or "").split(",") if x.strip().isdigit()]
    pctx = {"plant_seq": ctx.plant_seq, "crew_seq": ctx.crew_seq, "term_seq": ctx.term_seq, "worker_seq": ctx.worker_seq, "wo": w,
            "result": res, "now": ctx.now or clock.now(), "joint_seqs": sel, "insp_seq": batch}
    st = pan.panel_state(pctx, session=s)
    methods = pan.proc_methods(wo_, s)
    mset = {m["insp_item_seq"] for m in methods}
    targets = [t for t in nde.nde_targets(wo_.wo_seq, None, s) if t["insp_item_seq"] in mset]
    tkeys = {(t["joint_seq"], t["repair_rev"], t["insp_item_seq"]) for t in targets}
    rows = pan.plan_rows(wo_, mset, s)
    fail = [n for n, _ in rows if nm(n.req_status, s) == "불합격"]
    nos = sorted({jj.joint_no for _, jj in rows})
    head = {"wo_seq": wo_.wo_seq, "erp_wo_no": wo_.erp_wo_no, "proc_cd": w.get("proc_cd"), "proc_name": w.get("proc_name"),
            "joint_range": nde.joint_range(nos), "judged": st["progress"]["done"], "total": st["progress"]["total"], "fail_cnt": len(fail),
            "retest_wait": sum(1 for n, jj in rows if nm(n.req_status, s) in ("대기", "보류")
                               and (jj.joint_seq, n.repair_rev, n.insp_item_seq) not in tkeys)}
    batches = nde.batches_of_wo(wo_.wo_seq, s)
    cur = batch or (batches[0]["insp_seq"] if batches else None)
    docs = []
    try:
        from ...md.doc_services import doc_for_pop, doc_open_url

        for d in doc_for_pop(wo_.item_seq, wo_.proc_seq, wo_.disp_wc_seq, "검사기준서", wo_.routing_seq, session=s):
            docs.append({"rev_seq": d["rev_seq"], "doc_no": d.get("doc_no"), "title": d.get("title"), "rev_no": d.get("rev_no"),
                         "url": doc_open_url("검사기준서", d["rev_seq"], {"wo_no": wo_.erp_wo_no}, session=s)})
    except Exception:  # noqa: BLE001  문서가 없으면 버튼을 끈다
        docs = []
    me = ctx.worker_seq
    can_shoot = bool(me) and has_func(me, ins.FUNC_SHOOT, session=s)
    can_read = bool(me) and has_func(me, ins.FUNC_READ, session=s)
    has_res = res is not None and not res.get("paused")
    buttons = {"std_doc": {"enabled": bool(docs)}, "new_batch": {"enabled": (can_read or can_shoot) and bool(targets)},
               "shoot": {"enabled": can_shoot and has_res, "reason": None if has_res else "작업 시작 먼저"},
               "read": {"enabled": can_read and has_res, "reason": None if has_res else "작업 시작 먼저", "program_id": READ_PROGRAM},
               "confirm": {"enabled": can_read}, "ncr": {"enabled": st["selection"] is not None, "program_id": "P05-07"}}
    return j({"head": head, "methods": methods, "targets": targets, "batches": batches,
              "batch": nde.nde_batch_view(cur, session=s) if cur else None, "state": st, "open_result": res, "std_docs": docs,
              "buttons": buttons, "refresh_sec": 30, "ncr_ctx": ({"channel": "POP", "wo_seq": wo_.wo_seq, "result_seq": res["result_seq"] if res else None,
                                                                  "worker_seq": me, "term_seq": ctx.term_seq,
                                                                  "targets": st["selection"]["targets"], "found_insp_seq": st["selection"]["insp_seq"],
                                                                  "src": "MANUAL"} if st["selection"] else None)})


@router.post("/nde/batches", summary="검사 묶음 새로")
@pop_api(program=PROGRAM, action="저장")
def create_batch(ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    w = wo_of(ctx, body.get("wo_seq"))
    res = open_result(ctx, w["wo_seq"], required=False)
    data = {**body, "result_seq": res["result_seq"] if res and not res.get("paused") else None}
    return j(guarded(ctx, nde.nde_batch_create, data, actor=actor_of_pop(ctx), session=ctx.session))


@router.get("/nde/batches/{insp_seq}", summary="검사 묶음 한 건")
@pop_api(program=PROGRAM)
def get_batch(insp_seq: int, ctx: PopCtx):
    _batch_of(ctx, insp_seq)
    return j(nde.nde_batch_view(insp_seq, session=ctx.session))


@router.post("/nde/batches/{insp_seq}/shots", summary="촬영 기록")
@pop_api(ins.FUNC_SHOOT, program=PROGRAM, action="저장")
def save_shots(insp_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _batch_of(ctx, insp_seq)
    r = open_result(ctx, i.wo_seq)
    return j(guarded(ctx, nde.nde_shots, insp_seq, body.get("rows") or [], actor=actor_of_pop(ctx), result_seq=r["result_seq"], session=ctx.session))


@router.post("/nde/batches/{insp_seq}/reads", summary="이음 판독 (P05-05)")
@pop_api(ins.FUNC_READ, program=READ_PROGRAM, action="저장")
def save_reads(insp_seq: int, ctx: PopCtx, body: dict = Body(...)):
    i = _batch_of(ctx, insp_seq)
    r = open_result(ctx, i.wo_seq)
    return j(run(nde.nde_reads, insp_seq, body.get("rows") or [], actor=actor_of_pop(ctx), result_seq=r["result_seq"], session=ctx.session))


@router.post("/nde/batches/{insp_seq}/confirm", summary="묶음 확정")
@pop_api(ins.FUNC_READ, program=PROGRAM, action="처리")
def confirm_batch(insp_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    i = _batch_of(ctx, insp_seq)
    s = ctx.session
    out = guarded(ctx, ins.insp_confirm, insp_seq, actor=actor_of_pop(ctx), session=s)
    fails = [{"target_kind": "이음", "joint_seq": x.joint_seq, "target_no": x.joint_no, "defect_rev": x.repair_rev, "qty": 1}
             for x in s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq, QiNdeJoint.judge == cd("5514", "불합격", s))
                                .order_by(QiNdeJoint.joint_no))]
    out["open_ncr"] = ncr_ctx(ctx, i, fails) if fails else None
    return j(out)


@router.get("/nde/joints/{joint_seq}", summary="이음 판독 창 (P05-05)")
@pop_api(program=READ_PROGRAM)
def joint_view(joint_seq: int, ctx: PopCtx, batch: int = Query(...)):
    i = _batch_of(ctx, batch)
    s = ctx.session
    from ...sy.attach_services import attach_list
    from ...wd.services import joint_get
    from ..cert_services import inspector_qualified
    from ..models import QiNde

    jr = s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == i.insp_seq, QiNdeJoint.joint_seq == joint_seq)
                   .order_by(QiNdeJoint.repair_rev.desc())).first()
    if jr is None:
        raise Forbidden("이 묶음의 이음이 아닙니다.", detail={})
    v = nde.nde_batch_view(i.insp_seq, session=s)
    row = next(x for x in v["joints"] if x["joint_seq"] == joint_seq and x["repair_rev"] == jr.repair_rev)
    imgs = []
    if jr.attach_group_seq:
        for f in attach_list(jr.attach_group_seq, session=s):
            imgs.append({"serl": f["serl"], "file_name": f["file_name"],
                         "url": f"/api/v1/pop/attach/{jr.attach_group_seq}/{f['serl']}/pages/1"})
    prev = []
    from ..models import QiInsp

    for x in s.scalars(select(QiNdeJoint).where(QiNdeJoint.joint_seq == joint_seq, QiNdeJoint.insp_seq != i.insp_seq)
                       .order_by(QiNdeJoint.repair_rev)):
        o = s.get(QiInsp, x.insp_seq)
        if o is not None and nm(o.status, s) != "취소":
            prev.append({"insp_no": o.insp_no, "repair_rev": x.repair_rev, "judge_name": nm(x.judge, s), "media_no": x.media_no,
                         "attach_group_seq": x.attach_group_seq})
    n = s.get(QiNde, i.insp_seq)
    q = inspector_qualified(ctx.worker_seq, n.insp_item_seq, session=s) if ctx.worker_seq else None
    reader = None
    if q is not None:
        reader = {"ok": q["ok"], "level_name": nm(q["level"], s), "cert_no": q["cert_no"], "valid_to": q["valid_to"],
                  "eye_next_date": q["eye_next_date"], "message": q["message"]}
    # AI 선판독(AI 09 5.3절): 영상별 흔적 상자. 처음 여는 영상은 `first_view`라 화면이 표시를 끈 채로 연다. 무작위 확인에 뽑혔는지는 싣지 않는다
    ai = nde_ai.ai_images(i.insp_seq, joint_seq, jr.repair_rev, s)
    return j({"joint": joint_get(joint_seq, session=s), "row": row, "images": imgs, "prev": prev, "reader": reader, "ai": ai,
              "batch": {"insp_seq": i.insp_seq, "insp_no": i.insp_no, "method_cd": v["head"]["method_cd"]}})


@router.post("/nde/ai/{ai_seq}/seen", summary="선판독 영상을 열었다 (P05-05)")
@pop_api(program=READ_PROGRAM)
def ai_seen(ai_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    """판독 창에서 다른 영상을 열었을 때(`reader_viewed`), 확대 보기를 열었을 때(`zoom: true` → `zoom_viewed`) 부른다. 응답은 비어 있다 —
    무작위 확인에 뽑혔는지는 어느 응답에도 싣지 않는다."""
    a = ctx.session.get(QiNdeAi, ai_seq)
    if a is None:
        raise Forbidden("선판독 영상이 아닙니다.", detail={})
    _batch_of(ctx, a.insp_seq)
    nde_ai.mark_seen(ai_seq, ctx.session, zoom=bool((body or {}).get("zoom")))
    return j({"ok": True})
