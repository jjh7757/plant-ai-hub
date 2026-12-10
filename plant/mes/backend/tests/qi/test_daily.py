"""05 7.18절 `QI.DAILY`(단계 등록형)와 7.19절 일일 알림 대상 추출(`QI-NOTICE-DUE`·`QI-HOLD-WAIT`·`QI-CERT-SOON`·`QI-ITP-MISSING`)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock

from mes.modules.nt.services import EXTRACTORS
from mes.modules.qi import request_services as rs
from mes.modules.qi.jobs import daily
from mes.modules.sy.job_services import JOBS, JobContext
from mes.modules.sy.models import SyJob

from .helpers import act_of, make_cert, make_flow_itp, make_flow_plan, make_wo_late


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 5, 15, 0))
    yield
    clock.set_frozen(None)


def _ctx(s, base=date(2027, 1, 18)) -> JobContext:
    return JobContext(session=s, job_seq=0, job_name="검사 일일 판정", task_name="QI.DAILY", run_seq=0, run_kind="수동",
                      now=datetime.combine(base, datetime.min.time()).replace(hour=5, minute=15), base_date=base)


def test_job_registered(db):  # 4.5·7.18: @job('QI.DAILY', prereq=['CL.CALIB.DAILY']), 05:15, 추출 처리 넷
    assert JOBS["QI.DAILY"].prereq == ("CL.CALIB.DAILY",)
    for rule, fn in (("QI-NOTICE-DUE", daily.qi_ext_notice_due), ("QI-HOLD-WAIT", daily.qi_ext_hold_wait), ("QI-CERT-SOON", daily.qi_ext_cert),
                     ("QI-ITP-MISSING", daily.qi_ext_itp_missing)):
        assert EXTRACTORS[rule] is fn
    assert sorted(daily.STEPS)[:5] == [10, 20, 30, 40, 50]
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "QI.DAILY")).one()
        assert (j.run_time.hour, j.run_time.minute) == (5, 15)


def test_register_step_and_run(db, monkeypatch):  # 정함: register_daily_step(order, name, fn) — 뒤 에이전트(부적합 기한)가 같은 작업에 더한다
    monkeypatch.setattr(daily, "STEPS", dict(daily.STEPS))
    seen = []
    daily.register_daily_step(60, "부적합 결정 기한", lambda ctx: seen.append(ctx.base_date) or {"processed": 2, "warnings": 1, "detail": "2건"})
    with db() as s:
        r = daily.qi_daily_job(_ctx(s))
        assert seen == [date(2027, 1, 18)] and r.warnings >= 1 and "부적합 결정 기한: 2건" in r.detail and "검사원 자격" in r.detail


def test_cert_state_step(db, make_user):  # 7.18 1·7.8: 만료일 − 오늘 ≤ qi.cert_warn_days → 만료임박. 알림은 본인·품질책임자
    w = make_user("tqd901", ["INSPECTOR"]).worker_seq
    with db() as s:
        c = make_cert(s, w, "RT", to=date(2027, 2, 1), eye=date(2026, 6, 1))
        r = daily._step_cert(_ctx(s))
        from plant_common.codes import code_name

        assert r["processed"] >= 1 and code_name(c.state, session=s) == "만료임박"
        out = daily.qi_ext_cert(date(2027, 2, 1) - timedelta(days=30))
        assert any(o[2]["state"] == "만료임박" and o[3] == f"{c.cert_seq}:2027-02-01:soon" for o in out)
        assert any(o[2]["state"] == "만료" for o in daily.qi_ext_cert(date(2027, 2, 2)))


def test_cert_soon_catches_skipped_day_and_does_not_repeat(db, make_user):  # 7.18·7.19: 매일 작업이 하루 못 돌아도 한 번 나가고 다음 날 또 나가지 않는다
    from mes.modules.nt.models import NtItem, NtRule
    from mes.modules.nt.services import nt_daily

    w = make_user("tqd902", ["INSPECTOR"]).worker_seq
    qa = make_user("tqd903", ["QAMGR"])
    end = date(2027, 3, 1)
    with db() as s:
        c = make_cert(s, w, "UT", to=end, eye=date(2026, 6, 1))
        daily._step_cert(_ctx(s))
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "QI-CERT-SOON")).one()

        def mine():
            return [i for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq, NtItem.dedup_key.like(f"{c.cert_seq}:%")))]

        assert not any(o[3].startswith(f"{c.cert_seq}:") for o in daily.qi_ext_cert(end - timedelta(days=31)))
        nt_daily(end - timedelta(days=29), session=s)  # 만료임박이 된 날(−30)을 건너뜀
        first = len(mine())
        assert first >= 1
        nt_daily(end - timedelta(days=28), session=s)
        assert len(mine()) == first  # 다음 날 또 나가지 않는다
        nt_daily(end + timedelta(days=5), session=s)  # 만료 다음 날을 건너뜀
        assert len(mine()) > first and any(i.dedup_key.endswith(":exp") for i in mine())
        n = len(mine())
        nt_daily(end + timedelta(days=6), session=s)
        assert len(mine()) == n


def test_itp_missing(db):  # 7.18 3·7.1: 작업지시를 받은 지 1일이 지났는데 ITP가 확정 전 → QI-ITP-MISSING(검사원·품질책임자)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QD-0001")
        for w in wos.values():
            w.first_recv_at = datetime(2027, 1, 16, 13, 0)
        plan2, wos2 = make_flow_plan(s, "T-QD-0002")
        for w in wos2.values():
            w.first_recv_at = datetime(2027, 1, 18, 4, 0)  # 오늘 받음 → 아직
        s.flush()
        nos = [p.erp_plan_no for p, _ in daily.itp_missing_plans(date(2027, 1, 18), s)]
        assert "T-QD-0001" in nos and "T-QD-0002" not in nos
        out = [o for o in daily.qi_ext_itp_missing(date(2027, 1, 18)) if o[3] == "T-QD-0001"]
        assert out and out[0][2]["status"] == "없음"
        make_flow_itp(s, plan)
        assert "T-QD-0001" not in [p.erp_plan_no for p, _ in daily.itp_missing_plans(date(2027, 1, 18), s)]


def test_notice_due_and_hold_wait(db):  # 7.18 2·4: 통지 기한 지난 미통지 통지, 예정 시작이 오늘 + 2일 안인 배분 작업지시의 H 대기
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QD-0003")
        itp = make_flow_itp(s, plan)
        r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": act_of(s, itp, 30).act_seq, "want_at": "2027-01-18T20:00"}, session=s)
        rs.req_accept(r["req_seq"], session=s)  # 공인검사원 W 기한 = 01-17 20:00 → 지남
        assert any(n.req_seq == r["req_seq"] for n in daily.overdue_notices(datetime(2027, 1, 18, 5, 15), s))
        assert any(o[2]["req_no"] == r["req_no"] for o in daily.qi_ext_notice_due(date(2027, 1, 18)))
        hw = [o for o in daily.qi_ext_hold_wait(date(2027, 1, 18)) if o[3] == wos["P50"].erp_wo_no]
        assert hw and hw[0][2]["act_name"] == "착수 서류 검토" and hw[0][2]["party"] == "자체"
        assert daily._step_hold(_ctx(s))["processed"] >= 1


def test_sync_step_creates_rows_for_late_wo(db):  # 정함(40): 확정 ITP의 실행 행 맞추기 — 확정 뒤 받은 작업지시
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QD-0004", procs=(("P50", 10),))
        make_flow_itp(s, plan)
        make_wo_late(s, plan, "TWQD0004P70", "P70", 20)
        r = daily._step_sync(_ctx(s))
        assert "더함" in r["detail"] and r["processed"] >= 1
