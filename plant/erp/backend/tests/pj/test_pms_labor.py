"""IF-PMS-10 실적공수 송신 (ERP 02 9절, 연동 계약 4.2절, PMS 06 7.13절). 본문 키는 PMS가 정한 이름을 따른다(`pj/interfaces/pms_labor.py`)."""

from datetime import date, datetime
from decimal import Decimal
from itertools import count

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import state_code
from plant_common.jobs import JOBS, run_task_now

from erp.modules.co.close_data import labor_hours
from erp.modules.da.models import DaDept
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from erp.modules.pd.models import PdWorkLabor, PdWorkResult
from erp.modules.pj import master_services
from erp.modules.pj.interfaces import pms_labor
from erp.modules.pj.models import IfPmsLaborSent, PjMhUnit, PjResActual, PjUnit

from tests.hr.orghelp import outbox_rows

from .masterkit import biz_unit, ctx_system, make_emp, make_project, make_resource

YM = "202612"
TODAY = datetime(2026, 12, 20, 23, 30)
WBS1 = "6b1f0c2e-1111-4222-8333-444455556666"
_n = count(1)


def _case(s, no, *, units=2, status="확정"):
    b = biz_unit(s, "P1")
    p = make_project(s, no, status=status, biz_unit_seq=b.biz_unit_seq)
    us = []
    for i in range(1, units + 1):
        u = PjUnit(pjt_seq=p.pjt_seq, unit_order=i, unit_no=f"{no}-{i:02d}", unit_name=f"{no} {i}호기")
        s.add(u)
        us.append(u)
    s.flush()
    return p, us, b


def _emp(s, no, dept=True):
    e = make_emp(s, no)
    if dept:
        d = s.scalars(select(DaDept).order_by(DaDept.dept_seq)).first()
        e.work_dept_seq = d.dept_seq
    s.flush()
    return e


def _labor(s, p, b, emp, unit, d, *, hr=None, minutes=None, wbs=WBS1, canceled=False):
    r = PdWorkResult(result_no=f"TPL{next(_n):05d}", source=code("6013", "MES", session=s), work_date=d, wo_seq=1, item_seq=1, pjt_seq=p.pjt_seq,
                     unit_seq=unit.unit_seq if unit else None, biz_unit_seq=b.biz_unit_seq, wbs_key=wbs, is_canceled=canceled)
    s.add(r)
    s.flush()
    lab = PdWorkLabor(result_seq=r.result_seq, emp_seq=emp.emp_seq, labor_hr=hr, work_min=minutes, work_date=d, pjt_seq=p.pjt_seq,
                      unit_seq=unit.unit_seq if unit else None, wbs_key=wbs, biz_unit_seq=b.biz_unit_seq)
    s.add(lab)
    s.flush()
    return r, lab


def _sent(db, pjt_no, ym=YM):
    return [o for o in outbox_rows(db, "IF-PMS-10") if o["key"] == f"{pjt_no}:{ym}"]


def test_job_and_hook_registered():
    assert "IF-PMS-10.DAILY" in JOBS
    assert pms_labor.on_mh_close in master_services.MH_CLOSE_HOOKS


