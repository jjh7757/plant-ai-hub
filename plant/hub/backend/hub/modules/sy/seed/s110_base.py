"""그룹(AI 01 2.2절), 환경설정, 채번 규칙, 예약 작업(01 9절), 관리자 `hubadmin`(01 2.1절)."""

from __future__ import annotations

from datetime import time, timedelta

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password
from plant_common.system import cfg

from ....config import env_name, resolve_admin_password
from ..models import SyEnv, SyExtKeyRule, SyGroup, SyGroupMember, SyJob, SyUser

ORDER = 110

GROUPS = [
    # (코드, 이름, 로그인 때 2단계 인증, 설명)
    ("IT-OPS", "IT 운영", True, "정보보안팀. 대시보드·승인함·에이전트 관리·감사 기록. 로그인 때 2단계 인증 필수"),
    ("EMP", "재직 내부사원", False, "동기화 때 자동. 헬프데스크"),
    ("EXT", "외부사원", False, "동기화 때 자동. 헬프데스크(본인 계정만), VDI 구역에서만 접속"),
    ("AUDIT", "감사 담당", False, "감사 기록 조회와 무결성 검사만(읽기 전용)"),
]

ENV = [
    # (키, 이름, 형식, 값, 설명)
    ("IF_SIGN_SKEW_SEC", "연동 서명 시각 허용 차(초)", "int", "300", "연동 계약 6절"),
    ("IF_MAX_BODY_BYTES", "연동 수신 본문 상한(바이트)", "int", "1048576", "연동 계약 6절"),
    ("SY_LOGIN_FAIL_LIMIT", "로그인 실패 허용 횟수", "int", "5", "넘으면 잠김(01 2.1절)"),
    ("SY_SESSION_TIMEOUT_MIN", "세션 유지 시간(분)", "int", "30", "쓰지 않으면 끝난다"),
    ("SY_MFA_VALID_MIN", "인증번호 유효 시간(분)", "int", "5", "메일 인증번호 6자리"),
    ("SY_SETUP_LINK_HOURS", "설정 링크 유효 시간(시간)", "int", "24", "첫 비밀번호 설정 링크(일회용)"),
    ("SY_ITOPS_EMP_NOS", "IT-OPS 첫 지정 사번", "text", "", "사원 동기화가 사용자를 처음 만들 때 IT-OPS에 넣을 사번(쉼표). 그 뒤는 사용자·그룹 화면"),
    ("SY_EMP_SYNC_MARK", "사원 동기화 기준 시각", "text", "", "지난번에 받은 가장 늦은 ERP changed_at. 비면 전체를 받는다"),
]

JOBS = [
    # (작업명, 처리 이름, 예약유형, 시각, 간격(분))
    ("사원 동기화", "SY.EMP.SYNC", "매일", time(5, 30), None),
    ("감사 앵커", "AU.ANCHOR", "간격", None, 60),
    ("감사 무결성 검사", "AU.VERIFY", "매일", time(0, 20), None),
    ("본문·자료 보관함 정리", "AU.BODY.PURGE", "매일", time(3, 0), None),
]


def run(s):
    for cd, name, mfa, remark in GROUPS:
        s.add(SyGroup(group_cd=cd, group_name=name, mfa_login=mfa, remark=remark))
    for i, (key, name, vtype, value, desc) in enumerate(ENV, start=1):
        s.add(SyEnv(env_key=key, env_name=name, value_type=vtype, env_value=value, description=desc, sort_order=i))
    # 승인 번호 A-YYYYMMDD-nnn(01 5.1절). 승인 게이트는 순서 5에서 쓴다
    s.add(SyExtKeyRule(rule_cd="AP_NO", rule_name="승인 번호", auto_yn=True, pattern="A-(A)-(B)",
                       date_kind=code("1017", "YYYYMMDD", session=s), serial_len=3))
    now = clock.now()
    next_hour = (now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
    for name, task, kind, at, interval in JOBS:
        s.add(SyJob(job_name=name, task_name=task, job_kind=code("1011", kind, session=s), run_time=at,
                    interval_min=interval, use_yn=True,
                    # 매시 정각: 첫 실행을 다음 정각에 두고, 작업자가 실행 뒤 다시 정각에 맞춘다(cli._align_hourly)
                    next_run_at=next_hour if task == "AU.ANCHOR" else None))
    s.flush()
    env = env_name()

    admin = SyUser(user_id="hubadmin", emp_no=None, email=getattr(cfg().extra.get("settings"), "admin_email", None) or "hubadmin@example.invalid",
                   pw_hash=hash_password(resolve_admin_password(env)), pw_changed_at=now,
                   login_status=code("1001", "사용", session=s), fail_count=0, is_system=True)
    s.add(admin)
    s.flush()
    itops = s.query(SyGroup).filter(SyGroup.group_cd == "IT-OPS").one()
    s.add(SyGroupMember(group_seq=itops.group_seq, user_seq=admin.user_seq, auto_yn=False))


