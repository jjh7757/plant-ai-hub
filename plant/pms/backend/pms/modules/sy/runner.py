"""PMS 예약 작업 실행기: 선행 작업 대기 (설계서 01 4.9절)와 [지금 실행].

공용 `run_due`는 선행 작업을 모른다. `run_due_with_prereq()`가 대신 돈다(`uv run pms worker`):

- 예약 시각(`next_run_at`)이 된 작업이라도 `prereq_tasks`의 작업이 모두 **오늘** 끝나기(성공·경고·실패 모두)를 기다린다.
  기다리는 동안은 잠그지도 기록하지도 않고 다음 틱에 다시 본다. 기다린 분(예약 시각부터)은 `sy_job_run.wait_min`이다.
- `wait_max_min`이 지나면 `timeout_action`대로 한다. `실행`: 실행 기록에 "선행 미완료" 경고를 남기고 돈다.
  `건너뜀`: 돌지 않고 경고 한 줄만 남기고 다음 예약으로 넘어간다.
- 선행이 실패로 끝났으면 돌되 "선행 실패" 경고를 남긴다.
- 선행 작업이 `use_yn` 0이거나 `@job` 등록이 없는 작업(아직 만들지 않은 모듈)이면 기다리지 않고 "끝난 것"으로 본다.
- `@job` 등록이 없는 작업 자체는 실행 기록에 경고 한 줄만 남기고 넘어간다(실행기가 죽지 않게).
- 한 번의 틱 안에서 선행이 먼저 돌아 뒤 작업이 바로 이어 돈다(같은 시각 06:00 작업들의 사슬).

공용 `run_job`·`compute_next`·잠금(`locked_until`)을 그대로 쓴다. 공용이 채우지 못하는 `wait_min`과 선행 경고는 실행 뒤 이 파일이 채운다.

[지금 실행]은 `run_now(s, job_seq, user_seq, params)`다. 선행을 기다리지 않고 실행구분 `수동`으로 남긴다.
작업이 매개변수를 선언했으면(`declare_job_params`) 값을 검사해 `ctx.params`로 넘긴다.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.jobs import JOBS, JobAlreadyRunning, next_run_of, run_job
from plant_common.screen.model import Field
from plant_common.system import cfg

from .models import SyJob, SyJobRun

log = logging.getLogger("pms.runner")

UNREGISTERED = "등록되지 않은 처리입니다(아직 만들지 않은 모듈의 작업)."

# ---------------------------------------------------------------- 작업 매개변수 선언

JOB_PARAMS: dict[str, list[Field]] = {}


def declare_job_params(task_name: str, fields: list[Field]) -> None:
    """작업이 [지금 실행]에서 받는 매개변수를 선언한다(예: 03 지연 판정의 프로젝트). 01-15가 값을 묻고 검사해 `ctx.params`로 넘긴다."""
    JOB_PARAMS[task_name] = list(fields)


def parse_params(task_name: str, raw: Any) -> dict:
    """`이름=값, 이름=값`(줄바꿈도 됨) 또는 JSON 글을 선언된 형식으로 바꾼다. 선언에 없는 이름, 빠진 필수 값, 형식 오류는 `Invalid`."""
    decl = {f.name: f for f in JOB_PARAMS.get(task_name, [])}
    given: dict[str, Any] = {}
    if isinstance(raw, dict):
        given = dict(raw)
    elif raw and str(raw).strip():
        text = str(raw).strip()
        if text.startswith("{"):
            try:
                given = json.loads(text)
            except ValueError as e:
                raise Invalid("매개변수 JSON을 읽을 수 없습니다.") from e
        else:
            for part in text.replace("\n", ",").split(","):
                if part.strip():
                    k, sep, v = part.partition("=")
                    if not sep:
                        raise Invalid(f"매개변수는 '이름=값' 모양이어야 합니다: {part.strip()}")
                    given[k.strip()] = v.strip()
    unknown = sorted(set(given) - set(decl))
    if unknown:
        raise Invalid(f"이 작업이 받지 않는 매개변수입니다: {', '.join(unknown)}"
                      + (f" (받는 값: {', '.join(decl)})" if decl else " (이 작업은 매개변수가 없습니다)"))
    out: dict[str, Any] = {}
    for name, f in decl.items():
        v = given.get(name)
        if v in (None, ""):
            if f.required:
                raise Invalid(f"매개변수 '{f.label}'({name})을 넣으십시오.")
            continue
        try:
            if f.type in ("int", "help"):
                out[name] = int(v)
            elif f.type == "date":
                out[name] = date.fromisoformat(str(v)[:10]).isoformat()
            elif f.type == "check":
                out[name] = str(v).strip().lower() in ("1", "true", "예", "y", "yes")
            else:
                out[name] = str(v)
        except ValueError as e:
            raise Invalid(f"매개변수 '{f.label}'({name})의 형식이 맞지 않습니다: {v}") from e
    return out


# ---------------------------------------------------------------- 선행 작업 판정


def prereq_names(job: SyJob) -> list[str]:
    return [x.strip() for x in (job.prereq_tasks or "").split(",") if x.strip()]


def _run_today(s: Session, job_seq: int, day: date) -> SyJobRun | None:
    """그 작업의 오늘(시작일이 `day`) 끝난 실행 중 가장 마지막 것."""
    lo = datetime.combine(day, datetime.min.time())
    return s.scalars(select(SyJobRun).where(
        SyJobRun.job_seq == job_seq, SyJobRun.started_at >= lo, SyJobRun.started_at < lo + timedelta(days=1),
        SyJobRun.ended_at.is_not(None)).order_by(SyJobRun.run_seq.desc())).first()


def prereq_state(s: Session, job: SyJob, day: date) -> tuple[list[str], list[str]]:
    """(아직 안 끝난 선행 작업 이름, 실패로 끝난 선행 작업 이름). `use_yn` 0이거나 `@job` 등록이 없는 선행 작업은 끝난 것으로 본다."""
    pending, failed = [], []
    fail_cd = code("1205", "실패", session=s)
    for name in prereq_names(job):
        p = s.scalars(select(SyJob).where(SyJob.task_name == name)).first()
        if p is None or not p.use_yn or p.task_name not in JOBS:
            continue
        run = _run_today(s, p.job_seq, day)
        if run is None:
            pending.append(name)
        elif run.pms_result_cd == fail_cd:
            failed.append(name)
    return pending, failed


def _pending_due(s: Session, names: list[str], now: datetime) -> bool:
    """안 끝난 선행 작업이 이번 틱에 곧 도는 중(예약 시각이 지났다)인가. 그렇다면 한도가 지났어도 기다린다 —
    실행기가 오래 멈췄다 켜진 날 사슬의 앞 작업이 아직 돌기 전에 뒤 작업이 한도 초과로 먼저 도는 것을 막는다."""
    rows = s.scalars(select(SyJob).where(SyJob.task_name.in_(names or ["-"]))).all()
    return any(p.next_run_at is not None and p.next_run_at <= now for p in rows)


# ---------------------------------------------------------------- 기록 도우미


def _warn_run(s: Session, job: SyJob, now: datetime, detail: str, *, kind: str = "예약", by: int | None = None,
              wait_min: int = 0) -> int:
    """돌지 않은 실행의 경고 한 줄(등록 없음, 선행 미완료로 건너뜀)을 남긴다. `run_seq`."""
    run = SyJobRun(job_seq=job.job_seq, run_kind_cd=code("1206", kind, session=s), run_by=by, base_date=now.date(), started_at=now,
                   ended_at=now, wait_min=wait_min, pms_result_cd=code("1205", "경고", session=s), pms_detail=detail[:2000],
                   processed_count=0, warn_count=1, error_count=0)
    s.add(run)
    s.flush()
    job.last_run_seq = run.run_seq
    job.locked_until = None
    if kind == "예약":
        job.next_run_at = next_run_of(job, now)
    return run.run_seq


def _annotate(run_seq: int, *, wait_min: int, warnings: list[str]) -> None:
    """공용 `run_job`이 끝난 실행에 `wait_min`과 선행 경고를 채운다(성공은 경고로, 실패는 그대로)."""
    with cfg().database.session() as s:
        run = s.get(SyJobRun, run_seq)
        if run is None:
            return
        run.wait_min = max(wait_min, 0)
        if warnings:
            note = " ".join(warnings)
            run.pms_detail = (f"{note} {run.pms_detail}" if run.pms_detail else note)[:2000]
            run.warn_count = int(run.warn_count or 0) + len(warnings)
            if run.pms_result_cd == code("1205", "성공", session=s):
                run.pms_result_cd = code("1205", "경고", session=s)


# ---------------------------------------------------------------- 실행기


def _due_jobs(now: datetime) -> list[int]:
    """시각이 된(그리고 잠기지 않은) 작업. `next_run_at`이 비었으면 이번에 계산만 해 둔다."""
    out: list[int] = []
    with cfg().database.session() as s:
        rows = s.scalars(select(SyJob).where(SyJob.use_yn == True,  # noqa: E712
                                             or_(SyJob.locked_until.is_(None), SyJob.locked_until < now))
                         .order_by(SyJob.next_run_at, SyJob.job_seq)).all()
        for j in rows:
            if j.next_run_at is None:
                j.next_run_at = next_run_of(j, now)
            elif j.next_run_at <= now:
                out.append(j.job_seq)
    return out


def _step(job_seq: int, now: datetime) -> int | None:
    """작업 하나를 한 번 본다. 돌았거나(또는 경고를 남기고 넘어갔으면) `run_seq`, 기다리는 중이면 None."""
    with cfg().database.session() as s:
        j = s.get(SyJob, job_seq)
        if j is None or not j.use_yn or j.next_run_at is None or j.next_run_at > now:
            return None
        if j.locked_until is not None and j.locked_until >= now:
            return None
        if j.task_name not in JOBS:
            return _warn_run(s, j, now, UNREGISTERED)
        pending, failed = prereq_state(s, j, now.date())
        waited = int((now - j.next_run_at).total_seconds() // 60)
        warnings: list[str] = []
        if pending:
            if waited < int(j.wait_max_min or 0) or _pending_due(s, pending, now):
                return None  # 기다린다: 기록도 잠금도 없다
            who = ", ".join(pending)
            if (j.timeout_action or "실행") == "건너뜀":
                return _warn_run(s, j, now, f"선행 미완료({who})로 {waited}분 기다린 뒤 건너뜀.", wait_min=waited)
            warnings.append(f"선행 미완료({who}): {waited}분 기다린 뒤 실행.")
        if failed:
            warnings.append(f"선행 실패({', '.join(failed)}): 선행 작업이 실패로 끝났지만 실행.")
        wait = waited if (pending or failed or prereq_names(j)) else 0
    try:
        run_seq = run_job(job_seq, now=now)  # 잠금은 공용 run_job이 조건부 UPDATE로 잡는다(여기서 먼저 잡으면 자기 잠금에 걸린다)
    except JobAlreadyRunning:
        return None  # 그 사이 다른 실행기가 잡았다
    _annotate(run_seq, wait_min=wait, warnings=warnings)
    return run_seq


def run_due_with_prereq(now: datetime | None = None) -> list[int]:
    """시각이 된 작업을 선행 작업 순서를 지켜 실행한다. 실행했거나 경고를 남긴 `run_seq` 목록."""
    t = now or clock.now()
    done: list[int] = []
    todo = _due_jobs(t)
    while todo:
        left: list[int] = []
        for js in todo:
            try:
                seq = _step(js, t)
            except Exception:  # 작업 하나의 오류가 실행기를 멈추지 않게
                log.exception("예약 작업 %s 처리 중 오류", js)
                continue
            if seq is None:
                left.append(js)
            else:
                done.append(seq)
        if len(left) == len(todo):
            break  # 더 나아갈 수 없다(선행을 기다리는 중)
        todo = left
    return done


# ---------------------------------------------------------------- 지금 실행


def run_now(s: Session, job_seq: int, user_seq: int, params: dict | None = None) -> dict:
    """[지금 실행]: 선행을 기다리지 않고 한 번 돌리고 실행구분 `수동`으로 남긴다. 부르는 세션 `s`는 읽기만 하고(공용 `run_job`이
    자기 세션으로 돌고 커밋한다) 결과 `{run_seq, result, detail, processed_count}`를 돌려준다.
    이미 실행 중이면 `Conflict`, 없는 작업이면 `NotFound`. `@job` 등록이 없는 작업은 돌지 않고 경고 한 줄만 남긴다."""
    job = s.get(SyJob, job_seq)
    if job is None:
        raise NotFound("없는 예약 작업입니다. 다시 조회하십시오.")
    now = clock.now()
    if job.locked_until is not None and job.locked_until > now:
        raise Conflict("이 작업은 지금 실행 중입니다. 끝난 뒤에 다시 하십시오.")
    task = job.task_name
    if task not in JOBS:
        with cfg().database.session() as s2:
            j2 = s2.get(SyJob, job_seq)
            run_seq = _warn_run(s2, j2, now, UNREGISTERED, kind="수동", by=user_seq)
    else:
        run_seq = run_job(job_seq, manual_by=user_seq, params=parse_params(task, params))
    s.expire_all()
    run = s.get(SyJobRun, run_seq)
    return {"run_seq": run_seq, "result": code_name(run.pms_result_cd) if run and run.pms_result_cd else None,
            "detail": run.pms_detail if run else None, "processed_count": run.processed_count if run else None}


def rerun_nt_daily(s: Session, user_seq: int, base_date: date) -> dict:
    """01-10 배치 실행 탭의 `다시 실행`: 그날 기준으로 `NT.DAILY`를 다시 돈다(대상 추출은 다시, 같은 알림은 중복 키로 걸러지고 `대기`만 묶는다)."""
    job = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).first()
    if job is None:
        raise NotFound("예약 작업 NT.DAILY가 없습니다.")
    return run_now(s, job.job_seq, user_seq, {"base_date": base_date.isoformat()})
