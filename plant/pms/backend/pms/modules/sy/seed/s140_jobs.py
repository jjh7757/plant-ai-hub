"""예약 작업 (PMS 01 4.9절) + 다른 문서가 자기 seed에서 부를 `add_job`.

01이 가진 여섯 개와, 아침 배치 순서(조정 결정 D11)의 다른 문서 작업 여섯 줄을 01이 함께 seed한다. 처리(`@job`)는 각 문서가 등록한다.
등록 전에 실행되면 실행 기록에 "등록되지 않은 처리"로 실패가 남는다. 순서에 들지 않는 작업(03 `WK.PERIOD.CLOSE` 등)은 그 문서가 `add_job`으로 넣는다.

- 선행 작업(`prereq_tasks`)은 모두 그날 끝나야(성공·경고·실패) 시작한다. 시각은 화면에서 바꿀 수 있지만 선행 관계는 seed로만 바꾼다.
- 대기 한도(`wait_max_min`) 기본 120분, `NT.DAILY`는 설정 `01.nt.prereq_wait_min`(30분). 한도가 지나면 `timeout_action`(seed는 모두 `실행`)대로 한다.
  이 파일은 선행 관계와 한도를 **저장만** 한다. 선행 대기 실행은 예약 작업 실행기의 다음 작업이다.
"""

from __future__ import annotations

from datetime import time

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyJob

ORDER = 140


def add_job(s, job_name: str, task_name: str, kind: str, run_time: time | None = None, interval_min: int | None = None, *,
            run_weekday: int | None = None, run_day: int | None = None, prereq: list[str] | str | None = None,
            wait_max_min: int = 120, timeout_action: str = "실행", owner_doc: str = "01", use_yn: bool = True,
            remark: str | None = None) -> SyJob:
    """예약 작업 한 줄을 넣는다(멱등: 같은 작업명이 있으면 그것을 돌려준다). `kind`는 예약유형(1204) 이름."""
    row = s.scalars(select(SyJob).where(SyJob.task_name == task_name)).first()
    if row is not None:
        return row
    row = SyJob(job_name=job_name, task_name=task_name, job_kind_cd=code("1204", kind, session=s), run_time=run_time,
                run_weekday=run_weekday, run_day=run_day, interval_min=interval_min,
                prereq_tasks=",".join(prereq) if isinstance(prereq, list) else prereq, wait_max_min=wait_max_min,
                timeout_action=timeout_action, use_yn=use_yn, owner_doc=owner_doc, remark=remark)
    s.add(row)
    s.flush()
    return row


MORNING = ["WK.DELAY.JUDGE", "PJ.FORECAST", "gr.daily", "MF.DAILY", "PJ.STATUS", "rp_daily_snapshot"]

# (예약명, 작업명, 예약유형, 시각, 간격, 선행 작업, 담당 문서, 대기 한도, 일자)
JOBS = [
    # 4.9절 위 표: 01이 가진 예약 작업
    ("일일 알림", "NT.DAILY", "매일", time(9, 0), None, MORNING, "01", 30, None),
    ("즉시 알림 메일 발송", "NT.MAIL.SEND", "간격", None, 1, None, "01", 120, None),
    ("연동 대기열 송신", "IF.OUTBOX.DISPATCH", "간격", None, 1, None, "01", 120, None),
    ("동기화 미수신 점검", "SY.SYNC.CHECK", "매일", time(8, 0), None, None, "01", 120, None),
    ("세션 정리", "SY.SESSION.PURGE", "간격", None, 10, None, "01", 120, None),
    ("기록 보관 정리", "SY.LOG.PURGE", "매월", time(3, 0), None, None, "01", 120, 1),
    # 4.9절 아침 배치 순서 1~6 (7번 NT.DAILY는 위)
    ("지연 판정", "WK.DELAY.JUDGE", "매일", time(6, 0), None, None, "03", 120, None),
    ("예상 일정 재계산", "PJ.FORECAST", "매일", time(6, 0), None, ["WK.DELAY.JUDGE"], "02", 120, None),
    ("게이트 일일 점검", "gr.daily", "매일", time(6, 0), None, ["WK.DELAY.JUDGE"], "04", 120, None),
    ("제조 일일 점검", "MF.DAILY", "매일", time(6, 0), None, ["PJ.FORECAST"], "05", 120, None),
    ("프로젝트 상태 판정", "PJ.STATUS", "매일", time(6, 20), None, ["PJ.FORECAST"], "02", 120, None),
    ("일별 집계", "rp_daily_snapshot", "매일", time(6, 30), None, ["gr.daily", "MF.DAILY", "PJ.STATUS"], "06", 120, None),
]


def run(s):
    for name, task, kind, t, interval, prereq, owner, wait, day in JOBS:
        add_job(s, name, task, kind, t, interval, run_day=day, prereq=prereq, wait_max_min=wait, owner_doc=owner)
