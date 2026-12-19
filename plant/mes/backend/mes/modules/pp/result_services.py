"""03 POP 실적 처리 본문 (MES 03 7.1~7.10절, 7.19절). `pp/services.py`의 9.9절 처리(`pp_save_result`·`pp_force_close`·
`pp_open_result`·`pp_day_summary`)와 POP·관리 화면이 이 파일을 부른다.

## 규약

- 세션: 키워드 인자 `session=`(없으면 `current_session()`). 커밋하지 않는다. 거절은 `PpReject(code, message, detail)` 예외이고,
  거절하면 부른 쪽 트랜잭션을 되돌려야 아무것도 남지 않는다(POP·관리 화면은 요청 하나 = 트랜잭션 하나라 그대로 된다).
- `ctx`(정함): `src_kind`(`POP`·`관리화면`·`배치`·`수신`), `worker_seq`(POP 작업자 또는 관리 화면 사용자의 작업자), `user_seq`(관리 화면 사용자),
  `term_seq`, `crew_seq`(단말의 작업반), `principal`(관리 화면의 `Principal` — 권한 판정에 넘긴다), `confirm_worker_seq`(반장 확인 토큰으로 확인한
  반장, `foreman_verify`의 결과).
- 시각은 `plant_common.clock`(한국 표준시, 초 단위). 수량은 `Decimal`.

## 거절 코드 (`PpReject.code`)

9.9절의 `not_open`·`cannot_start`·`stopped`·`proc_done_blocked`·`linked_records`·`worker_busy`·`time_invalid`에 구현이 더한 것(03 12절):
`not_found`, `bad_status`(그 동작을 할 수 없는 상태), `bad_qty`(수량·불량유형), `need_reason`, `confirm_required`(확인 창이 필요:
`detail.kind` = `overtime`·`lot`·`done`), `need_foreman`(반장 확인 필요: `detail.func_cd`·`detail.ref`), `forbidden`, `panel_blocked`(패널 `on_close`의
막음), `paused`(정지 중), `no_worker`(작업자가 없음), `last_worker`(마지막 작업자를 뺌), `done_by_erp`(작업지시가 ERP 완료).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.db import current_session

from ..md.models import MdCrew, MdDefectType, MdProc, MdWorker
from ..md.services import crew_members, shift_of, worker_active
from ..mt.models import MtCut, MtInput, MtProdLot
from ..nt.services import nt_put
from ..sy import services as _sy
from ..sy.models import SyPopTerminal, SyUserGroup, SyUserGroupMember
from ..wo import services as wo_s
from ..wo.models import WoPlan, WoWorkorder
from . import outbound as ob
from .models import PpEvent, PpPanelMap, PpResult, PpResultHist, PpResultWorker, PpStop, PpTermWo

log = logging.getLogger("mes.pp")

ZERO = Decimal("0")
Q5 = Decimal("0.00001")
CLOSE_BACK_MIN = 30  # 종료 시각을 지금부터 앞당길 수 있는 한도(분, 5.7절)


class PpReject(Exception):
    """실적 처리의 거절(`pp_save_result`, 7.7절). `code` = 위 머리말의 거절 코드, `message` = 사람이 읽을 문장, `detail` = 덧붙는 값."""

    def __init__(self, code: str, message: str = "", detail: dict | None = None):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message
        self.detail = detail or {}


# ================================================================ 도우미


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def _c(major: str, name: str, s: Session) -> str:
    return _sy.code(major, name, session=s)


def _n(cd: str | None, s: Session) -> str | None:
    return _sy.code_name(cd, session=s) if cd else None


def dec(v: Any, what: str = "수량") -> Decimal:
    if v is None or v == "":
        return ZERO
    try:
        return Decimal(str(v).strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise PpReject("bad_qty", f"{what}이(가) 숫자가 아닙니다.") from None


def to_dt(v: Any, what: str = "시각") -> datetime | None:
    """`datetime` 또는 ISO 글(`2026-12-16T17:20:00`, `2026-12-16 17:20`) → 초 단위 `datetime`."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.replace(microsecond=0)
    try:
        return datetime.fromisoformat(str(v).strip().replace("Z", "")).replace(microsecond=0, tzinfo=None)
    except ValueError:
        raise PpReject("time_invalid", f"{what}의 형식이 틀렸습니다({v}).") from None


def q5(d: Decimal) -> Decimal:
    return d.quantize(Q5, rounding=ROUND_HALF_UP)


def mins(sec: float) -> int:
    """초 → 분(반올림, 7.4절)."""
    return int((Decimal(str(sec)) / 60).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def worker_name(s: Session, worker_seq: int | None) -> str | None:
    w = s.get(MdWorker, worker_seq) if worker_seq else None
    return w.worker_name if w else None


def term_no(s: Session, term_seq: int | None) -> str | None:
    t = s.get(SyPopTerminal, term_seq) if term_seq else None
    return t.term_no if t else None


def in_group(s: Session, worker_seq: int | None, group_cd: str) -> bool:
    if not worker_seq:
        return False
    return s.scalar(select(SyUserGroupMember.worker_seq).join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
                    .where(SyUserGroup.group_cd == group_cd, SyUserGroupMember.worker_seq == worker_seq)) is not None


def crew_leader_seq(s: Session, crew_seq: int | None) -> int | None:
    c = s.get(MdCrew, crew_seq) if crew_seq else None
    return c.leader_worker_seq if c else None


def is_leader_of_any(s: Session, worker_seq: int | None) -> bool:
    if not worker_seq:
        return False
    return s.scalar(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == worker_seq, MdCrew.use_yn == True)) is not None  # noqa: E712


@dataclass
class Actor:
    """`ctx`를 읽은 것(머리말)."""

    src_kind: str = "POP"
    worker_seq: int | None = None
    user_seq: int | None = None
    term_seq: int | None = None
    crew_seq: int | None = None
    principal: Any = None
    confirm_worker_seq: int | None = None

    @property
    def who(self) -> Any:
        """권한 판정(`has_func`)에 넘길 사람."""
        return self.principal if self.principal is not None else self.worker_seq

    @property
    def is_super(self) -> bool:
        return _sy.is_super(self.principal)


def actor(ctx: dict | None) -> Actor:
    c = dict(ctx or {})
    p = c.get("principal")
    w = c.get("worker_seq")
    if w is None and p is not None:
        w = getattr(p, "emp_seq", None)
    u = c.get("user_seq")
    if u is None and p is not None:
        u = getattr(p, "user_seq", None)
    return Actor(src_kind=c.get("src_kind") or "POP", worker_seq=w, user_seq=u, term_seq=c.get("term_seq"), crew_seq=c.get("crew_seq"),
                 principal=p, confirm_worker_seq=c.get("confirm_worker_seq"))


def lock(s: Session, result_seq: int) -> PpResult:
    r = s.scalars(select(PpResult).where(PpResult.result_seq == result_seq).with_for_update()
                  .execution_options(populate_existing=True)).first() if result_seq else None
    if r is None:
        raise PpReject("not_found", "없는 실적입니다.")
    return r


def rows_of(s: Session, result_seq: int) -> list[PpResultWorker]:
    return list(s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == result_seq).order_by(PpResultWorker.serl)))


def stops_of(s: Session, result_seq: int) -> list[PpStop]:
    return list(s.scalars(select(PpStop).where(PpStop.result_seq == result_seq).order_by(PpStop.from_at, PpStop.stop_seq)))


def open_stop(s: Session, result_seq: int) -> PpStop | None:
    return s.scalars(select(PpStop).where(PpStop.result_seq == result_seq, PpStop.to_at.is_(None))).first()


def open_rows_of_worker(s: Session, worker_seq: int) -> list[tuple[PpResultWorker, PpResult]]:
    """그 사람이 지금 든(빠진 시각 없음) 열린(작업중) 실적의 행."""
    working = _c("3501", "작업중", s)
    return list(s.execute(select(PpResultWorker, PpResult).join(PpResult, PpResult.result_seq == PpResultWorker.result_seq)
                          .where(PpResultWorker.worker_seq == worker_seq, PpResultWorker.to_at.is_(None), PpResult.status == working)
                          .order_by(PpResult.start_at)).all())


def open_results_of_wo(s: Session, wo_seq: int) -> list[PpResult]:
    return list(s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq, PpResult.status == _c("3501", "작업중", s))
                          .order_by(PpResult.start_at, PpResult.result_seq)))


def work_date_now(s: Session, crew_seq: int, now: datetime | None = None) -> date:
    now = now or clock.now()
    try:
        return shift_of(crew_seq, now, session=s)["work_date"]
    except Exception:  # noqa: BLE001  조업 기준이 없어도 날짜는 낸다
        return now.date()


# ================================================================ 작업이력·정정 이력


def add_event(s: Session, kind: str, a: Actor, *, plant_seq: int, crew_seq: int, wo_seq: int | None = None, result_seq: int | None = None,
              term_seq: int | None = None, ref_table: str | None = None, ref_seq: int | None = None, good: Decimal | None = None,
              bad: Decimal | None = None, detail: str | None = None, at: datetime | None = None) -> PpEvent:
    e = PpEvent(occurred_at=(at or clock.now()).replace(microsecond=0), plant_seq=plant_seq, crew_seq=crew_seq,
                term_seq=term_seq if term_seq is not None else a.term_seq, src_kind=a.src_kind[:10], worker_seq=a.worker_seq,
                user_seq=a.user_seq, event_kind=_c("3503", kind, s), wo_seq=wo_seq, result_seq=result_seq, ref_table=ref_table,
                ref_seq=ref_seq, good_qty=good, bad_qty=bad, detail=(detail or None) and detail[:500])
    s.add(e)
    return e


def r_event(s: Session, kind: str, r: PpResult, a: Actor, **kw) -> PpEvent:
    kw.setdefault("term_seq", a.term_seq if a.term_seq is not None else r.term_seq)
    return add_event(s, kind, a, plant_seq=r.plant_seq, crew_seq=r.crew_seq, wo_seq=r.wo_seq, result_seq=r.result_seq, **kw)


def snapshot(s: Session, r: PpResult) -> dict:
    """정정 이력의 이전·이후(바뀐 칸만 남긴다)."""
    return {
        "start_at": r.start_at, "end_at": r.end_at, "work_date": r.work_date, "shift_kind": _n(r.shift_kind, s),
        "worked_break": bool(r.worked_break), "break_min": r.break_min, "stop_min": r.stop_min, "work_min": r.work_min,
        "worker_cnt": r.worker_cnt, "labor_hr": r.labor_hr, "rep_worker_seq": r.rep_worker_seq, "prod_qty": r.prod_qty,
        "good_qty": r.good_qty, "bad_qty": r.bad_qty, "defect_type_seq": r.defect_type_seq, "is_proc_done": bool(r.is_proc_done),
        "status": _n(r.status, s), "close_kind": _n(r.close_kind, s), "remark": r.remark, "confirmed_by": r.confirmed_by,
        "workers": [[w.worker_seq, _n(w.role, s), w.from_at, w.to_at, bool(w.is_rep)] for w in rows_of(s, r.result_seq)],
        "stops": [[p.stop_seq, _n(p.stop_reason, s), p.from_at, p.to_at] for p in stops_of(s, r.result_seq)],
    }


def _js(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False, default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v))


def add_hist(s: Session, r: PpResult, act: str, a: Actor, before: dict, after: dict, *, reason: str | None = None,
             at: datetime | None = None) -> None:
    keys = [k for k in after if before.get(k) != after.get(k)] if before else list(after)
    s.add(PpResultHist(result_seq=r.result_seq, seq_no=r.seq_no or 0, act=_c("3503", act, s),
                       before_json=_js({k: before.get(k) for k in keys}) if before else "{}", after_json=_js({k: after.get(k) for k in keys}),
                       reason=(reason or None) and reason[:500], src_kind=a.src_kind[:10], worker_seq=a.worker_seq, user_seq=a.user_seq,
                       confirm_worker_seq=a.confirm_worker_seq, occurred_at=(at or clock.now()).replace(microsecond=0)))


