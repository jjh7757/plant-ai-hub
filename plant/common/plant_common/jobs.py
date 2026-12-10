"""예약 작업 (ERP 01 4.8절, 5.57·5.58절).

처리 등록(모듈의 `jobs/` 폴더에 파일 하나):

```python
@job("IF-PMS-07.DAILY")
def send_costs(ctx: JobContext) -> JobResult:
    n = ...
    return JobResult(processed=n)
```

`sy_job`(예약명, 작업명, 예약유형·시각)은 그 모듈의 seed가 넣는다. 실행기는 `run_due()`가 돌린다
(`uv run erp worker`). 한 번 실행할 때마다 `sy_job_run` 한 줄을 남기고, 서버 하나에서만 돌도록
`locked_until`로 잠근다. [지금실행]은 `run_job(job_seq, manual_by=user_seq)`.

예약유형(코드 이름): 매일 `run_time`, 매주 `run_weekday`(1=월 … 7=일) + `run_time`,
매월 `run_day`(달의 끝을 넘으면 마지막 날) + `run_time`, 간격 `interval_min`.
"""

from __future__ import annotations

import calendar
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from . import clock
from . import context as ctxmod
from .codes import code, code_name
from .db.engine import bind_session
from .errors import AppError, Conflict
from .system import cfg

log = logging.getLogger("plant.jobs")
LOCK_MIN = 30  # 작업이 잡는 잠금 시간(분). 오래 도는 작업은 `@job(..., lock_min=N)`으로 넉넉히 준다
JOB_LOCK_MIN: dict[str, int] = {}


class JobAlreadyRunning(Conflict):
    """같은 작업이 이미 실행 중이다(예약 실행과 수동 실행이 겹칠 때)."""

    code = "job_running"


@dataclass
class JobContext:
    session: Session
    job_seq: int
    job_name: str
    task_name: str
    run_seq: int
    run_kind: str  # 예약 | 수동
    now: datetime
    params: dict = field(default_factory=dict)


@dataclass
class JobResult:
    processed: int = 0
    errors: int = 0
    warnings: int = 0
    agent_result: str | None = None  # 상대 시스템 쪽 결과(송신 작업만). None이면 비움
    agent_detail: str | None = None
    result: str | None = None  # 이 시스템 업무 처리 결과. None이면 오류 수로 정한다
    detail: str | None = None


JOBS: dict[str, Callable[[JobContext], JobResult | None]] = {}


def job(task_name: str, *, lock_min: int | None = None):
    """`lock_min`: 이 작업이 도는 동안 잡는 잠금 시간(분). 이 시간 안에 끝나야 한다(기본 `LOCK_MIN`)."""

    def deco(fn):
        if task_name in JOBS and JOBS[task_name].__module__ != fn.__module__:
            raise ValueError(f"예약 작업 '{task_name}'이 이미 등록되어 있습니다.")
        JOBS[task_name] = fn
        if lock_min:
            JOB_LOCK_MIN[task_name] = int(lock_min)
        return fn

    return deco


def compute_next(kind_name: str | None, *, run_time: time | None, weekday: int | None, day: int | None,
                 interval_min: int | None, after: datetime) -> datetime | None:
    rt = run_time or time(0, 0)
    if kind_name == "간격":
        return after + timedelta(minutes=max(int(interval_min or 1), 1))
    if kind_name == "매일":
        cand = datetime.combine(after.date(), rt)
        return cand if cand > after else cand + timedelta(days=1)
    if kind_name == "매주":
        wd = int(weekday or 1)
        for i in range(0, 8):
            d = after.date() + timedelta(days=i)
            if d.isoweekday() == wd:
                cand = datetime.combine(d, rt)
                if cand > after:
                    return cand
        return None
    if kind_name == "매월":
        y, m = after.year, after.month
        for _ in range(0, 3):
            last = calendar.monthrange(y, m)[1]
            cand = datetime.combine(date(y, m, min(int(day or 1), last)), rt)
            if cand > after:
                return cand
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return None
    return None  # 즉시·수신은 예약이 아니다


def _result_value(name: str) -> str:
    c = cfg()
    return code(c.major("work_result"), name) if c.result_is_code else name


def _run_kind_value(name: str) -> str:
    c = cfg()
    return code(c.major("run_kind"), name) if c.result_is_code and "run_kind" in c.code_majors else name


def next_run_of(job_row: Any, after: datetime) -> datetime | None:
    b = cfg().b("job")
    return compute_next(
        code_name(b.get(job_row, "job_kind")),
        run_time=b.get(job_row, "run_time"),
        weekday=b.get(job_row, "run_weekday"),
        day=b.get(job_row, "run_day"),
        interval_min=b.get(job_row, "interval_min"),
        after=after,
    )


def run_due(now: datetime | None = None) -> list[int]:
    """시각이 된 예약 작업을 실행한다. 실행한 `run_seq` 목록."""
    c = cfg()
    b = c.b("job")
    t = now or clock.now()
    picked: list[int] = []
    with c.database.session() as s:
        rows = s.scalars(
            select(b.model)
            .where(b.col("use_yn") == True)  # noqa: E712
            .where(or_(b.col("locked_until").is_(None), b.col("locked_until") < t))
        ).all()
        for j in rows:
            nxt = b.get(j, "next_run_at")
            if nxt is None:
                b.set(j, "next_run_at", next_run_of(j, t))
                continue
            if nxt > t:
                continue
            picked.append(b.get(j, "job_seq"))
    runs: list[int] = []
    for js in picked:
        try:
            runs.append(run_job(js, now=t))  # 잠금은 run_job이 조건부 UPDATE로 잡는다
        except JobAlreadyRunning:
            continue  # 다른 실행(수동 실행 등)이 돌고 있으면 건너뛴다
    return runs


