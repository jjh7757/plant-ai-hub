"""P03-10 절단 패널 `PP_CUT` POP API와 패널 등록 (MES 03 5.11절, 5.2절, 7.15절, 9.10절). 응답의 키는 `백엔드-약속.md` 4절.

| 주소 (`/api/v1/pop/mt`) | 기능 | 요청 | 응답 |
|---|---|---|---|
| `GET cuts?wo=` | — | — | `{wo_seq, open_result, cuts: [{cut_seq, cut_at, src_kind, tag_no, src_piece_no, consumed_qty, kerf_mm, loss_qty, canceled, pieces[]}]}` 열린 실적(없으면 오늘 이 작업지시)의 절단 |
| `POST cuts/preview` | `MT.CUT` | `POST cuts`와 같은 본문 | `{consumed_qty, kerf_mm, loss_qty, remnant, remain_qty}` (저장하지 않는다. 주소를 더함) |
| `POST cuts` | `MT.CUT` | `{wo_seq, src: {tag_seq\\|piece_seq}, pieces: [{length_mm\\|qty, dims_text?, transfer_method★, transfer_mark?, location?, input_now?}], stock_length_mm?, use_qty?, loss_qty?, kerf_mm?, remnant?: {transfer_method?, transfer_mark?, location?}, remark?}` | `mt_cut_save`의 출력 + `inputs: [{piece_no, input_seq \\| code, message}]`(☐바로 투입) |
| `POST pieces/{피스}/transfer-verify` | — (확인하는 사람에게 `MT.TRANSFER.VERIFY`) | `{confirm_token?}` — 로그인한 사람이 자른 사람이 아니고 기능이 있으면 토큰 없이, 아니면 확인하는 사람의 토큰(01 `/auth/foreman-confirm` `func_cd: MT.TRANSFER.VERIFY`, `ref: piece:{피스}`) | `{piece_seq, piece_no, status_name, verified_by}` |
| `POST pieces/{피스}/print` | `MT.CUT` | — | PDF(피스 라벨 한 장. 출력 횟수가 오르고 응답 머리 `X-Print-Count`. 다른 공장의 피스는 403, 없으면 404) |
| `POST cuts/{절단}/cancel` | `MT.CUT` | `{reason★, confirm_token?}` (자른 사람이 아니면 반장 확인 `PP.EDIT.CREW`, `ref: cut:{절단}`) | `{cut_seq, pieces[]}` |

- 열린 실적이 있어야 저장한다: 없으면 409 `no_open_result`, 정지 중이면 409 `paused`(5.2절 "틀이 먼저 막는 것"). 처리(`mt_cut_save`)는 `작업중`만 본다.
- 패널 `PP_CUT`(⑥ 작업조건, 담당 03): `state` = {can_save(열린 실적 있음·정지 아님), can_proc_done 참(절단은 공정완료를 막지 않는다), progress
  {done: 이 실적의 절단 수, total: None, label: "절단"}, selection: 마지막 절단의 피스들(구분 `피스`)}, `on_close` = 없음, `linked_count` = 그 실적의 절단 수.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query, Response
from sqlalchemy import select

from plant_common.errors import Conflict, Forbidden, NotFound

from ...pp.models import PpResult
from ...pp.pop._common import foreman_of, j, run
from ...pp.result_services import work_date_now
from ...pp.services import pop_panel, pp_open_result
from ...sy import services as _sy
from ...sy.pop_services import PopCtx, pop_api
from ...wo.models import WoWorkorder
from .. import cut_services as cs
from .. import label
from ..models import MtCut, MtIdtag, MtPiece
from ..services import MtReject, mt_input_add

router = APIRouter(prefix="/api/v1/pop/mt", tags=["pop-mt"])


# ---------------------------------------------------------------- 패널 등록 (5.2절)


@pop_panel("PP_CUT", "작업조건", "03")
class CutPanel:
    """P10 절단의 ⑥ 패널."""

    @staticmethod
    def state(ctx: dict) -> dict:
        res = ctx.get("result")
        n, last = 0, None
        if res:
            sm = cs.mt_cut_summary(res["result_seq"])
            n, last = sm["count"], sm["last_cut_seq"]
        targets = []
        if last:
            from plant_common.db import current_session

            for p in current_session().scalars(select(MtPiece).where(MtPiece.cut_seq == last).order_by(MtPiece.piece_no)):
                targets.append({"kind": "피스", "no": p.piece_no, "piece_seq": p.piece_seq})
        msgs = [] if res else ["작업 시작 먼저 하십시오."]
        return {"can_save": bool(res) and not res.get("paused"), "can_proc_done": True, "block_codes": [] if res else ["PP_NO_OPEN"],
                "messages": msgs, "progress": {"done": n, "total": None, "label": "절단"}, "pending_input": False,
                "selection": {"targets": targets, "insp_seq": None} if targets else None}

    @staticmethod
    def on_close(ctx: dict) -> dict | None:
        return None

    @staticmethod
    def linked_count(result_seq: int) -> int:
        return int(cs.mt_cut_summary(result_seq)["count"])


# ---------------------------------------------------------------- 도우미


def _wo(ctx: PopCtx, wo_seq: int) -> WoWorkorder:
    w = ctx.session.get(WoWorkorder, wo_seq)
    if w is None:
        raise NotFound("없는 작업지시입니다.")
    if w.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    return w


def _open(ctx: PopCtx, w: WoWorkorder) -> dict:
    o = pp_open_result(w.wo_seq, ctx.worker_seq, ctx.term_seq, session=ctx.session)
    if o is None:
        raise Conflict("열린 실적이 있어야 절단을 저장할 수 있습니다. 작업을 먼저 시작하십시오.", code="no_open_result")
    if o["paused"]:
        raise Conflict("작업정지 중입니다. 정지를 해제한 뒤 저장하십시오.", code="paused")
    return o


def _src_check(ctx: PopCtx, src: dict) -> None:
    s = ctx.session
    if src.get("piece_seq"):
        p = s.get(MtPiece, int(src["piece_seq"]))
        if p is not None and p.plant_seq != ctx.plant_seq:
            raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    elif src.get("tag_seq"):
        t = s.get(MtIdtag, int(src["tag_seq"]))
        if t is not None and t.plant_seq != ctx.plant_seq:
            raise Forbidden("이 단말의 공장 자료가 아닙니다.")


def _opts(body: dict) -> dict:
    return {k: body.get(k) for k in ("stock_length_mm", "use_qty", "loss_qty", "kerf_mm")}


def _cut_row(s, c: MtCut) -> dict:
    tag = s.get(MtIdtag, c.tag_seq)
    src_p = s.get(MtPiece, c.src_piece_seq) if c.src_piece_seq else None
    pieces = [cs._piece_out(p, s) for p in s.scalars(select(MtPiece).where(MtPiece.cut_seq == c.cut_seq).order_by(MtPiece.piece_no))]
    return {"cut_seq": c.cut_seq, "cut_at": c.cut_at, "src_kind": c.src_kind, "tag_no": tag.tag_no if tag else None,
            "src_piece_no": src_p.piece_no if src_p else None, "stock_length_mm": c.stock_length_mm, "consumed_qty": c.consumed_qty,
            "kerf_mm": c.kerf_mm, "loss_qty": c.loss_qty, "result_seq": c.result_seq, "cut_by": c.cut_by,
            "canceled": (c.remark or "").startswith(cs.CANCEL_MARK), "remark": c.remark, "pieces": pieces}


# ---------------------------------------------------------------- 주소


@router.get("/cuts", summary="절단 패널 목록")
@pop_api(program="P03-10")
def cuts(ctx: PopCtx, wo: int = Query(...)):
    s = ctx.session
    w = _wo(ctx, wo)
    o = pp_open_result(w.wo_seq, ctx.worker_seq, ctx.term_seq, session=s)
    if o is not None:
        q = select(MtCut).where(MtCut.result_seq == o["result_seq"])
    else:
        wd = work_date_now(s, ctx.crew_seq)
        rs_ = select(PpResult.result_seq).where(PpResult.wo_seq == w.wo_seq, PpResult.work_date == wd)
        q = select(MtCut).where(MtCut.result_seq.in_(rs_))
    return j({"wo_seq": w.wo_seq, "open_result": o, "kerf_mm_default": _sy.env_int("mt.cut_kerf_mm", 3, session=s),
              "cuts": [_cut_row(s, c) for c in s.scalars(q.order_by(MtCut.cut_seq.desc()))]})


@router.post("/cuts/preview", summary="절단 계산 미리 보기")
@pop_api("MT.CUT", program="P03-10", action="조회")
def preview(ctx: PopCtx, body: dict = Body(...)):
    src = body.get("src") or {}
    _src_check(ctx, src)
    return j(run(cs.mt_cut_preview, src, list(body.get("pieces") or []), **_opts(body), session=ctx.session))


@router.post("/cuts", summary="절단 저장")
@pop_api("MT.CUT", program="P03-10", action="저장")
def save(ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    w = _wo(ctx, int(body.get("wo_seq") or 0))
    o = _open(ctx, w)
    src = body.get("src") or {}
    _src_check(ctx, src)
    pieces = list(body.get("pieces") or [])
    out = run(cs.mt_cut_save, o["result_seq"], src, pieces, {"worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq}, **_opts(body),
              remnant=body.get("remnant"), remark=body.get("remark"), session=s)
    made = [p for p in out["pieces"] if not p["is_remnant"]]
    inputs = []
    for p_in, p_out in zip(pieces, made):
        if not p_in.get("input_now"):
            continue
        try:
            seq = mt_input_add(o["result_seq"], {"piece_seq": p_out["piece_seq"]}, None, {"worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq},
                               session=s)
            inputs.append({"piece_no": p_out["piece_no"], "input_seq": seq, "code": None, "message": None})
        except MtReject as e:  # 이기 확인 전이면 투입되지 않는다(절단은 저장한다)
            inputs.append({"piece_no": p_out["piece_no"], "input_seq": None, "code": e.code, "message": e.message})
    return j({**out, "inputs": inputs})


@router.post("/pieces/{piece_seq}/transfer-verify", summary="이기 확인")
@pop_api(program="P03-10", action="처리")
def transfer_verify(piece_seq: int, ctx: PopCtx, body: dict = Body(default={})):
    s = ctx.session
    p = s.get(MtPiece, piece_seq)
    if p is None:
        raise NotFound("없는 피스입니다.")
    if p.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    verifier = foreman_of(ctx, body, "MT.TRANSFER.VERIFY", f"piece:{piece_seq}")
    if verifier is None:
        if not _sy.has_func(ctx.worker_seq, "MT.TRANSFER.VERIFY", session=s):
            raise Forbidden("이기 확인은 자른 사람이 아닌 반장·검사원이 합니다(사번 + PIN 확인).", code="need_foreman",
                            detail={"func_cd": "MT.TRANSFER.VERIFY", "ref": f"piece:{piece_seq}"})
        verifier = ctx.worker_seq
    return j(run(cs.mt_piece_transfer_verify, piece_seq, verifier, session=s))


@router.post("/pieces/{piece_seq}/print", summary="피스 라벨 출력(P03-10 [라벨 재출력])")
@pop_api("MT.CUT", program="P03-10", action="출력")
def print_piece(piece_seq: int, ctx: PopCtx):
    p = ctx.session.get(MtPiece, piece_seq)
    if p is None:
        raise NotFound("없는 피스입니다.")
    if p.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    pdf, infos = label.render_one(ctx.session, "piece", [p.piece_no])
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "X-Print-Count": str(infos[0]["print_count"])})


@router.post("/cuts/{cut_seq}/cancel", summary="절단 취소")
@pop_api("MT.CUT", program="P03-10", action="삭제")
def cancel(cut_seq: int, ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    c = s.get(MtCut, cut_seq)
    if c is None:
        raise NotFound("없는 절단 기록입니다.")
    if c.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    f = foreman_of(ctx, body, "PP.EDIT.CREW", f"cut:{cut_seq}")
    return j(run(cs.mt_cut_cancel, cut_seq, body.get("reason") or "", worker_seq=ctx.worker_seq, foreman_worker_seq=f, session=s))
