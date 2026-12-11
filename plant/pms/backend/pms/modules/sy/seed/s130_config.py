"""시스템 설정 (PMS 01 3.5절 표 전부) + 다른 문서가 자기 seed에서 부를 `add_config`.

형식(`value_type`)은 숫자·글·시각·예아니오·비밀 다섯이다. 예아니오는 `"1"`/`"0"`으로 저장한다(설정 화면의 체크 칸이 같은 문자열을 쓴다).
숫자의 최소·최대는 설정 화면이 값을 검사하는 데 쓴다. 설계서가 범위를 적은 것은 비밀번호 최소 길이(8~20)뿐이고 나머지 범위는 이 파일이 정했다(01 12절).
묶음(`config_group`)은 설정 화면 왼쪽 트리다: 일반, 로그인·비밀번호, 조직·사용자, 알림·메일, 엑셀 다운로드, 연동, 기록 보관, 그 밖에 문서별 묶음.

```python
from pms.modules.sy.seed.s130_config import add_config
add_config(s, "PJ_DEFAULT_DURATION", "프로젝트", "기본 작업 기간(일)", "숫자", 7, min_val=1, max_val=365,
           description="…", owner_doc="02")
```
"""

from __future__ import annotations

import os
from datetime import time

from plant_common.security.tokens import Cipher
from plant_common.system import cfg

from ..models import SyConfig

ORDER = 130

TYPES = ("숫자", "글", "시각", "예아니오", "비밀")


def add_config(s, key: str, group: str, name: str, value_type: str, value=None, *, min_val: int | None = None,
               max_val: int | None = None, description: str = "", owner_doc: str = "01") -> SyConfig:
    """설정 항목 하나를 넣는다(멱등: 같은 키가 있으면 그것을 돌려준다). 비밀 형식의 값은 암호화해 `value_enc`에 둔다."""
    row = s.get(SyConfig, key)
    if row is not None:
        return row
    if value_type not in TYPES:
        raise ValueError(f"설정 형식은 {TYPES} 중 하나여야 합니다: {value_type}")
    text, enc = None, None
    if value is not None and value != "":
        if value_type == "비밀":
            enc = Cipher(cfg().enc_key).encrypt(str(value).encode("utf-8"))
        elif value_type == "예아니오":
            text = "1" if value in (True, 1, "1", "예") else "0"
        elif value_type == "시각":
            text = value.strftime("%H:%M") if isinstance(value, time) else str(value)
        else:
            text = str(value)
    row = SyConfig(config_key=key, config_group=group, config_name=name, value_type=value_type, value_text=text,
                   value_enc=enc, min_val=min_val, max_val=max_val, description=description, owner_doc=owner_doc)
    s.add(row)
    s.flush()
    return row


