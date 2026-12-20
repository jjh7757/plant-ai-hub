"""상 경보 즉시 알림(AI 02 4.5절), 점검 이력 보관(4.6절), 경보 조사(9절), 수집 기록 보관(AI 06 2절), 허브 감시(AI 22)의 환경설정과 예약 작업."""

from __future__ import annotations

from datetime import time

from plant_common.codes import code

from ...sy.models import SyEnv, SyJob

ORDER = 210


def run(s):
    s.add(SyEnv(env_key="OP_ALERT_MAIL_PER_HOUR", env_name="상 경보 메일 상한(한 시간)", value_type="int", env_value="6",
                description="이보다 많으면 기다렸다가 다음 메일에 모아 보낸다. 화면 알림은 바로 남는다(02 4.5절)", sort_order=210))
    s.add(SyJob(job_name="상 경보 즉시 알림", task_name="OP.ALERT.NOTIFY", job_kind=code("1011", "간격", session=s), interval_min=1,
                use_yn=True))
    s.add(SyEnv(env_key="OP_INVESTIGATE_PER_HOUR", env_name="경보 조사 상한(한 시간)", value_type="int", env_value="6",
                description="이보다 많으면 기다렸다가 다음 조사 한 건에 모은다(02 9.2절)", sort_order=212))
    s.add(SyJob(job_name="경보 조사", task_name="OP.ALERT.INVESTIGATE", job_kind=code("1011", "간격", session=s), interval_min=1, use_yn=True))
    s.add(SyEnv(env_key="OP_CHECK_LOG_DAYS", env_name="점검 이력 보관(일)", value_type="int", env_value="14",
                description="모니터링 화면의 시간대별 상태와 그래프가 쓰는 이력(02 4.6절)", sort_order=211))
    s.add(SyJob(job_name="점검 이력 정리", task_name="OP.CHECK.PURGE", job_kind=code("1011", "매일", session=s), run_time=time(0, 40), use_yn=True))
    # 수집기 기록은 48시간만 둔다(AI 06 2절)
    s.add(SyJob(job_name="수집 기록 정리", task_name="OP.RECORD.PURGE", job_kind=code("1011", "간격", session=s), interval_min=60, use_yn=True))
    # 허브 감시(AI 22): 수집기 침묵·허브 예약 작업 미실행·백업 실패를 5분마다 본다. 임계값과 켜고 끄기는 hub.toml [op.watch]
    s.add(SyJob(job_name="허브 감시", task_name="OP.WATCH", job_kind=code("1011", "간격", session=s), interval_min=5, use_yn=True))
    # 퇴직자 계정 대조(AI 26): 사원 동기화(05:30) 뒤, 아침 점검(07:30) 앞. 대상·유예는 hub.toml [op.accounts]
    s.add(SyJob(job_name="퇴직자 계정 대조", task_name="OP.ACCOUNTS", job_kind=code("1011", "매일", session=s), run_time=time(6, 30), use_yn=True))
    # 문서 대사(AI 28): 퇴직자 계정 대조(06:30) 뒤, 아침 점검(07:30) 앞. 흐름·기간·유예는 hub.toml [op.recon]
    s.add(SyJob(job_name="문서 대사", task_name="OP.RECON", job_kind=code("1011", "매일", session=s), run_time=time(6, 40), use_yn=True))
