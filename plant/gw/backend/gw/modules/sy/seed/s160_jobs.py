"""예약 작업 표 (그룹웨어 01 4.7절 두 표와 매일 배치의 선행 관계).

처리(`@job`)와 선행·대기 한도를 지키는 실행기는 담당 문서가 만든다. 처리가 등록되지 않은 작업을 실행기가 만나면
실행 기록에 실패(`등록되지 않은 처리입니다`)로 남기고 실행기는 멈추지 않는다(`plant_common.jobs.run_job`, 테스트 `test_seed.py`).
02~04의 작업(`AL.DAILY`·`AP.DAILY`·`EX.DAILY`·`EX.DRAFT.EXPIRE`)도 4.7절 둘째 표가 원본이라 이 seed가 같은 `sy_job` 표에 넣는다.
담당 문서가 자기 seed에서 `add_job`을 다시 불러도 된다(같은 작업명이면 고친다).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import time

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyJob
from .s100_codes import _set, seed_helper

ORDER = 160

# (예약명, 작업명, 예약유형(1519), 시각, 간격(분), 일자, 선행, 대기 한도(분), 주말 건너뜀, 담당 문서)
JOBS = [
    ("연동 대기열 송신", "IF.OUTBOX.DISPATCH", "간격", None, 1, None, None, 60, False, "01"),
    ("ERP 파일 가져오기", "SY.ATTACH.FETCH", "간격", None, 1, None, None, 60, False, "01"),
    ("즉시 알림 메일", "NT.MAIL.SEND", "간격", None, 1, None, None, 60, False, "01"),
    ("세션 정리", "SY.SESSION.PURGE", "간격", None, 10, None, None, 60, False, "01"),
    ("기간 만료 계정 중지", "SY.USER.EXPIRE", "매일", time(0, 10), None, None, None, 60, False, "01"),
    ("휴면 계정", "SY.USER.DORMANT", "매일", time(1, 0), None, None, None, 60, False, "01"),
    # 매일 배치(4.7절 둘째 표): 점검 → 판정 → 리마인더 → 알림. 1·2번은 선행이 없다
    ("조직 미수신 점검", "SY.ORG.CHECK", "매일", time(5, 0), None, None, None, 60, False, "01"),
    ("인증키 만료 점검", "IF.KEY.CHECK", "매일", time(5, 5), None, None, None, 60, False, "01"),
    ("부재·결재선 매일 점검", "AL.DAILY", "매일", time(5, 10), None, None, ["SY.ORG.CHECK"], 60, False, "02"),
    ("연동 작성 건 만료", "EX.DRAFT.EXPIRE", "간격", None, 5, None, None, 60, False, "04"),
    ("ERP 연동 매일 점검", "EX.DAILY", "매일", time(7, 20), None, None, ["SY.ORG.CHECK"], 60, True, "04"),
    ("결재 매일 점검", "AP.DAILY", "매일", time(7, 30), None, None, ["SY.ORG.CHECK", "AL.DAILY", "EX.DAILY"], 60, True, "03"),
    ("리마인더", "NT.REMIND", "매일", time(8, 0), None, None, ["SY.ORG.CHECK", "AP.DAILY"], 60, True, "01"),
    # 대기 한도는 `nt.prereq_wait_min`(30분). 1~6 모두가 선행
    ("일일 알림", "NT.DAILY", "매일", time(8, 10), None, None,
     ["SY.ORG.CHECK", "IF.KEY.CHECK", "AL.DAILY", "EX.DAILY", "AP.DAILY", "NT.REMIND"], 30, True, "01"),
    ("기록 보관 정리", "SY.LOG.PURGE", "매월", time(3, 0), None, 1, None, 60, False, "01"),
    ("첨부 정리", "SY.ATTACH.PURGE", "매월", time(3, 30), None, 1, None, 60, False, "01"),
]


@seed_helper
def add_job(s, job_name: str, task_name: str, kind: str, *, run_time: time | None = None, interval_min: int | None = None,
            run_weekday: int | None = None, run_day: int | None = None, prereq: Sequence[str] | str | None = None,
            wait_max_min: int = 60, timeout_action: str = "실행", skip_weekend: bool = False, owner_doc: str = "01",
            use_yn: bool = True, remark: str | None = None) -> SyJob:
    """예약 작업 한 줄(`sy_job`). `kind`는 1519 이름(매일·매주·매월·간격·즉시·수신). `prereq`는 선행 작업명 목록
    (모두 그날 끝나야 시작, 4.7절). `timeout_action` `실행`·`건너뜀`. 이미 있으면 고치되 시각·간격·사용 여부는 화면에서 바꾼
    값을 지키려고 그대로 둔다(선행 관계는 seed로만 바뀐다)."""
    pre = ",".join(prereq) if isinstance(prereq, (list, tuple)) else (prereq or None)
    j = s.scalars(select(SyJob).where(SyJob.task_name == task_name)).first()
    if j is None:
        j = SyJob(task_name=task_name, run_time=run_time, interval_min=interval_min, run_weekday=run_weekday,
                  run_day=run_day, use_yn=use_yn)
        s.add(j)
    _set(j, job_name=job_name, owner_doc=owner_doc, job_kind=code("1519", kind, session=s), prereq_tasks=pre,
         wait_max_min=wait_max_min, timeout_action=timeout_action, skip_weekend=skip_weekend, remark=remark)
    s.flush()
    return j


def run(s):
    for name, task, kind, t, interval, day, pre, wait, weekend, doc in JOBS:
        add_job(s, name, task, kind, run_time=t, interval_min=interval, run_day=day, prereq=pre, wait_max_min=wait,
                skip_weekend=weekend, owner_doc=doc)