# (키, 묶음, 설정명, 형식, seed 값, 최소, 최대, 설명)
CONFIGS = [
    # 설치 때의 초기값은 환경 변수 `PMS_BASE_URL`(예: 한 PC 시연 `http://localhost:8200`). 그 뒤에는 설정 화면에서 바꾼다.
    ("01.site.base_url", "일반", "시스템 주소", "글", (os.environ.get("PMS_BASE_URL") or "").strip() or "https://pms.example.local", None, None,
     "알림 메일 바로가기 링크의 앞부분"),
    ("01.site.name", "일반", "시스템 이름", "글", "PMS", None, None, "메일 머리와 화면 제목"),
    ("01.login.pw_min_len", "로그인·비밀번호", "비밀번호 최소 길이", "숫자", 9, 8, 20, "영문·숫자·특수문자 모두 포함. ERP seed와 같게 했다"),
    ("01.login.pw_valid_days", "로그인·비밀번호", "비밀번호 유효일수", "숫자", 90, 30, 365, "지나면 로그인 뒤 변경 화면으로 보낸다"),
    ("01.login.fail_limit", "로그인·비밀번호", "실패 허용 횟수", "숫자", 5, 3, 10, "넘으면 계정상태 `잠김`"),
    ("01.login.session_min", "로그인·비밀번호", "세션 유지 시간(분)", "숫자", 30, 5, 480, "마지막 요청 뒤"),
    ("01.login.mfa_groups", "로그인·비밀번호", "2단계 인증 대상 그룹", "글", "SYSADMIN,PARTNER", None, None, "메일 인증번호 6자리, 5분"),
    ("01.login.sso_use", "로그인·비밀번호", "SSO 사용", "예아니오", False, None, None, "2차. 켜도 1차 코드는 자체 인증만 한다"),
    ("01.org.scope_duties", "조직·사용자", "부서 조회 범위 직책", "글", "팀장, 공장장, 본부장, 대표", None, None, "3.3절"),
    ("01.user.default_group", "조직·사용자", "신규 내부 사용자 기본 그룹", "글", "GENERAL", None, None, ""),
    ("01.user.partner_group", "조직·사용자", "신규 협력업체 사용자 기본 그룹", "글", "PARTNER", None, None, ""),
    ("01.sync.missing_hours", "조직·사용자", "동기화 미수신 경고 시간", "숫자", 26, 1, 168,
     "마지막 IF-PMS-01 성공 수신 뒤 이 시간이 지나면 알림"),
    ("01.nt.daily_time", "알림·메일", "일일 알림 배치 시각", "시각", "09:00", None, None, "제품 표기 `DAILY 09:00`"),
    ("01.nt.weekly_day", "알림·메일", "주간 업무 보고 요일", "글", "월", None, None, ""),
    ("01.nt.prereq_wait_min", "알림·메일", "일일 알림의 선행 배치 대기 한도(분)", "숫자", 30, 0, 240,
     "4.9절. `NT.DAILY`의 `sy_job.wait_max_min` 기본값"),
    ("01.nt.smtp_host", "알림·메일", "SMTP 서버 주소", "글", None, None, None, "설치 때 입력"),
    ("01.nt.smtp_port", "알림·메일", "SMTP 포트", "숫자", None, 1, 65535, "설치 때 입력"),
    ("01.nt.smtp_user", "알림·메일", "SMTP 사용자", "글", None, None, None, "설치 때 입력"),
    ("01.nt.smtp_password", "알림·메일", "SMTP 비밀번호", "비밀", None, None, None, "설치 때 입력. 암호화 저장, 화면에서 가림"),
    ("01.nt.mail_from", "알림·메일", "발신 주소", "글", "pms-noreply@example.local", None, None, ""),
    ("01.nt.mail_retry", "알림·메일", "메일 재시도 횟수", "숫자", 3, 0, 10, "5분, 10분, 20분"),
    ("01.excel.secret_reason_min", "엑셀 다운로드", "대외비 다운로드 사유 최소 글자", "숫자", 10, 5, 100, "7.4절"),
    ("01.if.retry_max", "연동", "연동 재시도 최대 횟수", "숫자", 6, 1, 10, ""),
    ("01.if.retry_first_sec", "연동", "연동 첫 재시도 간격(초)", "숫자", 60, 10, 3600, "이후 2배씩"),
    ("01.if.clock_skew_sec", "연동", "서명 허용 시각 차(초)", "숫자", 300, 30, 900, "연동 계약 6절"),
    ("01.if.body_log_mode", "연동", "대외비 이상 본문 기록 방식", "글", "요약", None, None, "요약 = 인터페이스·연동 키·항목 수·해시"),
    ("01.keep.login_log_days", "기록 보관", "로그인 기록 보관(일)", "숫자", 730, 30, 3650, ""),
    ("01.keep.audit_log_days", "기록 보관", "감사 기록 보관(일)", "숫자", 1825, 30, 3650, ""),
    ("01.keep.nt_days", "기록 보관", "알림·메일 기록 보관(일)", "숫자", 365, 30, 3650, ""),
    ("01.keep.if_payload_days", "기록 보관", "연동 본문 보관(일)", "숫자", 30, 1, 3650, "성공한 대기열 건의 `payload`를 비운다"),
]


def run(s):
    for key, group, name, vtype, value, lo, hi, desc in CONFIGS:
        add_config(s, key, group, name, vtype, value, min_val=lo, max_val=hi, description=desc, owner_doc="01")
