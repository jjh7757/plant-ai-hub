"""보수 차수 — 열기·취소·결함 제거 확인·한도 초과 승인·보수 WPS 바꾸기 (MES 04 7.11절, 4.4절, 5.5·5.21절).

| 처리 | 하는 일 |
|---|---|
| `joint_start_repair_impl(joint_seq, ncr_seq, ncr_no, rework_wo_seq)` | 9.3절 `joint_start_repair`(05 `ncr_rework_linked`가 같은 트랜잭션에서) |
| `joint_cancel_repair_impl(repair_seq 또는 rework_wo_seq, reason)` | 9.3절 `joint_cancel_repair`(05 처리유형 변경, 02 재작업지시 취소, 04-13 [보수 취소]) |
| `repair_excavate(repair_seq, wo_seq, body, a, checked_by)` | P04-05 보수 준비: 결함 제거 방법·확인(반장·검사원 확인, 제거한 사람과 다름) |
| `repair_over_decide(repair_seq, approve, reason, user)` | 04-13 [한도 초과 승인]·[반려] (`WD.REPAIR.OVER`) |
| `repair_wps_change(repair_seq, wps_rev_seq, combo_no, reason, user)` | 04-13 [보수 WPS 바꾸기] (보수 용접 시작 전, `WD.JOINT.EDIT`) |
| `repair_rows(plant_seq, **cond)` | 04-13 시트 |

보수 완료(이음 `검사대기`, PWHT 다시 요구 `pwht_reset`)는 P04-04 저장(`weld_services.apply_complete`)이 한다.

## 정한 것
- 새 차수 = 그 이음의 가장 큰 보수 차수(취소 포함) + 1. `wd_repair`의 고유 (`joint_seq`, `repair_rev`) 때문에 취소된 차수 번호는 다시 쓰지 않는다.
- 보수 취소의 "보수 기록": 결함 제거 확인(`exc_at`)이나 그 차수의 용접 기록(취소 아닌 패스)이 있으면 기록이 있다. 한 번에 여러 보수를 취소할 때
  하나라도 기록이 있으면 아무것도 바꾸지 않고 거절한다. 취소한 차수의 요구 행은 지우지 않고 `src_note`를 "보수 취소(무효)"로 둔다.
- 결함 제거 확인한 사람은 POP 반장 확인 토큰(`/auth/foreman-confirm`, 기능 `WD.REPAIR.PREP`, ref `repair:{보수}`)의 사람이다. 제거한 사람은 **로그인한 작업자로 고정**한다
  (본문 `exc_by`는 없어도 되고, 있는데 로그인 작업자와 다르면 422 `exc_by_mismatch`). 확인한 사람이 로그인 작업자와 같으면 403 `self_verify`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..md.models import MdInspItem, MdWorker
from ..md.services import crew_leader
from ..nt.services import nt_put
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from ..wo.services import wo_get
from .models import WdJoint, WdJointNde, WdRepair, WdWeld, WdWps, WdWpsCombo, WdWpsRev
from .weld_services import VOID_NOTE, Actor, _code_of, _dec, hist, now, passes_of, put_photos, scene, weld_of

OPEN = ("대기", "보수중", "용접완료")
EXC_METHODS = ("가우징", "그라인딩", "절단")
EXC_CHECKS = ("MT", "PT", "VT")


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(cd: str | None, s: Session) -> str | None:
    return _sy.code_name(cd, session=s) if cd else None


def _no(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "message": message}


def _valid_rev(s: Session, wps_rev_seq: int) -> WdWpsRev | None:
    """이음 WPS의 유효 개정(그 개정이 유효가 아니면 같은 WPS의 유효 개정)."""
    rev = s.get(WdWpsRev, wps_rev_seq)
    if rev is None:
        return None
    eff = _c("1510", "유효", s)
    if rev.status == eff:
        return rev
    w = s.get(WdWps, rev.wps_seq)
    cur = s.get(WdWpsRev, w.current_rev_seq) if w is not None and w.current_rev_seq else None
    if cur is not None and cur.status == eff:
        return cur
    return s.scalars(select(WdWpsRev).where(WdWpsRev.wps_seq == rev.wps_seq, WdWpsRev.status == eff).order_by(WdWpsRev.wps_rev_seq.desc())).first() or rev


def _combo_like(s: Session, rev: WdWpsRev, combo_seq: int | None) -> int | None:
    """이음의 조합 번호로 새 개정의 조합을 맞춘다. 없으면 이음의 조합 그대로."""
    old = s.get(WdWpsCombo, combo_seq) if combo_seq else None
    if old is None:
        first = s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq).order_by(WdWpsCombo.combo_no)).first()
        return first.combo_seq if first else None
    if old.wps_rev_seq == rev.wps_rev_seq:
        return old.combo_seq
    same = s.scalars(select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq, WdWpsCombo.combo_no == old.combo_no)).first()
    return same.combo_seq if same else old.combo_seq


# ================================================================ joint_start_repair


def joint_start_repair_impl(joint_seq: int, ncr_seq: int, ncr_no: str, rework_wo_seq: int, *, session: Session | None = None) -> dict:
    s = _s(session)
    j = s.scalars(select(WdJoint).where(WdJoint.joint_seq == joint_seq).with_for_update()).first() if joint_seq is not None else None
    if j is None:
        return _no("no_such_joint", "이음이 없습니다.")
    # 1
    if j.is_void:
        return _no("void_joint", f"{j.joint_no}은(는) 무효인 이음입니다.")
    open_codes = {_c("4510", n, s) for n in OPEN}
    reps = list(s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq).order_by(WdRepair.repair_rev)))
    if any(r.status in open_codes for r in reps):
        return _no("repair_open", f"{j.joint_no}에 열린 보수가 있습니다.")
    # 2
    rw = wo_get(rework_wo_seq, session=s) if rework_wo_seq is not None else None
    orig = s.get(WoWorkorder, j.wo_seq)
    canceled = _c("4510", "취소", s)
    allowed = {j.wo_seq} | {r.rework_wo_seq for r in reps if r.status != canceled}
    if (rw is None or rw.get("work_kind_name") != "재작업" or rw.get("orig_wo_seq") not in allowed
            or orig is None or rw.get("plan_seq") != orig.plan_seq):
        return _no("wo_mismatch", "재작업지시의 작업구분·원작업지시·생산계획이 이음과 맞지 않습니다.")
    # 3
    rev_no = max([r.repair_rev for r in reps] or [0]) + 1
    rev = _valid_rev(s, j.wps_rev_seq)
    combo = _combo_like(s, rev, j.combo_seq) if rev is not None else j.combo_seq
    # 4
    # 한도는 취소되지 않은 보수 차수의 수로 본다(차수 번호는 취소된 것까지 세어 올라가도 — 유일키 `(이음, 차수)`와 무효 표시한 요구·이력이 그 번호에 걸려 있다)
    limit = _sy.env_int("wd.repair_max", 2, session=s)
    over = sum(1 for r in reps if r.status != canceled) + 1 > limit
    at = now()
    r = WdRepair(joint_seq=j.joint_seq, repair_rev=rev_no, ncr_seq=ncr_seq, ncr_no=(ncr_no or None) and str(ncr_no)[:20],
                 rework_wo_seq=rework_wo_seq, repair_wps_rev_seq=rev.wps_rev_seq if rev else j.wps_rev_seq, repair_combo_seq=combo or 0,
                 status=_c("4510", "대기", s), opened_at=at, over_limit=over, over_approval=_c("4507", "대기", s) if over else None,
                 pwht_reset=False)
    s.add(r)
    s.flush()
    # 5 검사 요구 복사(앞 차수 → 새 차수, 불합격 방법은 100%)
    prev_rev = j.repair_rev or 0
    for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.repair_rev == prev_rev).order_by(WdJointNde.nde_seq)):
        if (n.src_note or "").startswith(VOID_NOTE):
            continue
        failed = _n(n.req_status, s) == "불합격"
        s.add(WdJointNde(joint_seq=j.joint_seq, repair_rev=rev_no, insp_item_seq=n.insp_item_seq, extent_pct=100 if failed else n.extent_pct,
                         stage=n.stage, req_status=_c("4509", "대기", s), is_extra=False, src_note="보수 복사"))
    # 6
    j.repair_rev, j.repair_seq = rev_no, r.repair_seq
    hist(s, j, "보수열림", j.status, j.status, None, rev=rev_no, src="05", ref_text=f"{ncr_no or ''} / {rw.get('erp_wo_no') or ''}",
         detail=f"보수 R{rev_no} 대기" + (f" — 한도({limit}) 초과, 품질책임자 승인 필요" if over else ""), at=at)
    s.flush()
    # 7 알림
    _notify_open(s, j, r, rw, orig, over, limit)
    return {"ok": True, "repair_seq": r.repair_seq, "repair_rev": rev_no, "over_limit": over}


def _notify_open(s: Session, j: WdJoint, r: WdRepair, rw: dict, orig: WoWorkorder | None, over: bool, limit: int) -> None:
    target = {"plant_seq": j.plant_seq, "ref_table": "wd_repair", "ref_seq": r.repair_seq, "sec_grade": "사내"}
    merge = f"NCR:{r.ncr_no or r.repair_seq}"[:100]
    weldeng = [("U", u) for u in _sy.group_members("WELDENG", j.plant_seq, session=s)]
    rec = list(weldeng)
    leader = crew_leader(orig.crew_seq, session=s) if orig is not None and orig.crew_seq else None
    if leader and leader.get("user_seq") and ("U", leader["user_seq"]) not in rec:
        rec.append(("U", leader["user_seq"]))
    params = {"joint_no": j.joint_no, "rev": r.repair_rev, "ncr_no": r.ncr_no or "", "wo_no": rw.get("erp_wo_no") or ""}
    if rec:
        nt_put("WD-REPAIR-OPEN", rec, target, params, f"WD-REPAIR-OPEN:{j.joint_no}:R{r.repair_rev}"[:100], merge_key=merge, session=s)
    if over:
        rec2 = [("U", u) for u in _sy.group_members("QAMGR", j.plant_seq, session=s)]
        rec2 += [x for x in weldeng if x not in rec2]
        if rec2:
            nt_put("WD-REPAIR-LIMIT", rec2, target, {"joint_no": j.joint_no, "rev": r.repair_rev, "max": limit},
                   f"WD-REPAIR-LIMIT:{j.joint_no}:R{r.repair_rev}"[:100], merge_key=merge, session=s)


# ================================================================ joint_cancel_repair


def has_records(s: Session, r: WdRepair) -> bool:
    if r.exc_at is not None or r.exc_judge is not None:
        return True
    w = weld_of(s, r.joint_seq, r.repair_rev)
    return w is not None and bool(passes_of(s, w.weld_seq))


def joint_cancel_repair_impl(repair_seq: int | None, reason: str, *, rework_wo_seq: int | None = None, by: Actor | None = None,
                             session: Session | None = None) -> dict:
    s = _s(session)
    canceled = _c("4510", "취소", s)
    if repair_seq is not None:
        r = s.get(WdRepair, int(repair_seq))
        reps = [r] if r is not None and r.status != canceled else []
    elif rework_wo_seq is not None:
        reps = list(s.scalars(select(WdRepair).where(WdRepair.rework_wo_seq == rework_wo_seq, WdRepair.status != canceled)
                              .order_by(WdRepair.repair_seq)))
    else:
        raise ValueError("repair_seq 또는 rework_wo_seq가 필요합니다.")
    started = [r for r in reps if has_records(s, r)]
    if started:
        names = ", ".join(f"{s.get(WdJoint, r.joint_seq).joint_no} R{r.repair_rev}" for r in started)
        return _no("repair_started", f"보수 기록(결함 제거 확인·패스)이 있어 취소할 수 없습니다: {names}")
    at = now()
    for r in reps:
        j = s.get(WdJoint, r.joint_seq)
        r.status, r.cancel_reason, r.closed_at = canceled, (str(reason or "")[:200] or None), at
        for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.repair_rev == r.repair_rev)):
            n.src_note = f"{VOID_NOTE} {n.src_note or ''}".strip()[:100]
        s.flush()
        others = [x.repair_rev for x in s.scalars(select(WdRepair).where(WdRepair.joint_seq == j.joint_seq, WdRepair.status != canceled))]
        prev = max(others or [0])
        if j.repair_rev == r.repair_rev:
            j.repair_rev = prev
            j.repair_seq = None
            # 앞 차수의 판정으로 이음 상태를 다시 계산한다(앞 차수 정정 뒤 취소하면 합격으로 돌아가야 한다, 7.10절 4)
            from .insp_services import recalc_status
            from .weld_services import nde_rows

            if _n(j.status, s) in ("불합격", "합격", "검사대기") and nde_rows(s, j.joint_seq, prev):
                j.status = recalc_status(s, j, prev)
        hist(s, j, "변경", j.status, j.status, by, rev=r.repair_rev, src=(by.src if by else "05"), ref_text=r.ncr_no or "",
             detail=f"보수 R{r.repair_rev} 취소: {reason}", at=at)
    s.flush()
    return {"ok": True, "canceled": len(reps)}


# ================================================================ P04-05 결함 제거 확인


def repair_view(s: Session, r: WdRepair) -> dict:
    from .insp_services import repair_row

    j = s.get(WdJoint, r.joint_seq)
    rev = s.get(WdWpsRev, r.repair_wps_rev_seq)
    w = s.get(WdWps, rev.wps_seq) if rev else None
    combo = s.get(WdWpsCombo, r.repair_combo_seq) if r.repair_combo_seq else None
    return {**repair_row(s, r), "joint_seq": j.joint_seq, "joint_no": j.joint_no, "joint_status_name": _n(j.status, s),
            "wps": {"wps_no": w.wps_no if w else None, "rev_no": rev.rev_no if rev else None, "combo_no": combo.combo_no if combo else None,
                    "filler_class": combo.filler_class if combo else None, "preheat_min_c": combo.preheat_min_c if combo else None,
                    "interpass_max_c": combo.interpass_max_c if combo else None},
            "exc_methods": list(EXC_METHODS), "exc_checks": list(EXC_CHECKS)}


def _worker_of(s: Session, v: Any) -> int | None:
    if v in (None, ""):
        return None
    if isinstance(v, int) or str(v).isdigit() and s.get(MdWorker, int(v)) is not None:
        return int(v)
    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == str(v).strip())).first()
    if w is None:
        raise Invalid(f"없는 작업자입니다: {v}", code="bad_value")
    return w.worker_seq


def repair_excavate(repair_seq: int, wo_seq: int, body: dict, a: Actor, checked_by: int | None, *, session: Session | None = None) -> dict:
    """P04-05 [저장](5.5절, 7.11절). `body`: `{exc_method★(가우징·그라인딩·절단), exc_depth_mm?, exc_check★(MT·PT·VT 또는 검사항목 키),
    exc_judge★(합격·불합격), exc_by?(제거한 사람 — 로그인 작업자로 고정, 다른 사람이면 422 `exc_by_mismatch`), files?}`. `checked_by` = 반장 확인 토큰의 작업자(없으면 None → 403).
    ① 05가 허락하지 않으면 `WD_REPAIR_NOT_ALLOWED` ② 한도 초과 미승인 `WD_REPAIR_OVER_LIMIT` ③ 합격 → 이음 `보수`, 보수 `보수중`, 불합격은 기록만 ④ 확인한 사람 ≠ 제거한 사람."""
    s = _s(session)
    r = s.get(WdRepair, int(repair_seq))
    if r is None:
        raise NotFound("보수 차수가 없습니다.")
    sc = scene(s, wo_seq, r.joint_seq, a, "prep")
    if sc.repair is None or sc.repair.repair_seq != r.repair_seq:
        raise Conflict("이 재작업지시의 보수 차수가 아닙니다.", code="WD_JOINT_NOT_IN_WO", detail={})
    method = str(body.get("exc_method") or "").strip()
    if method not in EXC_METHODS:
        raise Invalid(f"제거 방법은 {', '.join(EXC_METHODS)} 중에서 고르십시오.", code="need_exc_method")
    chk = body.get("exc_check") or body.get("exc_check_item_seq")
    item = None
    if chk not in (None, ""):
        item = (s.get(MdInspItem, int(chk)) if str(chk).isdigit()
                else s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == str(chk).strip().upper())).first())
    if item is None or item.insp_item_cd not in EXC_CHECKS:
        raise Invalid("제거 확인 방법은 MT·PT·VT 중에서 고르십시오.", code="need_exc_check")
    judge = _code_of("6034", body.get("exc_judge"), s, "판정")
    # 제거한 사람은 로그인 작업자로 고정한다(본문으로 자기 신고하면 "확인한 사람 ≠ 제거한 사람"이 무력해진다). 본문 값은 있으면 같아야 한다
    exc_by = a.worker_seq
    if exc_by is None:
        raise Invalid("제거한 사람(로그인 작업자)을 알 수 없습니다.", code="need_worker")
    if body.get("exc_by") not in (None, "") and _worker_of(s, body.get("exc_by")) != exc_by:
        raise Invalid("제거한 사람은 로그인한 작업자입니다. 다른 사람이 제거했다면 그 사람이 로그인해 저장하십시오.", code="exc_by_mismatch")
    if checked_by is None:
        raise Forbidden("확인한 사람(검사원·반장)의 확인이 필요합니다.", code="need_foreman",
                        detail={"func_cd": "WD.REPAIR.PREP", "ref": f"repair:{r.repair_seq}"})
    if checked_by == exc_by:
        raise Forbidden("확인한 사람은 제거한 사람과 달라야 합니다.", code="self_verify")
    at = now()
    r.exc_method, r.exc_depth_mm, r.exc_check_item_seq, r.exc_judge = method, _dec(body.get("exc_depth_mm"), "제거 깊이"), item.insp_item_seq, judge
    r.exc_by, r.exc_checked_by, r.exc_at, r.exc_result_seq = exc_by, checked_by, at, sc.result["result_seq"]
    if body.get("files"):
        r.exc_attach_group_seq = put_photos(s, r.exc_attach_group_seq, body["files"], "wd_repair", r.repair_seq)
    j = sc.joint
    frm = j.status
    ok = _n(judge, s) == "합격"
    if ok:
        r.status = _c("4510", "보수중", s)
        j.status = _c("4504", "보수", s)
        hist(s, j, "보수시작", frm, j.status, a, rev=r.repair_rev, result_seq=r.exc_result_seq, ref_text=r.ncr_no or "",
             detail=f"결함 제거 확인 합격({method}, {item.insp_item_cd})")
    else:
        hist(s, j, "정정", frm, j.status, a, rev=r.repair_rev, result_seq=r.exc_result_seq, ref_text=r.ncr_no or "",
             detail=f"결함 제거 확인 불합격({method}, {item.insp_item_cd}) — 다시 제거")
    s.flush()
    return {**repair_view(s, r), "warnings": sc.warnings, "prepared": ok}


# ================================================================ 04-13 처리


def _repair_or_404(s: Session, repair_seq: Any) -> WdRepair:
    r = s.get(WdRepair, int(repair_seq)) if repair_seq not in (None, "") else None
    if r is None:
        raise NotFound("보수 차수가 없습니다.")
    return r


def _actor_hist(user: Any) -> Actor:
    return Actor(worker_seq=getattr(user, "emp_seq", None), user=user, src="관리화면")


def repair_over_decide(repair_seq: int, approve: bool, reason: str, user: Any, *, session: Session | None = None) -> WdRepair:
    """[한도 초과 승인]·[반려](7.11절, 기능 `WD.REPAIR.OVER`, 사유★)."""
    s = _s(session)
    r = _repair_or_404(s, repair_seq)
    if not str(reason or "").strip():
        raise Invalid("사유를 넣으십시오.", code="need_reason")
    if not r.over_limit:
        raise Conflict("한도 초과 보수가 아닙니다.", code="bad_status")
    if _n(r.status, s) not in OPEN:
        raise Conflict(f"{_n(r.status, s)} 상태의 보수입니다.", code="bad_status")
    r.over_approval = _c("4507", "승인" if approve else "반려", s)
    r.over_approved_by, r.over_approved_at, r.over_reason = getattr(user, "user_seq", None), now(), str(reason).strip()[:500]
    j = s.get(WdJoint, r.joint_seq)
    hist(s, j, "변경", j.status, j.status, _actor_hist(user), rev=r.repair_rev, ref_text=r.ncr_no or "",
         detail=f"보수 R{r.repair_rev} 한도 초과 {'승인' if approve else '반려'}: {reason}")
    s.flush()
    return r


def repair_wps_change(repair_seq: int, wps_rev_seq: int, combo_no: int | None, reason: str, user: Any, *, session: Session | None = None) -> WdRepair:
    """[보수 WPS 바꾸기](5.21절 ①): 보수 용접이 시작되기 전(제거 확인·패스 없음)에만, 유효 개정만."""
    s = _s(session)
    r = _repair_or_404(s, repair_seq)
    if not str(reason or "").strip():
        raise Invalid("사유를 넣으십시오.", code="need_reason")
    if _n(r.status, s) != "대기" or has_records(s, r):
        raise Conflict("보수 용접이 시작된 차수는 WPS를 바꿀 수 없습니다.", code="repair_started")
    rev = s.get(WdWpsRev, int(wps_rev_seq)) if wps_rev_seq not in (None, "") else None
    if rev is None or rev.status != _c("1510", "유효", s):
        raise Invalid("유효한 WPS 개정을 고르십시오.", code="bad_value")
    q = select(WdWpsCombo).where(WdWpsCombo.wps_rev_seq == rev.wps_rev_seq)
    q = q.where(WdWpsCombo.combo_no == int(combo_no)) if combo_no not in (None, "") else q.order_by(WdWpsCombo.combo_no)
    combo = s.scalars(q).first()
    if combo is None:
        raise Invalid("그 WPS 개정에 맞는 조합이 없습니다.", code="bad_value")
    j = s.get(WdJoint, r.joint_seq)
    from .wps_services import wps_match
    from .weldmap_services import joint_wps_cond

    m = wps_match(rev.wps_rev_seq, {**joint_wps_cond(j), "combo_seq": combo.combo_seq}, session=s)
    if not m["ok"]:
        raise Conflict(" / ".join(f["message"] for f in m["fails"]), code=m["fails"][0]["code"])
    old = f"{r.repair_wps_rev_seq}/{r.repair_combo_seq}"
    r.repair_wps_rev_seq, r.repair_combo_seq = rev.wps_rev_seq, combo.combo_seq
    w = s.get(WdWps, rev.wps_seq)
    hist(s, j, "변경", j.status, j.status, _actor_hist(user), rev=r.repair_rev, ref_text=r.ncr_no or "",
         detail=f"보수 WPS 바꿈 {old} → {w.wps_no if w else ''} Rev.{rev.rev_no} 조합 {combo.combo_no}: {reason}")
    s.flush()
    return r


def repair_rows(plant_seq: int, *, session: Session | None = None, ncr_no: str | None = None, rework_wo_no: str | None = None,
                joint_no: str | None = None, statuses: list[str] | None = None, over_only: bool = False, pjt_no: str | None = None,
                unit_no: str | None = None, repair_seq: int | None = None, limit: int = 2000) -> list[dict]:
    """04-13 시트(5.21절): 이음번호, 차수, 보수 상태, 부적합번호, 재작업지시번호·상태, 열린 일시, 한도 초과·승인, 보수 WPS, 결함 제거, 보수 용접, 재검사, 이음 상태."""
    s = _s(session)
    from .insp_services import repair_row
    from .weld_services import nde_rows, stamp_of

    q = select(WdRepair, WdJoint).join(WdJoint, WdJoint.joint_seq == WdRepair.joint_seq).where(WdJoint.plant_seq == plant_seq)
    if repair_seq:
        q = q.where(WdRepair.repair_seq == int(repair_seq))
    if ncr_no:
        q = q.where(WdRepair.ncr_no.like(f"%{ncr_no.strip()}%"))
    if joint_no:
        q = q.where(WdJoint.joint_no.like(f"%{joint_no.strip()}%"))
    if pjt_no:
        q = q.where(WdJoint.pjt_no == pjt_no)
    if unit_no:
        q = q.where(WdJoint.unit_no == unit_no)
    if rework_wo_no:
        q = q.join(WoWorkorder, WoWorkorder.wo_seq == WdRepair.rework_wo_seq).where(WoWorkorder.erp_wo_no.like(f"%{rework_wo_no.strip()}%"))
    if statuses:
        q = q.where(WdRepair.status.in_([x if len(x) == 7 and x.isdigit() else _c("4510", x, s) for x in statuses]))
    if over_only:
        q = q.where(WdRepair.over_limit == True)  # noqa: E712
    out = []
    for r, j in s.execute(q.order_by(WdJoint.joint_no, WdRepair.repair_rev).limit(limit)):
        base = repair_row(s, r)
        rw = s.get(WoWorkorder, r.rework_wo_seq)
        rev = s.get(WdWpsRev, r.repair_wps_rev_seq)
        wps = s.get(WdWps, rev.wps_seq) if rev else None
        combo = s.get(WdWpsCombo, r.repair_combo_seq) if r.repair_combo_seq else None
        w = s.get(WdWeld, r.weld_seq) if r.weld_seq else weld_of(s, j.joint_seq, r.repair_rev)
        stamps = []
        if w is not None:
            for p in passes_of(s, w.weld_seq):
                st = stamp_of(s, p.welder_seq)
                if st and st not in stamps:
                    stamps.append(st)
        reins = [n for n in nde_rows(s, j.joint_seq, r.repair_rev)]
        checker = s.get(MdWorker, r.exc_checked_by) if r.exc_checked_by else None
        out.append({**base, "joint_seq": j.joint_seq, "joint_no": j.joint_no, "wo_seq": j.wo_seq, "plant_seq": j.plant_seq,
                    "rework_status_name": _n(rw.status, s) if rw else None, "status": r.status,
                    "status_text": f"보수 대기 R{r.repair_rev}" if _n(r.status, s) == "대기" else _n(r.status, s),
                    "over_text": ("승인 대기" if _n(r.over_approval, s) == "대기" else _n(r.over_approval, s)) if r.over_limit else "",
                    "over_approved_at": r.over_approved_at, "over_reason": r.over_reason,
                    "wps_text": f"{wps.wps_no} Rev.{rev.rev_no} 조합 {combo.combo_no if combo else '-'}" if wps and rev else "",
                    "exc_text": (f"{r.exc_method or ''} / {base['exc_check'] or ''} / {base['exc_judge_name'] or ''}" if r.exc_at else ""),
                    "exc_checked_name": checker.worker_name if checker else None,
                    "weld_welders": ", ".join(stamps), "reinsp_text": " / ".join(f"{n.insp_no or '-'} {_n(n.req_status, s)}" for n in reins),
                    "joint_status_name": _n(j.status, s)})
    return out
