"""01이 등록하는 예약 작업 (MES 01 4.8절 표, 아침 배치의 선행 관계).

처리(`@job`)와 선행·대기 한도를 지키는 실행기는 뒤 단계가 만든다. 등록 전에 실행되면 실행 기록에 실패로 남는다.
02~06은 자기 `@job`을 `add_job`으로 넣고 선행을 4.8절 표에 맞춘다(예: `add_job(s, "용접사 자격 판정", "WD.QUAL.DAILY",
"매일", run_time=time(5, 10), prereq=["SY.MD.CHECK"], owner_doc="04")`).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import time

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyJob
from .s100_codes import _set, seed_helper

ORDER = 160

# (예약명, 작업명, 예약유형, 시각, 간격(분), 일자, 선행, 대기 한도(분))
JOBS = [
    ("연동 대기열 송신", "IF.OUTBOX.DISPATCH", "간격", None, 1, None, None, 60),
    ("ERP 파일 가져오기", "SY.ATTACH.FETCH", "간격", None, 1, None, None, 60),
    ("즉시 알림 메일", "NT.MAIL.SEND", "간격", None, 1, None, None, 60),
    ("POP 무입력 로그아웃", "SY.POP.IDLE", "간격", None, 1, None, None, 60),
    ("관리 화면 세션 정리", "SY.SESSION.PURGE", "간격", None, 10, None, None, 60),
    ("문서 시행", "MD.DOC.EFFECTIVE", "매일", time(0, 5), None, None, None, 60),
    ("휴면 계정", "SY.USER.DORMANT", "매일", time(1, 0), None, None, None, 60),
    ("기준정보 미수신 점검", "SY.MD.CHECK", "매일", time(5, 0), None, None, None, 60),
    # 아침 배치 7번: 1~6 모두가 선행(4.8절). 대기 한도는 `nt.prereq_wait_min`(30분)
    ("일일 알림", "NT.DAILY", "매일", time(6, 30), None, None,
     ["SY.MD.CHECK", "WD.QUAL.DAILY", "CL.CALIB.DAILY", "QI.DAILY", "WO.DAILY", "RP.DAILY"], 30),
    ("기록 보관 정리", "SY.LOG.PURGE", "매월", time(3, 0), None, 1, None, 60),
    ("첨부 정리", "SY.ATTACH.PURGE", "매월", time(3, 30), None, 1, None, 60),
]


@seed_helper
def add_job(s, job_name: str, task_name: str, kind: str, *, run_time: time | None = None, interval_min: int | None = None,
            run_weekday: int | None = None, run_day: int | None = None, prereq: Sequence[str] | str | None = None,
            wait_max_min: int = 60, timeout_action: str = "실행", owner_doc: str = "01", use_yn: bool = True,
            remark: str | None = None) -> SyJob:
    """예약 작업 한 줄(`sy_job`). `kind`는 1520 이름(매일·매주·매월·간격·즉시·수신). `prereq`는 선행 작업명 목록
    (모두 그날 끝나야 시작, 4.8절). `timeout_action` `실행`·`건너뜀`. 이미 있으면 고치되 시각·간격은 화면에서 바꾼
    값을 지키려고 그대로 둔다(선행 관계는 seed로만 바뀐다, 4.8절)."""
    pre = ",".join(prereq) if isinstance(prereq, (list, tuple)) else (prereq or None)
    j = s.scalars(select(SyJob).where(SyJob.task_name == task_name)).first()
    if j is None:
        j = SyJob(task_name=task_name, run_time=run_time, interval_min=interval_min, run_weekday=run_weekday,
                  run_day=run_day, use_yn=use_yn)
        s.add(j)
    _set(j, job_name=job_name, owner_doc=owner_doc, job_kind=code("1520", kind, session=s), prereq_tasks=pre,
         wait_max_min=wait_max_min, timeout_action=timeout_action, remark=remark)
    s.flush()
    return j


def run(s):
    for name, task, kind, t, interval, day, pre, wait in JOBS:
        add_job(s, name, task, kind, run_time=t, interval_min=interval, run_day=day, prereq=pre, wait_max_min=wait)
