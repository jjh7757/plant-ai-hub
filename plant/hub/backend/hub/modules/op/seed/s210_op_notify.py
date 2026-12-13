"""상 경보 즉시 알림(AI 02 4.5절): 환경설정과 예약 작업 `OP.ALERT.NOTIFY`."""

from __future__ import annotations

from plant_common.codes import code

from ...sy.models import SyEnv, SyJob

ORDER = 210


def run(s):
    s.add(SyEnv(env_key="OP_ALERT_MAIL_PER_HOUR", env_name="상 경보 메일 상한(한 시간)", value_type="int", env_value="6",
                description="이보다 많으면 기다렸다가 다음 메일에 모아 보낸다. 화면 알림은 바로 남는다(02 4.5절)", sort_order=210))
    s.add(SyJob(job_name="상 경보 즉시 알림", task_name="OP.ALERT.NOTIFY", job_kind=code("1011", "간격", session=s), interval_min=1,
                use_yn=True))
