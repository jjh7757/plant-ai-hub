"""05 공정 이동표 — MES 05 7.17절, 5.11절(05-03), 6.3절 `qi_trv`·`qi_trv_sign`, 9.4절 `trv_get`.

세션 규약은 `mes/core.py` 머리말과 같다. 이 파일은 `mes.core`를 import하지 않는다.

## 칸과 채우는 곳 (7.17절)

| 칸 | 채우는 곳 |
|---|---|
| 단계 | 02 `wo_siblings(생산계획)`의 작업지시 순서(재작업지시는 원작업지시 아래) × 그 작업지시의 ITP 활동(`expected_runs`). 공정에 매지 않은 활동은 끝에 작업지시 없이 |
| 작업자 | 그 작업지시의 공정완료 실적(03 `pp_result`, 취소 제외)의 대표 작업자와 종료일 — POP 로그인(사번 + PIN)으로 남긴 기록이라 전자 서명으로 본다 |
| 검사원 | 그 활동의 자체 실행 행을 완료한 검사 기록의 확정자·확정일. 기록이 없는 칸(공정에 매지 않은 서류 최종 검토 등)만 손 서명(`qi_trv_sign`) |
| 공인검사원·발주처 | 그 활동의 외부 실행 행을 완료한 입회확인 기록의 입회자·검사일(대리 기록자 괄호), 포기·면제면 그 표시와 사유. 기록이 없으면 대리 서명 |

- 손 서명 [서명](검사원·품질책임자 칸)·[대리 서명](공인검사원·발주처 칸, 입회자★·서명본★)은 **기록이 없는 칸만**(409 `has_record`). 기능 `QI.TRV.CONFIRM`.
  공정에 매지 않은 활동의 서명은 그 실행 행을 완료로 둔다(근거 "이동표 서명", 정함 — 그 활동의 기록이 곧 서명이다). 공정에 맨 활동의 손 서명은 표시만 한다(H 포인트를 서명으로 끝내지 않는다).
- [이동표 확인](품질책임자, `QI.TRV.CONFIRM`): 모든 H 실행 행이 완료·면제, 미결 부적합(`open_ncr({plan_seq})`) 0, 취소 아닌 모든 작업지시가 공정완료·완료일 때만
  (409 `trv_not_ready`, `detail.reasons[]`). 확인하면 PDF 출력본을 만들어 01 첨부(출처 `시스템생성`, 등급 = ITP 등급)에 두고 `qi_trv`에 남긴다.
- 확인 뒤 기록이 정정되면 `trv_reopen_for_insp`(검사 기록 에이전트가 부른다)가 `확인완료`를 풀고 `QI-TRV-REOPEN`(품질책임자).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, FieldError, Invalid, NotFound

from ..md.models import MdCrew, MdItem, MdProc, MdWorkcenter
from ..pp.models import PpResult
from ..wo.models import WoPlan, WoWorkorder
from . import point_services as ps
from .common import (
    EXTERNAL, PARTY_COLS, RUN_DONE, Actor, cd, claim, files_in, group_users, need, nm, notify, now, pending_group, row, sess, to_date,
    user_name, worker_name,
)
from .models import QiInsp, QiItp, QiItpAct, QiNotice, QiTrv, QiTrvSign, QiWitness

log = logging.getLogger("mes.qi")
FUNC = "QI.TRV.CONFIRM"
SIGN_COLS = ("작업자", "검사원", "공인검사원", "발주처", "품질책임자")
COL_KEY = {"작업자": "sign_worker", "검사원": "sign_inspector", "공인검사원": "sign_ai", "발주처": "sign_owner", "품질책임자": "sign_qa"}

__all__ = ["trv_grid", "trv_sign", "trv_confirm", "trv_unconfirm", "trv_missing", "trv_reopen_for_insp", "trv_of"]


def trv_of(itp_seq: int, s: Session) -> QiTrv:
    t = s.get(QiTrv, itp_seq)
    if t is None:
        t = QiTrv(itp_seq=itp_seq, trv_status="진행")
        s.add(t)
        s.flush()
    return t


def _itp(itp_seq: int, s: Session) -> QiItp:
    itp = s.get(QiItp, itp_seq) if itp_seq else None
    if itp is None:
        raise NotFound("ITP가 없습니다.", code="not_found")
    return itp


def _results(wo_seq: int, s: Session) -> tuple[PpResult | None, PpResult | None]:
    """(첫 실적, 공정완료 실적) — 취소된 실적은 뺀다."""
    cancel = cd("3501", "취소", s) if _has_major("3501", "취소", s) else None
    rows = [r for r in s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq).order_by(PpResult.start_at, PpResult.result_seq))
            if cancel is None or r.status != cancel]
    done = [r for r in rows if r.is_proc_done]
    return (rows[0] if rows else None), (done[-1] if done else None)


def _has_major(major: str, name: str, s: Session) -> bool:
    try:
        cd(major, name, s)
        return True
    except Exception:  # noqa: BLE001
        return False


def _cell(text: str | None, d: Any = None, *, kind: str = "기록", sign_seq: int | None = None) -> dict:
    return {"text": text, "date": d, "kind": kind, "sign_seq": sign_seq}


def _signs(itp_seq: int, s: Session) -> dict[tuple, QiTrvSign]:
    out = {}
    for g in s.scalars(select(QiTrvSign).where(QiTrvSign.itp_seq == itp_seq, QiTrvSign.is_void == False).order_by(QiTrvSign.sign_seq)):  # noqa: E712
        out[(g.act_seq, g.wo_seq, nm(g.sign_col, s))] = g
    return out


def _insp(insp_seq: int | None, s: Session) -> QiInsp | None:
    i = s.get(QiInsp, insp_seq) if insp_seq else None
    return i if i is not None and nm(i.status, s) in ("확정", "정정중") else None


def trv_grid(itp_seq: int, *, session: Session | None = None) -> dict:
    """05-03 머리와 시트(단계 × 활동). 행 키: `act_seq`·`wo_seq`. 칸: 순서, 작업지시, 공정, 워크센터·작업반, 작업 시작·공정완료, 활동, 주체별 포인트·진행·검사번호,
    서명칸별 `{text, date, kind(기록·손서명·대리서명·포기·면제), sign_seq}` — 키 `sign_worker`·`sign_inspector`·`sign_ai`·`sign_owner`·`sign_qa`."""
    s = sess(session)
    from ..wo.services import wo_siblings
    from .itp_services import itp_effective

    itp = _itp(itp_seq, s)
    plan = s.get(WoPlan, itp.plan_seq)
    item = s.get(MdItem, itp.item_seq)
    t = s.get(QiTrv, itp.itp_seq)
    head = {"itp_seq": itp.itp_seq, "itp_no": itp.itp_no, "rev_no": itp.rev_no, "itp_status_name": nm(itp.status, s),
            "plan_seq": itp.plan_seq, "erp_plan_no": plan.erp_plan_no if plan else None, "item_no": item.item_no if item else None,
            "item_name": item.item_name if item else None, "unit_name": plan.unit_name if plan else None,
            "drawing_no": plan.drawing_no if plan else None, "pjt_no": plan.pjt_no if plan else None,
            "pjt_name": plan.pjt_name if plan else None, "cust_name": plan.cust_name if plan else None,
            "trv_status": t.trv_status if t else "진행", "confirmed_by": t.confirmed_by if t else None,
            "confirmed_by_nm": user_name(t.confirmed_by, s) if t else None, "confirmed_at": t.confirmed_at if t else None,
            "print_attach_group_seq": t.print_attach_group_seq if t else None, "sec_grade": itp.sec_grade, "prod_lot_no": None}
    try:
        from ..mt.services import prod_lot_of

        lot = prod_lot_of(itp.plan_seq, session=s)
        head["prod_lot_no"] = (lot or {}).get("lot_no") if isinstance(lot, dict) else None
    except Exception:  # noqa: BLE001  03이 없거나 미구현이면 비운다
        head["prod_lot_no"] = None
    rows: list[dict] = []
    if not itp_effective(itp, s):
        return {"head": head, "rows": rows}
    exps = ps.expected_runs(itp, s)
    signs = _signs(itp.itp_seq, s)
    by_key: dict[tuple, list] = {}
    for e in exps:
        by_key.setdefault((e.act.act_seq, e.wo_seq), []).append(e)
    sib = wo_siblings(itp.plan_seq, session=s)
    order = [x["wo_seq"] for x in sib] + [None]
    sort = 0
    for wo_seq in order:
        keys = sorted([k for k in by_key if k[1] == wo_seq], key=lambda k: by_key[k][0].act.sort_no)
        w = s.get(WoWorkorder, wo_seq) if wo_seq else None
        first, done = _results(wo_seq, s) if wo_seq else (None, None)
        wc = s.get(MdWorkcenter, w.disp_wc_seq) if w and w.disp_wc_seq else None
        crew = s.get(MdCrew, w.crew_seq) if w and w.crew_seq else None
        p = s.get(MdProc, w.proc_seq) if w else None
        for k in keys:
            es = by_key[k]
            a = es[0].act
            sort += 1
            r = {"row_no": sort, "act_seq": a.act_seq, "wo_seq": wo_seq, "erp_wo_no": w.erp_wo_no if w else None,
                 "step_no": w.step_no if w else None, "is_rework": bool(w and w.orig_wo_seq), "proc_cd": p.proc_cd if p else None,
                 "proc_name": p.proc_name if p else None, "wc_cd": wc.wc_cd if wc else None, "crew_cd": crew.crew_cd if crew else None,
                 "wo_status_name": nm(w.status, s) if w else None, "start_at": first.start_at if first else None,
                 "proc_done_at": done.end_at if done else None, "act_no": a.sort_no, "act_name": a.act_name}
            for col, party in PARTY_COLS.items():
                e = next((x for x in es if x.party_name == party), None)
                r[f"{col}_kind"] = e.kind_name if e else None
                r[f"{col}_status"] = e.status_name if e else None
                r[f"{col}_insp_no"] = (s.get(QiInsp, e.run.insp_seq).insp_no if e and e.run and e.run.insp_seq and s.get(QiInsp, e.run.insp_seq) else None)
                r[f"{col}_run_seq"] = e.run.run_seq if e and e.run else None
            # 서명 칸
            r["sign_worker"] = _cell(f"{worker_name(done.rep_worker_seq, s) or ''}", done.end_at.date() if done and done.end_at else None,
                                     kind="기록") if done else None
            self_e = next((x for x in es if x.party_name == "자체"), None)
            ins = _insp(self_e.run.insp_seq if self_e and self_e.run else None, s)
            g = signs.get((a.act_seq, wo_seq, "검사원"))
            if ins is not None:
                r["sign_inspector"] = _cell(user_name(ins.confirmed_by, s) or worker_name(ins.inspector_seq, s),
                                            ins.confirmed_at.date() if ins.confirmed_at else ins.insp_date)
            elif g is not None:
                r["sign_inspector"] = _cell(worker_name(g.signer_worker_seq, s), g.sign_date, kind="손서명", sign_seq=g.sign_seq)
            elif self_e is not None and self_e.run is not None and self_e.status_name == "완료":  # 기록 없이 끝난 행(근거 글)
                r["sign_inspector"] = _cell(self_e.run.waive_reason or "완료", self_e.run.done_at.date() if self_e.run.done_at else None)
            else:
                r["sign_inspector"] = None
            g = signs.get((a.act_seq, wo_seq, "품질책임자"))
            r["sign_qa"] = _cell(worker_name(g.signer_worker_seq, s), g.sign_date, kind="손서명", sign_seq=g.sign_seq) if g else None
            for col, party in (("sign_ai", "공인검사원"), ("sign_owner", "발주처")):
                e = next((x for x in es if x.party_name == party), None)
                r[col] = _ext_cell(e, signs.get((a.act_seq, wo_seq, party)), s) if e else None
            r["has_point"] = {party: any(x.party_name == party for x in es) for party in PARTY_COLS.values()}
            rows.append(r)
    return {"head": head, "rows": rows}


def _ext_cell(e, g: QiTrvSign | None, s: Session) -> dict | None:
    if e.run is not None and e.status_name in ("포기", "면제"):
        return _cell(f"{e.status_name}: {e.run.waive_reason or ''}".strip(), e.run.done_at.date() if e.run.done_at else None, kind=e.status_name)
    ins = _insp(e.run.insp_seq if e.run else None, s)
    if ins is not None:
        wit = s.get(QiWitness, ins.witness_seq) if ins.witness_seq else None
        proxy = user_name(ins.proxy_by, s)
        return _cell(f"{wit.witness_name if wit else ''}" + (f" ({proxy})" if proxy else ""), ins.insp_date)
    if g is None and e.run is not None and e.status_name == "완료":  # 기록 없이 끝난 행(예: 부적합 동의로 끝난 보수 H, 7.13절 7)
        return _cell(e.run.waive_reason or "완료", e.run.done_at.date() if e.run.done_at else None)
    if g is not None:
        wit = s.get(QiWitness, g.witness_seq) if g.witness_seq else None
        return _cell(f"{wit.witness_name if wit else ''} ({user_name(g.proxy_by, s) or ''})", g.sign_date, kind="대리서명", sign_seq=g.sign_seq)
    if e.run is not None and e.run.notice_seq:
        n = s.get(QiNotice, e.run.notice_seq)
        if n is not None and nm(n.outcome, s) in ("입회", "서류확인"):
            wit = s.get(QiWitness, n.witness_seq) if n.witness_seq else None
            return _cell(f"{wit.witness_name if wit else ''} (입회 기록, 확인 기록 전)", n.outcome_at.date() if n.outcome_at else None,
                         kind="입회기록")
    return None


def trv_missing(itp: QiItp, s: Session) -> list[dict]:
    """`trv_get`의 `missing`에 더할 서명 칸: 공정완료 실적이 없는 작업지시의 작업자 칸, 포인트가 있는데 기록·서명이 없는 검사원·외부 칸.
    원소 키는 `trv_get`의 실행 행 원소와 같고(`run_seq`, `act_no`, `act_name`, `insp_party`…, `wo_no`) `sign_col`(서명칸 이름)을 더한다."""
    out = []
    grid = trv_grid(itp.itp_seq, session=s)
    seen_wo: set[int] = set()
    for r in grid["rows"]:
        if r["wo_seq"] and r["wo_seq"] not in seen_wo and r["sign_worker"] is None and r["wo_status_name"] != "취소":
            seen_wo.add(r["wo_seq"])
            out.append({"run_seq": None, "act_no": r["act_no"], "act_name": r["act_name"], "insp_party": None, "insp_party_name": None,
                        "point_kind": None, "point_kind_name": None, "status": None, "status_name": None, "wo_no": r["erp_wo_no"],
                        "sign_col": "작업자"})
        for col, party, key in (("pt_self", "자체", "sign_inspector"), ("pt_ai", "공인검사원", "sign_ai"), ("pt_owner", "발주처", "sign_owner")):
            if r["has_point"].get(party) and r[key] is None:
                out.append({"run_seq": r[f"{col}_run_seq"], "act_no": r["act_no"], "act_name": r["act_name"],
                            "insp_party": cd("6032", party, s), "insp_party_name": party, "point_kind": None,
                            "point_kind_name": r[f"{col}_kind"], "status": None, "status_name": r[f"{col}_status"], "wo_no": r["erp_wo_no"],
                            "sign_col": "검사원" if party == "자체" else party})
    return out


def trv_sign(itp_seq: int, act_seq: int, wo_seq: int | None, sign_col: str, *, actor: Actor | None = None, sign_date: Any = None,
             witness_seq: int | None = None, attach_group_seq: int | None = None, session: Session | None = None) -> dict:
    """[서명](검사원·품질책임자 칸, 전자 = 로그인한 사람)·[대리 서명](공인검사원·발주처 칸: 입회자★·일자★·서명본★). 기록이 없는 칸만. 기능 `QI.TRV.CONFIRM`."""
    s = sess(session)
    need(actor, FUNC, s, "이동표에 서명할")
    itp = _itp(itp_seq, s)
    a = s.get(QiItpAct, act_seq)
    if a is None or a.itp_seq != itp.itp_seq or a.is_void:
        raise NotFound("이 ITP의 활동이 아닙니다.", code="not_found")
    col = (sign_col or "").strip()
    if col not in SIGN_COLS:
        raise Invalid("서명칸이 올바르지 않습니다.", [FieldError("params", None, "sign_col", "서명칸을 고르십시오.")], code="bad_value")
    if col == "작업자":
        raise Conflict("작업자 칸은 공정완료 실적에서 채워집니다(손 서명 없음).", code="auto_only")
    grid = trv_grid(itp.itp_seq, session=s)
    r = next((x for x in grid["rows"] if x["act_seq"] == act_seq and x["wo_seq"] == (wo_seq or None)), None)
    if r is None:
        raise NotFound("이동표에 없는 칸입니다(작업지시·활동을 확인).", code="not_found")
    key = COL_KEY[col]
    if r.get(key) is not None:
        raise Conflict(f"{col} 칸은 이미 {'기록이' if r[key]['kind'] in ('기록', '포기', '면제', '입회기록') else '서명이'} 있습니다.",
                       code="has_record" if r[key]["kind"] in ("기록", "포기", "면제", "입회기록") else "signed")
    party = "자체" if col in ("검사원", "품질책임자") else col
    if party in EXTERNAL and not r["has_point"].get(party):
        raise Conflict(f"이 활동에는 {party} 포인트가 없습니다.", code="no_point")
    d = to_date(sign_date, "일자", field="sign_date", block="params") or now().date()
    g = QiTrvSign(itp_seq=itp.itp_seq, act_seq=act_seq, wo_seq=wo_seq or None, sign_col=cd("5531", col, s), sign_date=d, is_void=False,
                  sign_method="전자")
    if party in EXTERNAL:
        wit = s.get(QiWitness, int(witness_seq)) if witness_seq else None
        if wit is None or nm(wit.insp_party, s) != party:
            raise Invalid(f"{party} 입회자를 명부에서 고르십시오.", [FieldError("params", None, "witness_seq", "필수 항목입니다.")], code="need_witness")
        grp = None
        for cand in (attach_group_seq, pending_group(s, "qi_trv_sign", actor.user_seq if actor else None)):
            if cand and files_in(cand, s):
                grp = int(cand)
                break
        if grp is None:
            raise Invalid("서명본을 첨부하십시오(외부 칸은 필수).", [FieldError("head", None, "attach_group_seq", "서명본이 필요합니다.")],
                          code="need_signed_copy")
        g.witness_seq, g.proxy_by, g.attach_group_seq, g.sign_method = wit.witness_seq, (actor.user_seq if actor else None), grp, "대리"
    else:
        g.signer_worker_seq = actor.worker_seq if actor else None
    s.add(g)
    s.flush()
    if g.attach_group_seq:
        claim(g.attach_group_seq, "qi_trv_sign", g.sign_seq, s)
    if a.proc_seq is None:  # 공정에 매지 않은 활동: 서명이 곧 기록(정함)
        run = ps.ensure_run(a.act_seq, cd("6032", party, s), None, session=s)
        if run is not None and nm(run.status, s) not in RUN_DONE:
            ps.point_complete(run_seq=run.run_seq, done_at=now(), basis=f"이동표 서명({col})", session=s)
    return {**row(g), "sign_col_name": col}


def trv_confirm(itp_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[이동표 확인](7.17절, 5.11절 규칙 ②·③). 막히면 409 `trv_not_ready`(`reasons[]`). 확인하면 PDF를 01 첨부에 두고 `qi_trv` 갱신."""
    from ..nc import services as nc_s
    from .itp_services import itp_effective
    from .print_api import render_trv_pdf

    s = sess(session)
    need(actor, FUNC, s, "이동표를 확인할")
    itp = _itp(itp_seq, s)
    t = trv_of(itp.itp_seq, s)
    if t.trv_status == "확인완료":
        raise Conflict("이미 확인한 이동표입니다.", code="bad_state")
    if not itp_effective(itp, s):
        raise Conflict("ITP가 확정되지 않았습니다.", code="trv_not_ready", reasons=["ITP 미확정"])
    reasons = []
    open_h = [e for e in ps.expected_runs(itp, s) if e.kind_name == "H" and e.status_name not in ("완료", "면제")]
    if open_h:
        reasons.append("H 포인트 미완료: " + ", ".join(f"{e.act.sort_no} {e.act.act_name}({e.party_name})" for e in open_h[:5]))
    try:
        n_open = len(nc_s.open_ncr({"plan_seq": itp.plan_seq}, session=s))
    except NotImplementedError:
        n_open = 0
        log.warning("open_ncr 미구현 — 미결 부적합 0으로 봄")
    if n_open:
        reasons.append(f"미결 부적합 {n_open}건")
    cancel = cd("2501", "취소", s)
    okst = {cd("2501", n, s) for n in ("공정완료", "완료")}
    pend = [w.erp_wo_no for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == itp.plan_seq)) if w.status != cancel and w.status not in okst]
    if pend:
        reasons.append("공정완료 전 작업지시: " + ", ".join(pend[:5]))
    if reasons:
        raise Conflict("이동표를 확인할 수 없습니다: " + " / ".join(reasons), code="trv_not_ready", reasons=reasons)
    grid = trv_grid(itp.itp_seq, session=s)
    stamp = now()
    pdf = render_trv_pdf(grid, printer=user_name(actor.user_seq, s) if actor else "SYSTEM", printed_at=stamp.strftime("%Y-%m-%d %H:%M"),
                         grade_name=nm(itp.sec_grade, s) or "-")
    from ..sy.attach_services import attach_put

    gseq, _ = attach_put(None, [(f"공정이동표-{itp.itp_no}-Rev{itp.rev_no}.pdf", pdf)], itp.sec_grade, "자사", "05", "qi_trv", itp.itp_seq,
                         "시스템생성", session=s)
    t.trv_status, t.confirmed_by, t.confirmed_at = "확인완료", (actor.user_seq if actor else None), stamp
    t.print_attach_group_seq, t.print_rev = gseq, itp.rev_no
    s.flush()
    return row(t)