# ================================================================ 작업시간·공수 계산 (7.4절)


def _ov(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> float:
    return max(0.0, (min(a1, b1) - max(a0, b0)).total_seconds())


def breaks_of(s: Session, r: PpResult) -> list[tuple[datetime, datetime]]:
    """그 실적의 조업 휴게 구간(시작 시각의 근무일·조업). 조업외 시작이거나 휴게 중 작업이면 없다."""
    if r.worked_break or r.is_overtime:
        return []
    try:
        sh = shift_of(r.crew_seq, r.start_at, session=s)
    except Exception:  # noqa: BLE001
        return []
    if sh.get("shift_kind") in (None, "조업외"):
        return []
    return [(b["start_at"], b["end_at"]) for b in sh.get("breaks") or []]


def window_net(w0: datetime, w1: datetime, brks: list, stops: list) -> tuple[float, float, float]:
    """구간 [w0, w1]의 (휴게 초, 정지 초, 일한 초). 정지 중 휴게와 겹친 부분은 정지에서 뺀다(두 번 빼지 않게)."""
    if w1 <= w0:
        return 0.0, 0.0, 0.0
    total = (w1 - w0).total_seconds()
    brk = sum(_ov(w0, w1, b0, b1) for b0, b1 in brks)
    stp = 0.0
    for p0, p1 in stops:
        a0, a1 = max(w0, p0), min(w1, p1)
        if a1 <= a0:
            continue
        stp += (a1 - a0).total_seconds() - sum(_ov(a0, a1, b0, b1) for b0, b1 in brks)
    return brk, stp, max(0.0, total - brk - stp)


def compute(s: Session, r: PpResult, end_at: datetime | None = None, *, save: bool = True) -> dict:
    """7.4절 계산. `end_at`이 없으면 실적의 종료 시각(작업중이면 지금). 열린 행·정지는 그 시각까지로 센다.
    `save`면 실적·작업자·정지 행의 계산 칸에 쓴다. 출력 {break_min, stop_min, work_min, worker_cnt, labor_hr, persons{worker_seq: min}}."""
    end = end_at or r.end_at or clock.now()
    brks = breaks_of(s, r)
    stops = stops_of(s, r.result_seq)
    ivs = [(p.from_at, p.to_at or end) for p in stops]
    b, p, w = window_net(r.start_at, end, brks, ivs)
    persons: dict[int, int] = {}
    rows = rows_of(s, r.result_seq)
    for row in rows:
        f, t = max(row.from_at, r.start_at), min(row.to_at or end, end)
        rb, rp, rw = window_net(f, t, brks, ivs)
        wm = mins(rw)
        persons[row.worker_seq] = persons.get(row.worker_seq, 0) + wm
        if save:
            row.break_min, row.stop_min, row.work_min = mins(rb), mins(rp), wm
            row.labor_hr = q5(Decimal(wm) / 60)
    if save:
        for st in stops:
            a0, a1 = max(r.start_at, st.from_at), min(end, st.to_at or end)
            net = 0.0 if a1 <= a0 else (a1 - a0).total_seconds() - sum(_ov(a0, a1, b0, b1) for b0, b1 in brks)
            st.stop_min = mins(max(net, 0.0))
    out = {"break_min": mins(b), "stop_min": mins(p), "work_min": mins(w), "worker_cnt": len({x.worker_seq for x in rows}),
           "labor_hr": q5(Decimal(sum(persons.values())) / 60), "persons": persons}
    if save:
        r.break_min, r.stop_min, r.work_min = out["break_min"], out["stop_min"], out["work_min"]
        r.worker_cnt, r.labor_hr = out["worker_cnt"], out["labor_hr"]
        reps = [x for x in rows if x.is_rep]
        if reps:
            r.rep_worker_seq = reps[0].worker_seq
    return out


# ================================================================ 패널 (5.2절, 7.19절)


def _panel_specs():
    from . import services as pps  # PANELS는 services가 가진다(시험이 바꿔 끼운다)

    return pps.PANELS


def panels_for(s: Session, plant_seq: int, proc_seq: int) -> list[dict]:
    """공정의 사용 중인 패널(⑥·⑦). `[{map_seq, slot, slot_name, panel_cd, owner_doc, spec(등록 안 됐으면 None)}]`(작업조건 먼저)."""
    specs = _panel_specs()
    rows = list(s.scalars(select(PpPanelMap).where(PpPanelMap.plant_seq == plant_seq, PpPanelMap.proc_seq == proc_seq,
                                                   PpPanelMap.use_yn == True).order_by(PpPanelMap.slot, PpPanelMap.sort_no)))  # noqa: E712
    return [{"map_seq": m.map_seq, "slot": m.slot, "slot_name": _n(m.slot, s), "panel_cd": m.panel_cd, "owner_doc": m.owner_doc,
             "spec": specs.get(m.panel_cd)} for m in rows]


def result_ctx(s: Session, r: PpResult | None) -> dict | None:
    """패널 `ctx`의 `result`(5.2절)."""
    if r is None:
        return None
    return {"result_seq": r.result_seq, "result_no": r.result_no, "status": _n(r.status, s), "start_at": r.start_at,
            "workers": [{"worker_seq": w.worker_seq, "role": _n(w.role, s), "from_at": w.from_at, "to_at": w.to_at} for w in rows_of(s, r.result_seq)],
            "paused": open_stop(s, r.result_seq) is not None}


def panel_ctx(s: Session, wo_seq: int, *, worker_seq: int | None, term_seq: int | None, crew_seq: int | None,
              result: PpResult | None, now: datetime | None = None) -> dict:
    """틀이 패널에 주는 `ctx`(5.2절)."""
    wo = wo_s.wo_get(wo_seq, session=s) or {}
    now = now or clock.now()
    crew = crew_seq or wo.get("crew_seq")
    sh = None
    try:
        sh = shift_of(crew, now, session=s) if crew else None
    except Exception:  # noqa: BLE001
        sh = None
    return {"plant_seq": wo.get("plant_seq"), "crew_seq": crew, "term_seq": term_seq, "worker_seq": worker_seq, "wo": wo,
            "result": result_ctx(s, result), "work_date": sh["work_date"] if sh else now.date(),
            "shift_kind": sh["shift_kind"] if sh else None, "now": now}


def panel_states(s: Session, wo_seq: int, ctx: dict, *, frame_block: str | None = None) -> list[dict]:
    """⑥·⑦ 패널의 `state(ctx)`를 한 번씩 부른다. 등록되지 않은 패널은 "준비 중"(state None). `frame_block`(틀이 먼저 막는 사유)이 있으면
    `can_save = False`로 덮어쓴다(5.2절). 출력 `[{slot_name, panel_cd, owner_doc, registered, state, notice}]`."""
    w = s.get(WoWorkorder, wo_seq)
    out = []
    for p in panels_for(s, w.plant_seq, w.proc_seq) if w else []:
        item = {"slot_name": p["slot_name"], "panel_cd": p["panel_cd"], "owner_doc": p["owner_doc"], "registered": p["spec"] is not None,
                "state": None, "notice": None}
        if p["spec"] is None:
            item["notice"] = f"패널 준비 중({p['panel_cd']})"
        else:
            try:
                st = dict(p["spec"].state(ctx) or {})
            except NotImplementedError:
                item["registered"] = False
                item["notice"] = f"패널 미구현({p['panel_cd']})"
                st = None
            except Exception as e:  # noqa: BLE001  패널 하나의 오류가 틀을 멈추지 않게. 공정완료는 막는다
                log.exception("패널 state 오류: %s", p["panel_cd"])
                st = {"can_save": False, "can_proc_done": False, "block_codes": [f"PANEL_ERROR"],
                      "messages": [f"{p['panel_cd']} 패널 오류: {e}"], "progress": None, "pending_input": False, "selection": None}
            if st is not None:
                st.setdefault("block_codes", [])
                st.setdefault("messages", [])
                if frame_block:
                    st["can_save"] = False
                    st["frame_block"] = frame_block
                item["state"] = st
        out.append(item)
    return out


def linked_total(s: Session, r: PpResult) -> tuple[int, list[dict], list[str]]:
    """실적에 묶인 기록 수(7.8절): 등록된 모든 패널의 `linked_count` + 절단 기록(취소 제외). (합, [{panel_cd, count}], 경고)."""
    from ..mt.cut_services import CANCEL_MARK

    details, warns = [], []
    cuts = [c for c in s.scalars(select(MtCut).where(MtCut.result_seq == r.result_seq)) if not (c.remark or "").startswith(CANCEL_MARK)]
    if cuts:
        details.append({"panel_cd": "PP_CUT", "count": len(cuts), "label": "절단 기록"})
    for cd, spec in _panel_specs().items():
        if cd == "PP_CUT":
            continue
        try:
            n = int(spec.linked_count(r.result_seq) or 0)
        except NotImplementedError:
            warns.append(f"묶인 기록 수 미구현({cd})")
            continue
        if n:
            details.append({"panel_cd": cd, "count": n, "label": f"{cd} 기록"})
    return sum(d["count"] for d in details), details, warns


def _on_close(s: Session, r: PpResult, a: Actor, *, can_block: bool) -> tuple[list[str], list[str]]:
    """패널 `on_close(ctx)`(5.2절). (막는 문구, 경고)."""
    w = s.get(WoWorkorder, r.wo_seq)
    ctx = panel_ctx(s, r.wo_seq, worker_seq=a.worker_seq, term_seq=a.term_seq or r.term_seq, crew_seq=r.crew_seq, result=r)
    blocks, warns = [], []
    for p in panels_for(s, w.plant_seq, w.proc_seq):
        if p["spec"] is None:
            continue
        try:
            res = p["spec"].on_close(ctx)
        except NotImplementedError:
            warns.append(f"{p['panel_cd']} 종료 처리 미구현")
            continue
        except Exception as e:  # noqa: BLE001
            if can_block:
                raise
            log.exception("패널 on_close 오류(%s)", p["panel_cd"])
            warns.append(f"{p['panel_cd']} 종료 처리 오류: {e}")
            continue
        if isinstance(res, dict) and res.get("block"):
            msgs = [str(m) for m in (res.get("messages") or [f"{p['panel_cd']} 패널이 종료를 막았습니다."])]
            (blocks if can_block else warns).extend(msgs)
        elif isinstance(res, dict) and res.get("messages"):
            warns.extend(str(m) for m in res["messages"])
    return blocks, warns


# ================================================================ 공정완료 판정 (7.6절)


def _prior_qty(s: Session, wo_seq: int, exclude: int | None) -> tuple[Decimal, Decimal]:
    done = _c("3501", "종료", s)
    q = select(func.coalesce(func.sum(PpResult.good_qty), 0), func.coalesce(func.sum(PpResult.bad_qty), 0)).where(
        PpResult.wo_seq == wo_seq, PpResult.status == done)
    if exclude:
        q = q.where(PpResult.result_seq != exclude)
    g, b = s.execute(q).one()
    return Decimal(str(g)), Decimal(str(b))


def default_good(s: Session, wo: WoWorkorder, exclude: int | None) -> Decimal:
    """끝내는 실적의 양품 기본값 = 지시수량 − 앞 실적 양품 누계(단품은 1, 7.1절)."""
    g, _b = _prior_qty(s, wo.wo_seq, exclude)
    return max(ZERO, wo.wo_qty - g)


def pp_can_proc_done(wo_seq: int, result_seq: int | None = None, ctx: dict | None = None, *, qty: dict | None = None,
                     check_func: bool = True, session: Session | None = None) -> dict:
    """공정완료를 켤 수 있는가(7.6절 `pp_can_proc_done(wo_seq, result_seq)`). 종료 확인 창이 열릴 때와 저장 때 부른다.

    `qty` = 이 실적의 {good_qty, bad_qty, defect_type_seq}(없으면 양품 기본값). 출력(정함): `{ok, reasons[], codes[], warnings[],
    good_qty(기본 양품), panels[{panel_cd, slot_name, can_proc_done, messages}], weld: wo_weld_done 결과 | None}`.
    용접 판정(04)·패널이 아직 없으면 막지 않고 `warnings[]`에 "미구현"을 싣는다(조용히 통과시키지 않는다).
    """
    s = _s(session)
    a = actor(ctx)
    reasons, codes, warns = [], [], []
    w = s.get(WoWorkorder, wo_seq)
    if w is None:
        return {"ok": False, "reasons": ["없는 작업지시입니다."], "codes": ["not_found"], "warnings": [], "good_qty": ZERO, "panels": [], "weld": None}
    # 1 기능
    if check_func and a.who is not None and not _sy.has_func(a.who, "PP.PROC_DONE", session=s):
        reasons.append("공정완료는 반장·검사원이 합니다 — 관리자호출")
        codes.append("PP_NO_FUNC")
    # 2 작업지시
    can = wo_s.wo_can_start(wo_seq, None, session=s)
    if not can["ok"] and can["code"] in ("canceled", "done", "not_dispatched", "stopped", "not_found"):
        reasons.append(can["message"])
        codes.append(f"PP_WO_{can['code'].upper()}")
    elif not can["ok"] and can["code"] == "proc_done":
        mine = result_seq and s.scalar(select(PpResult.result_seq).where(PpResult.result_seq == result_seq, PpResult.is_proc_done == True))  # noqa: E712
        if not mine:
            reasons.append(can["message"])
            codes.append("PP_WO_PROC_DONE")
    # 3 다른 열린 실적
    others = [r for r in open_results_of_wo(s, wo_seq) if r.result_seq != result_seq]
    if others:
        reasons.append(f"다른 열린 작업 {len(others)}건을 먼저 종료하세요(" + ", ".join(
            f"{term_no(s, r.term_seq) or '관리화면'} {r.result_no}" for r in others) + ")")
        codes.append("PP_OTHER_OPEN")
    # 4 공정완료 실적은 하나
    done = _c("3501", "종료", s)
    pd = s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq, PpResult.status == done, PpResult.is_proc_done == True,  # noqa: E712
                                          PpResult.result_seq != (result_seq or -1))).first()
    if pd is not None:
        reasons.append(f"이미 공정완료 실적 {pd.result_no}가 있습니다")
        codes.append("PP_ALREADY_DONE")
    # 5 수량
    gd = default_good(s, w, result_seq)
    q = qty or {}
    g = dec(q.get("good_qty")) if q.get("good_qty") not in (None, "") else (ZERO if dec(q.get("bad_qty")) > 0 else gd)
    b = dec(q.get("bad_qty"))
    pg, pb = _prior_qty(s, wo_seq, result_seq)
    if not (pg + g >= w.wo_qty or (pg + pb + g + b >= w.wo_qty and b > 0 and q.get("defect_type_seq"))):
        reasons.append("양품이 지시수량에 모자랍니다" if b <= 0 else "불량으로 끝내려면 불량유형(불량코드)을 고르십시오")
        codes.append("PP_QTY")
    # 6 패널
    res = s.get(PpResult, result_seq) if result_seq else None
    pctx = panel_ctx(s, wo_seq, worker_seq=a.worker_seq, term_seq=a.term_seq, crew_seq=w.crew_seq, result=res)
    panels = []
    for p in panel_states(s, wo_seq, pctx):
        st = p["state"]
        if st is None:
            warns.append(p["notice"] or f"패널 준비 중({p['panel_cd']})")
            panels.append({"panel_cd": p["panel_cd"], "slot_name": p["slot_name"], "can_proc_done": None, "messages": []})
            continue
        ok = bool(st.get("can_proc_done"))
        panels.append({"panel_cd": p["panel_cd"], "slot_name": p["slot_name"], "can_proc_done": ok, "messages": st.get("messages") or []})
        if not ok:
            reasons.extend(st.get("messages") or [f"{p['panel_cd']} 패널이 공정완료를 허락하지 않습니다"])
            codes.extend(st.get("block_codes") or [f"{p['panel_cd']}_BLOCK"])
    # 7 용접 공정
    weld = None
    proc = s.get(MdProc, w.proc_seq)
    if proc is not None and proc.proc_cd in wo_s.weld_proc_cds(session=s):
        from ..wd import services as wd_s  # 부를 때마다 모듈 속성으로 찾는다(시험이 바꿔 끼운다)

        try:
            weld = wd_s.wo_weld_done(wo_seq, session=s)
        except NotImplementedError:
            warns.append("용접 완료 판정 미구현(04) — 반장이 이음을 직접 확인하십시오")
        else:
            if not weld.get("done"):
                reasons.append(weld.get("message") or "용접이 끝나지 않은 이음이 있습니다")
                codes.append("WD_NOT_DONE")
    return {"ok": not reasons, "reasons": reasons, "codes": codes, "warnings": warns, "good_qty": gd, "panels": panels, "weld": weld}


