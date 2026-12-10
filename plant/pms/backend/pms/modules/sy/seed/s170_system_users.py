"""시스템 계정 (PMS 01 3.4절): `pmsadmin`(처음 설정용 관리자), `SYSTEM`, `SYSTEM-ERP`.

- `pmsadmin`: 사용자구분 `시스템`이지만 비밀번호가 있어 로그인한다. 권한그룹 `SYSADMIN`. 비밀번호는 설정(환경 변수 `PMS_ADMIN_PASSWORD`,
  없으면 `Admin!2026`), 비밀번호유형 `정상`. SYSADMIN은 2단계 인증 대상이라 인증번호가 `data/mail.log`에 남는다.
  동기화된 사람이 `SYSADMIN`에 들어온 뒤 중지한다(8.6절).
- `SYSTEM`(이름 `시스템`: 배치가 만든 행의 작성자, 자동 이슈의 제기자), `SYSTEM-ERP`(이름 `시스템(ERP)`: IF-PMS-06 승인 요청의 요청자):
  비밀번호가 없어 로그인할 수 없다.
- 시연 조직·사용자(3.4절 사람들)는 IF-PMS-01 받는 처리가 만들어진 뒤 800번대 seed에서 넣는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password
from plant_common.system import cfg

from ..models import SyRoleGroupMember, SyUser
from .s110_groups import group

ORDER = 170


def _user(s, login_id: str, name: str, *, email: str | None, pw: str | None) -> SyUser:
    u = s.scalars(select(SyUser).where(SyUser.login_id == login_id)).first()
    if u is not None:
        return u
    u = SyUser(login_id=login_id, emp_no=None, user_name=name, email=email, dept_seq=None,
               emp_status_cd=code("1001", "재직", session=s), emp_type_cd=code("1002", "정규직", session=s),
               user_kind_cd=code("1005", "시스템", session=s), acct_status_cd=code("1006", "사용", session=s),
               pw_hash=hash_password(pw) if pw else None, pw_type_cd=code("1007", "정상", session=s),
               pw_changed_at=clock.now(), fail_count=0, mfa_tries=0, role_review_yn=False, is_deleted=False)
    s.add(u)
    s.flush()
    return u


def run(s):
    settings = cfg().extra["settings"]
    admin = _user(s, "pmsadmin", "PMS 관리자", email="pmsadmin@example.invalid", pw=settings.admin_password)
    if s.get(SyRoleGroupMember, (group(s, "SYSADMIN").group_seq, admin.user_seq)) is None:
        s.add(SyRoleGroupMember(group_seq=group(s, "SYSADMIN").group_seq, user_seq=admin.user_seq, auto_yn=False))
    _user(s, "SYSTEM", "시스템", email=None, pw=None)
    _user(s, "SYSTEM-ERP", "시스템(ERP)", email=None, pw=None)