def trv_unconfirm(itp_seq: int, *, actor: Actor | None = None, session: Session | None = None) -> dict:
    """[확인 취소](QI.TRV.CONFIRM): `확인완료` → `진행`. 출력본 묶음은 지우지 않는다(다시 확인하면 새 출력본)."""
    s = sess(session)
    need(actor, FUNC, s, "이동표 확인을 취소할")
    t = trv_of(_itp(itp_seq, s).itp_seq, s)
    if t.trv_status != "확인완료":
        raise Conflict("확인한 이동표가 아닙니다.", code="bad_state")
    t.trv_status = "진행"
    s.flush()
    return row(t)


def trv_reopen_for_insp(insp_seq: int, *, session: Session | None = None) -> bool:
    """확인한 이동표의 기록이 정정되면(7.17절 끝) `확인완료`를 풀고 `QI-TRV-REOPEN`(품질책임자). **검사 기록 에이전트가 정정 확정 때 부른다.** 풀었으면 True."""
    s = sess(session)
    i = s.get(QiInsp, insp_seq)
    if i is None:
        return False
    itp = s.scalars(select(QiItp).where(QiItp.plan_seq == i.plan_seq)).first()
    t = s.get(QiTrv, itp.itp_seq) if itp else None
    if t is None or t.trv_status != "확인완료":
        return False
    t.trv_status = "진행"
    s.flush()
    notify("QI-TRV-REOPEN", group_users("QAMGR", itp.plant_seq, s),
           {"plant_seq": itp.plant_seq, "ref_table": "qi_trv", "ref_seq": itp.itp_seq, "sec_grade": itp.sec_grade},
           {"itp_no": itp.itp_no, "insp_no": i.insp_no}, f"TRV:{itp.itp_no}:{i.insp_no}:{i.correct_cnt}", s=s)
    return True