# ================================================================ 작업지시 상태 (4.4절)


def set_wo(s: Session, wo_seq: int, to: str, reason: str, a: Actor, result_no: str | None, *, crew_seq: int | None = None,
           at: datetime | None = None) -> dict:
    ctx = {"src_kind": a.src_kind if a.src_kind in ("POP", "관리화면", "배치", "수신") else "POP", "result_no": result_no,
           "worker_seq": a.worker_seq, "term_seq": a.term_seq, "user_seq": a.user_seq, "crew_seq": crew_seq, "at": at}
    try:
        return wo_s.wo_set_status(wo_seq, to, reason, ctx, session=s)
    except wo_s.WoReject as e:
        code = e.code if e.code in ("cannot_start", "stopped", "done_by_erp") else "bad_status"
        raise PpReject(code, e.message, {"wo_code": e.code, **(e.detail or {})}) from None


def _lot_done(s: Session, r: PpResult, wo: WoWorkorder, a: Actor, on: bool) -> None:
    """마지막 공정의 공정완료 → 생산 Lot 완성·생산입고 대상(7.17절). `on=False`면 되돌림(생산중 + 대상취소)."""
    lot = s.get(MtProdLot, r.prod_lot_seq) if r.prod_lot_seq else None
    rework = wo.work_kind == _c("6011", "재작업", s)
    if on:
        if not wo.is_last_proc or rework or lot is None:
            return
        if r.good_qty > 0:
            lot.status = _c("3517", "완성", s)
            lot.done_result_seq, lot.done_at, lot.last_wo_seq = r.result_seq, r.end_at, wo.wo_seq
            seq = ob.enqueue_prod_target(s, r, "대상")
            lot.in_target_seq_no = seq
        elif r.bad_qty > 0:
            lot.status = _c("3517", "폐기", s)
            lot.done_result_seq, lot.done_at, lot.last_wo_seq = r.result_seq, r.end_at, wo.wo_seq
    else:
        if r.in_target_seq_no:
            seq = ob.enqueue_prod_target(s, r, "대상취소")
            if lot is not None:
                lot.in_target_seq_no = seq
        if lot is not None and lot.done_result_seq == r.result_seq:
            lot.status = _c("3517", "생산중", s)
            lot.done_result_seq = lot.done_at = None


# ================================================================ 시작 (7.2절)


def _role_of(s: Session, wo_seq: int, worker_seq: int, role: Any) -> str:
    if role:
        t = str(role).strip()
        if len(t) == 7 and t.isdigit():
            return t
        try:
            return _c("2506", t, s)
        except LookupError:
            raise PpReject("bad_value", f"알 수 없는 역할입니다({t}).") from None
    for x in wo_s.wo_assignees(wo_seq, session=s):
        if x["worker_seq"] == worker_seq:
            return x["role"]
    return _c("2506", "작업자", s)


def resolve_worker(s: Session, item: Any) -> MdWorker:
    """`{worker_seq}`·`{emp_no}`·int(키)·str(사번) → 작업자."""
    key = (item.get("worker_seq") or item.get("emp_no")) if isinstance(item, dict) else item
    w = None
    if isinstance(key, int) and not isinstance(key, bool):
        w = s.get(MdWorker, key)
    elif isinstance(key, str) and key.strip():
        w = s.scalars(select(MdWorker).where(MdWorker.emp_no == key.strip())).first()
    if w is None or w.erp_deleted:
        raise PpReject("not_found", f"없는 작업자입니다({key}).")
    return w


def _busy_rows(s: Session, worker_seqs: list[int], exclude_result: int | None) -> list[dict]:
    out = []
    for ws in worker_seqs:
        for row, res in open_rows_of_worker(s, ws):
            if res.result_seq == exclude_result:
                continue
            out.append({"worker_seq": ws, "worker_name": worker_name(s, ws), "result_seq": res.result_seq, "result_no": res.result_no,
                        "term_no": term_no(s, res.term_seq), "serl": row.serl})
    return out


def move_out(s: Session, busy: list[dict], a: Actor, at: datetime) -> None:
    """다른 열린 실적의 행을 지금 시각으로 닫는다(7.3절 "한 사람 한 실적"). 그 실적의 마지막 사람이면 거절."""
    for b in busy:
        res = s.get(PpResult, b["result_seq"])
        open_left = [x for x in rows_of(s, res.result_seq) if x.to_at is None and x.worker_seq != b["worker_seq"]]
        if not open_left:
            raise PpReject("worker_busy", f"{b['worker_name']}은(는) {b['term_no'] or ''} {b['result_no']}의 마지막 작업자입니다. 그 작업을 먼저 종료하십시오.",
                           {"workers": [b], "confirmable": False})
        for row in rows_of(s, res.result_seq):
            if row.worker_seq == b["worker_seq"] and row.to_at is None:
                row.to_at, row.leave_reason = at, "다른 작업으로 이동"
                if row.is_rep:
                    row.is_rep = False
                    open_left[0].is_rep = True
                    res.rep_worker_seq = open_left[0].worker_seq
        res.last_activity_at = at
        r_event(s, "작업자빠짐", res, a, detail=f"{b['worker_name']} 다른 작업으로 이동")


def _lot_for_start(s: Session, wo: WoWorkorder, data: dict) -> MtProdLot:
    from ..mt.services import prod_lot_of

    lots = list(s.scalars(select(MtProdLot).where(MtProdLot.plan_seq == wo.plan_seq).order_by(MtProdLot.prod_lot_seq)))
    if data.get("prod_lot_seq"):
        lot = next((x for x in lots if x.prod_lot_seq == int(data["prod_lot_seq"])), None)
        if lot is None:
            raise PpReject("bad_value", "그 생산계획의 생산 Lot이 아닙니다.")
        return lot
    live = [x for x in lots if _n(x.status, s) == "생산중"]
    if len(live) > 1:
        raise PpReject("confirm_required", "생산 Lot을 고르십시오.", {"kind": "lot", "lots": [
            {"prod_lot_seq": x.prod_lot_seq, "lot_no": x.lot_no, "qty": x.qty, "is_default": bool(x.is_default)} for x in live]})
    lp = prod_lot_of(wo.plan_seq, True, session=s)
    return s.get(MtProdLot, lp["prod_lot_seq"])


