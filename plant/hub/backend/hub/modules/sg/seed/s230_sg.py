"""시스템 그래프(AI 10): 지난 판 정리 예약 작업 `SG.GRAPH.PURGE`(매일)."""

from __future__ import annotations

from datetime import time

from plant_common.codes import code

from ...sy.models import SyJob

ORDER = 230


def run(s):
    s.add(SyJob(job_name="시스템 그래프 지난 판 정리", task_name="SG.GRAPH.PURGE", job_kind=code("1011", "매일", session=s), run_time=time(0, 50),
                use_yn=True))
