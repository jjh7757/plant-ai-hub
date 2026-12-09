"""조직·사원 동기화 예약 작업 (ERP 01 4.8·9.1~9.3절): `IF-GW-01.DAILY`(02:00), `IF-PMS-01.DAILY`(02:10).

- 지난 성공 실행 뒤에 바뀐 행만 쌓는다(차분). 지난 성공 실행이 없거나 `params.full`이면 모두 쌓는다([전체재전송]).
- PMS는 처리하지 못한 행의 키를 응답으로 돌려주고, 그 건의 `last_error`에 `PMS 미처리: 키…`로 남는다(`interfaces/org_sync.py`).
  이 작업이 그 행을 다시 쌓고 표시를 `PMS 재송신: …`으로 바꾼다.
- `IF-MES-01.DAILY`는 거래처·품목·창고·코드와 04 묶음도 함께 쌓아야 해서 `ifm/jobs/mes_master.py`에 있다.
  사업단위·부서·사원 묶음은 거기서 `collect_changed`와 `org_sync.push_*`에 `targets=(MES,)`를 준다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import enqueue
from plant_common.jobs import JobContext, JobResult, job

from ...da.models import DaBizUnit, DaDept
from ...ifm.models import IfOutbox
from ...sy.models import SyJob, SyJobRun
from .. import org_sync as osync
from ..models import HrEmp

UNHANDLED = "PMS 미처리: "
RESENT = "PMS 재송신: "


def last_success_start(s: Session, ctx: JobContext) -> datetime | None:
    """같은 작업의 지난 성공(경고 포함) 실행의 시작 시각. 이번 실행은 뺀다."""
    return s.scalar(select(func.max(SyJobRun.started_at)).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(
        SyJob.task_name == ctx.task_name, SyJobRun.run_seq != ctx.run_seq, SyJobRun.erp_result.in_(["성공", "경고"])))


def collect_changed(s: Session, since: datetime | None) -> tuple[list[DaBizUnit], list[DaDept], list[HrEmp]]:
    """`since` 뒤에 바뀐 사업단위·부서·사원. `since`가 없으면 모두."""
    out = []
    for model in (DaBizUnit, DaDept, HrEmp):
        q = select(model)
        if since is not None:
            q = q.where(model.updated_at > since)
        out.append(list(s.scalars(q)))
    return out[0], out[1], out[2]


def _push(s: Session, target: str, since: datetime | None, batch: str, extra=()) -> int:
    bus, depts, emps = collect_changed(s, since)
    seen_b, seen_d, seen_e = {b.biz_unit_seq for b in bus}, {d.dept_seq for d in depts}, {e.emp_seq for e in emps}
    for x in extra:
        if isinstance(x, DaBizUnit) and x.biz_unit_seq not in seen_b:
            bus.append(x)
        elif isinstance(x, DaDept) and x.dept_seq not in seen_d:
            depts.append(x)
        elif isinstance(x, HrEmp) and x.emp_seq not in seen_e:
            emps.append(x)
    n = 0
    for b in bus:
        n += osync.push_biz_unit(s, b, targets=(target,), batch=batch)
    for d in depts:
        n += osync.push_dept(s, d, targets=(target,), batch=batch)
    for e in emps:
        n += osync.push_emp(s, e, targets=(target,), batch=batch)
    return n


@job("IF-GW-01.DAILY")
def gw_daily(ctx: JobContext) -> JobResult:
    s = ctx.session
    if not osync.gw_enabled(s):
        return JobResult(detail="환경설정 '그룹웨어 조직도 동기화 사용'이 꺼져 있습니다.")
    full = bool(ctx.params.get("full"))
    since = None if full else last_success_start(s, ctx)
    n = _push(s, osync.GW, since, "전체" if since is None else "매일")
    if n == 0:
        # 바뀐 것이 없는 날도 빈 묶음 한 건을 보낸다: 그룹웨어는 마지막 조직 수신이 26시간을 넘으면 "조직 미수신" 경고를 낸다.
        # 건수(processed)에는 세지 않는다.
        enqueue(osync.GW, f"heartbeat:{clock.today():%Y%m%d}", {"bundle": "biz-units", "batch_kind": "매일", "rows": []},
                session=s)
    return JobResult(processed=n)


@job("IF-PMS-01.DAILY")
def pms_daily(ctx: JobContext) -> JobResult:
    s = ctx.session
    full = bool(ctx.params.get("full"))
    since = None if full else last_success_start(s, ctx)
    extra = []
    if not full:
        for ob in s.scalars(select(IfOutbox).where(IfOutbox.if_no == osync.PMS, IfOutbox.state == code("1010", "성공"),
                                                   IfOutbox.last_error.like(f"{UNHANDLED}%"))):
            for key in (ob.last_error[len(UNHANDLED):] or "").split(","):
                key = key.strip()
                if not key:
                    continue
                extra += list(s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == key)))
                extra += list(s.scalars(select(DaDept).where(DaDept.dept_cd == key)))
                extra += list(s.scalars(select(HrEmp).where(HrEmp.emp_no == key)))
            ob.last_error = RESENT + ob.last_error[len(UNHANDLED):]
    n = _push(s, osync.PMS, since, "전체" if since is None else "매일", extra)
    return JobResult(processed=n)
