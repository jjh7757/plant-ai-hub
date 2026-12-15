"""RT 선판독(AI 09): 차단 스위치 `lg_switch.rt`(켜짐)와 예약 작업 `RT.PREREAD`(1분마다)."""

from __future__ import annotations

from plant_common.codes import code

from ...lg.models import LgSwitch
from ...sy.models import SyJob

ORDER = 220


def run(s):
    s.add(LgSwitch(switch_cd="rt", enabled=True))
    s.add(SyJob(job_name="RT 선판독", task_name="RT.PREREAD", job_kind=code("1011", "간격", session=s), interval_min=1, use_yn=True))
