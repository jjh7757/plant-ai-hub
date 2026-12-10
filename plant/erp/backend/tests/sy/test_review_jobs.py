"""ERP 01 검토 지적 1번: 예약 작업(SY.USER.EXPIRE·SY.USER.DORMANT)이 마지막 Administrator를 멈추지 않는다."""

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import run_task_now

from erp.modules.sy.models import SyJobRun, SyUser


def _stop_seed_admin(db):
    """시드의 admin 계정을 쓸 수 없게 해서 시험용 관리자를 마지막 Administrator로 만든다."""
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().login_status = code("1001", "영구중지")


def _status(db, uid):
    with db() as s:
        return s.scalars(select(SyUser).where(SyUser.user_id == uid)).one().login_status


def test_dormant_job_skips_last_administrator_and_records_reason(app, db, make_user):  # 지적 1
    make_user("adm2", ["Administrator"])
    _stop_seed_admin(db)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "adm2")).one().last_login_at = clock.now() - timedelta(days=91)
    run = run_task_now("SY.USER.DORMANT")
    assert _status(db, "adm2") == code("1001", "영구사용")  # 휴면으로 넘어가지 않았다
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.processed_count == 0 and r.erp_result == "경고" and "adm2" in r.erp_detail and "한 명 이상" in r.erp_detail


def test_dormant_job_still_stops_admin_when_another_admin_can_login(app, db, make_user):
    make_user("adm3", ["Administrator"])
    with db() as s:  # 시드의 admin이 로그인할 수 있으니 adm3은 멈춰도 된다
        s.scalars(select(SyUser).where(SyUser.user_id == "adm3")).one().last_login_at = clock.now() - timedelta(days=91)
        s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().last_login_at = clock.now()
    run_task_now("SY.USER.DORMANT")
    assert _status(db, "adm3") == code("1001", "휴면")


def test_expire_job_skips_last_administrator(app, db, make_user):  # 지적 1
    make_user("adm4", ["Administrator"])
    _stop_seed_admin(db)
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "adm4")).one()
        u.login_status, u.use_to = code("1001", "기간사용"), clock.today() - timedelta(days=1)
    run = run_task_now("SY.USER.EXPIRE")
    assert _status(db, "adm4") == code("1001", "기간사용")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.erp_result == "경고" and "adm4" in r.erp_detail
