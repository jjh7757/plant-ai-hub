"""연동 계정 seed(5.56절, 키는 운영 때 발급)와 관리자 계정 하나.

관리자 계정 `admin`은 사원이 없는 시스템 계정이다(사원·발령 시연 seed가 오기 전에도 로그인할 수 있어야 한다).
비밀번호는 환경 변수 `ERP_ADMIN_PASSWORD`(개발은 없으면 `Admin!2026`, 운영 `ERP_ENV=prod`는 반드시 넣어야 하고 비밀번호유형을
`임시암호`로 둬 첫 로그인 때 변경을 요구한다). Administrator 구성원이라 2단계 인증 대상이고,
인증번호는 메일 대신 `data/mail.log`에 남는다(메일 서버 없음).
"""

from __future__ import annotations

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password

from ....config import env_name, resolve_admin_password
from ...ifm.models import IfAccount
from ..models import SyUser, SyUserGroupMember
from .s130_groups import group

ORDER = 190

ACCOUNTS = [
    ("MES", "받음", "mes-to-erp", "IF-MES-03,IF-MES-04,IF-MES-05,IF-MES-06,IF-MES-07,IF-MES-09", None),
    ("MES", "보냄", "erp-to-mes", "IF-MES-01,IF-MES-02,IF-MES-08,IF-MES-09", "http://127.0.0.1:8300"),
    ("그룹웨어", "받음", "gw-to-erp", "IF-GW-03,IF-GW-02", None),
    ("그룹웨어", "보냄", "erp-to-gw", "IF-GW-01,IF-GW-02,IF-GW-04,IF-GW-05", "http://127.0.0.1:8400"),
    # PMS(연동 계약 4.2절): ERP가 부르는 것 — 01·02·03, WBS 가져오기(04, ERP가 GET), 06~10
    ("PMS", "보냄", "erp-to-pms", "IF-PMS-01,IF-PMS-02,IF-PMS-03,IF-PMS-04,IF-PMS-06,IF-PMS-07,IF-PMS-08,IF-PMS-09,IF-PMS-10",
     "http://127.0.0.1:8200"),
    # PMS가 부르는 것 — 진척 통지(05), 기준선 저장 통지(04)
    ("PMS", "받음", "pms-to-erp", "IF-PMS-04,IF-PMS-05", None),
    # AI 허브(AI 02 1절): 읽기(운영 요약·계정 상태·사원 목록)와 실행(승인된 잠금 해제·비밀번호 재설정)을 계정으로 나눈다.
    # 허브는 계정 ID로 보낼 계정을 고른다. 기존 시스템 사이 계정에는 IF-AI를 허용하지 않는다.
    ("허브", "받음", "hub-to-erp", "IF-AI-01,IF-AI-02,IF-AI-03,IF-AI-04,IF-AI-09", None),
    ("허브", "받음", "hubx-to-erp", "IF-AI-11,IF-AI-12", None),
]


def admin_pw_type_name(env: str) -> str:
    """운영은 첫 로그인 때 비밀번호 변경을 요구한다(비밀번호유형 `임시암호`). 개발은 지금처럼 `인증암호`."""
    return "임시암호" if env == "prod" else "인증암호"


def run(s):
    for peer, direction, acc, allowed, url in ACCOUNTS:
        s.add(IfAccount(peer_system=code("1024", peer, session=s), direction=code("1025", direction, session=s),
                        account_id=acc, allowed_if=allowed, base_url=url, use_yn=True))
    env = env_name()
    pw = resolve_admin_password(env)  # 운영은 환경 변수가 없으면 여기서도 멈춘다(`erp reset`이 먼저 걸러 낸다)
    admin = SyUser(user_id="admin", emp_seq=None, user_kind=code("2001", "내부사원", session=s),
                   pw_hash=hash_password(pw), pw_type=code("1002", admin_pw_type_name(env), session=s), pw_changed_at=clock.now(),
                   login_status=code("1001", "영구사용", session=s), login_type=code("1003", "비밀번호", session=s),
                   mfa_method=code("1004", "E-mail", session=s), email="admin@example.invalid", fail_count=0)
    s.add(admin)
    s.flush()
    s.add(SyUserGroupMember(group_seq=group(s, "Administrator").group_seq, user_seq=admin.user_seq))