def _acquire_lock(s: Session, job_seq: int, lock_min: int) -> datetime | None:
    """잠금을 조건부 UPDATE로 잡는다(비었거나 만료된 때만). 잡았으면 내 잠금 값(`locked_until`), 못 잡았으면 None."""
    b = cfg().b("job")
    now = clock.now()
    mine = (now + timedelta(minutes=lock_min)).replace(microsecond=0)
    res = s.execute(
        update(b.model)
        .where(b.col("job_seq") == job_seq)
        .where(or_(b.col("locked_until").is_(None), b.col("locked_until") < now))
        .values({b.attr_name("locked_until"): mine})
    )
    return mine if (res.rowcount or 0) == 1 else None


def run_job(job_seq: int, *, manual_by: int | None = None, now: datetime | None = None, params: dict | None = None) -> int:
    """작업을 한 번 실행한다. 이미 실행 중이면(잠금이 살아 있으면) `JobAlreadyRunning`(409)."""
    c = cfg()
    b, rb = c.b("job"), c.b("job_run")
    t = now or clock.now()
    run_kind = "수동" if manual_by is not None else "예약"
    with c.database.session() as s:
        j = s.get(b.model, job_seq)
        if j is None:
            raise LookupError(f"예약 작업 {job_seq}이 없습니다.")
        task = b.get(j, "task_name")
        name = b.get(j, "job_name")
        my_lock = _acquire_lock(s, job_seq, JOB_LOCK_MIN.get(task, LOCK_MIN))
        if my_lock is None:
            raise JobAlreadyRunning("이미 실행 중인 작업입니다. 끝난 뒤에 다시 하십시오.")
        run = rb.new(job_seq=job_seq, run_kind=_run_kind_value(run_kind), run_by=manual_by, started_at=clock.now(),
                     base_date=t.date())
        s.add(run)
        s.flush()
        run_seq = rb.get(run, "run_seq")
    started = clock.now()
    handler = JOBS.get(task)
    res = JobResult()
    failed_detail = None
    if handler is None:
        failed_detail = f"등록되지 않은 처리입니다: {task}"
    else:
        try:
            with c.database.session() as s, bind_session(s), ctxmod.use(actor_kind="system", actor_label=f"예약:{task}",
                                                                         user_seq=manual_by):
                out = handler(JobContext(s, job_seq, name, task, run_seq, run_kind, t, params or {}))
                res = out or JobResult()
        except Exception as e:  # 작업 하나의 실패가 실행기를 멈추지 않게
            log.exception("예약 작업 실패: %s", task)
            # 예외 원문(SQL·값이 들어 있을 수 있다)은 서버 로그로만 보낸다. 업무 거절 문구는 그대로 둔다.
            if isinstance(e, AppError):
                failed_detail = f"{type(e).__name__}: {e.message}"[:1900]
            else:
                failed_detail = f"{type(e).__name__}: 작업 처리 중 오류가 났습니다(서버 로그 참고)."
    ended = clock.now()
    with c.database.session() as s:
        run = s.get(rb.model, run_seq)
        rb.set(run, "ended_at", ended)
        rb.set(run, "elapsed_sec", int((ended - started).total_seconds()))
        if failed_detail:
            rb.set(run, "sys_result", _result_value("실패"))
            rb.set(run, "sys_detail", failed_detail)
            rb.set(run, "error_count", 1)
            rb.set(run, "processed_count", 0)
        else:
            sys_result = res.result or ("실패" if res.errors else ("경고" if res.warnings else "성공"))
            rb.set(run, "sys_result", _result_value(sys_result))
            rb.set(run, "sys_detail", (res.detail or "")[:2000] or None)
            if res.agent_result:
                rb.set(run, "agent_result", _result_value(res.agent_result))
                rb.set(run, "agent_detail", (res.agent_detail or "")[:2000] or None)
            rb.set(run, "processed_count", res.processed)
            rb.set(run, "error_count", res.errors)
            rb.set(run, "warn_count", res.warnings)
        j = s.get(b.model, job_seq)
        b.set(j, "last_run_seq", run_seq)
        if manual_by is None:
            b.set(j, "next_run_at", next_run_of(j, max(t, ended)))
        s.flush()
        # 자기가 건 잠금만 푼다(잠금이 만료돼 다른 실행이 새로 잡았으면 그대로 둔다)
        s.execute(update(b.model).where(b.col("job_seq") == job_seq).where(b.col("locked_until") == my_lock)
                  .values({b.attr_name("locked_until"): None}))
    return run_seq


def run_task_now(task_name: str, *, manual_by: int | None = None, session: Session | None = None) -> int:
    c = cfg()
    b = c.b("job")
    own = session is None
    s = session or c.database.new_session()
    try:
        j = s.scalars(select(b.model).where(b.col("task_name") == task_name)).first()
        if j is None:
            raise LookupError(f"예약 작업 '{task_name}'이 sy_job에 없습니다.")
        job_seq = b.get(j, "job_seq")
    finally:
        if own:
            s.close()
    return run_job(job_seq, manual_by=manual_by)
