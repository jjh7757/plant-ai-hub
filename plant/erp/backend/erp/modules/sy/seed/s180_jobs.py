"""이 문서가 등록하는 예약 작업 (ERP 01 4.8절).

처리(`@job`)가 등록된 작업: IF.OUTBOX.DISPATCH, SY.APPR.EXPIRE, SY.USER.EXPIRE, SY.USER.DORMANT, SY.LOG.PURGE.
HR.ORDER.APPLY(인사 묶음)와 IF-GW-01/IF-PMS-01/IF-MES-01 .DAILY(동기화 본문, 9.2~9.4절)는 처리를 만드는 묶음이
`jobs/` 폴더에 `@job`으로 등록한다. 등록 전에 실행되면 실행 기록에 "등록되지 않은 처리"로 실패가 남는다.
"""

from __future__ import annotations

from datetime import time

from plant_common.codes import code

from ..models import SyJob

ORDER = 180

JOBS = [
    ("발령 반영", "HR.ORDER.APPLY", "매일", time(0, 5), None),
    ("기간 만료 계정 중지", "SY.USER.EXPIRE", "매일", time(0, 10), None),
    ("휴면 계정 처리", "SY.USER.DORMANT", "매일", time(1, 0), None),
    ("조직·사원 동기화(그룹웨어)", "IF-GW-01.DAILY", "매일", time(2, 0), None),
    ("사용자·조직 동기화(PMS)", "IF-PMS-01.DAILY", "매일", time(2, 10), None),
    ("기준정보 동기화(MES)", "IF-MES-01.DAILY", "매일", time(2, 20), None),
    ("연동 대기열 송신", "IF.OUTBOX.DISPATCH", "간격", None, 1),
    ("결재 작성중 만료", "SY.APPR.EXPIRE", "간격", None, 5),
    ("기록 보관 정리", "SY.LOG.PURGE", "매월", time(3, 0), None),
]


def add_job(s, name: str, task: str, kind: str, run_time=None, interval_min=None, *, run_day=None, run_weekday=None,
            owner_doc: str = "01") -> SyJob:
    j = SyJob(job_name=name, task_name=task, job_kind=code("1011", kind, session=s), run_time=run_time,
              interval_min=interval_min, run_day=run_day, run_weekday=run_weekday, use_yn=True, owner_doc=owner_doc)
    s.add(j)
    s.flush()
    return j


def run(s):
    for name, task, kind, t, interval in JOBS:
        add_job(s, name, task, kind, t, interval, run_day=1 if kind == "매월" else None)
