"""P04-01 용접 패널 `WD_WELD`(⑥ 작업조건, 공정 P50)와 P04-02~P04-05 POP API (MES 04 5.1~5.5절, 7.9~7.13절, 9.2절 `/api/v1/pop/wd/…`).

## 패널 객체 (`@pop_panel('WD_WELD', '작업조건', '04')`, 03 5.2절 규약)

| 처리 | 입력 → 출력 |
|---|---|
| `state(ctx)` | `{can_save, can_proc_done(= wo_weld_done.done), block_codes[](WD_WELDMAP_NOT_CONFIRMED·WD_NO_JOINTS·WD_NOT_DONE), messages[], progress{done, total, label "이음"\\|"보수 이음"}, pending_input, selection{targets[{target_kind "이음", joint_seq, target_no, defect_rev, qty, stamps[]}], insp_seq}\\|null, weld_done}` |
| `on_close(ctx)` | 이 실적의 `진행` 패스를 실적 종료 시각으로 닫는다(정상 `완료`, 자동·강제 `미완`). 막지 않는다 `{block: False, messages[]}` |
| `linked_count(result_seq)` | 그 실적의 취부 + 취소 아닌 패스 + 완료 + 결함 제거 확인 수 |

본문은 `wd/weld_services.py`의 `panel_state`·`panel_on_close`·`panel_linked_count`다.

## POP 주소 (`/api/v1/pop/wd`) — 요청·응답 키는 `plant/mes/frontend/백엔드-약속.md` 6절

| 주소 | 기능 | 화면 |
|---|---|---|
| `GET panel?wo=&filter=&joint=` | — | P04-01 머리 줄·이음 목록·고른 이음 카드·용접사 줄·패널 상태 |
| `GET joints/{이음}?wo=` | — | 고른 이음 카드 |
| `GET scan?code=&wo=` | — | 이음 꼬리표·피스·식별표·생산 Lot QR |
| `GET wps-view?joint=&wo=` (더함) | — | [WPS 보기] 01 `attach_get(경로 POP)` |
| `POST fitups` | `WD.FITUP.RECORD` | P04-02 |
| `POST passes/check` | `WD.WELD.RECORD` | P04-03 검사 결과 줄(저장 안 함) |
| `POST passes` · `POST passes/{패스}/end` · `POST passes/{패스}/cancel` | `WD.WELD.RECORD` | P04-03 |
| `POST passes/{패스}/edit` | `WD.WELD.EDIT.POP` | P04-01 패스 줄 [정정](같은 근무일) |
| `POST welds/{용접 기록}/complete` | `WD.WELD.RECORD` | P04-04 |
| `GET repairs/{보수}?wo=` · `POST repairs/{보수}/excavation` | — · `WD.REPAIR.PREP` | P04-05 |
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from sqlalchemy import select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid, NotFound
from plant_common.screen.values import to_json_value

from ...md.models import MdWorker
from ...md.services import crew_members
from ...pp import services as pp_services
from ...pp.services import pop_panel
from ...sy import attach_services as att
from ...sy.pop_services import PopCtx, foreman_verify, pop_api
from ...sy.services import code_name
from ...wo.services import wo_assignees, wo_get
from .. import qual_services as qs
from .. import repair_services as rp
from .. import weld_services as ws
from ..models import WdFitup, WdJoint, WdRepair, WdWeldmap, WdWelder, WdWps, WdWpsCombo, WdWpsLayer, WdWpsRev

router = APIRouter(prefix="/api/v1/pop/wd", tags=["pop-wd"])

FILTERS = ("할 일", "취부", "용접 중", "용접완료", "모두")


@pop_panel("WD_WELD", "작업조건", "04")
class WeldPanel:
    """03 POP 틀(P50 ⑥ 자리)이 부르는 패널 객체."""

    @staticmethod
    def state(ctx: dict) -> dict:
        return ws.panel_state(ctx)

    @staticmethod
    def on_close(ctx: dict) -> dict | None:
        return ws.panel_on_close(ctx)

    @staticmethod
    def linked_count(result_seq: int) -> int:
        return ws.panel_linked_count(result_seq)


# ================================================================ 도우미


def _actor(ctx: PopCtx) -> ws.Actor:
    return ws.Actor(worker_seq=ctx.worker_seq, term_seq=ctx.term_seq, crew_seq=ctx.crew_seq, plant_seq=ctx.plant_seq, src="POP")


def _wo(ctx: PopCtx, wo_seq) -> dict:
    if wo_seq in (None, ""):
        raise Invalid("작업지시(wo_seq)를 넣으십시오.", code="need_wo")
    w = wo_get(int(wo_seq), session=ctx.session)
    if w is None:
        raise NotFound("작업지시가 없습니다.")
    if w["plant_seq"] != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    _crew_scope(ctx, w)
    return w


def _crew_scope(ctx: PopCtx, w: dict) -> None:
    """03 POP 실적 API·`wo_list_for_pop`과 같은 범위: 단말의 작업반에 배분된 작업지시만 본다(03 7.9절 `PP.WORK`)."""
    if w.get("crew_seq") != ctx.crew_seq:
        raise Forbidden("이 단말의 작업반에 배분된 작업지시가 아닙니다.", code="forbidden")


def _n(cd):
    return code_name(cd) if cd else None


def _run(ctx: PopCtx, fn, *a, **kw):
    """처리를 부른다. `WD-WELD-BLOCKED`를 넣은 막힘은 그 알림을 남긴다(오류여도 이 요청의 쓰기를 커밋)."""
    try:
        return fn(*a, **kw)
    except ws.WdBlocked as e:
        if e.notified:
            ctx.keep_writes()
        raise


def _open_result(ctx: PopCtx, wo_seq: int) -> dict | None:
    if not ctx.worker_seq:
        return None
    try:
        return pp_services.pp_open_result(wo_seq, ctx.worker_seq, ctx.term_seq, session=ctx.session)
    except NotImplementedError:
        return None


def _pctx(ctx: PopCtx, wo: dict, result: dict | None, joint_seq: int | None = None) -> dict:
    r = None
    if result:
        from ...pp.models import PpResult
        from ...pp.result_services import result_ctx

        r = result_ctx(ctx.session, ctx.session.get(PpResult, result["result_seq"]))
    return {"plant_seq": ctx.plant_seq, "crew_seq": ctx.crew_seq, "term_seq": ctx.term_seq, "worker_seq": ctx.worker_seq, "wo": wo,
            "result": r, "now": ctx.now or clock.now(), "joint_seq": joint_seq}


def _wps_text(s, wps_rev_seq) -> str:
    return ws._wps_label(s, wps_rev_seq)


def _row(s, wo: dict, j: WdJoint, rep: WdRepair | None, rev: int) -> dict:
    """이음 목록 한 줄(5.1절): 이음번호, 시트·위치, 유형 약호, WPS·Rev, 상태, 차수, 최근 용접사, 다음 할 일, 막힘."""
    from ..models import WdJointType

    jt = s.get(WdJointType, j.jt_seq)
    st = _n(j.status)
    w = ws.weld_of(s, j.joint_seq, rev)
    ps = ws.passes_of(s, w.weld_seq) if w is not None else []
    opened = [p for p in ps if _n(p.status) == "진행"]
    last = ws.stamp_of(s, ps[-1].welder_seq) if ps else None
    blocked, reason = False, None
    status_text = st
    if rep is not None:
        rst = _n(rep.status)
        if rst == "대기":
            status_text = f"보수 대기 R{rep.repair_rev}"
            if rep.over_limit and _n(rep.over_approval) != "승인":
                nxt, blocked, reason = "승인 대기", True, "보수 차수 한도 초과 — 품질책임자 승인 전"
            elif _n(rep.exc_judge) != "합격":
                nxt = "보수 준비"
            else:
                nxt = "패스"
        elif rst == "보수중":
            nxt = "패스 끝" if opened else ("완료" if ps else "패스")
        else:
            nxt = "검사 대기" if rst == "용접완료" else "끝"
    else:
        if st == "불합격" and j.repair_seq:
            r2 = ws.open_repair_of(s, j)
            if r2 is not None and _n(r2.status) == "대기":
                status_text = f"보수 대기 R{r2.repair_rev}"
        if st == "미착수":
            nxt = "취부"
        elif st == "취부":
            nxt = "패스 끝" if opened else ("완료" if ps else "패스")
        elif st == "검사대기":
            nxt = "검사 대기"
        elif st in ("불합격", "보수"):
            nxt, blocked, reason = "보수", True, "보수는 재작업지시에서"
        else:
            nxt = "끝"
    welded = w is not None and _n(w.status) == "완료"
    return {"joint_seq": j.joint_seq, "joint_no": j.joint_no, "sheet_no": j.sheet_no, "location": j.location, "jt_abbr": jt.jt_abbr if jt else None,
            "wps_text": _wps_text(s, rep.repair_wps_rev_seq if rep else j.wps_rev_seq), "status": j.status, "status_name": st,
            "status_text": status_text, "repair_rev": rev, "repair_seq": rep.repair_seq if rep else None, "last_stamp": last,
            "pass_count": len(ps), "open_pass": bool(opened), "welded": welded, "next_action": nxt, "blocked": blocked, "block_reason": reason}


def _in_filter(r: dict, f: str) -> bool:
    if f == "모두":
        return True
    if f == "할 일":
        return r["status_name"] in ("미착수", "취부") or (r["repair_seq"] is not None and not r["welded"])
    if f == "취부":
        return r["status_name"] == "취부" and r["pass_count"] == 0
    if f == "용접 중":
        return r["pass_count"] > 0 and not r["welded"]
    if f == "용접완료":
        return r["welded"]
    return True


def _welders(ctx: PopCtx, wo: dict, result: dict | None) -> list[dict]:
    """용접사 줄(5.1절): 실적의 역할 `용접사` 작업자, 실적 전에는 02 배정 용접사 → 작업반 명단의 등록 용접사."""
    s = ctx.session
    src, ids = [], []
    if result:
        ids = [(w, "실적") for w in ws.result_welders(s, result["result_seq"])]
    else:
        ids = [(a["worker_seq"], "배정") for a in wo_assignees(wo["wo_seq"], "용접사", session=s)]
        ids += [(m["worker_seq"], "명단") for m in crew_members(ctx.crew_seq, clock.today(), session=s)] if ctx.crew_seq else []
    seen = set()
    for wseq, kind in ids:
        if wseq in seen:
            continue
        w = qs.welder_of(wseq, session=s)
        if w is None:
            continue
        seen.add(wseq)
        wk = s.get(MdWorker, wseq)
        quals = []
        procs = sorted({p for p in s.scalars(select(qs.WdWpq.process).where(qs.WdWpq.welder_seq == w.welder_seq))})
        for p in procs:
            j = qs.qual_judge(w.welder_seq, p, clock.today(), session=s)
            quals.append({"process": _n(p), "state_name": j["state"], "expire_date": j["expire_date"]})
        src.append({"worker_seq": wseq, "emp_no": wk.emp_no if wk else None, "worker_name": wk.worker_name if wk else None,
                    "stamp_no": w.stamp_no, "source": kind, "quals": quals})
    return src


def _card(ctx: PopCtx, wo: dict, j: WdJoint) -> dict:
    """고른 이음 카드(5.1절)와 버튼 상태."""
    from .. import services as wd

    s = ctx.session
    g = wd.joint_get(j.joint_seq, session=s)
    rework = wo.get("work_kind_name") == "재작업"
    rep = None
    if rework:
        rep = s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq, WdRepair.rework_wo_seq == wo["wo_seq"],
                                               WdRepair.status != ws._c("4510", "취소", s)).order_by(WdRepair.repair_rev.desc())).first()
    rev = rep.repair_rev if rep else 0
    rev_seq = rep.repair_wps_rev_seq if rep else j.wps_rev_seq
    combo = s.get(WdWpsCombo, rep.repair_combo_seq if rep else j.combo_seq) if (rep.repair_combo_seq if rep else j.combo_seq) else None
    wrev = s.get(WdWpsRev, rev_seq)
    layers = [{"layer_kind_name": _n(x.layer_kind), "process": _n(x.process), "filler_class": x.filler_class, "filler_dia_text": x.filler_dia_text}
              for x in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev_seq).order_by(WdWpsLayer.sort_no))]
    w = ws.weld_of(s, j.joint_seq, rev)
    passes = []
    for p in (ws.passes_of(s, w.weld_seq) if w else []):
        passes.append({"pass_seq": p.pass_seq, "pass_no": p.pass_no, "layer_kind_name": _n(p.layer_kind), "stamp": ws.stamp_of(s, p.welder_seq),
                       "process": _n(p.process), "tag_no": _tag_no(s, p.tag_seq), "preheat_c": p.preheat_c, "interpass_c": p.interpass_c,
                       "start_at": p.start_at, "end_at": p.end_at, "status_name": _n(p.status), "recorded_by": p.recorded_by,
                       "mine": ctx.worker_seq in (p.recorded_by, _worker_of_welder(s, p.welder_seq))})
    fitups = [{"fitup_seq": f.fitup_seq, "at": f.at, "gap_mm": f.gap_mm, "hilo_mm": f.hilo_mm, "bevel_deg": f.bevel_deg, "clean_ok": f.clean_ok,
               "purge_ok": f.purge_ok, "judge_name": _n(f.judge), "is_refit": f.is_refit, "tack_pass_seq": f.tack_pass_seq}
              for f in s.scalars(select(WdFitup).where(WdFitup.joint_seq == j.joint_seq).order_by(WdFitup.fitup_seq))]
    nde = [n for n in g["nde"] if n["repair_rev"] == rev]
    st = _n(j.status)
    opened = any(p["status_name"] == "진행" for p in passes)
    welded = w is not None and _n(w.status) == "완료"

    def btn(ok: bool, why: str | None = None) -> dict:
        return {"enabled": ok, "reason": None if ok else why}

    if rework:
        rst = _n(rep.status) if rep else None
        prep_ok = rst == "대기"
        buttons = {"fitup": btn(False, "보수 차수는 결함 제거 확인이 취부를 대신합니다"),
                   "pass_start": btn(rst in ("대기", "보수중") and _n(rep.exc_judge) == "합격", "보수 준비(결함 제거 확인) 먼저"),
                   "pass_end": btn(opened, "진행 중 패스 없음"), "complete": btn(rst == "보수중" and bool(passes) and not opened, "패스를 모두 끝낸 뒤"),
                   "repair_prep": btn(prep_ok, "보수 차수가 대기일 때만")}
    else:
        can = st in ("미착수", "취부") and not welded
        buttons = {"fitup": btn(can and not passes, "패스가 있거나 기록할 수 없는 상태"),
                   "pass_start": btn(can and ws.passed_fitup(s, j.joint_seq, 0) is not None, "취부 합격 먼저" if can else "보수는 재작업지시에서"),
                   "pass_end": btn(opened, "진행 중 패스 없음"), "complete": btn(can and bool(passes) and not opened, "패스를 모두 끝낸 뒤"),
                   "repair_prep": btn(False, "재작업지시에서")}
    return {"joint": {k: g[k] for k in ("joint_seq", "joint_no", "status", "status_name", "repair_rev", "drawing_no", "sheet_no", "location",
                                         "weld_position", "od_mm", "thk_mm", "jt_abbr", "jt_name", "pwht_req", "welded_at", "fitup_at",
                                         "last_insp_no", "is_void")},
            "rev": rev, "base_a": g["base_a"], "base_b": g["base_b"],
            "wps": {"wps_rev_seq": rev_seq, "text": _wps_text(s, rev_seq), "status_name": _n(wrev.status) if wrev else None,
                    "purge_required": bool(wrev.purge_required) if wrev else False, "positions": wrev.positions if wrev else None,
                    "combo_no": combo.combo_no if combo else None, "filler_class": combo.filler_class if combo else None,
                    "preheat_min_c": combo.preheat_min_c if combo else None, "interpass_max_c": combo.interpass_max_c if combo else None,
                    "pwht_req": combo.pwht_req if combo else None, "layers": layers},
            "nde": nde, "passes": passes, "fitups": fitups, "weld_seq": w.weld_seq if w else None,
            "weld_status_name": _n(w.status) if w else None, "repair": rp.repair_view(s, rep) if rep else g["open_repair"],
            "buttons": buttons, "selection": ws.selection_of(s, j, rev)}


def _tag_no(s, tag_seq) -> str | None:
    if not tag_seq:
        return None
    from ...mt.models import MtIdtag

    t = s.get(MtIdtag, tag_seq)
    return t.tag_no if t else None


def _worker_of_welder(s, welder_seq) -> int | None:
    w = s.get(WdWelder, welder_seq)
    return w.worker_seq if w else None


def _target_joint(ctx: PopCtx, wo: dict, joint_seq: int) -> WdJoint:
    s = ctx.session
    targets = ws.wo_targets(s, wo)
    j = next((x for x, _r, _v in targets if x.joint_seq == int(joint_seq)), None)
    if j is None:
        raise NotFound("이 작업지시의 이음이 아닙니다.")
    return j


# ================================================================ P04-01


@router.get("/panel", summary="용접 패널(P04-01)")
@pop_api(program="P04-01")
def get_panel(ctx: PopCtx, wo: int = Query(...), filter: str = Query("할 일"), joint: int | None = Query(None)):  # noqa: A002
    s = ctx.session
    w = _wo(ctx, wo)
    f = filter if filter in FILTERS else "할 일"
    result = _open_result(ctx, w["wo_seq"])
    targets = ws.wo_targets(s, w)
    rows = [_row(s, w, j, rep, rev) for j, rep, rev in targets]
    rework = w.get("work_kind_name") == "재작업"
    mp = None
    if not rework:
        mp = s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == w["wo_seq"])).first()
    elif targets:
        mp = s.get(WdWeldmap, targets[0][0].map_seq)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status_name"]] = counts.get(r["status_name"], 0) + 1
    state = ws.panel_state(_pctx(ctx, w, result, joint), session=s)
    confirmed_by = None
    if mp is not None and mp.confirmed_by:
        from ...sy.models import SyUser

        u = s.get(SyUser, mp.confirmed_by)
        wk = s.get(MdWorker, u.worker_seq) if u is not None and u.worker_seq else None
        confirmed_by = wk.worker_name if wk else (u.user_id if u else None)
    rep_info = None
    if rework:
        reps = [rep for _j, rep, _v in targets if rep is not None]
        rep_info = {"ncr_nos": sorted({r.ncr_no for r in reps if r.ncr_no}), "revs": sorted({r.repair_rev for r in reps}),
                    "text": " · ".join(f"보수 R{r.repair_rev} · {r.ncr_no or ''}" for r in reps[:3])}
    head = {"wo_seq": w["wo_seq"], "erp_wo_no": w["erp_wo_no"], "proc_cd": w.get("proc_cd"), "is_rework": rework,
            "weldmap": ({"map_seq": mp.map_seq, "status_name": _n(mp.status), "confirmed_by_name": confirmed_by, "confirmed_at": mp.confirmed_at}
                        if mp else None),
            "progress": state["progress"], "counts": counts, "rework": rep_info}
    sel = None
    if joint:
        sel = _card(ctx, w, _target_joint(ctx, w, joint))
    return to_json_value({"head": head, "filter": f, "filters": list(FILTERS), "joints": [r for r in rows if _in_filter(r, f)],
                          "selected": sel, "welders": _welders(ctx, w, result), "state": state,
                          "open_result": result, "refresh_sec": 30})


@router.get("/joints/{joint_seq}", summary="고른 이음(P04-01)")
@pop_api(program="P04-01")
def get_joint(joint_seq: int, ctx: PopCtx, wo: int = Query(...)):
    w = _wo(ctx, wo)
    return to_json_value(_card(ctx, w, _target_joint(ctx, w, joint_seq)))


@router.get("/scan", summary="이음·피스·식별표 QR(P04-01~03)")
@pop_api(program="P04-01")
def scan(ctx: PopCtx, code: str = Query(...), wo: int | None = Query(None)):
    """이음 꼬리표(이음번호, 끝 세 자리만도 된다 — 이 작업지시 대상 이음 중), 아니면 03 `mt_scan_resolve`(피스·식별표·생산 Lot)."""
    s = ctx.session
    text = (code or "").strip()
    if not text:
        raise Invalid("읽은 글이 없습니다.", code="need_code")
    if wo:
        w = _wo(ctx, wo)
        targets = [j for j, _r, _v in ws.wo_targets(s, w)]
        hit = next((j for j in targets if j.joint_no.upper() == text.upper()), None)
        if hit is None and text.isdigit() and len(text) <= 3:
            cands = [j for j in targets if j.joint_no.endswith(text.zfill(3))]
            if len(cands) == 1:
                hit = cands[0]
            elif len(cands) > 1:
                return to_json_value({"kind": "이음", "candidates": [{"joint_seq": j.joint_seq, "joint_no": j.joint_no} for j in cands]})
        if hit is not None:
            return to_json_value({"kind": "이음", "joint_seq": hit.joint_seq, "joint_no": hit.joint_no})
    j = s.scalars(select(WdJoint).where(WdJoint.joint_no == text.upper())).first()
    if j is not None:
        if j.plant_seq != ctx.plant_seq:
            raise Forbidden("이 단말의 공장 자료가 아닙니다.")
        return to_json_value({"kind": "이음", "joint_seq": j.joint_seq, "joint_no": j.joint_no, "other_wo": True})
    b = ws.resolve_base(s, {"code": text}, ctx.plant_seq)
    out = {k: b.get(k) for k in ("kind", "seq", "no", "heat", "item_seq", "p_no", "material")}
    from ...md.models import MdItem

    it = s.get(MdItem, b["item_seq"]) if b.get("item_seq") else None
    out.update(item_no=it.item_no if it else None, item_name=it.item_name if it else None,
               inputted=ws.base_inputted(s, b, int(wo)) if wo else None)
    return to_json_value(out)


@router.get("/wps-view", summary="[WPS 보기](P04-01)")
@pop_api(program="P04-01")
def wps_view(ctx: PopCtx, joint: int = Query(...), wo: int = Query(...)):
    """고른 이음의 WPS 개정 본문 첫 파일을 01 `attach_get(경로 POP)`으로 연다(워터마크·열람 기록은 01)."""
    s = ctx.session
    w = _wo(ctx, wo)
    j = _target_joint(ctx, w, joint)
    rep = ws.open_repair_of(s, j) if w.get("work_kind_name") == "재작업" else None
    rev = s.get(WdWpsRev, rep.repair_wps_rev_seq if rep else j.wps_rev_seq)
    files = att.attach_list(rev.attach_group_seq, session=s) if rev else []
    if not files:
        raise NotFound("WPS 본문 파일이 없습니다.")
    f = files[0]
    info = att.attach_get(rev.attach_group_seq, f["serl"], ctx.worker_seq, att.CH_POP, w["erp_wo_no"], term_seq=ctx.term_seq, session=s)
    wps = s.get(WdWps, rev.wps_seq)
    return to_json_value({"wps_no": wps.wps_no if wps else None, "rev_no": rev.rev_no, "file_name": f.get("file_name"), **info})


# ================================================================ P04-02 취부


@router.post("/fitups", summary="취부 기록(P04-02)")
@pop_api(ws.FN_FITUP, program="P04-02", action="저장")
def post_fitup(ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    return to_json_value(_run(ctx, ws.fitup_save, body.get("wo_seq"), body.get("joint_seq"), body, _actor(ctx), session=ctx.session))


# ================================================================ P04-03 패스


@router.post("/passes/check", summary="패스 저장 전 검사(P04-03)")
@pop_api(ws.FN_WELD, program="P04-03", action="조회")
def post_pass_check(ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    return to_json_value(ws.pass_check(body.get("wo_seq"), body.get("joint_seq"), body, _actor(ctx), session=ctx.session))


@router.post("/passes", summary="패스 시작(P04-03)")
@pop_api(ws.FN_WELD, program="P04-03", action="저장")
def post_pass(ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    return to_json_value(_run(ctx, ws.pass_start, body.get("wo_seq"), body.get("joint_seq"), body, _actor(ctx), session=ctx.session))


@router.post("/passes/{pass_seq}/end", summary="패스 끝(P04-03)")
@pop_api(ws.FN_WELD, program="P04-03", action="저장")
def post_pass_end(pass_seq: int, ctx: PopCtx):
    ctx.require_worker()
    return to_json_value(ws.pass_end(pass_seq, _actor(ctx), session=ctx.session))


@router.post("/passes/{pass_seq}/cancel", summary="진행 중 패스 취소(P04-03)")
@pop_api(ws.FN_WELD, program="P04-03", action="저장")
def post_pass_cancel(pass_seq: int, ctx: PopCtx):
    ctx.require_worker()
    return to_json_value(ws.pass_cancel_pop(pass_seq, _actor(ctx), session=ctx.session))


@router.post("/passes/{pass_seq}/edit", summary="패스 정정(같은 근무일, P04-01)")
@pop_api(ws.FN_EDIT_POP, program="P04-03", action="저장")
def post_pass_edit(pass_seq: int, ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    # 본문 전체가 아니라 7.15절이 정한 칸(고칠 수 있는 칸 + 고칠 수 없다고 알려 줄 칸 + 확인 창 응답)만 받는다
    allowed = set(ws.PASS_EDITABLE) | set(ws.PASS_FIXED) | {"confirm_other_wo"}
    changes = {k: v for k, v in body.items() if k in allowed}
    return to_json_value(ws.pass_edit(pass_seq, changes, body.get("reason"), _actor(ctx), pop=True, session=ctx.session))


# ================================================================ P04-04 용접 완료


@router.post("/welds/{weld_seq}/complete", summary="용접 완료(P04-04)")
@pop_api(ws.FN_WELD, program="P04-04", action="저장")
def post_complete(weld_seq: int, ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    return to_json_value(ws.weld_complete(weld_seq or None, body.get("wo_seq"), body, _actor(ctx), joint_seq=body.get("joint_seq"),
                                          session=ctx.session))


# ================================================================ P04-05 보수 준비


@router.get("/repairs/{repair_seq}", summary="보수 준비 창(P04-05)")
@pop_api(program="P04-05")
def get_repair(repair_seq: int, ctx: PopCtx, wo: int | None = Query(None)):
    s = ctx.session
    r = s.get(WdRepair, repair_seq)
    if r is None:
        raise NotFound("보수 차수가 없습니다.")
    j = s.get(WdJoint, r.joint_seq)
    if j.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.")
    rw = wo_get(r.rework_wo_seq, session=s)
    if rw is None or (wo is not None and int(wo) != r.rework_wo_seq):
        raise NotFound("이 작업지시의 보수가 아닙니다.")
    _crew_scope(ctx, rw)  # 보수의 재작업지시가 단말의 작업반에 배분된 것이어야 부적합 내용·처분을 본다
    allowed = ws.ncr_allowed(s, r)
    ncr = allowed
    return to_json_value({**rp.repair_view(s, r), "rework_wo_no": rw["erp_wo_no"] if rw else None, "ncr": ncr,
                          "foreman_func": ws.FN_PREP, "foreman_ref": f"repair:{r.repair_seq}"})


@router.post("/repairs/{repair_seq}/excavation", summary="결함 제거 확인(P04-05)")
@pop_api(ws.FN_PREP, program="P04-05", action="저장")
def post_excavation(repair_seq: int, ctx: PopCtx, body: dict = Body(...)):
    ctx.require_worker()
    tok = body.get("confirm_token")
    checked = None
    if tok:
        checked = foreman_verify(tok, ws.FN_PREP, ref=f"repair:{repair_seq}")
        if checked is None:
            raise Forbidden("확인한 사람의 확인이 맞지 않거나 10분이 지났습니다. 다시 확인하십시오.", code="foreman_invalid")
    return to_json_value(rp.repair_excavate(repair_seq, body.get("wo_seq"), body, _actor(ctx), checked, session=ctx.session))