def test_payload_shape_merge_and_conversion_equals_close(db):  # 연동 계약 4.2: 키 = 프로젝트번호+일자+사원+작업 키+원천. 결산(close_data)과 같은 수
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-1")
        e = _emp(s, "TPL-E1")
        _labor(s, p, b, e, us[0], date(2026, 12, 7), hr=Decimal("5.5"))
        _labor(s, p, b, e, us[1], date(2026, 12, 7), hr=Decimal("2"))              # 같은 키 → 합침, 호기 대표는 공수가 큰 1호기
        _labor(s, p, b, e, us[0], date(2026, 12, 8), minutes=90)                    # labor_hr 없음 → 분 ÷ 60 = 1.5
        _labor(s, p, b, e, us[0], date(2026, 12, 9), hr=Decimal("9"), canceled=True)  # 취소된 작업실적 제외
        _labor(s, p, b, e, us[0], date(2026, 12, 10), hr=Decimal("3"), wbs=None)    # 작업 키 없음
        _labor(s, p, b, e, us[0], date(2026, 11, 30), hr=Decimal("4"))              # 다른 달
        assert pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        s.commit()
        close_total = sum(r.hours for r in labor_hours(s, b.acc_unit_seq, YM, date(2026, 12, 1), date(2026, 12, 31)) if r.pjt_seq == p.pjt_seq)
    (msg,) = _sent(db, "TPL-1")
    body = msg["payload"]
    assert body["erp_pjt_no"] == "TPL-1" and body["send_seq"] == 1 and set(body) >= {"rows", "sec_grade", "data_origin"}
    rows = body["rows"]
    assert [(r["work_date"], r["mh"], r["task_key"], r["unit_no"]) for r in rows] == [
        ("2026-12-07", 7.5, WBS1, "TPL-1-01"), ("2026-12-08", 1.5, WBS1, "TPL-1-01"), ("2026-12-10", 3.0, "", "TPL-1-01")]
    for r in rows:
        assert set(r) == {"pjt_no", "work_date", "emp_no", "task_key", "unit_no", "dept_cd", "src", "mh", "is_confirmed", "send_seq"}
        assert r["pjt_no"] == "TPL-1" and r["emp_no"] == "TPL-E1" and r["src"] == "MES 노무실적" and r["send_seq"] == 1 and r["is_confirmed"] is False
        assert r["dept_cd"]
    assert Decimal(str(sum(r["mh"] for r in rows))) == close_total == Decimal("12.0")


def test_human_resource_source_and_other_sources_stay_separate(db):  # 두 원천은 같은 사원·일자라도 합치지 않는다. 인적자원은 월 말일, 승인된 것만, 공수단위 환산
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-2")
        e = _emp(s, "TPL-E2")
        res = make_resource(s, e)
        mu = PjMhUnit(unit_name="시험 인일", conv_num=8, conv_den=1)
        s.add(mu)
        s.flush()
        _labor(s, p, b, e, us[0], date(2026, 12, 31), hr=Decimal("1"))
        s.add(PjResActual(res_seq=res.res_seq, pjt_seq=p.pjt_seq, unit_seq=us[0].unit_seq, wbs_key=WBS1, work_ym=YM, work_mh=Decimal("2"), appr_mh=Decimal("1.5"),
                          mh_unit_seq=mu.mh_unit_seq, is_approved=True, biz_unit_seq=b.biz_unit_seq))
        s.add(PjResActual(res_seq=res.res_seq, pjt_seq=p.pjt_seq, unit_seq=us[1].unit_seq, wbs_key=WBS1, work_ym=YM, work_mh=Decimal("40"), is_approved=False,
                          biz_unit_seq=b.biz_unit_seq))  # 승인 전은 제외
        s.flush()
        assert pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        s.commit()
        close_total = sum(r.hours for r in labor_hours(s, b.acc_unit_seq, YM, date(2026, 12, 1), date(2026, 12, 31)) if r.pjt_seq == p.pjt_seq)
    rows = _sent(db, "TPL-2")[0]["payload"]["rows"]
    assert sorted((r["src"], r["work_date"], r["mh"]) for r in rows) == [("MES 노무실적", "2026-12-31", 1.0), ("인적자원실적", "2026-12-31", 12.0)]
    assert Decimal(str(sum(r["mh"] for r in rows))) == close_total == Decimal("13")


def test_representative_unit_and_dept_is_largest_hours(db):  # 같은 키에 호기가 여럿이면 공수가 가장 큰 호기가 대표(같으면 호기번호가 앞선 것)
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-3")
        e = _emp(s, "TPL-E3")
        _labor(s, p, b, e, us[0], date(2026, 12, 7), hr=Decimal("1"))
        _labor(s, p, b, e, us[1], date(2026, 12, 7), hr=Decimal("3"))
        _labor(s, p, b, e, None, date(2026, 12, 8), hr=Decimal("2"))
        pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        s.commit()
    rows = _sent(db, "TPL-3")[0]["payload"]["rows"]
    assert [(r["work_date"], r["mh"], r["unit_no"]) for r in rows] == [("2026-12-07", 4.0, "TPL-3-02"), ("2026-12-08", 2.0, None)]