def set_term_wo(s: Session, term_seq: int | None, wo_seq: int | None, worker_seq: int | None) -> None:
    if not term_seq:
        return
    row = s.get(PpTermWo, term_seq)
    now = clock.now()
    if row is None:
        s.add(PpTermWo(term_seq=term_seq, wo_seq=wo_seq, selected_by=worker_seq or 0, selected_at=now))
    else:
        row.wo_seq, row.selected_by, row.selected_at = wo_seq, worker_seq or 0, now


def _op_start(s: Session, a: Actor, data: dict) -> dict:
    try:
        wo_seq = int(data.get("wo_seq"))
    except (TypeError, ValueError):
        raise PpReject("not_found", "작업지시를 고르십시오.") from None
    wo = s.get(WoWorkorder, wo_seq)
    if wo is None:
        raise PpReject("not_found", "없는 작업지시입니다.")
    crew_seq = a.crew_seq or wo.crew_seq
    now = clock.now()
    # 2. 로그인한 작업자가 이미 이 작업지시의 열린 실적에 들었으면 그 실적
    if a.worker_seq:
        for _row, res in open_rows_of_worker(s, a.worker_seq):
            if res.wo_seq == wo_seq:
                return {"result_seq": res.result_seq, "result_no": res.result_no, "seq_no": res.seq_no, "existing": True, "warnings": []}
    # 3. 시작 판정
    can = wo_s.wo_can_start(wo_seq, crew_seq, session=s)
    if not can["ok"]:
        raise PpReject("stopped" if can["code"] == "stopped" else "cannot_start", can["message"], dict(can))
    warnings = [can["warn"]] if can.get("warn") else []
    # 5. 근무일·조업
    sh = shift_of(crew_seq, now, session=s)
    overtime = sh["shift_kind"] == "조업외"
    if overtime and a.src_kind == "POP" and not data.get("confirm_overtime"):
        raise PpReject("confirm_required", "조업 시간이 아닙니다. 잔업으로 시작합니까?", {"kind": "overtime"})
    # 4. 작업자 묶음
    wanted = data.get("workers") or ([{"worker_seq": a.worker_seq}] if a.worker_seq else [])
    people: list[tuple[MdWorker, str]] = []
    for it in wanted:
        w = resolve_worker(s, it)
        if any(p.worker_seq == w.worker_seq for p, _ in people):
            continue
        if not worker_active(w.worker_seq, sh["work_date"], session=s):
            warnings.append(f"{w.worker_name}: 재직·계약기간 밖이라 넣지 않았습니다")
            continue
        people.append((w, _role_of(s, wo_seq, w.worker_seq, it.get("role") if isinstance(it, dict) else None)))
    if not people:
        raise PpReject("no_worker", "작업자가 없습니다.")
    busy = _busy_rows(s, [p.worker_seq for p, _ in people], None)
    if busy:
        if not data.get("confirm_move"):
            raise PpReject("worker_busy", " · ".join(f"{b['term_no'] or ''} {b['result_no']} 작업에서 {b['worker_name']}을(를) 빼고 넣습니까?"
                                                     for b in busy), {"workers": busy, "confirmable": True})
        move_out(s, busy, a, now)
    # 6. 생산 Lot
    lot = _lot_for_start(s, wo, data)
    # 7. 실적번호
    result_no = _sy.next_no("PP_RESULT", sh["work_date"], session=s)
    roster = {m["worker_seq"] for m in crew_members(crew_seq, sh["work_date"], session=s)} if crew_seq else set()
    rep_seq = a.worker_seq if any(p.worker_seq == a.worker_seq for p, _ in people) else people[0][0].worker_seq
    if data.get("rep_worker_seq") and any(p.worker_seq == int(data["rep_worker_seq"]) for p, _ in people):
        rep_seq = int(data["rep_worker_seq"])
    r = PpResult(result_no=result_no, plant_seq=wo.plant_seq, wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq,
                 item_seq=wo.item_seq, wc_seq=wo.disp_wc_seq or wo.erp_wc_seq, crew_seq=crew_seq, term_seq=a.term_seq,
                 work_date=sh["work_date"], shift_kind=None if overtime else _c("1506", sh["shift_kind"], s), is_overtime=overtime,
                 status=_c("3501", "작업중", s), start_at=now, break_min=0, worked_break=False, stop_min=0, work_min=0,
                 worker_cnt=len(people), labor_hr=ZERO, rep_worker_seq=rep_seq, prod_qty=ZERO, good_qty=ZERO, bad_qty=ZERO,
                 is_proc_done=False, prod_lot_seq=lot.prod_lot_seq, lot_no=lot.lot_no, seq_no=0, started_by=a.worker_seq or 0,
                 last_activity_at=now, src_kind=a.src_kind[:10], pjt_no=wo.pjt_no, unit_no=wo.unit_no, wbs_key=wo.wbs_key,
                 sec_grade=wo.sec_grade, data_origin=wo.data_origin)
    s.add(r)
    s.flush()
    for i, (w, role) in enumerate(people, start=1):
        s.add(PpResultWorker(result_seq=r.result_seq, serl=i, worker_seq=w.worker_seq, role=role, is_rep=w.worker_seq == rep_seq,
                             other_crew=w.worker_seq not in roster, from_at=now, added_by=a.worker_seq or w.worker_seq))
    s.flush()
    # 9. 작업지시 상태 배분 → 진행 (진행이면 그대로)
    set_wo(s, wo.wo_seq, "진행", "시작", a, result_no, crew_seq=crew_seq, at=now)
    # 10. 작업이력
    r_event(s, "시작", r, a, detail=f"{result_no} {worker_name(s, rep_seq) or ''}")
    for w, role in people:
        if w.worker_seq != rep_seq:
            r_event(s, "작업자추가", r, a, detail=f"{w.worker_name}({_n(role, s)}), 넣은 사람 {worker_name(s, a.worker_seq) or ''}")
    set_term_wo(s, a.term_seq, wo.wo_seq, a.worker_seq)
    s.flush()
    return {"result_seq": r.result_seq, "result_no": result_no, "seq_no": 0, "existing": False, "warnings": warnings,
            "lot_no": lot.lot_no}


# ================================================================ 수량 (7.1절)


def _defect(s: Session, data: dict) -> int | None:
    if data.get("defect_type_seq"):
        return int(data["defect_type_seq"])
    cd = data.get("defect_type_cd")
    if cd:
        dt = s.scalars(select(MdDefectType).where(MdDefectType.defect_type_cd == str(cd).strip())).first()
        if dt is None:
            raise PpReject("bad_qty", f"없는 불량유형입니다({cd}).")
        return dt.defect_type_seq
    return None


def output_kind(s: Session, crew_seq: int) -> str:
    c = s.get(MdCrew, crew_seq)
    return (_n(c.output_kind, s) if c else None) or "단품"


def decide_qty(s: Session, r: PpResult, wo: WoWorkorder, data: dict, proc_done: bool) -> tuple[Decimal, Decimal, int | None]:
    """(양품, 불량, 불량유형) — 7.1절·5.7절 수량 규칙."""
    good = dec(data["good_qty"], "양품") if data.get("good_qty") not in (None, "") else None
    bad = dec(data.get("bad_qty"), "불량")
    if (good is not None and good < 0) or bad < 0:
        raise PpReject("bad_qty", "수량은 0 이상입니다.")
    defect = _defect(s, data)
    if output_kind(s, r.crew_seq) == "단품":
        if not proc_done:
            if (good or ZERO) != 0 or bad != 0:
                raise PpReject("bad_qty", "산출유형 단품: 공정완료를 켜지 않은 실적의 수량은 0입니다.")
            return ZERO, ZERO, None
        # 7.1절 "끝내는 실적": 양품 = 지시수량 − 앞 실적 양품 누계, 폐기된 단품이면 양품 0 + 불량(남은 수량을 넘지 않음). 값이 와도 서버가 가린다
        left = default_good(s, wo, r.result_seq)
        if bad > 0:
            if good:
                raise PpReject("bad_qty", "산출유형 단품: 폐기(불량)로 끝내는 실적의 양품은 0입니다.")
            if bad > left:
                raise PpReject("bad_qty", f"산출유형 단품: 불량수량이 남은 수량({left.normalize():f})을 넘습니다.")
            good = ZERO
        elif good is None:
            good = left
        elif good != left:
            raise PpReject("bad_qty", f"산출유형 단품: 공정완료 실적의 양품은 지시수량 기준 {left.normalize():f}입니다"
                                      f"(넘치거나 모자라게 넣을 수 없습니다).")
    else:
        good = good or ZERO
        pg, pb = _prior_qty(s, wo.wo_seq, r.result_seq)
        if pg + pb + good + bad > wo.wo_qty:
            raise PpReject("bad_qty", f"양품·불량 누계가 지시수량({wo.wo_qty.normalize():f})을 넘습니다.")
    if bad > 0 and not defect:
        raise PpReject("bad_qty", "불량을 넣으면 불량유형(불량코드)을 고르십시오.")
    return good, bad, (defect if bad > 0 else None)


# ================================================================ 종료 (7.7절)


def _close_rows(s: Session, r: PpResult, end: datetime, stop_kind: str, a: Actor) -> None:
    for st in stops_of(s, r.result_seq):
        if st.to_at is None:
            st.to_at, st.end_kind, st.ended_by = max(end, st.from_at), stop_kind, a.worker_seq
    for row in rows_of(s, r.result_seq):
        if row.to_at is None:
            row.to_at = max(end, row.from_at)


def _send_close(s: Session, r: PpResult, *, inputs: bool = True) -> None:
    """종료·자동·강제·추가의 송신(7.18절): IF-MES-03(순번), 04(사람마다), 06(이 실적의 투입)."""
    ob.enqueue_result(s, r)
    ob.enqueue_labor(s, r)
    if inputs:
        ob.enqueue_inputs_of_result(s, r)


def _op_close(s: Session, a: Actor, data: dict) -> dict:
    r = lock(s, int(data.get("result_seq") or 0))
    if r.status != _c("3501", "작업중", s):
        raise PpReject("not_open", "이미 종료되었거나 취소된 실적입니다(다른 단말이 먼저 종료했거나 자동·강제 종료됨).")
    wo = s.get(WoWorkorder, r.wo_seq)
    can = wo_s.wo_can_start(wo.wo_seq, None, session=s)
    if not can["ok"] and can["code"] in ("stopped", "canceled", "done"):
        raise PpReject("stopped" if can["code"] == "stopped" else "cannot_start", can["message"], dict(can))
    now = clock.now()
    end = to_dt(data.get("end_at"), "종료 시각") or now
    if end < r.start_at or end > now or (a.src_kind == "POP" and end < now - timedelta(minutes=CLOSE_BACK_MIN)):
        raise PpReject("time_invalid", f"종료 시각은 시작 뒤, 지금 이전, 지금부터 {CLOSE_BACK_MIN}분 앞까지입니다. 더 앞당기려면 종료 뒤 정정하십시오.")
    if "worked_break" in data:
        r.worked_break = bool(data.get("worked_break"))
    proc_done = bool(data.get("is_proc_done"))
    before = snapshot(s, r)
    _close_rows(s, r, end, "실적종료", a)
    r.end_at = end
    s.flush()
    compute(s, r, end)
    good, bad, defect = decide_qty(s, r, wo, data, proc_done)
    warnings: list[str] = []
    if proc_done:
        chk = pp_can_proc_done(wo.wo_seq, r.result_seq, {"worker_seq": a.worker_seq, "term_seq": a.term_seq, "principal": a.principal,
                                                          "src_kind": a.src_kind},
                               qty={"good_qty": good, "bad_qty": bad, "defect_type_seq": defect}, session=s)
        if not chk["ok"]:
            raise PpReject("proc_done_blocked", " / ".join(chk["reasons"]), {"reasons": chk["reasons"], "codes": chk["codes"]})
        warnings += chk["warnings"]
    blocks, pw = _on_close(s, r, a, can_block=True)
    if blocks:
        raise PpReject("panel_blocked", " / ".join(blocks), {"messages": blocks})
    warnings += pw
    r.good_qty, r.bad_qty, r.prod_qty, r.defect_type_seq, r.is_proc_done = good, bad, good + bad, defect, proc_done
    r.status, r.close_kind, r.closed_by = _c("3501", "종료", s), _c("3502", "정상", s), a.worker_seq
    r.last_activity_at = now
    if data.get("remark") is not None:
        r.remark = (str(data["remark"]).strip() or None) and str(data["remark"]).strip()[:200]
    s.flush()
    _send_close(s, r)
    if proc_done:
        set_wo(s, wo.wo_seq, "공정완료", "공정완료", a, r.result_no, at=end)
        _lot_done(s, r, wo, a, True)
    add_hist(s, r, "종료", a, before, snapshot(s, r))
    r_event(s, "종료", r, a, good=good, bad=bad, detail=f"{r.result_no} 정상" + (f" ({'; '.join(warnings)})" if warnings else ""))
    if proc_done:
        r_event(s, "공정완료", r, a, good=good, bad=bad, detail=r.result_no)
    s.flush()
    return {"result_seq": r.result_seq, "result_no": r.result_no, "seq_no": r.seq_no, "warnings": warnings}


