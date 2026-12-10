"""03 관리자호출 (MES 03 7.11절, 5.6·5.16절). POP P03-05(`pp/pop/calls.py`)와 관리 화면 03-04가 같이 부른다.

- 세션 규약은 `result_services`와 같다(`session=`, 커밋하지 않음). 거절은 `PpReject`.
- `who`(응답하는 사람): POP은 작업자 키(int), 관리 화면은 `Principal`(`emp_seq`가 작업자 키). 설치 관리자(`is_admin`)는 모든 권한.

| 처리 | 7.11절 |
|---|---|
| `call_create(ctx, data)` | 호출(같은 단말·같은 구분의 열린 호출이 있으면 그것을 돌려줌), `PP-CALL` |
| `call_receive(call_seq, who)` | 접수 — 받는 범위 판정, 호출한 작업반 띠에 "접수: 이름" |
| `call_done(call_seq, who, action_note)` | 조치완료(조치 내용★) |
| `call_cancel(call_seq, worker_seq)` | 취소(호출한 사람 또는 그 작업반 반장, 상태 `호출`일 때만) |
| `call_escalate(now)` | 무응답 상향(`PP.WATCH`) → `PP-CALL-ESC` |
| `calls_of_term(term_seq)`, `calls_to_answer(who, plant_seq)`, `call_row(call)` | P03-05 목록 |

받는 사람(7.11절, 정함): 작업·기타 = 호출한 작업반의 반장(없으면 생산관리) + 그 작업반 POP 띠. 품질 = 공장의 검사원(`INSPECTOR`),
`pp.call_quality_crew` 작업반들의 POP 띠와 그 반장, 호출한 작업반의 반장. 접수할 수 있는 사람: 반장은 자기 작업반의 작업·기타 호출과 모든 품질 호출,
검사원은 품질 호출, 상향된 호출은 생산관리도(`PP.CALL.RESPOND` 기능 필수).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.models import MdCrew, MdWorker
from ..nt.services import nt_put
from ..sy import services as _sy
from ..sy.models import SyPopTerminal
from ..wo.models import WoWorkorder
from .models import PpCall
from .result_services import PpReject, _c, _n, _s, add_event, actor, in_group, open_result, worker_name

log = logging.getLogger("mes.pp")


def _code_of(s: Session, major: str, v: Any, what: str) -> str:
    t = str(v or "").strip()
    if not t:
        raise PpReject("bad_value", f"{what}을(를) 고르십시오.")
    if len(t) == 7 and t.isdigit() and t.startswith(major):
        return t
    try:
        return _c(major, t, s)
    except LookupError:
        raise PpReject("bad_value", f"알 수 없는 {what}입니다({t}).") from None


def _reason_kind(s: Session, reason_cd: str) -> str | None:
    """호출사유(3506)의 추가 열 `호출구분`(3505 코드)."""
    for row in _sy.code_list("3506", session=s):
        if row["code"] == reason_cd:
            return row.get("attr1")
    return None


def _quality_crews(s: Session, plant_seq: int) -> list[int]:
    raw = _sy.env("pp.call_quality_crew", "WC170-A", session=s) or ""
    cds = [x.strip() for x in raw.split(",") if x.strip()]
    if not cds:
        return []
    return list(s.scalars(select(MdCrew.crew_seq).where(MdCrew.plant_seq == plant_seq, MdCrew.crew_cd.in_(cds))))


def _leader_user(s: Session, crew_seq: int | None) -> int | None:
    c = s.get(MdCrew, crew_seq) if crew_seq else None
    return _sy.user_of_worker(c.leader_worker_seq, session=s) if c and c.leader_worker_seq else None


def recipients(s: Session, call: PpCall) -> list[tuple[str, int]]:
    """`PP-CALL`의 받는 사람(머리말)."""
    out: list[tuple[str, int]] = []
    kind = _n(call.call_kind, s)
    lead = _leader_user(s, call.crew_seq)
    if kind == "품질":
        out += [("U", u) for u in _sy.group_members("INSPECTOR", call.plant_seq, session=s)]
        for c in _quality_crews(s, call.plant_seq):
            out.append(("C", c))
            lu = _leader_user(s, c)
            if lu:
                out.append(("U", lu))
        if lead:
            out.append(("U", lead))
    else:
        out.append(("C", call.crew_seq))
        if lead:
            out.append(("U", lead))
        else:
            out += [("U", u) for u in _sy.group_members("PRODCTL", call.plant_seq, session=s)]
    seen: set = set()
    return [r for r in out if not (r in seen or seen.add(r))]


def _params(s: Session, call: PpCall, **extra) -> dict:
    crew = s.get(MdCrew, call.crew_seq)
    term = s.get(SyPopTerminal, call.term_seq)
    out = {"crew": crew.crew_cd if crew else "", "term": term.term_no if term else "", "call_kind": _n(call.call_kind, s) or "",
           "reason": _n(call.call_reason, s) or "", "memo": call.memo or "", "call_seq": call.call_seq}
    out.update(extra)
    return out


def _target(call: PpCall, s: Session) -> dict:
    wo = s.get(WoWorkorder, call.wo_seq) if call.wo_seq else None
    return {"plant_seq": call.plant_seq, "ref_table": "pp_call", "ref_seq": call.call_seq, "sec_grade": wo.sec_grade if wo else None}


def _notify(s: Session, rule: str, recips: list, call: PpCall, params: dict, dedup: str) -> None:
    if not recips:
        return
    try:
        nt_put(rule, recips, _target(call, s), params, dedup[:100], None, f"CALL:{call.call_seq}" if rule == "PP-CALL" else None, session=s)
    except LookupError:
        log.warning("알림 규칙 %s이 없습니다", rule)


def _ev(s: Session, kind: str, call: PpCall, ctx: dict, detail: str) -> None:
    a = actor(ctx)
    add_event(s, kind, a, plant_seq=call.plant_seq, crew_seq=call.crew_seq, wo_seq=call.wo_seq, result_seq=call.result_seq,
              term_seq=a.term_seq or call.term_seq, ref_table="pp_call", ref_seq=call.call_seq, detail=detail)


def call_row(s: Session, c: PpCall, now: datetime | None = None) -> dict:
    """호출 한 건(5.6·5.16절의 칸)."""
    from .models import PpResult

    now = now or clock.now()
    crew, term = s.get(MdCrew, c.crew_seq), s.get(SyPopTerminal, c.term_seq)
    wo = s.get(WoWorkorder, c.wo_seq) if c.wo_seq else None
    r = s.get(PpResult, c.result_seq) if c.result_seq else None
    recv_name = worker_name(s, c.recv_worker_seq) if c.recv_worker_seq else None
    if recv_name is None and c.recv_user_seq:
        from ..sy.models import SyUser

        u = s.get(SyUser, c.recv_user_seq)
        recv_name = worker_name(s, u.worker_seq) if u and u.worker_seq else (u.user_id if u else None)
    return {"call_seq": c.call_seq, "called_at": c.called_at, "crew_seq": c.crew_seq, "crew_cd": crew.crew_cd if crew else None,
            "term_seq": c.term_seq, "term_no": term.term_no if term else None, "call_kind": c.call_kind, "call_kind_name": _n(c.call_kind, s),
            "call_reason": c.call_reason, "call_reason_name": _n(c.call_reason, s), "memo": c.memo, "called_by": c.called_by,
            "called_by_name": worker_name(s, c.called_by), "wo_seq": c.wo_seq, "erp_wo_no": wo.erp_wo_no if wo else None,
            "result_seq": c.result_seq, "result_no": r.result_no if r else None, "status": c.status, "status_name": _n(c.status, s),
            "recv_name": recv_name, "recv_at": c.recv_at, "recv_min": int((c.recv_at - c.called_at).total_seconds() // 60) if c.recv_at else None,
            "done_at": c.done_at, "action_note": c.action_note, "escalated_at": c.escalated_at,
            "elapsed_min": int(((c.done_at or c.canceled_at or now) - c.called_at).total_seconds() // 60)}


# ================================================================ 호출


def call_create(ctx: dict, data: dict, *, session: Session | None = None) -> dict:
    """호출(기능 `PP.CALL`은 부른 쪽이 막는다). `ctx` = {plant_seq, crew_seq, term_seq, worker_seq}, `data` = {call_kind★(이름·코드),
    call_reason★(그 구분의 것), memo?, wo_seq?}. 출력 = `call_row` + `existing`(같은 단말·같은 구분의 열린 호출을 돌려줬으면 참)."""
    s = _s(session)
    kind = _code_of(s, "3505", data.get("call_kind"), "호출구분")
    reason = _code_of(s, "3506", data.get("call_reason"), "호출 사유")
    rk = _reason_kind(s, reason)
    if rk and rk != kind:
        raise PpReject("bad_value", f"'{_n(reason, s)}'은(는) {_n(kind, s)} 호출의 사유가 아닙니다.")
    open_cds = [_c("3507", "호출", s), _c("3507", "접수", s)]
    old = s.scalars(select(PpCall).where(PpCall.term_seq == ctx.get("term_seq"), PpCall.call_kind == kind, PpCall.status.in_(open_cds))
                    .order_by(PpCall.call_seq.desc())).first()
    if old is not None:
        return {**call_row(s, old), "existing": True}
    wo_seq = data.get("wo_seq") or None
    res = open_result(int(wo_seq), ctx.get("worker_seq"), ctx.get("term_seq"), session=s) if wo_seq else None
    now = clock.now()
    c = PpCall(plant_seq=ctx["plant_seq"], crew_seq=ctx["crew_seq"], term_seq=ctx["term_seq"], wo_seq=int(wo_seq) if wo_seq else None,
               result_seq=res["result_seq"] if res else None, call_kind=kind, call_reason=reason,
               memo=((data.get("memo") or "").strip() or None) and data["memo"].strip()[:200], status=open_cds[0],
               called_by=ctx.get("worker_seq") or 0, called_at=now)
    s.add(c)
    s.flush()
    _notify(s, "PP-CALL", recipients(s, c), c, _params(s, c), f"PP-CALL:{c.call_seq}")
    _ev(s, "호출", c, {**ctx, "src_kind": ctx.get("src_kind") or "POP"}, f"{_n(kind, s)}: {_n(reason, s)} {c.memo or ''}".strip())
    s.flush()
    return {**call_row(s, c), "existing": False}


def _who_worker(who: Any) -> int | None:
    if who is None or isinstance(who, int):
        return who
    return getattr(who, "emp_seq", None)


def can_answer(s: Session, c: PpCall, who: Any) -> bool:
    """접수·조치완료할 수 있는 사람인가(7.11절)."""
    if _sy.is_super(who):
        return True
    if not _sy.has_func(who, "PP.CALL.RESPOND", session=s):
        return False
    w = _who_worker(who)
    kind = _n(c.call_kind, s)
    crew = s.get(MdCrew, c.crew_seq)
    if crew is not None and crew.leader_worker_seq == w:
        return True
    is_leader = w is not None and s.scalar(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == w)) is not None
    if kind == "품질" and (is_leader or in_group(s, w, "INSPECTOR")):
        return True
    if c.escalated_at is not None and in_group(s, w, "PRODCTL"):
        return True
    return False


def _get(s: Session, call_seq: int) -> PpCall:
    c = s.get(PpCall, call_seq)
    if c is None:
        raise PpReject("not_found", "없는 호출입니다.")
    return c


def _actor_cols(who: Any) -> tuple[int | None, int | None]:
    """(작업자, 사용자) — POP은 작업자, 관리 화면은 사용자."""
    if isinstance(who, int) or who is None:
        return who, None
    return None, getattr(who, "user_seq", None)


def call_receive(call_seq: int, who: Any, *, ctx: dict | None = None, session: Session | None = None) -> dict:
    s = _s(session)
    c = _get(s, call_seq)
    if _n(c.status, s) != "호출":
        raise PpReject("bad_status", f"이미 {_n(c.status, s)} 상태인 호출입니다.")
    if not can_answer(s, c, who):
        raise PpReject("forbidden", "이 호출을 받는 사람이 아닙니다.")
    wseq, useq = _actor_cols(who)
    c.status, c.recv_worker_seq, c.recv_user_seq, c.recv_at = _c("3507", "접수", s), wseq, useq, clock.now()
    s.flush()
    row = call_row(s, c)
    _notify(s, "PP-CALL", [("C", c.crew_seq)], c, _params(s, c, reason=f"접수: {row['recv_name'] or ''}", memo=""), f"PP-CALL:{c.call_seq}:recv")
    _ev(s, "호출접수", c, {**(ctx or {}), "worker_seq": wseq, "user_seq": useq, "src_kind": (ctx or {}).get("src_kind") or ("POP" if wseq else "관리화면")},
        f"접수: {row['recv_name'] or ''}")
    s.flush()
    return call_row(s, c)


def call_done(call_seq: int, who: Any, action_note: str, *, ctx: dict | None = None, session: Session | None = None) -> dict:
    s = _s(session)
    c = _get(s, call_seq)
    if _n(c.status, s) not in ("호출", "접수"):
        raise PpReject("bad_status", f"이미 {_n(c.status, s)} 상태인 호출입니다.")
    if not (action_note or "").strip():
        raise PpReject("need_reason", "조치 내용을 넣으십시오.")
    if not can_answer(s, c, who):
        raise PpReject("forbidden", "이 호출을 조치할 사람이 아닙니다.")
    wseq, useq = _actor_cols(who)
    now = clock.now()
    if c.recv_at is None:
        c.recv_worker_seq, c.recv_user_seq, c.recv_at = wseq, useq, now
    c.status, c.done_by_worker_seq, c.done_by_user_seq, c.done_at = _c("3507", "완료", s), wseq, useq, now
    c.action_note = action_note.strip()[:500]
    s.flush()
    _ev(s, "호출완료", c, {**(ctx or {}), "worker_seq": wseq, "user_seq": useq, "src_kind": (ctx or {}).get("src_kind") or ("POP" if wseq else "관리화면")},
        c.action_note)
    s.flush()
    return call_row(s, c)


def call_cancel(call_seq: int, worker_seq: int | None, *, ctx: dict | None = None, session: Session | None = None) -> dict:
    s = _s(session)
    c = _get(s, call_seq)
    if _n(c.status, s) != "호출":
        raise PpReject("bad_status", "상태가 `호출`인 호출만 취소합니다.")
    crew = s.get(MdCrew, c.crew_seq)
    if worker_seq != c.called_by and not (crew is not None and crew.leader_worker_seq == worker_seq):
        raise PpReject("forbidden", "호출한 사람이나 그 작업반 반장만 취소합니다.")
    c.status, c.canceled_at = _c("3507", "취소", s), clock.now()
    s.flush()
    _ev(s, "호출취소", c, {**(ctx or {}), "worker_seq": worker_seq}, "취소")
    s.flush()
    return call_row(s, c)


def call_escalate(now: datetime | None = None, *, session: Session | None = None) -> int:
    """`PP.WATCH`: 상태 `호출`이고 호출 뒤 `pp.call_escalate_min`(15분)이 지났고 아직 상향하지 않은 호출 → `PP-CALL-ESC`(생산관리, 반장). 상향 수."""
    s = _s(session)
    now = now or clock.now()
    limit = _sy.env_int("pp.call_escalate_min", 15, session=s)
    n = 0
    for c in s.scalars(select(PpCall).where(PpCall.status == _c("3507", "호출", s), PpCall.escalated_at.is_(None),
                                            PpCall.called_at <= now - timedelta(minutes=limit))):
        c.escalated_at = now
        recips = [("U", u) for u in _sy.group_members("PRODCTL", c.plant_seq, session=s)]
        lu = _leader_user(s, c.crew_seq)
        if lu:
            recips.append(("U", lu))
        _notify(s, "PP-CALL-ESC", list(dict.fromkeys(recips)), c, _params(s, c, min=int((now - c.called_at).total_seconds() // 60)),
                f"PP-CALL-ESC:{c.call_seq}")
        n += 1
    s.flush()
    return n


# ================================================================ 목록


def calls_of_term(term_seq: int, *, session: Session | None = None) -> list[dict]:
    """이 단말에서 한 열린 호출(호출·접수)."""
    s = _s(session)
    open_cds = [_c("3507", "호출", s), _c("3507", "접수", s)]
    return [call_row(s, c) for c in s.scalars(select(PpCall).where(PpCall.term_seq == term_seq, PpCall.status.in_(open_cds))
                                              .order_by(PpCall.called_at.desc()))]


def calls_to_answer(who: Any, plant_seq: int, *, session: Session | None = None) -> list[dict]:
    """로그인한 사람이 받는 열린 호출(그 사람이 접수할 수 있는 것만). 응답할 권한이 없으면 빈 목록."""
    s = _s(session)
    if not _sy.is_super(who) and not _sy.has_func(who, "PP.CALL.RESPOND", session=s):
        return []
    open_cds = [_c("3507", "호출", s), _c("3507", "접수", s)]
    return [call_row(s, c) for c in s.scalars(select(PpCall).where(PpCall.plant_seq == plant_seq, PpCall.status.in_(open_cds))
                                              .order_by(PpCall.called_at)) if can_answer(s, c, who)]


def worker_of(s: Session, worker_seq: int | None) -> MdWorker | None:
    return s.get(MdWorker, worker_seq) if worker_seq else None
