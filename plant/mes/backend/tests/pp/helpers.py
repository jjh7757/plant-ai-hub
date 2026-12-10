"""03 실적(pp) 시험 도우미. 시험 번호는 시연과 겹치지 않게 `TP…`로 짓는다.

- 시각은 `clock.set_frozen`으로 고정한다(conftest가 테스트 끝에 푼다). 기본 2027-01-19(화) — `WC150-A`는 그날 2교대(주간 08:00~17:00,
  휴게 12:00~13:00 / 야간 20:00~05:00, 휴게 00:00~01:00).
- POP 세션의 무입력 자동 로그아웃(5분)에 걸리지 않게 `long_idle(db)`가 `pop.idle_logout_min`을 늘린다.
- 05 `hold_check`가 다른 에이전트의 구현으로 바뀌어도 시작이 막히지 않게 `no_hold` 픽스처(이 폴더의 conftest)가 대기 없음으로 바꿔 끼운다.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.ifm.models import IfOutbox
from mes.modules.md.models import MdCrew, MdWorker
from mes.modules.pp import result_services as rs
from mes.modules.pp import services as pp
from mes.modules.pp.models import PpEvent, PpResult, PpResultWorker, PpStop
from mes.modules.sy.models import SyEnv

from ..wo.helpers import make_plan, make_wo, set_dispatched

D0 = datetime(2027, 1, 19, 8, 0, 0)
FOREMAN = "190027"  # 박서준: WC150-A 반장(FOREMAN·WORKER)
EXT = "X250031"  # 송지호: 외부직원, WC150-A


def at(h: int, m: int = 0, day: int = 19, month: int = 1) -> datetime:
    return datetime(2027, month, day, h, m, 0)


def freeze(t: datetime) -> datetime:
    clock.set_frozen(t)
    return t


def set_env(db, key: str, value: str) -> None:
    with db() as s:
        row = s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one()
        row.env_value = value


def long_idle(db) -> None:
    set_env(db, "pop.idle_logout_min", "100000")


def crew_seq(db, cd: str = "WC150-A") -> int:
    with db() as s:
        return s.scalars(select(MdCrew.crew_seq).where(MdCrew.crew_cd == cd)).one()


def worker_seq(db, emp_no: str) -> int:
    with db() as s:
        return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp_no)).one()


def setup_wo(db, wo_no: str, *, plan_no: str | None = None, proc: str = "P50", status: str = "배분", crew: str = "WC150-A",
             last: bool = False, qty: str = "1", work_kind: str = "생산계획", start: date = date(2027, 1, 19), plan_seq: int | None = None,
             **kw) -> tuple[int, int]:
    """배분된 작업지시를 만들고 `(wo_seq, plan_seq)`를 돌려준다. `plan_seq`를 주면 그 계획 아래에 만든다."""
    from mes.modules.wo.models import WoPlan

    with db() as s:
        plan = s.get(WoPlan, plan_seq) if plan_seq else make_plan(s, plan_no or f"TP-PL-{wo_no}")
        w = make_wo(s, plan, wo_no, proc, "접수", is_last_proc=last, wo_qty=Decimal(qty), work_kind=code("6011", work_kind, session=s), **kw)
        set_dispatched(s, w, crew, start, start, status=status)
        return w.wo_seq, plan.plan_seq


def pctx(worker: int | None, *, term: int | None = None, crew: int | None = None, **kw) -> dict:
    return {"src_kind": "POP", "worker_seq": worker, "term_seq": term, "crew_seq": crew, **kw}


def start(db, wo_seq: int, worker: int, *, crew: int | None = None, term: int | None = None, workers=None, **data) -> dict:
    with db() as s:
        body = {"wo_seq": wo_seq, **data}
        if workers is not None:
            body["workers"] = workers
        return pp.pp_save_result("시작", pctx(worker, term=term, crew=crew), body, session=s)


def save(db, op: str, ctx: dict, data: dict) -> dict:
    with db() as s:
        return pp.pp_save_result(op, ctx, data, session=s)


def reject(db, op: str, ctx: dict, data: dict) -> pp.PpReject:
    """거절을 기대한다. 거절 코드가 담긴 예외를 돌려준다(블록은 되돌려진다)."""
    try:
        with db() as s:
            pp.pp_save_result(op, ctx, data, session=s)
    except pp.PpReject as e:
        return e
    raise AssertionError(f"{op}이(가) 거절되지 않았습니다")


def result(db, seq: int) -> dict:
    with db() as s:
        return pp.pp_result_get(seq, session=s)


def status_name(db, wo_seq: int) -> str:
    from mes.modules.wo.models import WoWorkorder
    from plant_common.codes import code_name

    with db() as s:
        return code_name(s.get(WoWorkorder, wo_seq).status)


def outbox(db, if_no: str, key_prefix: str | None = None, *, states=("대기",)) -> list[dict]:
    """대기열 행 → `{if_key, seq_no, state, path, body}`(쌓은 순서)."""
    from plant_common.codes import code_name

    with db() as s:
        q = select(IfOutbox).where(IfOutbox.if_no == if_no).order_by(IfOutbox.outbox_seq)
        out = []
        for o in s.scalars(q):
            if key_prefix and not o.if_key.startswith(key_prefix):
                continue
            st = code_name(o.state)
            if states and st not in states:
                continue
            out.append({"if_key": o.if_key, "seq_no": o.seq_no, "state": st, "path": o.path, "body": json.loads(o.payload or "{}")})
        return out


def events(db, result_seq: int | None = None, wo_seq: int | None = None) -> list[tuple[str, str | None]]:
    from plant_common.codes import code_name

    with db() as s:
        q = select(PpEvent).order_by(PpEvent.event_seq)
        if result_seq:
            q = q.where(PpEvent.result_seq == result_seq)
        if wo_seq:
            q = q.where(PpEvent.wo_seq == wo_seq)
        return [(code_name(e.event_kind), e.detail) for e in s.scalars(q)]


def stop_rows(db, result_seq: int) -> list[PpStop]:
    with db() as s:
        rows = list(s.scalars(select(PpStop).where(PpStop.result_seq == result_seq).order_by(PpStop.stop_seq)))
        for r in rows:
            s.expunge(r)
        return rows


def worker_rows(db, result_seq: int) -> list[PpResultWorker]:
    with db() as s:
        rows = list(s.scalars(select(PpResultWorker).where(PpResultWorker.result_seq == result_seq).order_by(PpResultWorker.serl)))
        for r in rows:
            s.expunge(r)
        return rows


def open_results(db, wo_seq: int) -> list[str]:
    with db() as s:
        return [r.result_no for r in rs.open_results_of_wo(s, wo_seq)]


def make_leader(db, worker: int, crew: str = "WC150-A") -> None:
    with db() as s:
        c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew)).one()
        c.leader_worker_seq = worker


def set_output_kind(db, kind: str, crew: str = "WC150-A") -> None:
    with db() as s:
        c = s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew)).one()
        c.output_kind = code("1534", kind, session=s)


def results_of(db, wo_seq: int) -> list[PpResult]:
    with db() as s:
        rows = list(s.scalars(select(PpResult).where(PpResult.wo_seq == wo_seq).order_by(PpResult.result_seq)))
        for r in rows:
            s.expunge(r)
        return rows
