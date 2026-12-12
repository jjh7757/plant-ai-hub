"""승인 게이트 seed(AI 01 5·9절): 코드 1050 승인상태·1051 조치종류, 환경설정, 예약 작업 `AP.EXPIRE`·`AP.NOTIFY`.

채번 규칙 `AP_NO`(A-YYYYMMDD-NNN)는 `sy/seed/s110_base.py`에 이미 있다. 파일 이름이 `codes`로 끝나야 seed 실행기가
코드 캐시를 비운다(`hub/seed.py`).
"""

from __future__ import annotations

from plant_common.codes import code

from ...sy.models import SyEnv, SyJob, SyMajorCode, SyMinorCode

ORDER = 200

MAJORS = [
    ("1050", "승인상태", ["요청됨", "승인", "실행중", "실행됨", "실행실패", "반려", "만료", "취소"]),
    ("1051", "조치종류", ["계정잠금해제", "비밀번호재설정"]),
]

ENV = [
    ("AP_EXPIRE_MIN", "승인 대기 만료(분)", "int", "120", "요청됨이 이 시간을 넘으면 AP.EXPIRE가 만료시킨다(01 5.1절)"),
    ("AP_REMIND_MIN", "승인 대기 다시 알림(분)", "int", "30", "이 시간을 넘은 대기를 IT-OPS에게 화면 알림으로 다시 알린다(01 5.2절)"),
]

JOBS = [
    # (작업명, 처리 이름, 간격(분))
    ("승인 대기 만료·다시 알림", "AP.EXPIRE", 5),
    ("승인 결과 알림", "AP.NOTIFY", 1),
]


def run(s):
    base = 900
    for i, (major, name, minors) in enumerate(MAJORS, start=1):
        s.add(SyMajorCode(major_cd=major, major_name=name, sort_order=base + i))
        s.flush()
        for j, minor in enumerate(minors, start=1):
            s.add(SyMinorCode(minor_cd=f"{major}{j:03d}", major_cd=major, minor_name=minor, sort_order=j, use_yn=True))
    for i, (key, name, vtype, value, desc) in enumerate(ENV, start=1):
        s.add(SyEnv(env_key=key, env_name=name, value_type=vtype, env_value=value, description=desc, sort_order=200 + i))
    for name, task, interval in JOBS:
        s.add(SyJob(job_name=name, task_name=task, job_kind=code("1011", "간격", session=s), interval_min=interval,
                    use_yn=True))