def test_removed_key_is_sent_once_as_zero(db):  # 전에 보낸 키가 사라지면 공수 0으로 한 번, 그 뒤에는 다시 보내지 않는다
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-4")
        e = _emp(s, "TPL-E4")
        r1, _ = _labor(s, p, b, e, us[0], date(2026, 12, 7), hr=Decimal("4"))
        r2, _ = _labor(s, p, b, e, us[0], date(2026, 12, 8), hr=Decimal("2"))
        assert pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        r2.is_canceled = True  # 12-08 실적이 취소됨
        s.flush()
        assert pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        assert not pms_labor.send(s, p.pjt_seq, YM, confirmed=False)  # 그 뒤에는 보내지 않는다
        for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-10", IfOutbox.if_key == "TPL-4:" + YM)):  # PMS로 갔다고 본다
            o.state = state_code("성공")
        s.flush()
        pjt_seq, r1_seq = p.pjt_seq, r1.result_seq
        s.commit()
    last = _sent(db, "TPL-4")[-1]["payload"]
    assert {r["work_date"]: r["mh"] for r in last["rows"]} == {"2026-12-07": 4.0, "2026-12-08": 0.0} and last["send_seq"] == 2
    assert all(r["send_seq"] == 2 for r in last["rows"])
    with ctx_system(), db() as s:
        s.get(PdWorkResult, r1_seq).is_canceled = True
        s.flush()
        assert pms_labor.send(s, pjt_seq, YM, confirmed=False)
        assert not pms_labor.send(s, pjt_seq, YM, confirmed=False)
        s.commit()
    last = _sent(db, "TPL-4")[-1]["payload"]
    assert {r["work_date"]: r["mh"] for r in last["rows"]} == {"2026-12-07": 0.0}  # 앞서 0으로 보낸 12-08은 다시 가지 않는다
    assert last["send_seq"] == 3


def test_zero_row_of_replaced_waiting_message_is_carried(db):  # 아직 안 간 대기 건이 새 건으로 대체돼도 그 건의 취소(0)는 사라지지 않는다
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-5")
        e = _emp(s, "TPL-E5")
        _labor(s, p, b, e, us[0], date(2026, 12, 7), hr=Decimal("4"))
        r2, _ = _labor(s, p, b, e, us[0], date(2026, 12, 8), hr=Decimal("2"))
        pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        r2.is_canceled = True
        s.flush()
        pms_labor.send(s, p.pjt_seq, YM, confirmed=False)  # 12-08 취소(0)가 대기 건에 있다
        _labor(s, p, b, e, us[0], date(2026, 12, 9), hr=Decimal("1"))
        pms_labor.send(s, p.pjt_seq, YM, confirmed=False)  # 새 건이 앞 대기 건을 대체한다
        s.commit()
    live = [m for m in _sent(db, "TPL-5") if m["state"] == _sent(db, "TPL-5")[-1]["state"]][-1]["payload"]
    assert {r["work_date"]: r["mh"] for r in live["rows"]} == {"2026-12-07": 4.0, "2026-12-08": 0.0, "2026-12-09": 1.0} and live["send_seq"] == 3


def test_send_seq_per_project_and_unchanged_not_resent(db):  # 송신 순번은 프로젝트마다 늘어난다. 바뀐 것이 없으면 다시 보내지 않는다
    with ctx_system(), db() as s:
        pa, usa, b = _case(s, "TPL-6A")
        pb, usb, _ = _case(s, "TPL-6B")
        e = _emp(s, "TPL-E6")
        _labor(s, pa, b, e, usa[0], date(2026, 12, 7), hr=Decimal("1"))
        _labor(s, pb, b, e, usb[0], date(2026, 12, 7), hr=Decimal("1"))
        assert pms_labor.send(s, pa.pjt_seq, YM, confirmed=False) and pms_labor.send(s, pb.pjt_seq, YM, confirmed=False)
        assert not pms_labor.send(s, pa.pjt_seq, YM, confirmed=False)
        _labor(s, pa, b, e, usa[0], date(2026, 12, 8), hr=Decimal("1"))
        assert pms_labor.send(s, pa.pjt_seq, YM, confirmed=False)
        s.commit()
    assert [m["payload"]["send_seq"] for m in _sent(db, "TPL-6A")] == [1, 2] and [m["payload"]["send_seq"] for m in _sent(db, "TPL-6B")] == [1]