def close_forced(s: Session, r: PpResult, end: datetime, kind: str, reason: str | None, a: Actor) -> list[str]:
    """자동종료·강제종료(7.9절): 수량 0, 공정완료 없음, 패널 `on_close`는 경고만. 상태는 바꾸지 않는다. 경고 목록을 돌려준다."""
    end = max(end, r.start_at)
    before = snapshot(s, r)
    _close_rows(s, r, end, kind, a)
    r.end_at = end
    s.flush()
    compute(s, r, end)
    _blocks, warns = _on_close(s, r, a, can_block=False)
    r.good_qty = r.bad_qty = r.prod_qty = ZERO
    r.defect_type_seq, r.is_proc_done = None, False
    r.status, r.close_kind, r.closed_by = _c("3501", "종료", s), _c("3502", kind, s), None
    note = " / ".join(x for x in [reason, *warns] if x)
    if note:
        r.remark = f"[{kind}] {note} {r.remark or ''}".strip()[:200]
    s.flush()
    _send_close(s, r)
    add_hist(s, r, kind, a, before, snapshot(s, r), reason=reason)
    r_event(s, kind, r, a, good=ZERO, bad=ZERO, detail=f"{r.result_no} {reason or ''}".strip())
    s.flush()
    return warns


def _op_auto(s: Session, a: Actor, data: dict) -> dict:
    r = lock(s, int(data.get("result_seq") or 0))
    if r.status != _c("3501", "작업중", s):
        raise PpReject("not_open", "열린 실적이 아닙니다.")
    end = to_dt(data.get("end_at")) or clock.now()
    warns = close_forced(s, r, end, "자동종료", data.get("reason") or "조업 끝 자동 종료", a)
    return {"result_seq": r.result_seq, "result_no": r.result_no, "seq_no": r.seq_no, "warnings": warns}


def _op_force(s: Session, a: Actor, data: dict) -> dict:
    r = lock(s, int(data.get("result_seq") or 0))
    if r.status != _c("3501", "작업중", s):
        raise PpReject("not_open", "열린 실적이 아닙니다.")
    end = to_dt(data.get("end_at")) or clock.now()
    warns = close_forced(s, r, end, "강제종료", data.get("reason") or "중단 수신", a)
    return {"result_seq": r.result_seq, "result_no": r.result_no, "seq_no": r.seq_no, "warnings": warns}


def force_close_wo(s: Session, wo_seq: int, at: datetime, reason: str) -> int:
    """`pp_force_close` 본문(7.9절): 그 작업지시의 모든 작업중 실적을 강제 종료. 닫은 수. 02의 수신 트랜잭션 안에서 돈다."""
    a = Actor(src_kind="수신")
    rs = open_results_of_wo(s, wo_seq)
    for r in rs:
        close_forced(s, r, at, "강제종료", reason, a)
    if rs:
        wo = s.get(WoWorkorder, wo_seq)
        crews = tuple({r.crew_seq for r in rs} | ({wo.crew_seq} if wo.crew_seq else set()))
        try:
            nt_put("PP-FORCE-CLOSED", wo_s.wo_recipients(wo.plant_seq, crews=crews, leaders=crews, session=s),
                   {"plant_seq": wo.plant_seq, "ref_table": "wo_workorder", "ref_seq": wo.wo_seq, "sec_grade": wo.sec_grade},
                   {"wo_no": wo.erp_wo_no, "n": len(rs), "reason": reason}, f"PP-FORCE-CLOSED:{wo.wo_seq}:{at:%Y%m%d%H%M%S}"[:100],
                   None, f"WO:{wo.erp_wo_no}"[:100], session=s)
        except LookupError:
            log.warning("알림 규칙 PP-FORCE-CLOSED가 없습니다")
    return len(rs)


# ================================================================ 정정·취소·시작취소·추가 (7.8절)


def _done_wo(s: Session, wo: WoWorkorder) -> bool:
    return _n(wo.status, s) == "완료"


def _is_prodctl(s: Session, a: Actor) -> bool:
    return a.is_super or in_group(s, a.worker_seq, "PRODCTL")


def check_edit(s: Session, r: PpResult, a: Actor, op: str, data: dict) -> None:
    """누가 언제(7.8절 표). 막히면 `forbidden`·`need_foreman`·`confirm_required`."""
    wo = s.get(WoWorkorder, r.wo_seq)
    leader = crew_leader_seq(s, r.crew_seq)
    if a.src_kind == "관리화면":
        if not a.is_super and not _sy.has_func(a.who, "PP.EDIT.ADMIN", session=s):
            raise PpReject("forbidden", "실적을 고칠 권한(PP.EDIT.ADMIN)이 없습니다.")
        prodctl = _is_prodctl(s, a)
        if _done_wo(s, wo):
            if not prodctl:
                raise PpReject("forbidden", "작업지시가 완료된 실적은 생산관리만 고칩니다.")
            if not data.get("confirm_done"):
                raise PpReject("confirm_required", "ERP 완료가 되돌려질 수 있습니다. 계속합니까?", {"kind": "done"})
        if not prodctl and a.worker_seq != leader:
            raise PpReject("forbidden", "자기가 반장인 작업반의 실적만 고칩니다.")
        return
    if a.src_kind != "POP":
        return
    if _done_wo(s, wo):
        raise PpReject("forbidden", "작업지시가 완료된 실적은 관리 화면(03-03)에서 생산관리가 고칩니다.")
    if a.worker_seq is not None and a.worker_seq == leader and _sy.has_func(a.worker_seq, "PP.EDIT.CREW", session=s):
        return
    if a.confirm_worker_seq is not None:
        # 반장 확인은 그 실적의 작업반 반장이 `PP.EDIT.CREW`를 가졌을 때만 인정한다(8.2절 "자기가 반장인 작업반").
        if leader is not None and a.confirm_worker_seq == leader and _sy.has_func(leader, "PP.EDIT.CREW", session=s):
            return
        raise PpReject("forbidden", "그 작업반의 반장만 확인할 수 있습니다.")
    mine =a.worker_seq is not None and (r.started_by == a.worker_seq or any(x.worker_seq == a.worker_seq for x in rows_of(s, r.result_seq)))
    if op == "정정" and mine and r.confirmed_at is None and _sy.has_func(a.worker_seq, "PP.EDIT.SELF", session=s):
        days = _sy.env_int("pp.self_edit_days", 0, session=s)
        if work_date_now(s, r.crew_seq) <= r.work_date + timedelta(days=days):
            return
    if op == "시작취소" and mine:
        lim = _sy.env_int("pp.start_cancel_min", 30, session=s)
        if clock.now() <= r.start_at + timedelta(minutes=lim):
            return
    raise PpReject("need_foreman", "반장 확인이 필요합니다.", {"func_cd": "PP.EDIT.CREW", "ref": f"result:{r.result_seq}"})


def _parse_workers(s: Session, r: PpResult, items: list, start: datetime, end: datetime) -> list[dict]:
    out = []
    for i, it in enumerate(items, start=1):
        w = resolve_worker(s, it)
        f = to_dt(it.get("from_at"), f"{i}번째 작업자의 시작") or start
        t = to_dt(it.get("to_at"), f"{i}번째 작업자의 빠진 시각") or end
        if f < start or t > end or t < f:
            raise PpReject("time_invalid", f"{w.worker_name}의 시각이 실적 시작~종료 밖입니다.")
        out.append({"worker_seq": w.worker_seq, "role": _role_of(s, r.wo_seq, w.worker_seq, it.get("role")), "from_at": f, "to_at": t,
                    "is_rep": bool(it.get("is_rep")), "leave_reason": it.get("leave_reason"), "added_by": it.get("added_by")})
    if not out:
        raise PpReject("no_worker", "작업자가 없는 실적은 둘 수 없습니다.")
    if sum(1 for x in out if x["is_rep"]) != 1:
        for x in out:
            x["is_rep"] = False
        out[0]["is_rep"] = True
    return out


def _parse_stops(s: Session, items: list, start: datetime, end: datetime) -> list[dict]:
    out = []
    for i, it in enumerate(items, start=1):
        f, t = to_dt(it.get("from_at"), f"{i}번째 정지의 시작"), to_dt(it.get("to_at"), f"{i}번째 정지의 해제")
        if f is None or t is None or t < f or f < start or t > end:
            raise PpReject("time_invalid", f"{i}번째 정지의 시각이 실적 시작~종료 밖입니다.")
        rs = it.get("stop_reason")
        cd = rs if (isinstance(rs, str) and len(rs) == 7 and rs.isdigit()) else None
        if cd is None:
            try:
                cd = _c("3504", str(rs or "").strip(), s)
            except LookupError:
                raise PpReject("bad_value", f"{i}번째 정지의 사유를 고르십시오.") from None
        out.append({"stop_reason": cd, "from_at": f, "to_at": t, "memo": it.get("memo")})
    out.sort(key=lambda x: x["from_at"])
    for a_, b_ in zip(out, out[1:]):
        if b_["from_at"] < a_["to_at"]:
            raise PpReject("time_invalid", "정지 구간이 서로 겹칩니다.")
    return out


def overlaps_of(s: Session, r: PpResult) -> list[dict]:
    """같은 사람이 같은 시각에 다른 실적에 든 겹침(7.8절 "시각 겹침", 03-03 이상)."""
    canceled = _c("3501", "취소", s)
    out = []
    for row in rows_of(s, r.result_seq):
        f, t = row.from_at, row.to_at or r.end_at or clock.now()
        q = (select(PpResultWorker, PpResult).join(PpResult, PpResult.result_seq == PpResultWorker.result_seq)
             .where(PpResultWorker.worker_seq == row.worker_seq, PpResult.result_seq != r.result_seq, PpResult.status != canceled))
        for o, orr in s.execute(q).all():
            of, ot = o.from_at, o.to_at or orr.end_at or clock.now()
            if of < t and f < ot:
                out.append({"worker_seq": row.worker_seq, "worker_name": worker_name(s, row.worker_seq), "result_no": orr.result_no})
    return out


