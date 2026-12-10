"""ERP 01 검토 지적 8·9번(hr): 동기화 대상 밖으로 옮긴 사원의 마지막 상태 전송, 휴대전화 변경 이력."""

import json

from sqlalchemy import select

from plant_common.codes import code
from plant_common.jobs import run_task_now

from erp.modules.hr import org_sync
from erp.modules.hr.models import HrEmp
from erp.modules.sy.models import SyDataChangeLog, SyEnv

from tests.hr.orghelp import outbox_rows, seq_of_emp
from tests.hr.test_org_sync import _env


def test_employee_moved_out_of_gw_scope_is_sent_as_deleted_once(db):  # 지적 8
    run_task_now("IF-GW-01.DAILY")  # 전체 범위로 한 번 보낸다(090011은 P1 소속)
    assert outbox_rows(db, "IF-GW-01", "employees:090011")
    _env(db, "SY_GW_ORG_SYNC_BIZ_UNITS", "S1")  # 범위를 서울사무소로 좁힌다 → 090011은 범위 밖
    with db() as s:
        e = s.get(HrEmp, seq_of_emp(db, "090011"))
        e.office_tel = "031-000-1234"
        s.flush()
        # 보낸 적이 있다: 그룹웨어가 모르는 새 소속 대신 `deleted`를 한 번 보낸다
        assert org_sync.push_emp(s, e, targets=(org_sync.GW,)) == 1
    waiting = [o for o in outbox_rows(db, "IF-GW-01", "employees:090011") if o["state"] == code("1010", "대기")]
    assert len(waiting) == 1
    row = waiting[0]["payload"]["rows"][0]
    assert row["emp_no"] == "090011" and row["deleted"] is True and "office_tel" not in row
    with db() as s:  # 그 뒤로는 고쳐도 다시 보내지 않는다
        e = s.get(HrEmp, seq_of_emp(db, "090011"))
        e.office_tel = "031-000-9999"
        s.flush()
        assert org_sync.push_emp(s, e, targets=(org_sync.GW,)) == 0
    _env(db, "SY_GW_ORG_SYNC_BIZ_UNITS", "")  # 대상 안으로 돌아오면 보통 경로로 다시 보낸다
    with db() as s:
        e = s.get(HrEmp, seq_of_emp(db, "090011"))
        assert org_sync.push_emp(s, e, targets=(org_sync.GW,)) == 1
    waiting = [o for o in outbox_rows(db, "IF-GW-01", "employees:090011") if o["state"] == code("1010", "대기")]
    assert len(waiting) == 1 and waiting[0]["payload"]["rows"][0].get("office_tel") == "031-000-9999"


def test_employee_never_sent_and_out_of_scope_is_not_sent(db):
    _env(db, "SY_GW_ORG_SYNC_BIZ_UNITS", "S1")
    with db() as s:
        e = s.get(HrEmp, seq_of_emp(db, "090011"))
        assert org_sync.push_emp(s, e, targets=(org_sync.GW,)) == 0  # 보낸 적이 없으면 범위 밖은 그대로 건너뛴다
    assert not outbox_rows(db, "IF-GW-01", "employees:090011")


def test_gw_off_still_sends_nothing_even_if_sent_before(db):
    run_task_now("IF-GW-01.DAILY")
    _env(db, "SY_GW_ORG_SYNC", "N")
    before = len(outbox_rows(db, "IF-GW-01", "employees:090011"))
    with db() as s:
        e = s.get(HrEmp, seq_of_emp(db, "090011"))
        assert org_sync.push_emp(s, e, targets=(org_sync.GW,)) == 0
    assert len(outbox_rows(db, "IF-GW-01", "employees:090011")) == before


def test_employee_mobile_is_not_in_change_log(admin, db):  # 지적 9: 휴대전화 평문
    seq = seq_of_emp(db, "090011")
    with db() as s:
        e = s.get(HrEmp, seq)
        e.mobile = "010-5555-6666"
        e.office_tel = "031-777-8888"
    with db() as s:
        logs = [c.changes for c in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "hr_emp"))]
    assert logs and all("010-5555-6666" not in (x or "") for x in logs)
    assert any("031-777-8888" in (x or "") for x in logs)
    assert all("mobile" not in json.loads(x) for x in logs if x)
