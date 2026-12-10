"""이음 검사 대상·검사 반영(MES 04 7.10절)과 06이 읽는 계보·데이터북 자료(9.3절 `joint_lineage`·`weld_book_items`).

`wd/services.py`의 `joint_nde_targets`·`joint_set_inspected`·`joint_lineage`·`weld_book_items`가 이 파일의 `…_impl`을 부른다.
`mes.core`를 import하지 않는다. 세션 규약은 `mes/core.py` 머리말과 같다(커밋하지 않는다).

## 정한 것

- 검사 반영의 요구 행 찾기(7.10절 2): ① 같은 차수·같은 `insp_seq`로 반영된 행(정정) ② 같은 차수·검사항목·시점의 `대기`·`보류` 행
  ③ 없으면 `is_extra` 행(범위 100%, 생긴 곳 "추가")을 만든다.
- 이음 상태는 그 차수가 이음의 **지금 차수**일 때만 다시 계산한다. 앞 차수의 정정(12절): 뒤 차수 보수에 기록(결함 제거·패스)이 있으면 거절 `repair_started`(아무것도 안 바꿈), 뒤 차수가 `대기`뿐이면 요구 행·이력만 고치고 이음 상태는 그대로 두고 결과에 `open_repair`를 실어 05가 `joint_cancel_repair`로 닫게 한다(취소가 이음 상태를 그 차수의 판정으로 다시 계산한다). `repair_rev`를 생략하면 지금 차수이고, 같은 `insp_seq`를 정정하는데 지금 차수에 그 판정이 없고 앞 차수에 있으면 그 차수다. 보수 차수의 판정이 `합격`·`불합격`으로
  닫히면 이음의 `repair_seq`(열린 보수)를 비운다(차수 `repair_rev`는 그대로).
- 보수 취소로 무효 표시한 요구 행(`src_note`가 "보수 취소(무효)")은 대상·판정에서 뺀다.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session
from plant_common.errors import AppError

from ..md.models import MdInspItem, MdItem
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from ..wo.services import is_weld_wo, wo_get
from .models import (
    WdJoint, WdJointNde, WdJointType, WdPqr, WdRepair, WdWeld, WdWeldmap, WdWeldPass, WdWelder, WdWpq, WdWps, WdWpsCombo, WdWpsRev,
)
from .weld_services import VOID_NOTE, hist, nde_rows, now, passes_of, stamp_of, weld_of

log = logging.getLogger("mes.wd")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(cd: str | None, s: Session) -> str | None:
    return _sy.code_name(cd, session=s) if cd else None


def _code(major: str, v: Any, s: Session) -> str | None:
    t = str(v or "").strip()
    if not t:
        return None
    if len(t) == 7 and t.isdigit():
        return t
    return _c(major, t, s)


def _insp(s: Session, insp_item_seq: int | None) -> MdInspItem | None:
    return s.get(MdInspItem, insp_item_seq) if insp_item_seq else None


# ================================================================ joint_nde_targets (7.10·7.12절)


def _joints_for_wo(s: Session, wo: dict) -> list[tuple[WdJoint, int]]:
    """작업지시의 검사 대상 이음과 차수. 용접 작업지시면 그 대상 이음(재작업지시는 그 보수 차수), 아니면(검사 작업지시 등)
    같은 생산계획의 용접 작업지시·재작업지시들의 이음(지금 차수)."""
    from .weld_services import wo_targets

    w = s.get(WoWorkorder, wo["wo_seq"])
    if w is not None and is_weld_wo(w, session=s):
        return [(j, rev) for j, _r, rev in wo_targets(s, wo)]
    wo_seqs = list(s.scalars(select(WoWorkorder.wo_seq).where(WoWorkorder.plan_seq == wo["plan_seq"])))
    if not wo_seqs:
        return []
    return [(j, j.repair_rev or 0) for j in s.scalars(select(WdJoint).where(WdJoint.wo_seq.in_(wo_seqs), WdJoint.is_void == False)  # noqa: E712
                                                       .order_by(WdJoint.joint_no))]


def joint_nde_targets_impl(wo_seq: int | None, insp_item_seq: int | None = None, stage: str | None = None, *, item_seq: int | None = None,
                           session: Session | None = None) -> list[dict]:
    s = _s(session)
    if wo_seq is None and item_seq is None:
        raise ValueError("wo_seq 또는 item_seq가 필요합니다.")
    if wo_seq is not None:
        wo = wo_get(wo_seq, session=s)
        if wo is None:
            return []
        pairs = _joints_for_wo(s, wo)
    else:
        pairs = [(j, j.repair_rev or 0) for j in s.scalars(select(WdJoint).where(WdJoint.item_seq == item_seq, WdJoint.is_void == False)  # noqa: E712
                                                           .order_by(WdJoint.joint_no))]
    st_cd = _code("4508", stage, s) if stage else None
    waiting = {_c("4509", "대기", s), _c("4509", "보류", s)}
    out = []
    for j, rev in pairs:
        w = weld_of(s, j.joint_seq, rev)
        if w is None or _n(w.status, s) != "완료":
            continue
        for n in nde_rows(s, j.joint_seq, rev):
            if n.req_status not in waiting:
                continue
            if insp_item_seq is not None and n.insp_item_seq != int(insp_item_seq):
                continue
            if st_cd and n.stage != st_cd:
                continue
            it = _insp(s, n.insp_item_seq)
            out.append({"joint_seq": j.joint_seq, "joint_no": j.joint_no, "repair_rev": rev, "nde_seq": n.nde_seq,
                        "insp_item_seq": n.insp_item_seq, "insp_item_cd": it.insp_item_cd if it else None, "extent_pct": n.extent_pct,
                        "stage": n.stage, "stage_name": _n(n.stage, s), "req_status": n.req_status, "req_status_name": _n(n.req_status, s),
                        "welded_at": j.welded_at, "pwht_done": j.pwht_done_at is not None, "wo_seq": j.wo_seq})
    return out


# ================================================================ joint_set_inspected (7.10절)


VERDICTS = ("합격", "불합격", "보류", "면제")


def _no(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "message": message}


def recalc_status(s: Session, j: WdJoint, rev: int) -> str:
    """7.10절 4: 그 차수의 요구 중 `불합격`이 있으면 `불합격`, 아니고 `대기`·`보류`가 있으면 `검사대기`, 모두 `합격`·`면제`(또는 요구 없음)면 `합격`."""
    names = [_n(n.req_status, s) for n in nde_rows(s, j.joint_seq, rev)]
    if "불합격" in names:
        return _c("4504", "불합격", s)
    if "대기" in names or "보류" in names:
        return _c("4504", "검사대기", s)
    return _c("4504", "합격", s)


def joint_set_inspected_impl(joint_seq: int, insp: dict, verdict: str, *, session: Session | None = None) -> dict:
    s = _s(session)
    q = select(WdJoint).where(WdJoint.joint_seq == joint_seq).with_for_update()
    j = s.scalars(q).first() if joint_seq is not None else None
    if j is None:
        return _no("no_such_joint", "이음이 없습니다.")
    if j.is_void:
        return _no("void_joint", f"{j.joint_no}은(는) 무효인 이음입니다.")
    insp = dict(insp or {})
    vname = str(verdict or "").strip()
    if len(vname) == 7 and vname.isdigit():
        vname = _n(vname, s) or vname
    if vname not in VERDICTS:
        raise ValueError(f"판정은 {', '.join(VERDICTS)} 중 하나입니다: {verdict}")
    cur = int(j.repair_rev or 0)
    if insp.get("repair_rev") not in (None, ""):
        rev = int(insp["repair_rev"])
    else:
        rev = cur  # 생략 = 지금 차수
        if insp.get("insp_seq") is not None and not any(n.insp_seq == insp["insp_seq"] for n in nde_rows(s, j.joint_seq, cur)):
            # 정정 경로(같은 insp_seq): 지금 차수에 그 판정이 없고 앞 차수에 있으면 그 차수의 정정이다
            hit = next((n for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.insp_seq == insp["insp_seq"])
                                             .order_by(WdJointNde.repair_rev.desc(), WdJointNde.nde_seq)) if not (n.src_note or "").startswith(VOID_NOTE)),
                       None)
            if hit is not None:
                rev = hit.repair_rev
    w = weld_of(s, j.joint_seq, rev)
    if w is None or _n(w.status, s) != "완료":
        return _no("not_welded", f"{j.joint_no} R{rev}의 용접이 끝나지 않아 검사할 수 없습니다.")
    # 앞 차수의 정정(rev < 지금 차수): 뒤 차수 보수에 기록이 있으면 거절, 대기뿐이면 행만 고치고 05가 그 보수를 취소하게 한다
    open_repair = None
    if rev < cur:
        from .repair_services import has_records

        canceled = _c("4510", "취소", s)
        later = [r for r in s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq, WdRepair.repair_rev > rev, WdRepair.status != canceled)
                                      .order_by(WdRepair.repair_rev))]
        started = [r for r in later if has_records(s, r)]
        if started:
            return _no("repair_started", f"{j.joint_no}의 보수 R{started[0].repair_rev}에 결함 제거·패스 기록이 있어 R{rev}의 판정을 정정할 수 없습니다.")
        if later:
            open_repair = {"repair_seq": later[-1].repair_seq, "repair_rev": later[-1].repair_rev}
    stage = _code("4508", insp.get("stage"), s) or _c("4508", "PWHT뒤" if j.pwht_done_at is not None else "용접뒤", s)
    item_seq = int(insp["insp_item_seq"]) if insp.get("insp_item_seq") not in (None, "") else None
    rows = nde_rows(s, j.joint_seq, rev)
    row = None
    if insp.get("insp_seq") is not None:
        row = next((n for n in rows if n.insp_seq == insp["insp_seq"] and (item_seq is None or n.insp_item_seq == item_seq)), None)
    if row is None:
        open_cd = {_c("4509", "대기", s), _c("4509", "보류", s)}
        row = next((n for n in rows if n.insp_item_seq == item_seq and n.stage == stage and n.req_status in open_cd), None)
    if row is None:
        if item_seq is None:
            raise ValueError("insp_item_seq(검사항목)가 필요합니다.")
        row = WdJointNde(joint_seq=j.joint_seq, repair_rev=rev, insp_item_seq=item_seq, extent_pct=100, stage=stage,
                         req_status=_c("4509", "대기", s), is_extra=True, src_note="추가")
        s.add(row)
    at = now()
    row.req_status, row.insp_seq, row.insp_no, row.judged_at = _c("4509", vname, s), insp.get("insp_seq"), insp.get("insp_no"), at
    s.flush()
    frm = j.status
    if rev == cur:
        j.status = recalc_status(s, j, rev)
        rep = s.get(WdRepair, w.repair_seq) if w.repair_seq else None
        if rep is not None:
            to = _n(j.status, s)
            if to in ("합격", "불합격"):
                rep.status, rep.closed_at = _c("4510", to, s), at
                if j.repair_seq == rep.repair_seq:
                    j.repair_seq = None
            elif _n(rep.status, s) in ("합격", "불합격"):  # 정정으로 다시 대기
                rep.status, rep.closed_at = _c("4510", "용접완료", s), None
                j.repair_seq = rep.repair_seq
    j.last_insp_no = insp.get("insp_no") or j.last_insp_no
    it = _insp(s, item_seq)
    tail = f" — 앞 차수 정정, 열린 보수 R{open_repair['repair_rev']} 취소 필요" if open_repair else ""
    hist(s, j, "검사반영", frm, j.status, None, rev=rev, ref_text=str(insp.get("insp_no") or ""), src="05", at=at,
         detail=f"{it.insp_item_cd if it else ''} {_n(stage, s)} {vname}{' (추가 검사)' if row.is_extra else ''}{tail}".strip())
    s.flush()
    out = {"ok": True, "joint_no": j.joint_no, "from_status": frm, "to_status": j.status, "repair_rev": rev,
           "from_status_name": _n(frm, s), "to_status_name": _n(j.status, s), "nde_seq": row.nde_seq}
    if open_repair:
        out["open_repair"] = open_repair
    return out


# ================================================================ joint_lineage (06 계보)


def _base(s: Session, side: str, j: WdJoint) -> dict | None:
    from ..mt import services as mt_s

    kind = _n(getattr(j, f"base_{side}_kind"), s)
    seq = getattr(j, f"base_{side}_seq")
    if not kind or seq is None:
        return None
    out = {"side": side.upper(), "kind": kind, "seq": seq, "no": getattr(j, f"base_{side}_no"), "heat_no": getattr(j, f"base_{side}_heat"),
           "p_no": getattr(j, f"base_{side}_p_no"), "item_seq": None, "item_no": None, "item_name": None, "lot_no": None, "mill_cert_no": None,
           "cert_bundle": None}
    try:
        if kind == "피스":
            p = mt_s.mt_piece_get(seq, session=s) or {}
            out.update(item_seq=p.get("item_seq"), item_no=p.get("item_no"), item_name=p.get("item_name"), lot_no=p.get("lot_no"),
                       heat_no=p.get("heat_no") or out["heat_no"], mill_cert_no=p.get("mill_cert_no"), cert_bundle=p.get("attach_group_seq"))
        elif kind == "식별표":
            t = mt_s.mt_tag_get(seq, session=s) or {}
            out.update(item_seq=t.get("item_seq"), item_no=t.get("item_no"), item_name=t.get("item_name"), lot_no=t.get("lot_no"),
                       heat_no=t.get("heat_no") or out["heat_no"], mill_cert_no=t.get("mill_cert_no"),
                       cert_bundle=(t.get("issue") or {}).get("attach_group_seq"))
        else:
            from ..mt.models import MtProdLot

            lot = s.get(MtProdLot, seq)
            if lot is not None:
                it = s.get(MdItem, lot.item_seq)
                out.update(item_seq=lot.item_seq, item_no=it.item_no if it else None, item_name=it.item_name if it else None, lot_no=lot.lot_no)
    except Exception:  # noqa: BLE001 — 03 자료를 못 읽어도 이음 쪽 값은 준다
        log.warning("모재 읽기 실패 %s", j.joint_no, exc_info=True)
    out["item"] = out["item_no"]
    return out


def _wps(s: Session, wps_rev_seq: int | None) -> tuple[str | None, str | None, WdWpsRev | None]:
    rev = s.get(WdWpsRev, wps_rev_seq) if wps_rev_seq else None
    w = s.get(WdWps, rev.wps_seq) if rev else None
    return (w.wps_no if w else None), (rev.rev_no if rev else None), rev


def pass_rows(s: Session, j: WdJoint, w: WdWeld) -> list[dict]:
    from ..mt.models import MtIdtag
    from ..pp.models import PpResult

    out = []
    for p in passes_of(s, w.weld_seq):
        welder = s.get(WdWelder, p.welder_seq)
        wps_no, rev_no, _rev = _wps(s, p.wps_rev_seq)
        combo = s.get(WdWpsCombo, p.combo_seq) if p.combo_seq else None
        pqr = s.get(WdPqr, combo.pqr_seq) if combo else None
        tag = s.get(MtIdtag, p.tag_seq) if p.tag_seq else None
        r = s.get(PpResult, p.result_seq)
        wpq = s.get(WdWpq, p.wpq_seq) if p.wpq_seq else None
        tagd = {"tag_seq": p.tag_seq, "tag_no": tag.tag_no if tag else None, "lot_no": tag.lot_no if tag else None,
                "heat_no": tag.heat_no if tag else None}
        out.append({"pass_seq": p.pass_seq, "pass_no": p.pass_no, "layer_kind": p.layer_kind, "layer_kind_name": _n(p.layer_kind, s),
                    "stamp": welder.stamp_no if welder else None, "welder_stamp": welder.stamp_no if welder else None,
                    "worker_seq": welder.worker_seq if welder else None, "process": _n(p.process, s), "wps_no": wps_no, "wps_rev": rev_no,
                    "combo_no": combo.combo_no if combo else None, "pqr_no": pqr.pqr_no if pqr else None, "tag": tagd,
                    "tag_no": tagd["tag_no"], "lot_no": tagd["lot_no"], "mfr_lot": tagd["heat_no"], "preheat_c": p.preheat_c,
                    "interpass_c": p.interpass_c, "at": p.start_at, "end_at": p.end_at, "status_name": _n(p.status, s),
                    "result_seq": p.result_seq, "result_no": r.result_no if r else None, "wpq_no": wpq.wpq_no if wpq else None,
                    "joint_no": j.joint_no, "repair_rev": w.repair_rev})
    return out


def joint_lineage_impl(joint_seq: int, *, session: Session | None = None) -> dict | None:
    s = _s(session)
    j = s.get(WdJoint, joint_seq) if joint_seq is not None else None
    if j is None:
        return None
    jt = s.get(WdJointType, j.jt_seq)
    wo = s.get(WoWorkorder, j.wo_seq)
    joint = {"joint_seq": j.joint_seq, "joint_no": j.joint_no, "jt_abbr": jt.jt_abbr if jt else None, "jt_name": jt.jt_name if jt else None,
             "status": j.status, "status_name": _n(j.status, s), "repair_rev": j.repair_rev, "is_void": j.is_void, "wo_seq": j.wo_seq,
             "erp_wo_no": wo.erp_wo_no if wo else None, "item_seq": j.item_seq, "pjt_no": j.pjt_no, "unit_no": j.unit_no,
             "location": j.location, "welded_at": j.welded_at}
    base = [b for b in (_base(s, "a", j), _base(s, "b", j)) if b is not None]
    revs = []
    weld_cancel = _c("4522", "취소", s)
    for w in s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.status != weld_cancel).order_by(WdWeld.repair_rev)):
        ww = s.get(WoWorkorder, w.wo_seq)
        revs.append({"repair_rev": w.repair_rev, "weld_seq": w.weld_seq, "wo_seq": w.wo_seq, "erp_wo_no": ww.erp_wo_no if ww else None,
                     "status_name": _n(w.status, s), "done_at": w.done_at, "vt_judge_name": _n(w.vt_judge, s), "passes": pass_rows(s, j, w)})
    nde = []
    for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq).order_by(WdJointNde.repair_rev, WdJointNde.nde_seq)):
        if (n.src_note or "").startswith(VOID_NOTE):
            continue
        it = _insp(s, n.insp_item_seq)
        nde.append({"repair_rev": n.repair_rev, "insp_item_cd": it.insp_item_cd if it else None, "method": it.insp_item_cd if it else None,
                    "extent_pct": n.extent_pct, "stage_name": _n(n.stage, s), "req_status_name": _n(n.req_status, s), "judge": _n(n.req_status, s),
                    "insp_seq": n.insp_seq, "insp_no": n.insp_no, "judged_at": n.judged_at, "is_extra": n.is_extra})
    repairs = [repair_row(s, r) for r in s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq).order_by(WdRepair.repair_rev))]
    pwht = None
    if j.pwht_charge_seq:
        from ..ht.models import HtCharge

        ch = s.get(HtCharge, j.pwht_charge_seq)
        if ch is not None:
            pwht = {"charge_seq": ch.charge_seq, "charge_no": ch.charge_no, "judge_name": _n(ch.judge, s),
                    "judge_date": ch.judged_at.date() if ch.judged_at else None, "done_at": j.pwht_done_at}
    return {"joint": joint, "base": base, "revs": revs, "nde": nde, "repairs": repairs, "pwht": pwht}


def repair_row(s: Session, r: WdRepair) -> dict:
    w = s.get(WdWeld, r.weld_seq) if r.weld_seq else None
    rw = s.get(WoWorkorder, r.rework_wo_seq)
    it = _insp(s, r.exc_check_item_seq)
    return {"repair_seq": r.repair_seq, "repair_rev": r.repair_rev, "ncr_seq": r.ncr_seq, "ncr_no": r.ncr_no, "rework_wo_seq": r.rework_wo_seq,
            "rework_wo_no": rw.erp_wo_no if rw else None, "status_name": _n(r.status, s), "opened_at": r.opened_at, "closed_at": r.closed_at,
            "over_limit": r.over_limit, "over_approval_name": _n(r.over_approval, s), "exc_method": r.exc_method, "exc_depth_mm": r.exc_depth_mm,
            "exc_check": it.insp_item_cd if it else None, "exc_judge_name": _n(r.exc_judge, s), "exc_at": r.exc_at,
            "exc_bundle": r.exc_attach_group_seq, "weld_done_at": w.done_at if w else None, "pwht_reset": r.pwht_reset,
            "cancel_reason": r.cancel_reason}


# ================================================================ weld_book_items (06 데이터북)


def weld_book_items_impl(item_seq: int | str, *, session: Session | None = None) -> dict:
    s = _s(session)
    q = select(WdJoint).where(WdJoint.is_void == False)  # noqa: E712
    if isinstance(item_seq, str):
        q = q.where(WdJoint.unit_no == item_seq)
        unit_no, item = item_seq, None
    else:
        q = q.where(WdJoint.item_seq == item_seq)
        unit_no, item = None, item_seq
    joints = list(s.scalars(q.order_by(WdJoint.joint_no)))
    out: dict[str, list] = {"weld_maps": [], "wps": [], "pqr": [], "wpq": [], "repairs": [], "pwht": [], "missing": []}
    missing = out["missing"]  # 못 만든 항목: [{kind, ref, reason}] — 06 `book_check`가 미비로 잡는다. 예기치 않은 예외는 삼키지 않고 올린다
    if not joints:
        return out
    from ..ht.charge_services import pwht_book_items
    from .print_api import weldmap_pdf

    for map_seq in sorted({j.map_seq for j in joints}):
        mp = s.get(WdWeldmap, map_seq)
        if mp is None:
            continue
        wo = s.get(WoWorkorder, mp.wo_seq)
        try:
            pdf = weldmap_pdf(s, map_seq, printer="데이터북")
            f = {"name": f"weldmap_{wo.erp_wo_no if wo else map_seq}.pdf", "content": pdf}
        except AppError as e:  # 설계된 거절(일람표 없음·첨부 못 읽음 등)만 미비로 적는다
            log.warning("일람표 PDF 실패 %s: %s", map_seq, e.message)
            f = {"name": None, "content": None, "error": e.message}
            missing.append({"kind": "weld_map", "ref": wo.erp_wo_no if wo else str(map_seq), "reason": f"일람표 PDF를 만들 수 없음: {e.message}"})
        out["weld_maps"].append({"map_seq": map_seq, "wo_seq": mp.wo_seq, "wo": wo.erp_wo_no if wo else None, "status_name": _n(mp.status, s),
                                 "map_file": f, "figure_bundle": mp.map_attach_group_seq})
    seqs = [j.joint_seq for j in joints]
    pass_cancel, weld_cancel = _c("4523", "취소", s), _c("4522", "취소", s)
    passes = list(s.scalars(select(WdWeldPass).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq)
                            .where(WdWeld.joint_seq.in_(seqs), WdWeld.status != weld_cancel, WdWeldPass.status != pass_cancel)))
    rev_seqs = sorted({p.wps_rev_seq for p in passes} | {j.wps_rev_seq for j in joints})
    for rs in rev_seqs:
        wps_no, rev_no, rev = _wps(s, rs)
        if rev is not None:
            out["wps"].append({"wps_rev_seq": rs, "wps_no": wps_no, "rev": rev_no, "bundle": rev.attach_group_seq})
    combo_seqs = {p.combo_seq for p in passes if p.combo_seq} | {j.combo_seq for j in joints if j.combo_seq}
    pqr_seqs = sorted({c.pqr_seq for c in s.scalars(select(WdWpsCombo).where(WdWpsCombo.combo_seq.in_(combo_seqs)))}) if combo_seqs else []
    for ps in pqr_seqs:
        pq = s.get(WdPqr, ps)
        if pq is not None:
            out["pqr"].append({"pqr_seq": ps, "pqr_no": pq.pqr_no, "bundle": pq.attach_group_seq})
    seen: set[int] = set()
    for p in sorted(passes, key=lambda x: (x.welder_seq, x.wpq_seq)):
        if not p.wpq_seq or p.wpq_seq in seen:
            continue
        seen.add(p.wpq_seq)
        wq = s.get(WdWpq, p.wpq_seq)
        if wq is not None:
            out["wpq"].append({"welder": stamp_of(s, p.welder_seq), "welder_seq": p.welder_seq,
                               "worker_seq": (s.get(WdWelder, p.welder_seq).worker_seq if s.get(WdWelder, p.welder_seq) else None),
                               "wpq_no": wq.wpq_no, "bundle": wq.attach_group_seq})
    canceled = _c("4510", "취소", s)
    for r in s.scalars(select(WdRepair).where(WdRepair.joint_seq.in_(seqs), WdRepair.status != canceled).order_by(WdRepair.joint_seq, WdRepair.repair_rev)):
        j = next(x for x in joints if x.joint_seq == r.joint_seq)
        out["repairs"].append({"joint_no": j.joint_no, "repair_rev": r.repair_rev, "ncr_no": r.ncr_no, "record": repair_row(s, r)})
    try:
        out["pwht"] = pwht_book_items(item_seq=item, unit_no=unit_no, session=s)
    except AppError as e:
        log.warning("PWHT 데이터북 자료 실패: %s", e.message)
        missing.append({"kind": "pwht", "ref": str(unit_no or item), "reason": f"PWHT 자료를 읽을 수 없음: {e.message}"})
    return out
