"""회계(ac) 시험 공통 픽스처."""

import pytest


@pytest.fixture()
def acc(make_user, login_as, db):
    """회계 그룹 사용자 `acc1`(사원 `Eacc1`). 프로젝트 행을 쓰려면 02 8.3절 프로젝트 데이터 권한이 있어야 해서
    프로젝트 슈퍼 권한(`pj_super_auth`)을 준다."""
    from erp.modules.pj.models import PjSuperAuth
    from erp.modules.sy.models import SyUser

    uid = make_user("acc1", ["회계"])
    with db() as s:
        s.add(PjSuperAuth(emp_seq=s.get(SyUser, uid).emp_seq))
    return login_as("acc1")
