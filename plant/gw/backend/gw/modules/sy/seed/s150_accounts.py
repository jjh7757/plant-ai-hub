"""시스템 계정 셋(3.5절)과 로그인 정책 한 줄(5.11절 seed).

- `gwadmin`: 설치 관리자. `설정` 탭의 모든 화면 권한(`is_super`). 첫 비밀번호는 설정 `GW_ADMIN_PASSWORD`(없으면 개발용 기본값,
  `gw/config.py`). 시스템관리자 그룹에 사람을 넣은 뒤 `영구중지`로 바꾼다(8.5절). 사람(사원)이 아니라 `emp_seq`가 없다.
- `SYSTEM`·`SYSTEM-ERP`: 로그인 불가(`can_login` 0). 비밀번호가 없다(`미설정`, 해시 NULL).
- 비밀번호 원문은 저장하지 않는다(6.0절). 시연용 사람·계정(3.9절)은 조직 수신 seed가 넣는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password
from plant_common.system import cfg, is_configured

from ....config import DEFAULT_ADMIN_PASSWORD
from ..models import SyLoginPolicy, SyUser

ORDER = 150

ADMIN_ID = "gwadmin"


def _admin_password() -> str:
    if is_configured():
        st = cfg().extra.get("settings")
        if st is not None and getattr(st, "admin_password", None):
            return st.admin_password
    return DEFAULT_ADMIN_PASSWORD


def _account(s, user_id: str, *, password: str | None, is_super: bool, can_login: bool) -> SyUser:
    u = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).first()
    if u is not None:
        return u  # 이미 있으면 그대로(비밀번호를 seed가 다시 바꾸지 않는다)
    u = SyUser(user_id=user_id, emp_seq=None, user_status=code("1501", "영구사용", session=s),
               pw_hash=hash_password(password) if password else None,
               pw_type=code("1502", "인증" if password else "미설정", session=s),
               pw_changed_at=clock.now() if password else None, fail_count=0, created_kind="시스템",
               is_super=is_super, is_system=True, can_login=can_login)
    s.add(u)
    s.flush()
    return u


def run(s):
    if s.get(SyLoginPolicy, 1) is None:
        # 5.11절: 9자리, 같은 문자 3번 연속 금지, 숫자·영문·특수문자 필수, 90일, 5회, 3회, 세션 30분, 화면잠금 15분, 휴면 90일.
        # 2단계 인증은 사용, 대상 관리 그룹(`admin`), E-mail, 6자리, 5분, 5회
        s.add(SyLoginPolicy(policy_seq=1, pw_min_len=9, pw_repeat_limit=3, req_digit=True, req_upper=False,
                            req_lower=True, req_special=True, pw_valid_days=90, fail_limit=5, reuse_limit=3,
                            session_timeout_min=30, lock_screen_min=15, dormant_days=90, mfa_use=True,
                            mfa_target="admin", mfa_methods=code("1505", "E-mail", session=s), mfa_code_len=6,
                            mfa_code_valid_min=5, mfa_fail_limit=5))
    _account(s, ADMIN_ID, password=_admin_password(), is_super=True, can_login=True)
    _account(s, "SYSTEM", password=None, is_super=False, can_login=False)
    _account(s, "SYSTEM-ERP", password=None, is_super=False, can_login=False)
    s.flush()
