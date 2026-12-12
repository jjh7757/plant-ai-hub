"""예약 작업 `OPS.MORNING` 매일 07:30(AI 01 9절)."""

from __future__ import annotations

from datetime import time

from plant_common.codes import code

from ...sy.models import SyJob

ORDER = 200


def run(s):
    s.add(SyJob(job_name="IT 운영 아침 점검", task_name="OPS.MORNING", job_kind=code("1011", "매일", session=s),
                run_time=time(7, 30), use_yn=True))