def _op_edit(s: Session, a: Actor, data: dict) -> dict:
    r = lock(s, int(data.get("result_seq") or 0))
    if r.status != _c("3501", "종료", s):
        raise PpReject("bad_status", "종료된 실적만 정정합니다(작업중 실적은 [종료] 또는 [시작취소]).")
    reason = (data.get("reason") or "").strip()
    if not reason:
        raise PpReject("need_reason", "정정 사유를 넣으십시오.")
    check_edit(s, r, a, "정정", data)
    wo = s.get(WoWorkorder, r.wo_seq)
    before = snapshot(s, r)
    warnings: list[str] = []
    now = clock.now()
    old_start, old_end = r.start_at, r.end_at
    start = to_dt(data.get("start_at"), "시작 시각") or r.start_at
    end = to_dt(data.get("end_at"), "종료 시각") or r.end_at
    if end < start or end > now:
        raise PpReject("time_invalid", "종료 시각은 시작 뒤, 지금 이전입니다.")
    if "worked_break" in data:
        r.worked_break = bool(data.get("worked_break"))
    r.start_at, r.end_at = start, end
    if start != old_start:  # 작업일·조업을 다시 계산한다(실적번호는 그대로)
        sh = shift_of(r.crew_seq, start, session=s)
        r.work_date = sh["work_date"]
        r.is_overtime = sh["shift_kind"] == "조업외"
        r.shift_kind = None if r.is_overtime else _c("1506", sh["shift_kind"], s)
    old_rows = rows_of(s, r.result_seq)
    if data.get("workers") is not None:
        new = _parse_workers(s, r, list(data["workers"]), start, end)
        for x in old_rows:
            s.delete(x)
        s.flush()
        for i, x in enumerate(new, start=1):
            s.add(PpResultWorker(result_seq=r.result_seq, serl=i, worker_seq=x["worker_seq"], role=x["role"], is_rep=x["is_rep"],
                                 other_crew=x["worker_seq"] not in {m["worker_seq"] for m in crew_members(r.crew_seq, r.work_date, session=s)},
                                 from_at=x["from_at"], to_at=x["to_at"], leave_reason=(x["leave_reason"] or None) and str(x["leave_reason"])[:100],
                                 added_by=x["added_by"] or a.worker_seq or 0))
    else:
        for x in old_rows:
            if x.from_at == old_start or x.from_at < start:
                x.from_at = start
            if x.to_at is None or x.to_at == old_end or x.to_at > end:
                x.to_at = end
            if x.to_at < x.from_at:
                x.to_at = x.from_at
    if data.get("stops") is not None:
        new_stops = _parse_stops(s, list(data["stops"]), start, end)
        for p in stops_of(s, r.result_seq):
            s.delete(p)
        s.flush()
        for x in new_stops:
            s.add(PpStop(result_seq=r.result_seq, wo_seq=r.wo_seq, crew_seq=r.crew_seq, term_seq=r.term_seq or 0, stop_reason=x["stop_reason"],
                         memo=(x["memo"] or None) and str(x["memo"])[:200], from_at=x["from_at"], to_at=x["to_at"], stop_min=0,
                         end_kind="해제", started_by=a.worker_seq or 0, ended_by=a.worker_seq, long_alerted=True))
    s.flush()
    removed = {x[0] for x in before["workers"]} - {x.worker_seq for x in rows_of(s, r.result_seq)}
    ov = overlaps_of(s, r)
    if ov:
        msg = "같은 사람의 시각이 다른 실적과 겹칩니다: " + ", ".join(f"{o['worker_name']}({o['result_no']})" for o in ov)
        if a.src_kind == "POP":
            raise PpReject("worker_busy", msg, {"overlaps": ov})
        warnings.append(msg)
    compute(s, r, end)
    was_done = bool(r.is_proc_done)
    proc_done = bool(data["is_proc_done"]) if "is_proc_done" in data else was_done
    single = output_kind(s, r.crew_seq) == "단품"
    keep = was_done or not single  # 공정완료를 새로 켜는 단품 실적은 양품 기본값을 다시 계산한다
    qdata = {"good_qty": data["good_qty"] if "good_qty" in data else (r.good_qty if keep else None),
             "bad_qty": data["bad_qty"] if "bad_qty" in data else (r.bad_qty if keep else 0)}
    if not proc_done and single:
        qdata = {"good_qty": data.get("good_qty", 0), "bad_qty": data.get("bad_qty", 0)}
    if "defect_type_seq" in data or "defect_type_cd" in data:
        qdata.update(defect_type_seq=data.get("defect_type_seq"), defect_type_cd=data.get("defect_type_cd"))
    else:
        qdata["defect_type_seq"] = r.defect_type_seq
    good, bad, defect = decide_qty(s, r, wo, qdata, proc_done)
    if proc_done and not was_done:
        chk = pp_can_proc_done(wo.wo_seq, r.result_seq, {"worker_seq": a.worker_seq, "term_seq": a.term_seq, "principal": a.principal,
                                                          "src_kind": a.src_kind},
                               qty={"good_qty": good, "bad_qty": bad, "defect_type_seq": defect}, session=s)
        if not chk["ok"]:
            raise PpReject("proc_done_blocked", " / ".join(chk["reasons"]), {"reasons": chk["reasons"], "codes": chk["codes"]})
        warnings += chk["warnings"]
    elif proc_done and was_done and (good, bad, defect) != (r.good_qty, r.bad_qty, r.defect_type_seq):
        # 이미 공정완료인 실적의 수량을 바꾸면 정정 뒤 값으로 7.6절 5번(수량)을 다시 본다. 공정완료가 유지될 수 없으면 거절한다
        # (풀려면 정정에서 공정완료를 끈다). 기능·패널·용접은 이미 통과한 실적이므로 수량이 바뀐 것만 다시 본다.
        chk = pp_can_proc_done(wo.wo_seq, r.result_seq, {"worker_seq": a.worker_seq, "term_seq": a.term_seq, "principal": a.principal,
                                                          "src_kind": a.src_kind},
                               qty={"good_qty": good, "bad_qty": bad, "defect_type_seq": defect}, check_func=False, session=s)
        if "PP_QTY" in chk["codes"]:
            msgs = [m for m, c in zip(chk["reasons"], chk["codes"]) if c == "PP_QTY"]
            raise PpReject("proc_done_blocked", " / ".join(msgs) + " — 공정완료를 유지하려면 수량을 맞추고, 아니면 공정완료를 끄십시오",
                           {"reasons": msgs, "codes": ["PP_QTY"]})
    r.good_qty, r.bad_qty, r.prod_qty, r.defect_type_seq, r.is_proc_done = good, bad, good + bad, defect, proc_done
    if data.get("remark") is not None:
        r.remark = (str(data["remark"]).strip() or None) and str(data["remark"]).strip()[:200]
    r.confirmed_by = r.confirmed_at = None  # 정정되면 반장 확인이 풀린다(7.10절)
    r.last_activity_at = now
    s.flush()
    ob.enqueue_result(s, r)
    ob.enqueue_labor(s, r, zero_workers=removed)
    if proc_done and not was_done:
        set_wo(s, wo.wo_seq, "공정완료", "공정완료", a, r.result_no)
        _lot_done(s, r, wo, a, True)
    elif was_done and not proc_done:
        if _done_wo(s, wo):
            warnings.append("작업지시가 ERP 완료라 상태는 두고 통지만 보냈습니다(ERP가 완료를 되돌리면 IF-MES-02로 고쳐짐).")
        else:
            set_wo(s, wo.wo_seq, "진행", "공정완료취소", a, r.result_no)
        _lot_done(s, r, wo, a, False)
    elif was_done and proc_done and wo.is_last_proc and r.in_target_seq_no:
        ob.enqueue_prod_target(s, r, "대상")  # 같은 키로 지금 값 전체(양품수량 등)
    after = snapshot(s, r)
    add_hist(s, r, "정정", a, before, after, reason=reason)
    r_event(s, "정정", r, a, good=good, bad=bad, detail=f"{r.result_no} {reason}")
    if was_done and not proc_done:
        r_event(s, "공정완료취소", r, a, detail=r.result_no)
        add_hist(s, r, "공정완료취소", a, {"is_proc_done": True}, {"is_proc_done": False}, reason=reason)
    elif proc_done and not was_done:
        r_event(s, "공정완료", r, a, good=good, bad=bad, detail=r.result_no)
    s.flush()
    return {"result_seq": r.result_seq, "result_no": r.result_no, "seq_no": r.seq_no, "warnings": warnings}


def cancel_inputs(s: Session, r: PpResult, a: Actor, reason: str) -> int:
    from ..mt import input_services as mi

    n = 0
    for inp in s.scalars(select(MtInput).where(MtInput.result_seq == r.result_seq, MtInput.status == _c("3516", "투입", s))):
        mi.revert_input(s, inp, a.worker_seq, f"실적 취소: {reason}")
        n += 1
    return n


def _back_to_dispatched(s: Session, r: PpResult, a: Actor) -> None:
    from . import services as pps

    if not pps.result_exists(r.wo_seq, session=s)["exists"]:
        wo = s.get(WoWorkorder, r.wo_seq)
        if _n(wo.status, s) == "진행":
            set_wo(s, wo.wo_seq, "배분", "시작취소", a, r.result_no)


def _op_cancel(s: Session, a: Actor, data: dict) -> dict:
    r = lock(s, int(data.get("result_seq") or 0))
    st = _n(r.status, s)
    if st == "작업중":
        raise PpReject("bad_status", "작업중 실적은 [시작취소]로 지웁니다.")
    if st != "종료":
        raise PpReject("bad_status", "이미 취소된 실적입니다.")
    reason = (data.get("reason") or "").strip()
    if not reason:
        raise PpReject("need_reason", "취소 사유를 넣으십시오.")
    check_edit(s, r, a, "취소", data)
    n, details, warns = linked_total(s, r)
    if n:
        raise PpReject("linked_records", " · ".join(f"{d['label']} {d['count']}건" for d in details) + "이 이 실적에 묶여 있습니다.",
                       {"linked": details})
    wo = s.get(WoWorkorder, r.wo_seq)
    before = snapshot(s, r)
    now = clock.now()
    cancel_inputs(s, r, a, reason)
    was_done = bool(r.is_proc_done)
    r.status = _c("3501", "취소", s)
    r.canceled_by, r.canceled_at, r.cancel_reason = a.worker_seq, now, reason[:200]
    s.flush()
    ob.enqueue_result(s, r, canceled=True)
    warnings = list(warns)
    if was_done:
        if _done_wo(s, wo):
            warnings.append("작업지시가 ERP 완료라 상태는 두고 취소 통지만 보냈습니다.")
        else:
            set_wo(s, wo.wo_seq, "진행", "공정완료취소", a, r.result_no)
        _lot_done(s, r, wo, a, False)
    if not _done_wo(s, wo):
        _back_to_dispatched(s, r, a)
    add_hist(s, r, "취소", a, before, snapshot(s, r), reason=reason)
    r_event(s, "취소", r, a, detail=f"{r.result_no} {reason}")
    if was_done:
        r_event(s, "공정완료취소", r, a, detail=r.result_no)
    s.flush()
    return {"result_seq": r.result_seq, "result_no": r.result_no, "seq_no": r.seq_no, "warnings": warnings}


