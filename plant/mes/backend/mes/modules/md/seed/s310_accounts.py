"""사람 seed 2: 관리 화면 계정·권한그룹 구성원·작업자 PIN (MES 개요 10.1절, 01 3.5·7.16절).

- **계정**: 7.16절 표에서 "관리 화면 계정"이 있는 8명(오세훈·박서준·최유진·강태민·윤가람·김도윤·서동민·윤가영). 사용자ID = 사번(ERP와 같다).
  송지호·임도현·장하준과 협력사 직원에게는 계정이 없다(POP만).
- **그룹 구성원**(구성원은 작업자 단위, 3.5절): 오세훈 `PRODCTL`, 박서준 `FOREMAN`·`WORKER`, 송지호·임도현·장하준·협력사 직원 `WORKER`,
  최유진 `INSPECTOR`, 강태민 `QAMGR`, 윤가람 `WELDENG`, 김도윤 `VIEWER`, 서동민 `SYSADMIN`, 윤가영 `AUDIT`. 등급 상한은 그룹 권한
  (`QAMGR`·`WELDENG` 통제기술, 그 밖은 기본값)이 주므로 사람 단위 데이터 권한 행은 없다(8.3절).
- **시연 비밀번호 `DEMO_PASSWORD`**, **시연 PIN `DEMO_PIN`**: 개발용 시연 값이다(ERP seed의 `DEMO_PASSWORD`와 같은 방식). 로그인 정책(9자리 이상,
  숫자·소문자·특수문자)과 PIN 규칙(숫자 6자리, 사번 끝 6자리·연속 숫자 아님)을 만족한다. 비밀번호 유형·PIN 상태는 `인증`이라 첫 로그인에서 변경을 강제하지
  않는다. 운영에서는 쓰지 않는다. PIN을 가진 사람은 POP 사용 작업자(박서준·송지호·임도현·장하준·최유진·구태오)다. 발급자는 오세훈.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password

from ...sy.models import SyUser, SyUserGroup, SyUserGroupMember, SyWorkerPin
from ..models import MdWorker

ORDER = 310

DEMO_PASSWORD = "Demo#pass2027"
DEMO_PIN = "482615"
PIN_ISSUED_AT = datetime(2026, 12, 1, 9, 30, 0)

ACCOUNTS = ["170031", "190027", "210044", "090014", "130027", "150012", "120015", "110008"]
GROUP_MEMBERS = {
    "170031": ["PRODCTL"], "190027": ["FOREMAN", "WORKER"], "X250031": ["WORKER"], "160022": ["WORKER"],
    "180041": ["WORKER"], "X260001": ["WORKER"], "210044": ["INSPECTOR"], "090014": ["QAMGR"], "130027": ["WELDENG"],
    "150012": ["VIEWER"], "120015": ["SYSADMIN"], "110008": ["AUDIT"],
}
PIN_HOLDERS = ["190027", "X250031", "160022", "180041", "210044", "X260001"]
PIN_ISSUER = "170031"


@lru_cache(maxsize=1)
def _password_hash() -> str:
    """같은 비밀번호라 해시를 한 번만 만든다(테스트마다 seed를 다시 넣어도 느려지지 않게)."""
    return hash_password(DEMO_PASSWORD)


@lru_cache(maxsize=1)
def _pin_hash() -> str:
    return hash_password(DEMO_PIN)


def run(s):
    workers = {w.emp_no: w for w in s.scalars(select(MdWorker))}
    groups = {g.group_cd: g for g in s.scalars(select(SyUserGroup))}

    users = {}
    for no in ACCOUNTS:
        u = SyUser(user_id=no, worker_seq=workers[no].worker_seq, user_status=code("1501", "영구사용", session=s),
                   pw_hash=_password_hash(), pw_type=code("1535", "인증", session=s), pw_changed_at=clock.now(), fail_count=0)
        s.add(u)
        users[no] = u
    s.flush()

    for no, cds in GROUP_MEMBERS.items():
        for cd in cds:
            s.add(SyUserGroupMember(group_seq=groups[cd].group_seq, worker_seq=workers[no].worker_seq))
    for no in PIN_HOLDERS:
        s.add(SyWorkerPin(worker_seq=workers[no].worker_seq, pin_hash=_pin_hash(), pin_type=code("1535", "인증", session=s),
                          fail_count=0, issued_by=users[PIN_ISSUER].user_seq, issued_at=PIN_ISSUED_AT, pin_history=""))
    s.flush()
