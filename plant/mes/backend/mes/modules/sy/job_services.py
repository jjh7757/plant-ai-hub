"""예약 작업 실행기와 기록 처리 — MES 01 4.8절, 7.14절(예약 작업 실행), 7.15절(감사 기록과 보관), 9.5절 "알림·연동·예약·기록".

02~06은 `from mes.core import job, JobContext, JobResult, audited, purge`로 가져온다.

## 예약 작업 (`@job`)

```python
from mes.core import job, JobContext, JobResult

@job("WD.QUAL.DAILY", prereq=["SY.MD.CHECK"])                  # 모듈의 jobs/ 폴더 파일. 불러오기만 하면 등록된다
def qual_daily(ctx: JobContext) -> JobResult:
    n = 판정(ctx.base_date)                                     # ctx.session(열린 세션, 커밋은 실행기가), ctx.params
    return JobResult(processed=n, warnings=w, detail="…")       # errors>0 → 실패, warnings>0 → 경고, 아니면 성공

@job("RP.DAILY", prereq=["WD.QUAL.DAILY", "CL.CALIB.DAILY", "QI.DAILY", "WO.DAILY"],
     params=[{"name": "base_date", "label": "기준일", "type": "date", "required": False}])
def rp_daily(ctx): ...
```

- 시각·간격은 seed(`mes.modules.sy.seed.s160_jobs.add_job(s, 예약명, 작업명, 예약유형, run_time=…, prereq=[…])`)가 넣고
  01-26에서 바꾼다. **선행 관계는 seed의 `sy_job.prereq_tasks`가 원본**이고, 그 칸이 비어 있을 때만 `@job(prereq=)`를 쓴다.
- 실행기(`run_due`, `uv run mes worker`): `locked_until`로 잠가 서버 하나에서만 돈다. 예약 시각이 되면 선행 작업이
  그날(`base_date` = 예약 시각의 날짜) 모두 끝났는지(성공·경고·실패) 본다. 아니면 다음 확인 때 다시 보고, 예약 시각 뒤
  `wait_max_min`분이 지나면 `timeout_action`대로 한다(`실행`: "선행 미완료" 경고를 남기고 돈다, `건너뜀`: 돌지 않고 경고 한 줄).
  선행이 실패로 끝났으면 돌고 "선행 실패" 경고를 남긴다. 실행 한 번 = `sy_job_run` 한 줄(`wait_min`·`base_date`·건수).
- 실행 안에서 `if_enqueue`로 쌓은 송신은 그 실행 번호(`if_outbox.job_run_seq`)를 잇는다(`current_run_seq()`).
- 처리가 등록되지 않은 작업명의 seed 행은 죽지 않고 실행 기록에 경고로 남긴다(담당 문서가 아직 만들지 않은 처리).
- [지금실행](01-26): `run_job(job_seq, manual_by=user_seq, params={…})` — 실행구분 `수동`, 선행을 기다리지 않는다.

## 데이터 변경 기록 (`@audited`)과 보관 기간 정리 (`@purge`)

```python
from mes.core import audited, purge

@audited("wo_order")                       # 모델 클래스에: 저장 때 sy_data_change_log에 남긴다(공용 훅)
class WoOrder(Base, AuditMixin): ...
audited("wd_weld_log", exclude={"sign_blob"})   # 또는 함수로(모델을 불러온 뒤)

purge("wd_dry_log", "logged_at", "log.audit_years")     # SY.LOG.PURGE가 보관 기간(년)이 지난 행을 함께 지운다
@purge("tr_index_log", "created_at", "log.payload_days")  # 키가 `_days`로 끝나면 일 단위
class TrIndexLog(Base, AuditMixin): ...
```
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db.engine import bind_session
from plant_common.jobs import JobResult, next_run_of
from plant_common.system import cfg

from .models import SyJob, SyJobRun

log = logging.getLogger("mes.jobs")
LOCK_MIN = 30

__all__ = ["job", "JobContext", "JobResult", "JobSpec", "JOBS", "run_due", "run_job", "run_task_now",
           "current_run_seq", "prereq_state", "audited", "purge", "PURGES", "PurgeSpec"]


# ================================================================ 등록


@dataclass
class JobSpec:
    task_name: str
    fn: Callable[["JobContext"], JobResult | None]
    prereq: tuple[str, ...] = ()
    # [지금실행] 때 물을 매개변수: [{"name", "label", "type", "required"}] (화면 정의 Field와 같은 칸)
    params: list[dict] = field(default_factory=list)


JOBS: dict[str, JobSpec] = {}


def job(task_name: str, prereq: Sequence[str] = (), params: Sequence[Any] = ()):
    """예약 작업 처리 등록(9.5절 `@job(task_name, prereq=[], params=[])`)."""

    def deco(fn):
        old = JOBS.get(task_name)
        if old is not None and (old.fn.__module__, old.fn.__qualname__) != (fn.__module__, fn.__qualname__):
            raise ValueError(f"예약 작업 '{task_name}'이 이미 등록되어 있습니다({old.fn.__module__}).")
        ps = []
        for p in params:
            if isinstance(p, dict):
                ps.append(dict(p))
            else:  # plant_common.screen.Field
                ps.append({"name": p.name, "label": p.label, "type": p.type, "required": bool(p.required)})
        JOBS[task_name] = JobSpec(task_name, fn, tuple(prereq), ps)
        return fn

    return deco


@dataclass
class JobContext:
    session: Session
    job_seq: int
    job_name: str
    task_name: str
    run_seq: int
    run_kind: str  # 예약 | 수동
    now: datetime
    base_date: date
    params: dict = field(default_factory=dict)
    wait_min: int = 0


_RUN: ContextVar[int | None] = ContextVar("mes_job_run", default=None)


def current_run_seq() -> int | None:
    """지금 도는 예약 실행의 `run_seq`(없으면 None). `if_enqueue`가 `job_run_seq`로 잇는다."""
    return _RUN.get()


# ================================================================ 선행 (4.8절, 7.14절)


def prereq_of(j: SyJob) -> list[str]:
    raw = (j.prereq_tasks or "").strip()
    if raw:
        return [x.strip() for x in raw.split(",") if x.strip()]
    spec = JOBS.get(j.task_name)
    return list(spec.prereq) if spec else []


def prereq_state(s: Session, tasks: Sequence[str], day: date) -> tuple[list[str], list[str]]:
    """선행 작업들이 `day`에 끝났는가. (아직 끝나지 않은 작업, 실패로 끝난 작업)."""
    pending, failed = [], []
    fail_cd = code("1519", "실패", session=s)
    for t in tasks:
        jseq = s.scalar(select(SyJob.job_seq).where(SyJob.task_name == t))
        run = None
        if jseq is not None:
            run = s.scalars(select(SyJobRun).where(SyJobRun.job_seq == jseq, SyJobRun.base_date == day,
                                                   SyJobRun.ended_at.is_not(None))
                            .order_by(SyJobRun.run_seq.desc()).limit(1)).first()
        if run is None:
            pending.append(t)
        elif run.mes_result == fail_cd:
            failed.append(t)
    return pending, failed


# ================================================================ 실행기


def _system_user(s: Session) -> int | None:
    from .models import SyUser

    return s.scalar(select(SyUser.user_seq).where(SyUser.user_id == "SYSTEM"))


def run_due(now: datetime | None = None) -> list[int]:
    """시각이 된 예약 작업을 실행한다(7.14절). 실행해 남긴 `run_seq` 목록."""
    db = cfg().database
    t = now or clock.now()
    due: list[int] = []
    with db.session() as s:
        for j in s.scalars(select(SyJob).where(SyJob.use_yn == True,  # noqa: E712
                                               or_(SyJob.locked_until.is_(None), SyJob.locked_until < t))):
            if j.next_run_at is None:  # 새로 넣은 작업: 다음 실행만 정한다
                j.next_run_at = next_run_of(j, t)
                continue
            if j.next_run_at <= t:
                due.append(j.job_seq)
    out: list[int] = []
    for job_seq in due:
        plan = _acquire(job_seq, t)
        if plan is None:
            continue
        out.append(run_job(job_seq, now=t, **plan))
    return out


def _acquire(job_seq: int, t: datetime) -> dict | None:
    """잠그고 선행을 본다. 돌릴 수 없으면 None(잠금을 푼다). 돌리면 run_job에 넘길 값."""
    db = cfg().database
    with db.session() as s:
        res = s.execute(update(SyJob).where(SyJob.job_seq == job_seq, SyJob.use_yn == True,  # noqa: E712
                                            or_(SyJob.locked_until.is_(None), SyJob.locked_until < t),
                                            SyJob.next_run_at <= t)
                        .values(locked_until=t + timedelta(minutes=LOCK_MIN))
                        .execution_options(synchronize_session=False))
        if not res.rowcount:
            return None  # 다른 실행기가 먼저 잡았다
        j = s.get(SyJob, job_seq)
        s.refresh(j)
        scheduled = j.next_run_at
        day = scheduled.date()
        notes: list[str] = []
        tasks = prereq_of(j)
        wait_min = 0
        if tasks:
            pending, failed = prereq_state(s, tasks, day)
            waited = (t - scheduled).total_seconds() / 60
            if pending:
                if waited < int(j.wait_max_min or 0):
                    j.locked_until = None  # 다음 확인(실행기 간격, 1분) 때 다시 본다
                    return None
                if (j.timeout_action or "실행") == "건너뜀":
                    _skip_run(s, j, t, day, int(waited), f"선행 미완료로 건너뜀: {', '.join(pending)}")
                    return None
                notes.append(f"선행 미완료: {', '.join(pending)}")
            if failed:
                notes.append(f"선행 실패: {', '.join(failed)}")
            wait_min = max(int(waited), 0)
    return {"base_date": day, "wait_min": wait_min, "notes": notes}


def _skip_run(s: Session, j: SyJob, t: datetime, day: date, wait_min: int, detail: str) -> None:
    run = SyJobRun(job_seq=j.job_seq, run_kind=code("1521", "예약", session=s), base_date=day, started_at=t,
                   ended_at=t, wait_min=wait_min, mes_result=code("1519", "경고", session=s), mes_detail=detail[:2000],
                   processed_count=0, warn_count=1, error_count=0)
    s.add(run)
    s.flush()
    j.last_run_seq = run.run_seq
    j.locked_until = None
    j.next_run_at = next_run_of(j, t)


def run_job(job_seq: int, *, manual_by: int | None = None, now: datetime | None = None, params: dict | None = None,
            base_date: date | None = None, wait_min: int = 0, notes: Sequence[str] = ()) -> int:
    """작업 한 번 실행 → `sy_job_run` 한 줄. `manual_by`가 있으면 실행구분 `수동`이고 다음 실행 시각을 바꾸지 않는다."""
    db = cfg().database
    t = now or clock.now()
    params = dict(params or {})
    manual = manual_by is not None
    if base_date is None:
        bd = params.get("base_date")
        if isinstance(bd, str) and bd:
            bd = date.fromisoformat(bd[:10])
        base_date = bd if isinstance(bd, date) else t.date()
    with db.session() as s:
        j = s.get(SyJob, job_seq)
        if j is None:
            raise LookupError(f"예약 작업 {job_seq}이 없습니다.")
        task, name = j.task_name, j.job_name
        if manual:
            j.locked_until = t + timedelta(minutes=LOCK_MIN)
        run = SyJobRun(job_seq=job_seq, run_kind=code("1521", "수동" if manual else "예약", session=s), run_by=manual_by,
                       base_date=base_date, started_at=clock.now(), wait_min=int(wait_min or 0), processed_count=0,
                       warn_count=0, error_count=0)
        s.add(run)
        s.flush()
        run_seq = run.run_seq
        sys_user = _system_user(s)
    spec = JOBS.get(task)
    res = JobResult()
    failed: str | None = None
    unregistered = spec is None
    if not unregistered:
        token = _RUN.set(run_seq)
        try:
            with db.session() as s, bind_session(s), ctxmod.use(actor_kind="system", actor_label=f"예약:{task}",
                                                                 user_seq=manual_by or sys_user):
                out = spec.fn(JobContext(s, job_seq, name, task, run_seq, "수동" if manual else "예약", t, base_date,
                                         params, int(wait_min or 0)))
                res = out or JobResult()
        except Exception as e:  # 작업 하나의 실패가 실행기를 멈추지 않게
            log.exception("예약 작업 실패: %s", task)
            failed = f"{type(e).__name__}: {e}"[:1900]
        finally:
            _RUN.reset(token)
    ended = clock.now()
    with db.session() as s:
        run = s.get(SyJobRun, run_seq)
        run.ended_at = ended
        detail_parts = list(notes)
        if unregistered:
            result = "경고"
            detail_parts.append(f"등록되지 않은 처리입니다: {task}(담당 문서가 아직 처리를 만들지 않았습니다)")
            run.warn_count = 1
        elif failed:
            result = "실패"
            detail_parts.append(failed)
            run.error_count = max(int(res.errors or 0), 1)
        else:
            result = res.result or ("실패" if res.errors else ("경고" if res.warnings else "성공"))
            if res.detail:
                detail_parts.append(res.detail)
            run.processed_count = int(res.processed or 0)
            run.error_count = int(res.errors or 0)
            run.warn_count = int(res.warnings or 0)
            if res.agent_result:
                run.agent_result = code("1519", res.agent_result, session=s)
                run.agent_detail = (res.agent_detail or "")[:2000] or None
        if notes:
            run.warn_count = int(run.warn_count or 0) + len(notes)
            if result == "성공":
                result = "경고"  # 01-31: 선행 미완료·선행 실패로 돈 줄은 MES 결과 경고
        run.mes_result = code("1519", result, session=s)
        run.mes_detail = "; ".join(p for p in detail_parts if p)[:2000] or None
        j = s.get(SyJob, job_seq)
        j.last_run_seq = run_seq
        j.locked_until = None
        if not manual:
            j.next_run_at = next_run_of(j, max(t, ended))
    return run_seq


def run_task_now(task_name: str, *, manual_by: int | None = None, params: dict | None = None,
                 now: datetime | None = None) -> int:
    """작업명으로 한 번 실행(시험·수동). `manual_by`가 없으면 실행구분 `예약`이고 다음 실행 시각도 다시 계산한다."""
    db = cfg().database
    with db.session() as s:
        jseq = s.scalar(select(SyJob.job_seq).where(SyJob.task_name == task_name))
    if jseq is None:
        raise LookupError(f"예약 작업 '{task_name}'이 sy_job에 없습니다.")
    return run_job(jseq, manual_by=manual_by, params=params, now=now)


def job_result_name(run: SyJobRun | None) -> str | None:
    return code_name(run.mes_result) if run is not None else None


# ================================================================ 데이터 변경 기록 (7.15절)


def _model_of(table: str):
    from ...db import Base

    for m in Base.registry.mappers:
        if getattr(m.class_, "__tablename__", None) == table:
            return m.class_
    return None


def _mark(cls, exclude: set[str]) -> None:
    cls.__change_log__ = True
    if exclude:
        cls.__change_log_exclude__ = set(getattr(cls, "__change_log_exclude__", set())) | set(exclude)


AUDITED: set[str] = set()


def audited(table: str, *, exclude: Sequence[str] = ()):
    """이 테이블의 추가·수정·삭제를 같은 트랜잭션에서 `sy_data_change_log`에 남긴다(공용 `db/hooks.py`).
    모델 클래스의 장식자로 쓰거나, 모델을 불러온 뒤 함수로 부른다. `exclude`는 남기지 않을 칸(비밀번호·키·큰 본문)."""
    ex = set(exclude)
    AUDITED.add(table)
    m = _model_of(table)
    if m is not None:
        _mark(m, ex)

    def deco(cls):
        if getattr(cls, "__tablename__", None) != table:
            raise ValueError(f"@audited('{table}')를 다른 테이블({getattr(cls, '__tablename__', None)})에 달았습니다.")
        _mark(cls, ex)
        return cls

    return deco


# ================================================================ 보관 기간 정리 (7.15절)


@dataclass
class PurgeSpec:
    table: str
    date_column: str
    env_key: str
    default: int  # 설정값이 없을 때(년 또는 일)

    @property
    def unit(self) -> str:
        return "days" if self.env_key.endswith("_days") else "years"


PURGES: dict[str, PurgeSpec] = {}
# 3.4절 기본값
DEFAULT_RETENTION = {"log.login_years": 2, "log.prog_use_years": 2, "log.audit_years": 5, "log.doc_view_years": 10,
                     "log.if_years": 1, "log.payload_days": 30, "log.nt_years": 1}


def purge(table: str, date_column: str, env_key: str, *, default: int | None = None):
    """`SY.LOG.PURGE`가 `date_column`이 보관 기간(`env_key`, `_days`로 끝나면 일, 아니면 년)보다 오래된 행을 지운다.
    함수로 불러도, 모델 클래스의 장식자로 써도 된다. 같은 테이블을 다시 부르면 바꾼다."""
    d = default if default is not None else DEFAULT_RETENTION.get(env_key, 5)
    PURGES[table] = PurgeSpec(table, date_column, env_key, d)

    def deco(cls):
        return cls

    return deco


def cutoff_of(spec: PurgeSpec, n: int, now: datetime) -> datetime:
    if spec.unit == "days":
        return now - timedelta(days=n)
    y = now.year - n
    try:
        return now.replace(year=y)
    except ValueError:  # 2월 29일
        return now.replace(year=y, day=28)


# 01이 가진 기록 테이블(7.15절 "보관")
purge("sy_login_log", "login_at", "log.login_years")
purge("sy_pop_login_log", "attempt_at", "log.login_years")
purge("sy_prog_use_log", "used_at", "log.prog_use_years")
purge("sy_account_change_log", "work_at", "log.audit_years")
purge("sy_auth_change_log", "work_at", "log.audit_years")
purge("sy_data_change_log", "created_at", "log.audit_years")
purge("sy_doc_view_log", "viewed_at", "log.doc_view_years")
purge("if_log", "started_at", "log.if_years")
purge("nt_item", "created_at", "log.nt_years")
purge("nt_mail", "queued_at", "log.nt_years")
