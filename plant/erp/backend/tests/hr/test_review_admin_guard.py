"""ERP 01 검토 지적 1번: 퇴사·휴직 발령과 외부직원 퇴사가 마지막 Administrator를 멈추지 않는다."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict
from plant_common.jobs import run_task_now

from erp.modules.hr.models import HrEmp, HrOrder, HrOrderItem
from erp.modules.hr.services import apply_order_item, retire_account
from erp.modules.sy.models import SyJobRun, SyUser, SyUserGroupMember

from tests.hr.orghelp import seq_of_bu
from tests.hr.test_FrmWHROrder import _emp


def _stop_seed_admin(db):
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().login_status = code("1001", "영구중지")


def _order(db, emp, kind, **kw):
    with db() as s:
        o = HrOrder(order_no=f"G{emp}{kind}", order_date=clock.today() - timedelta(days=1), order_title="직접",
                    biz_unit_seq=seq_of_bu(db, "P1"))
        s.add(o)
        s.flush()
        s.add(HrOrderItem(order_seq=o.order_seq, serl=1, emp_seq=emp, order_kind=code("2007", kind), **kw))
        return o.order_no


def _state(db, emp):
    with db() as s:
        e = s.get(HrEmp, emp)
        u = s.scalars(select(SyUser).where(SyUser.emp_seq == emp)).one()
        member = s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.user_seq == u.user_seq)).first()
        return code_name(e.work_status), code_name(u.login_status), member is not None


def test_retire_order_for_last_administrator_is_rejected_per_row(admin, db):  # 지적 1: 퇴사
    boss = _emp(db, "271001", joined=True, user=True, group="Administrator")
    other = _emp(db, "271002", joined=True)
    _stop_seed_admin(db)
    no1 = _order(db, boss, "퇴사", retire_date=clock.today())
    with db() as s:  # 같은 실행의 다른 행은 계속된다
        s.add(HrOrderItem(order_seq=s.scalars(select(HrOrder.order_seq)).first(), serl=2, emp_seq=other,
                          order_kind=code("2007", "직책변경"), duty=code("2005", "파트장")))
    run = run_task_now("HR.ORDER.APPLY")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.processed_count == 1 and r.error_count == 1 and no1 in r.erp_detail and "한 명 이상" in r.erp_detail
    assert _state(db, boss) == ("재직", "영구사용", True)  # 사원도 계정도 그룹도 그대로
    with db() as s:
        assert s.get(HrEmp, other).duty == code("2005", "파트장")


def test_suspend_order_for_last_administrator_is_rejected(admin, db):  # 지적 1: 휴직
    boss = _emp(db, "271003", joined=True, user=True, group="Administrator")
    _stop_seed_admin(db)
    _order(db, boss, "휴직")
    run = run_task_now("HR.ORDER.APPLY")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.processed_count == 0 and r.error_count == 1
    assert _state(db, boss) == ("재직", "영구사용", True)


def test_retire_order_goes_through_when_another_administrator_can_login(admin, db):
    boss = _emp(db, "271004", joined=True, user=True, group="Administrator")  # 시드의 admin이 남아 있다
    _order(db, boss, "퇴사", retire_date=clock.today())
    run_task_now("HR.ORDER.APPLY")
    assert _state(db, boss) == ("퇴직", "영구중지", False)


def test_retire_order_for_already_blocked_administrator_is_allowed(admin, db):
    boss = _emp(db, "271005", joined=True, user=True, group="Administrator")
    _stop_seed_admin(db)
    with db() as s:
        s.scalars(select(SyUser).where(SyUser.emp_seq == boss)).one().login_status = code("1001", "영구중지")
    _order(db, boss, "퇴사", retire_date=clock.today())
    run_task_now("HR.ORDER.APPLY")
    assert _state(db, boss)[0] == "퇴직"  # 이미 로그인할 수 없는 계정은 막지 않는다


def test_apply_and_retire_account_raise_conflict_for_last_administrator(admin, db):  # 화면(바로 반영)·외부직원 경로
    boss = _emp(db, "271006", joined=True, user=True, group="Administrator")
    _stop_seed_admin(db)
    _order(db, boss, "퇴사", retire_date=clock.today())
    with db() as s:
        item = s.scalars(select(HrOrderItem).where(HrOrderItem.emp_seq == boss)).one()
        with pytest.raises(Conflict, match="한 명 이상"):
            apply_order_item(s, s.get(HrOrder, item.order_seq), item)
        assert s.get(HrEmp, boss).work_status == code("2003", "재직")  # 바꾸기 전에 막았다
        with pytest.raises(Conflict, match="한 명 이상"):
            retire_account(s, s.get(HrEmp, boss), "퇴사")
