r"""P05-07 부적합 발행 (POP 창, MES 05 5.7절, 7.11절, 8.4절). 주소 `/api/v1/pop/nc/…`(9.3절 `POST /api/v1/pop/nc/ncrs`, 창을 그리려고 더한 것은 "(더함)").

| 주소 | 기능 | 요청 | 응답 |
|---|---|---|---|
| `POST ncrs/form` (더함) | 로그인 작업자 | `{ctx}` — 03 `selected.ncr_ctx`·05 검사 확정의 `open_ncr`와 같은 모양 `{channel, wo_seq, result_seq, worker_seq, term_seq, targets[], found_insp_seq, src}` | 창 값(아래 "form") |
| `POST ncrs` | `NC.DRAFT`(초안). `발행`은 처리가 `NC.ISSUE`를 본다 | `{ctx, act: "초안"\|"발행", defect_type_cd 또는 defect_type_seq, defect_cause_cd, content, found_via, proposed_disp, wo_seq?(결함을 만든 작업지시를 고칠 때), files[{name, data_b64}]}` | `{ncr_seq, ncr_no, status_name, detail_step_name, target_text, existing, message}` |
| `GET ncrs?days=` (더함) | 로그인 작업자 | — | `{rows: [부적합 행]}` 이 단말 작업반의 작업지시가 결함을 만든·발견한 미결 부적합과 최근 `days`일(기본 30) 안의 초안 |
| `GET ncrs/{부적합}` (더함) | 로그인 작업자 | — | 부적합 행 + `targets[]`(다른 공장 403) |

- 단말 공장(`PopCtx.plant_seq`)의 작업지시만 받는다(403). 본문의 `worker_seq`·`term_seq`·`channel`은 믿지 않고 로그인 작업자·단말로 바꾼다.
  발견한 작업지시(`ctx.wo_seq`)가 이 단말 작업반의 것이 아니면 `NC.ISSUE`(검사원)만 된다(403 `other_crew`).
- 오류 본문 `{code, message, detail}`: 403 `forbidden`·`no_permission`·`other_crew`, 404 `not_found`, 422 `no_target`·`bad_target`·`missing_field`·`bad_act`·`bad_value`,
  409 `split_by_wo`·`bad_state`. 열린 실적이 없어도 연다(5.7절 규칙 ④).

form: `{ctx, wo{wo_seq, erp_wo_no, proc_cd, proc_name}, found_insp{insp_seq, insp_no}|null, defect_wo{wo_seq, erp_wo_no, proc_cd}|null,
targets[{target_kind, target_no, joint_seq…, defect_rev, qty, jt_name, stamps[], wps_no, wo_no}], target_text, defect_type_seq(발견 검사 판독의 불량유형),
content(초안 문구), found_via "검사"|"공정중", defect_types[{defect_type_seq, defect_type_cd, defect_type_name}], defect_causes[…], via_options[], disp_options[],
existing{ncr_seq, ncr_no, detail_step_name}|null, buttons{draft{enabled, reason}, issue{enabled, reason}}, error{code, message}|null}`.
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Body, Query
from sqlalchemy import or_, select

from plant_common.errors import Forbidden

from ...md.models import MdDefectCause, MdDefectType, MdProc
from ...qi.pop._common import j, run, wo_of
from ...sy.pop_services import PopCtx, pop_api
from ...sy.services import has_func
from ...wo.models import WoWorkorder
from .. import ncr_services as ns
from ..common import DISP_KINDS, VIA, Actor, NcReject, cd, nm, now
from ..models import NcNcr
from ..services import ncr_get

router = APIRouter(prefix="/api/v1/pop/nc", tags=["pop-nc"])
PROGRAM = "P05-07"


def _ctx_of(ctx: PopCtx, raw: dict | None) -> dict:
    """본문의 맥락 → 서버가 믿는 맥락(단말·작업자는 세션에서)."""
    c = dict(raw or {})
    w = wo_of(ctx, c.get("wo_seq"))
    if w["crew_seq"] != ctx.crew_seq and not has_func(ctx.worker_seq, "NC.ISSUE", session=ctx.session):
        raise Forbidden("다른 작업반의 작업지시는 검사원만 부적합을 신고합니다.", code="other_crew", detail={})
    from ...qi.models import QiInsp

    fi = c.get("found_insp_seq")
    if fi:
        i = ctx.session.get(QiInsp, int(fi))
        if i is None or i.plant_seq != ctx.plant_seq:
            raise Forbidden("이 단말의 공장 검사가 아닙니다.", detail={})
    src = c.get("src") if c.get("src") in ("QI", "MT_TAG", "HT_CHARGE", "MANUAL") else "MANUAL"
    return {"channel": "POP", "plant_scope": [ctx.plant_seq], "wo_seq": w["wo_seq"], "result_seq": c.get("result_seq"), "worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq,
            "user_seq": ctx.user_seq, "crew_seq": ctx.crew_seq, "targets": [t for t in (c.get("targets") or []) if isinstance(t, dict)],
            "found_insp_seq": int(fi) if fi else None, "src": src, "src_seq": c.get("src_seq"),
            "actor": Actor(who=ctx.worker_seq, user_seq=ctx.user_seq, worker_seq=ctx.worker_seq, term_seq=ctx.term_seq, crew_seq=ctx.crew_seq, channel="POP")}


def _btn(ok: bool, reason: str) -> dict:
    return {"enabled": bool(ok), "reason": None if ok else reason}


@router.post("/ncrs/form", summary="부적합 발행 창 값 (P05-07)")
@pop_api(program=PROGRAM)
def ncr_form(ctx: PopCtx, body: dict = Body(...)):
    s = ctx.session
    c = _ctx_of(ctx, body.get("ctx") or body)
    from ...qi.models import QiInsp, QiNdeJoint
    from ...wd import services as wd_s

    w = s.get(WoWorkorder, c["wo_seq"])
    p = s.get(MdProc, w.proc_seq)
    fi = s.get(QiInsp, c["found_insp_seq"]) if c["found_insp_seq"] else None
    out = {"ctx": {k: v for k, v in c.items() if k not in ("actor", "plant_scope")}, "wo": {"wo_seq": w.wo_seq, "erp_wo_no": w.erp_wo_no, "proc_cd": p.proc_cd if p else None,
                                                                      "proc_name": p.proc_name if p else None},
           "found_insp": {"insp_seq": fi.insp_seq, "insp_no": fi.insp_no} if fi else None, "defect_wo": None, "targets": [], "target_text": None,
           "defect_type_seq": None, "content": "", "found_via": "검사" if fi else "공정중", "existing": None, "error": None}
    try:
        rows, wos = ns._resolve_targets(c["targets"], fi.wo_seq if fi else w.wo_seq, s, set(c["plant_scope"]))
    except NcReject as e:
        if e.code == "forbidden":  # 다른 공장의 대상: 정보를 돌려주지 않고 403
            raise Forbidden(e.message, detail={}) from None
        rows, wos = [], set()
        out["error"] = {"code": e.code, "message": e.message}
    for r in rows:
        extra = {}
        if r["joint_seq"]:
            g = wd_s.joint_get(r["joint_seq"], session=s) or {}
            extra = {"stamps": sorted({x["stamp_no"] for x in g.get("welders") or [] if x["repair_rev"] == r["defect_rev"]}),
                     "wps_no": (g.get("wps") or {}).get("wps_no"), "wo_no": next((x["erp_wo_no"] for x in g.get("works") or [] if x["repair_rev"] == r["defect_rev"]), None)}
            nj = s.scalars(select(QiNdeJoint).where(QiNdeJoint.insp_seq == fi.insp_seq, QiNdeJoint.joint_seq == r["joint_seq"])).first() if fi else None
            if nj is not None and nj.defect_type_seq and out["defect_type_seq"] is None:
                out["defect_type_seq"] = nj.defect_type_seq
                out["content"] = f"{fi.insp_no} {nj.joint_no} {nj.ind_location or ''} {nj.ind_size_mm or ''}mm".replace(" mm", "").strip()
        out["targets"].append({**{k: v for k, v in r.items()}, **extra})
    if rows:
        out["target_text"] = ns._target_text(rows)
    if len(wos) == 1:
        dw = s.get(WoWorkorder, next(iter(wos)))
        dp = s.get(MdProc, dw.proc_seq)
        out["defect_wo"] = {"wo_seq": dw.wo_seq, "erp_wo_no": dw.erp_wo_no, "proc_cd": dp.proc_cd if dp else None}
    elif len(wos) > 1:
        out["error"] = {"code": "split_by_wo", "message": "대상마다 결함을 만든 작업지시가 다릅니다. 작업지시별로 나눠 발행하십시오."}
    if rows and fi is not None:
        dup = ns._same_open(fi.insp_seq, rows, s)
        if dup is not None:
            out["existing"] = {"ncr_seq": dup.ncr_seq, "ncr_no": dup.ncr_no, "detail_step_name": nm(dup.detail_step, s), "content": dup.content}
            out["content"] = dup.content
            out["defect_type_seq"] = dup.defect_type_seq
    out["defect_types"] = [{"defect_type_seq": d.defect_type_seq, "defect_type_cd": d.defect_type_cd, "defect_type_name": d.defect_type_name}
                           for d in s.scalars(select(MdDefectType).where(MdDefectType.use_yn == True).order_by(MdDefectType.defect_type_cd))]  # noqa: E712
    out["defect_causes"] = [{"defect_cause_seq": d.defect_cause_seq, "defect_cause_cd": d.defect_cause_cd, "defect_cause_name": d.defect_cause_name}
                            for d in s.scalars(select(MdDefectCause).order_by(MdDefectCause.defect_cause_cd))]
    out["via_options"], out["disp_options"] = list(VIA), list(DISP_KINDS)
    can_draft, can_issue = has_func(ctx.worker_seq, "NC.DRAFT", session=s), has_func(ctx.worker_seq, "NC.ISSUE", session=s)
    ok = bool(rows) and out["error"] is None
    out["buttons"] = {"draft": _btn(can_draft and ok, "부적합 신고 권한(NC.DRAFT)이 없거나 대상이 없습니다"),
                      "issue": _btn(can_issue and ok, "발행은 검사원·품질책임자(NC.ISSUE)만 합니다 — 초안으로 저장하십시오")}
    return j(out)


@router.post("/ncrs", summary="부적합 초안·발행 (P05-07)")
@pop_api("NC.DRAFT", program=PROGRAM, action="저장")
def ncr_save(ctx: PopCtx, body: dict = Body(...)):
    act = body.get("act") or "초안"
    c = _ctx_of(ctx, body.get("ctx"))
    data = {k: body.get(k) for k in ("defect_type_cd", "defect_type_seq", "defect_cause_cd", "defect_cause_seq", "content", "found_via",
                                       "proposed_disp", "lot_no", "qty", "wo_seq", "files") if body.get(k) not in (None, "")}
    if data.get("wo_seq"):
        wo_of(ctx, data["wo_seq"])
    r = run(ns.ncr_create, c, data, act, session=ctx.session)
    msg = (f"부적합 {r['ncr_no']}을(를) 발행했습니다." if r["ncr_no"] else "부적합 초안을 저장했습니다. 검사원이 발행합니다.")
    if r.get("existing"):
        msg = ("같은 검사·대상의 부적합이 이미 있습니다. " + msg) if act == "초안" or not r["ncr_no"] else msg
    return j({**r, "message": msg})


def _row(n: NcNcr, s) -> dict:
    w = s.get(WoWorkorder, n.wo_seq)
    return {"ncr_seq": n.ncr_seq, "ncr_no": n.ncr_no, "issue_date": n.issue_date, "drafted_at": n.drafted_at, "status_name": nm(n.status, s),
            "detail_step_name": nm(n.detail_step, s), "disp_kind_name": nm(n.disp_kind, s), "target_text": n.target_text, "content": n.content,
            "wo_no": w.erp_wo_no if w else None}


@router.get("/ncrs", summary="내 작업반의 부적합 (P05-07)")
@pop_api(program=PROGRAM)
def ncr_list(ctx: PopCtx, days: int = Query(30, ge=1, le=365)):
    s = ctx.session
    wos = select(WoWorkorder.wo_seq).where(WoWorkorder.crew_seq == ctx.crew_seq, WoWorkorder.plant_seq == ctx.plant_seq)
    since = now() - timedelta(days=days)
    closed = cd("5515", "종결", s)
    q = (select(NcNcr).where(NcNcr.plant_seq == ctx.plant_seq, or_(NcNcr.wo_seq.in_(wos), NcNcr.found_wo_seq.in_(wos)), NcNcr.detail_step != closed)
         .where(or_(NcNcr.ncr_no.is_not(None), NcNcr.drafted_at >= since)).order_by(NcNcr.ncr_seq.desc()).limit(200))
    return j({"rows": [_row(n, s) for n in s.scalars(q)]})


@router.get("/ncrs/{ncr_seq}", summary="부적합 하나 (P05-07)")
@pop_api(program=PROGRAM)
def ncr_one(ncr_seq: int, ctx: PopCtx):
    s = ctx.session
    n = s.get(NcNcr, ncr_seq)
    if n is None:
        raise NcReject("not_found", "부적합이 없습니다.")
    if n.plant_seq != ctx.plant_seq:
        raise Forbidden("이 단말의 공장 자료가 아닙니다.", detail={})
    if not has_func(ctx.worker_seq, "NC.ISSUE", session=s):  # 목록(`ncr_list`)과 같은 범위: 이 단말 작업반의 작업지시가 결함을 만든·발견한 부적합(검사원은 예외)
        crews = {w.crew_seq for w in (s.get(WoWorkorder, x) for x in (n.wo_seq, n.found_wo_seq) if x) if w is not None}
        if ctx.crew_seq not in crews:
            raise Forbidden("다른 작업반의 부적합은 검사원만 봅니다.", code="other_crew", detail={})
    g = ncr_get(n.ncr_seq, session=s)
    return j({**_row(n, s), "targets": [{k: t[k] for k in ("serl", "target_kind_name", "target_no", "defect_rev", "qty", "repair_rev",
                                                          "repair_status_name", "retest_insp_no", "retest_judge_name")} for t in g["targets"]]})