def _op_start_cancel(s: Session, a: Actor, data: dict) -> dict:
    r = lock(s, int(data.get("result_seq") or 0))
    if r.status != _c("3501", "작업중", s):
        raise PpReject("not_open", "작업중 실적만 시작취소합니다.")
    check_edit(s, r, a, "시작취소", data)
    n, details, _w = linked_total(s, r)
    n_in = s.scalar(select(func.count()).select_from(MtInput).where(MtInput.result_seq == r.result_seq, MtInput.status == _c("3516", "투입", s))) or 0
    if n or n_in:
        if n_in:
            details = [*details, {"panel_cd": "MT_INPUT", "count": int(n_in), "label": "자재투입"}]
        raise PpReject("linked_records", " · ".join(f"{d['label']} {d['count']}건" for d in details) + "이 있어 시작취소할 수 없습니다. [종료]하십시오.",
                       {"linked": details})
    before = snapshot(s, r)
    now = clock.now()
    _close_rows(s, r, now, "실적종료", a)
    reason = (data.get("reason") or "시작취소").strip()
    r.status = _c("3501", "취소", s)
    r.end_at = now
    r.canceled_by, r.canceled_at, r.cancel_reason = a.worker_seq, now, reason[:200]
    s.flush()
    _back_to_dispatched(s, r, a)
    add_hist(s, r, "시작취소", a, before, snapshot(s, r), reason=reason)
    r_event(s, "시작취소", r, a, detail=r.result_no)
    s.flush()
    return {"result_seq": r.result_seq, "result_no": r.result_no, "seq_no": 0, "warnings": []}


def _op_add(s: Session, a: Actor, data: dict) -> dict:
    """관리 화면 03-03 [실적 추가](7.8절): 바로 `종료` 실적. 경로 `관리화면`."""
    if a.src_kind == "관리화면" and not a.is_super and not _sy.has_func(a.who, "PP.EDIT.ADMIN", session=s):
        raise PpReject("forbidden", "실적을 추가할 권한(PP.EDIT.ADMIN)이 없습니다.")
    reason = (data.get("reason") or "").strip()
    if not reason:
        raise PpReject("need_reason", "추가 사유를 넣으십시오.")
    wo = s.get(WoWorkorder, int(data.get("wo_seq") or 0))
    if wo is None:
        raise PpReject("not_found", "없는 작업지시입니다.")
    st = _n(wo.status, s)
    if st not in ("배분", "진행", "공정완료") or not wo.crew_seq:
        raise PpReject("cannot_start", f"작업반에 배분된 배분·진행·공정완료 작업지시만 실적을 추가합니다(지금 {st}).")
    if wo.is_stopped:
        raise PpReject("stopped", "ERP에서 중단된 작업지시입니다.")
    # 7.8절 "추가": 7.2절의 3 — `wo_can_start(작업지시, 그 작업반)`. 공정완료 작업지시는 수량 0만(아래)이라 `proc_done`만 통과시키고,
    # 그 밖의 사유(`hold_wait` 등)는 시작과 같이 막는다. 02의 `other_crew`는 배분 작업반으로 부르므로 나오지 않는다.
    can = wo_s.wo_can_start(wo.wo_seq, wo.crew_seq, session=s)
    if not can["ok"] and can["code"] != "proc_done":
        raise PpReject("stopped" if can["code"] == "stopped" else "cannot_start", can["message"], dict(can))
    if a.src_kind == "관리화면" and not _is_prodctl(s, a) and a.worker_seq != crew_leader_seq(s, wo.crew_seq):
        raise PpReject("forbidden", "자기가 반장인 작업반의 실적만 추가합니다.")
    start, end = to_dt(data.get("start_at"), "시작 시각"), to_dt(data.get("end_at"), "종료 시각")
    now = clock.now()
    if start is None or end is None or end < start or end > now:
        raise PpReject("time_invalid", "시작·종료 시각을 넣으십시오(시작 ≤ 종료 ≤ 지금).")
    proc_done = bool(data.get("is_proc_done"))
    if st == "공정완료" and (proc_done or dec(data.get("good_qty")) or dec(data.get("bad_qty"))):
        raise PpReject("bad_qty", "공정완료 작업지시에는 수량 0 실적만 추가합니다.")
    sh = shift_of(wo.crew_seq, start, session=s)
    overtime = sh["shift_kind"] == "조업외"
    # 7.8절 "추가": 7.2절의 4 — 재직·계약기간 밖(01 `worker_active`)인 사람은 넣지 않는다. 사후 입력이라 이동 확인(`worker_busy`)은 없고 겹침은 경고다.
    warnings: list[str] = []
    wanted, kept = list(data.get("workers") or []), []
    for it in wanted:
        w = resolve_worker(s, it)
        if worker_active(w.worker_seq, sh["work_date"], session=s):
            kept.append(it)
        else:
            warnings.append(f"{w.worker_name}: 재직·계약기간 밖이라 넣지 않았습니다")
    if wanted and not kept:
        raise PpReject("no_worker", "재직 중인 작업자가 없습니다.")
    data = {**data, "workers": kept}
    lot = _lot_for_start(s, wo, data)
    result_no = _sy.next_no("PP_RESULT", sh["work_date"], session=s)
    r = PpResult(result_no=result_no, plant_seq=wo.plant_seq, wo_seq=wo.wo_seq, plan_seq=wo.plan_seq, proc_seq=wo.proc_seq,
                 item_seq=wo.item_seq, wc_seq=wo.disp_wc_seq or wo.erp_wc_seq, crew_seq=wo.crew_seq, term_seq=None,
                 work_date=sh["work_date"], shift_kind=None if overtime else _c("1506", sh["shift_kind"], s), is_overtime=overtime,
                 status=_c("3501", "작업중", s), start_at=start, end_at=end, break_min=0, worked_break=bool(data.get("worked_break")),
                 stop_min=0, work_min=0, worker_cnt=0, labor_hr=ZERO, rep_worker_seq=0, prod_qty=ZERO, good_qty=ZERO, bad_qty=ZERO,
                 is_proc_done=False, prod_lot_seq=lot.prod_lot_seq, lot_no=lot.lot_no, seq_no=0, started_by=a.worker_seq or 0,
                 last_activity_at=end, src_kind="관리화면", pjt_no=wo.pjt_no, unit_no=wo.unit_no, wbs_key=wo.wbs_key,
                 sec_grade=wo.sec_grade, data_origin=wo.data_origin, remark=reason[:200])
    s.add(r)
    s.flush()
    roster = {m["worker_seq"] for m in crew_members(wo.crew_seq, r.work_date, session=s)}
    for i, x in enumerate(_parse_workers(s, r, list(data.get("workers") or []), start, end), start=1):
        s.add(PpResultWorker(result_seq=r.result_seq, serl=i, worker_seq=x["worker_seq"], role=x["role"], is_rep=x["is_rep"],
                             other_crew=x["worker_seq"] not in roster, from_at=x["from_at"], to_at=x["to_at"], added_by=a.worker_seq or 0))
    for x in _parse_stops(s, list(data.get("stops") or []), start, end):
        s.add(PpStop(result_seq=r.result_seq, wo_seq=wo.wo_seq, crew_seq=wo.crew_seq, term_seq=0, stop_reason=x["stop_reason"],
                     memo=(x["memo"] or None) and str(x["memo"])[:200], from_at=x["from_at"], to_at=x["to_at"], stop_min=0, end_kind="해제",
                     started_by=a.worker_seq or 0, ended_by=a.worker_seq, long_alerted=True))
    s.flush()
    ov = overlaps_of(s, r)
    if ov:
        warnings.append("같은 사람의 시각이 다른 실적과 겹칩니다: " + ", ".join(f"{o['worker_name']}({o['result_no']})" for o in ov))
    compute(s, r, end)
    good, bad, defect = decide_qty(s, r, wo, data, proc_done)
    if proc_done:
        chk = pp_can_proc_done(wo.wo_seq, r.result_seq, {"worker_seq": a.worker_seq, "principal": a.principal, "src_kind": a.src_kind},
                               qty={"good_qty": good, "bad_qty": bad, "defect_type_seq": defect}, session=s)
        if not chk["ok"]:
            raise PpReject("proc_done_blocked", " / ".join(chk["reasons"]), {"reasons": chk["reasons"], "codes": chk["codes"]})
        warnings += chk["warnings"]
    r.good_qty, r.bad_qty, r.prod_qty, r.defect_type_seq, r.is_proc_done = good, bad, good + bad, defect, proc_done
    r.status, r.close_kind, r.closed_by = _c("3501", "종료", s), _c("3502", "정상", s), a.worker_seq
    s.flush()
    if st == "배분":
        set_wo(s, wo.wo_seq, "진행", "시작", a, result_no, crew_seq=wo.crew_seq, at=start)
    _send_close(s, r)
    if proc_done:
        set_wo(s, wo.wo_seq, "공정완료", "공정완료", a, result_no, at=end)
        _lot_done(s, r, wo, a, True)
    add_hist(s, r, "종료", a, {}, snapshot(s, r), reason=f"실적 추가: {reason}")
    r_event(s, "종료", r, a, good=good, bad=bad, detail=f"{result_no} 실적 추가: {reason}")
    s.flush()
    return {"result_seq": r.result_seq, "result_no": result_no, "seq_no": r.seq_no, "warnings": warnings}


OPS = {"시작": _op_start, "종료": _op_close, "정정": _op_edit, "취소": _op_cancel, "시작취소": _op_start_cancel, "추가": _op_add,
       "자동종료": _op_auto, "강제종료": _op_force}


def save_result(op: str, ctx: dict, data: dict, *, session: Session | None = None) -> dict:
    """`pp_save_result(op, ctx, data)`의 본문."""
    fn = OPS.get(op)
    if fn is None:
        raise PpReject("bad_value", f"알 수 없는 동작입니다({op}).")
    return fn(_s(session), actor(ctx), dict(data or {}))


# ================================================================ 작업자 묶음 (7.3절)


def _need_open(s: Session, result_seq: int) -> PpResult:
    r = lock(s, result_seq)
    if r.status != _c("3501", "작업중", s):
        raise PpReject("not_open", "열린 실적이 아닙니다.")
    return r


def _member_or_leader(s: Session, r: PpResult, a: Actor) -> None:
    """실적 작업자 묶음의 누구나 또는 그 작업반의 반장(7.5절 ③, 7.3절)."""
    if a.src_kind != "POP" or a.worker_seq is None:
        return
    if any(x.worker_seq == a.worker_seq and x.to_at is None for x in rows_of(s, r.result_seq)):
        return
    if a.worker_seq == crew_leader_seq(s, r.crew_seq):
        return
    raise PpReject("forbidden", "이 실적의 작업자만 할 수 있습니다.")


