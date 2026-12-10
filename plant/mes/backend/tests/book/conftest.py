"""06 데이터북 테스트 공통: 시연 기준일(2027-01-18)로 시계를 고정하는 픽스처 `d0118`(`app`이 끝날 때 풀린다)."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock


@pytest.fixture()
def d0118(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


@pytest.fixture()
def people(db, make_user, make_plant):
    """시험용 공장 `TP1`의 읽기·쓰기 데이터 권한을 가진 사람들(`Principal`): `people.qa`(품질책임자 QAMGR)·`people.pc`(생산관리 PRODCTL)·`people.insp`(검사원 INSPECTOR).
    `people.plant` = 그 공장 키, `people.users` = 로그인용 사용자 ID. 세션 블록 밖에서 만든다(`make_user`가 따로 커밋한다)."""
    from types import SimpleNamespace

    from plant_common.web.principal import Principal

    from ..md.helpers import grant_plants

    plant = make_plant("TP1")

    def mk(uid: str, groups) -> Principal:
        u = make_user(uid, list(groups))
        grant_plants(db, u.worker_seq, rw=[plant])
        return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=u.worker_seq)

    return SimpleNamespace(plant=plant, qa=mk("tibkqa", ["QAMGR"]), pc=mk("tibkpc", ["PRODCTL"]), insp=mk("tibkin", ["INSPECTOR"]))
