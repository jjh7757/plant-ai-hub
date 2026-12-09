"""기준정보 동기화(MES) 예약 작업 `IF-MES-01.DAILY` (ERP 01 9.1·9.4절, 04 9.1절, 연동 계약 IF-MES-01)."""

from collections import Counter
from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import JOBS, run_job, run_task_now

from erp.modules.da.models import DaBizUnit, DaCust, DaCustKind, DaWh
from erp.modules.ifm.jobs.mes_master import MES_CODE_MAJORS
from erp.modules.sy.models import SyJob, SyJobRun, SyMinorCode

from tests.hr.orghelp import outbox_rows


def _bundle_counts(rows):
    return Counter(o["payload"]["bundle"] for o in rows)


def test_registered_and_scheduled(db):
    assert "IF-MES-01.DAILY" in JOBS
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF-MES-01.DAILY")).one()
        assert str(j.run_time) == "02:20:00"


def test_first_run_full_then_diff_then_full(db):  # 9.1절 차분 송신, [전체재전송]
    now = clock.now()
    with clock.freeze(now + timedelta(minutes=5)):
        run = run_task_now("IF-MES-01.DAILY")
    with db() as s:
        r = s.get(SyJobRun, run)
        assert r.erp_result == "성공", r.erp_detail
        total = r.processed_count
    first = outbox_rows(db, "IF-MES-01")
    assert len(first) == total > 0
    b = _bundle_counts(first)
    # 01 몫: 생산 사업단위만, 품목은 모두, 코드는 대상 대분류만
    with db() as s:
        factories = s.scalars(select(DaBizUnit).where(DaBizUnit.is_factory == True)).all()  # noqa: E712
    assert b["biz-units"] == len(factories) and b["items"] > 0 and b["depts"] > 0 and b["employees"] > 0
    codes = sorted(o["key"].split(":")[1] for o in first if o["payload"]["bundle"] == "codes")
    assert codes and set(codes) <= set(MES_CODE_MAJORS) and "1111" in codes
    row = next(o for o in first if o["key"] == "codes:1111")["payload"]
    assert row["batch_kind"] == "전체" and {m["name"] for m in row["rows"][0]["minors"]} >= {"현장창고"}
    assert set(row["rows"][0]["minors"][0]) == {"code", "name", "sort_order", "use_yn"}
    ours = {"biz-units", "depts", "employees", "customers", "items", "warehouses", "codes"}
    assert {o["payload"]["batch_kind"] for o in first if o["payload"]["bundle"] in ours} == {"전체"}
    assert {o["payload"]["bundle"] for o in first} - ours  # 04 몫(생산·품질 묶음)도 같은 실행에서 쌓인다
    last = max(o["seq"] for o in first)

    # 바뀐 것만: 창고 하나(생산 사업단위), 외주처 거래처 하나, 코드 소분류 하나
    with clock.freeze(now + timedelta(minutes=10)), db() as s:
        p1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "S1")).one()
        kind = code("1110", "관리창고")
        s.add(DaWh(wh_cd="MW1", wh_name="생산창고", biz_unit_seq=p1.biz_unit_seq, wh_kind=kind, wh_type=code("1111", "자재창고")))
        s.add(DaWh(wh_cd="MW2", wh_name="사무소창고", biz_unit_seq=s1.biz_unit_seq, wh_kind=kind, wh_type=code("1111", "자재창고")))
        c = DaCust(cust_cd="MC1", cust_name="외주 시험", trade_status=code("1104", "거래중"))
        s.add(c)
        s.flush()
        s.add(DaCustKind(cust_seq=c.cust_seq, cust_kind=code("1101", "외주처")))
        m = s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == "1105")).first()
        m.sort_order = (m.sort_order or 0) + 100
    with clock.freeze(now + timedelta(minutes=15)):
        run = run_task_now("IF-MES-01.DAILY")
    new = [o for o in outbox_rows(db, "IF-MES-01") if o["seq"] > last]
    assert sorted(o["key"] for o in new) == ["codes:1105", "customers:MC1", "warehouses:MW1"]
    assert {o["payload"]["batch_kind"] for o in new} == {"매일"}
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 3

    # 바뀐 것이 없으면 0건
    with clock.freeze(now + timedelta(minutes=20)):
        run = run_task_now("IF-MES-01.DAILY")
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == 0

    # params.full이면 다시 모두(새로 만든 둘 포함)
    with db() as s:
        job_seq = s.scalars(select(SyJob).where(SyJob.task_name == "IF-MES-01.DAILY")).one().job_seq
    with clock.freeze(now + timedelta(minutes=25)):
        run = run_job(job_seq, manual_by=1, params={"full": True})
    with db() as s:
        assert s.get(SyJobRun, run).processed_count == total + 2