def worker_add(result_seq: int, worker: Any, ctx: dict, *, role: Any = None, confirm_move: bool = False,
               session: Session | None = None) -> dict:
    """작업자 추가(P03-03 [배정 인원에서 추가]·[작업반 명단에서 추가]·[다른 반 작업자]). 다른 열린 실적에 든 사람은 `confirm_move` 뒤 거기서 뺀다.
    출력 `{result_seq, serl, worker_seq, worker_name, other_crew}`."""
    s = _s(session)
    a = actor(ctx)
    r = _need_open(s, result_seq)
    _member_or_leader(s, r, a)
    w = resolve_worker(s, worker)
    now = clock.now()
    if w.plant_seq is not None and w.plant_seq != r.plant_seq:
        raise PpReject("forbidden", f"{w.worker_name}은(는) 다른 공장의 작업자입니다.")
    if not w.pop_yn or not worker_active(w.worker_seq, r.work_date, session=s):
        raise PpReject("forbidden", f"{w.worker_name}은(는) POP를 쓰지 않거나 재직·계약기간 밖입니다.")
    if any(x.worker_seq == w.worker_seq and x.to_at is None for x in rows_of(s, r.result_seq)):
        raise PpReject("bad_status", f"{w.worker_name}은(는) 이미 이 실적의 작업자입니다.")
    busy = _busy_rows(s, [w.worker_seq], r.result_seq)
    if busy:
        if not confirm_move:
            b = busy[0]
            raise PpReject("worker_busy", f"{b['term_no'] or ''}의 {b['result_no']} 작업에서 빼고 넣습니까?", {"workers": busy, "confirmable": True})
        move_out(s, busy, a, now)
    roster = {m["worker_seq"] for m in crew_members(r.crew_seq, r.work_date, session=s)}
    serl = (s.scalar(select(func.max(PpResultWorker.serl)).where(PpResultWorker.result_seq == r.result_seq)) or 0) + 1
    rl = _role_of(s, r.wo_seq, w.worker_seq, role)
    row = PpResultWorker(result_seq=r.result_seq, serl=serl, worker_seq=w.worker_seq, role=rl, is_rep=False,
                         other_crew=w.worker_seq not in roster, from_at=now, added_by=a.worker_seq or 0)
    s.add(row)
    r.last_activity_at = now
    r.worker_cnt = len({x.worker_seq for x in rows_of(s, r.result_seq)} | {w.worker_seq})
    s.flush()
    r_event(s, "작업자추가", r, a, detail=f"{w.worker_name}({_n(rl, s)}), 넣은 사람 {worker_name(s, a.worker_seq) or ''}")
    s.flush()
    return {"result_seq": r.result_seq, "serl": serl, "worker_seq": w.worker_seq, "worker_name": w.worker_name, "other_crew": bool(row.other_crew)}


def worker_remove(result_seq: int, worker_seq: int, ctx: dict, *, reason: str | None = None, session: Session | None = None) -> dict:
    """작업자 빼기(사유: 다른 작업, 퇴근, 기타). 마지막 사람은 뺄 수 없다(`last_worker` — [종료]로). 대표가 빠지면 남은 사람 중 먼저 들어온 사람."""
    s = _s(session)
    a = actor(ctx)
    r = _need_open(s, result_seq)
    _member_or_leader(s, r, a)
    rows = rows_of(s, r.result_seq)
    mine = [x for x in rows if x.worker_seq == worker_seq and x.to_at is None]
    if not mine:
        raise PpReject("not_found", "이 실적에 든 작업자가 아닙니다.")
    left = [x for x in rows if x.to_at is None and x.worker_seq != worker_seq]
    if not left:
        raise PpReject("last_worker", "작업자가 없는 실적은 둘 수 없습니다. [종료]하십시오.")
    now = clock.now()
    for x in mine:
        x.to_at, x.leave_reason = now, ((reason or "").strip() or "기타")[:100]
        if x.is_rep:
            x.is_rep = False
            first = sorted(left, key=lambda y: (y.from_at, y.serl))[0]
            first.is_rep = True
            r.rep_worker_seq = first.worker_seq
    r.last_activity_at = now
    s.flush()
    r_event(s, "작업자빠짐", r, a, detail=f"{worker_name(s, worker_seq) or ''} \"{(reason or '기타').strip()}\"")
    s.flush()
    return {"result_seq": r.result_seq, "worker_seq": worker_seq, "rep_worker_seq": r.rep_worker_seq}


def worker_set_rep(result_seq: int, worker_seq: int, ctx: dict, *, session: Session | None = None) -> dict:
    """대표 지정(실적마다 하나)."""
    s = _s(session)
    a = actor(ctx)
    r = _need_open(s, result_seq)
    _member_or_leader(s, r, a)
    rows = rows_of(s, r.result_seq)
    if not any(x.worker_seq == worker_seq and x.to_at is None for x in rows):
        raise PpReject("not_found", "이 실적에 든 작업자가 아닙니다.")
    for x in rows:
        x.is_rep = x.worker_seq == worker_seq and x.to_at is None
    r.rep_worker_seq = worker_seq
    s.flush()
    return {"result_seq": r.result_seq, "rep_worker_seq": worker_seq}


# ================================================================ 작업정지 (7.5절)


def stop_start(result_seq: int, stop_reason: Any, ctx: dict, *, memo: str | None = None, session: Session | None = None) -> dict:
    """정지 시작: 열린 실적에만, 열린 정지가 없을 때. 출력 `{stop_seq, result_seq, from_at, suggest_call_kind}`(사유의 `권하는 호출구분` 이름)."""
    s = _s(session)
    a = actor(ctx)
    r = _need_open(s, result_seq)
    _member_or_leader(s, r, a)
    if open_stop(s, r.result_seq) is not None:
        raise PpReject("bad_status", "이미 정지 중입니다.")
    rs = str(stop_reason or "").strip()
    if not rs:
        raise PpReject("bad_value", "정지사유를 고르십시오.")
    try:
        cd = rs if (len(rs) == 7 and rs.isdigit()) else _c("3504", rs, s)
    except LookupError:
        raise PpReject("bad_value", "정지사유를 고르십시오.") from None
    now = clock.now()
    p = PpStop(result_seq=r.result_seq, wo_seq=r.wo_seq, crew_seq=r.crew_seq, term_seq=a.term_seq or r.term_seq or 0, stop_reason=cd,
               memo=(memo or None) and memo[:200], from_at=now, stop_min=0, started_by=a.worker_seq or 0, long_alerted=False)
    s.add(p)
    r.last_activity_at = now
    s.flush()
    r_event(s, "정지시작", r, a, ref_table="pp_stop", ref_seq=p.stop_seq, detail=_n(cd, s))
    suggest = None
    for row in _sy.code_list("3504", session=s):
        if row["code"] == cd and row.get("attr1"):
            suggest = _n(row["attr1"], s)
    s.flush()
    return {"stop_seq": p.stop_seq, "result_seq": r.result_seq, "from_at": now, "stop_reason_name": _n(cd, s), "suggest_call_kind": suggest}


def stop_end(stop_seq: int, ctx: dict, *, session: Session | None = None) -> dict:
    """정지 해제: 해제 시각 = 지금. 정지(분) = 겹친 분 − 휴게와 겹친 분."""
    s = _s(session)
    a = actor(ctx)
    p = s.get(PpStop, stop_seq)
    if p is None:
        raise PpReject("not_found", "없는 정지입니다.")
    if p.to_at is not None:
        raise PpReject("bad_status", "이미 해제된 정지입니다.")
    r = _need_open(s, p.result_seq)
    _member_or_leader(s, r, a)
    now = clock.now()
    p.to_at, p.end_kind, p.ended_by = now, "해제", a.worker_seq
    brks = breaks_of(s, r)
    net = (now - p.from_at).total_seconds() - sum(_ov(p.from_at, now, b0, b1) for b0, b1 in brks)
    p.stop_min = mins(max(net, 0.0))
    r.last_activity_at = now
    s.flush()
    r_event(s, "정지해제", r, a, ref_table="pp_stop", ref_seq=p.stop_seq, detail=f"{_n(p.stop_reason, s)} {p.stop_min}분")
    s.flush()
    return {"stop_seq": p.stop_seq, "result_seq": r.result_seq, "to_at": now, "stop_min": p.stop_min}


# ================================================================ 반장 확인 (7.10절)


def confirm_results(result_seqs: list[int], ctx: dict, *, undo: bool = False, session: Session | None = None) -> dict:
    """[확인]·[확인 취소]: 그 작업반의 반장(`PP.CONFIRM`) 또는 생산관리. 대상은 `종료` 실적. 출력 `{count, result_nos[]}`."""
    s = _s(session)
    a = actor(ctx)
    if not a.is_super and not _sy.has_func(a.who, "PP.CONFIRM", session=s):
        raise PpReject("forbidden", "실적을 확인할 권한(PP.CONFIRM)이 없습니다.")
    prodctl = _is_prodctl(s, a)
    done = _c("3501", "종료", s)
    now = clock.now()
    out = []
    for seq in result_seqs:
        r = lock(s, int(seq))
        if r.status != done:
            raise PpReject("bad_status", f"{r.result_no}: 종료된 실적만 확인합니다.")
        if not prodctl and a.worker_seq != crew_leader_seq(s, r.crew_seq):
            raise PpReject("forbidden", f"{r.result_no}: 자기가 반장인 작업반의 실적만 확인합니다.")
        if undo:
            if r.confirmed_at is None:
                continue
            r.confirmed_by = r.confirmed_at = None
        else:
            if r.confirmed_at is not None:
                continue
            r.confirmed_by, r.confirmed_at = a.worker_seq, now
        add_hist(s, r, "확인취소" if undo else "반장확인", a, {}, {"confirmed_by": r.confirmed_by, "confirmed_at": r.confirmed_at})
        out.append(r)
    if out:
        r0 = out[0]
        self_in = any(x.worker_seq == a.worker_seq for rr in out for x in rows_of(s, rr.result_seq))
        add_event(s, "확인취소" if undo else "반장확인", a, plant_seq=r0.plant_seq, crew_seq=r0.crew_seq, wo_seq=r0.wo_seq if len(out) == 1 else None,
                  result_seq=r0.result_seq if len(out) == 1 else None,
                  detail=f"{len(out)}건, {worker_name(s, a.worker_seq) or ''}" + (" (본인)" if self_in else ""))
    s.flush()
    return {"count": len(out), "result_nos": [r.result_no for r in out]}


# ================================================================ 열린 실적·하루 요약 (7.19절, 9.9절)


def open_result(wo_seq: int, worker_seq: int | None, term_seq: int | None, *, session: Session | None = None) -> dict | None:
    s = _s(session)
    working = _c("3501", "작업중", s)
    r = None
    if worker_seq:
        r = s.scalars(select(PpResult).join(PpResultWorker, PpResultWorker.result_seq == PpResult.result_seq)
                      .where(PpResult.wo_seq == wo_seq, PpResult.status == working, PpResultWorker.worker_seq == worker_seq,
                             PpResultWorker.to_at.is_(None)).order_by(PpResult.start_at, PpResult.result_seq)).first()
    if r is None and term_seq:
        r = s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq, PpResult.status == working, PpResult.term_seq == term_seq)
                      .order_by(PpResult.start_at, PpResult.result_seq)).first()
    if r is None:
        return None
    st = open_stop(s, r.result_seq)
    return {"result_seq": r.result_seq, "result_no": r.result_no, "start_at": r.start_at, "paused": st is not None,
            "stop_seq": st.stop_seq if st else None}


def day_summary(crew_seq: int, d: date | datetime, *, session: Session | None = None) -> dict:
    from .models import PpCall

    s = _s(session)
    day = d.date() if isinstance(d, datetime) else d
    canceled, working = _c("3501", "취소", s), _c("3501", "작업중", s)
    rs = list(s.scalars(select(PpResult).where(PpResult.crew_seq == crew_seq, PpResult.work_date == day, PpResult.status != canceled)))
    start, end = datetime.combine(day, datetime.min.time()), datetime.combine(day + timedelta(days=1), datetime.min.time())
    calls = list(s.scalars(select(PpCall).where(PpCall.crew_seq == crew_seq, PpCall.called_at >= start, PpCall.called_at < end)))
    cs = {n: _c("3507", n, s) for n in ("호출", "접수", "완료")}
    labor = sum((r.labor_hr for r in rs if r.status != working), ZERO)
    for r in rs:
        if r.status == working:
            labor += compute(s, r, clock.now(), save=False)["labor_hr"]
    return {"result_cnt": len(rs), "labor_hr": q5(labor), "stop_min": sum(r.stop_min or 0 for r in rs),
            "open_cnt": sum(1 for r in rs if r.status == working),
            "call_open_cnt": sum(1 for c in calls if c.status in (cs["호출"], cs["접수"])),
            "call_done_cnt": sum(1 for c in calls if c.status == cs["완료"]),
            "proc_done_cnt": sum(1 for r in rs if r.is_proc_done)}