def test_nothing_to_send_and_not_confirmed_project(db):  # 보낼 공수가 없거나 확정 상태가 아닌 프로젝트는 보내지 않는다
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-7A")
        pw, usw, _ = _case(s, "TPL-7B", status="완료")
        e = _emp(s, "TPL-E7")
        _labor(s, pw, b, e, usw[0], date(2026, 12, 7), hr=Decimal("1"))
        assert not pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        assert not pms_labor.send(s, pw.pjt_seq, YM, confirmed=False)
    assert _sent(db, "TPL-7A") == [] and _sent(db, "TPL-7B") == []


def test_mh_close_resends_confirmed_and_cancel_resends_provisional(db):  # 공수마감 → 확정, 공수마감 취소 → 잠정(더 큰 송신 순번)
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-8")
        e = _emp(s, "TPL-E8")
        _labor(s, p, b, e, us[0], date(2026, 12, 7), hr=Decimal("2"))
        pms_labor.send(s, p.pjt_seq, YM, confirmed=False)
        master_services.set_project_close(s, b.biz_unit_seq, YM, is_closed=False, is_mh_closed=True)
        master_services.set_project_close(s, b.biz_unit_seq, YM, is_closed=False, is_mh_closed=False)
        s.commit()
    msgs = _sent(db, "TPL-8")
    live = [m["payload"] for m in msgs]
    assert [(m["send_seq"], m["is_confirmed"], {r["is_confirmed"] for r in m["rows"]}) for m in live] == [
        (1, False, {False}), (2, True, {True}), (3, False, {False})]


def test_daily_job_sends_provisional_and_skips_mh_closed_month(db):  # IF-PMS-10.DAILY: 당월·전월 잠정. 공수마감이 된 달은 건너뛴다
    with ctx_system(), db() as s:
        p, us, b = _case(s, "TPL-9")
        e = _emp(s, "TPL-E9")
        _labor(s, p, b, e, us[0], date(2026, 12, 7), hr=Decimal("2"))
        _labor(s, p, b, e, us[0], date(2026, 11, 20), hr=Decimal("3"))
        ids = (p, us[0], b, e)
        s.commit()
    with clock.freeze(TODAY):
        run_task_now("IF-PMS-10.DAILY")
        assert [m["payload"]["is_confirmed"] for m in _sent(db, "TPL-9")] == [False]
        assert [m["payload"]["rows"][0]["mh"] for m in _sent(db, "TPL-9", "202611")] == [3.0]
        n = len(outbox_rows(db, "IF-PMS-10"))
        run_task_now("IF-PMS-10.DAILY")  # 바뀐 것이 없다
        assert len(outbox_rows(db, "IF-PMS-10")) == n
    with ctx_system(), db() as s:
        master_services.set_project_close(s, biz_unit(s, "P1").biz_unit_seq, "202611", is_closed=False, is_mh_closed=True)  # 11월 공수마감 → 확정 송신
        s.commit()
    seqs = [(m["payload"]["send_seq"], m["payload"]["is_confirmed"]) for m in _sent(db, "TPL-9", "202611")]  # 송신 순번은 프로젝트 안에서 달에 걸쳐 늘어난다
    assert [c for _, c in seqs] == [False, True] and seqs[0][0] < seqs[1][0]
    with ctx_system(), db() as s:
        p, u0, b, e = (s.merge(x) for x in ids)
        _labor(s, p, b, e, u0, date(2026, 11, 21), hr=Decimal("1"))
        s.commit()
    with clock.freeze(TODAY):
        run_task_now("IF-PMS-10.DAILY")  # 11월은 공수마감이라 일일 송신이 건드리지 않는다
    assert len(_sent(db, "TPL-9", "202611")) == 2
