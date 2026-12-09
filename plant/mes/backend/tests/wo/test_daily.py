"""매일 배치 `WO.DAILY`(02 7.11절)와 일일 알림의 대상 추출(7.12절: WO-NOT-DISPATCHED·WO-LATE·WO-ASSIGN-QUAL), 늦음(7.10절)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.db.engine import bind_session

from mes.modules.sy.job_services import JOBS, run_task_now
from mes.modules.sy.models import SyJob, SyJobRun
from mes.modules.wo.jobs.daily import wo_ext_assign_qual, wo_ext_late, wo_ext_not_dispatched
from mes.modules.wo.models import WoAssign, WoAssignCheck

from .helpers import (
    joints_fake, make_assign, make_plan, make_wo, nt_items, principal, set_dispatched, welder_fake, worker_of,
)

D = date(2027, 1, 18)


def test_job_registered_with_seed_prereq(db):  # 02 4.6·7.11: 05:20, 선행 WD.QUAL.DAILY(seed가 원본)
    assert "WO.DAILY" in JOBS and JOBS["WO.DAILY"].prereq == ("WD.QUAL.DAILY",)
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "WO.DAILY")).one()
        assert "WD.QUAL.DAILY" in (j.prereq_tasks or "")


def test_daily_rechecks_open_welder_assigns(db, monkeypatch):  # 02 7.11 1~4: 대상, 매일재확인, 자격만료·회복, 실행 기록
    joints_fake(monkeypatch)
    with db() as s:
        park, lim, jang, song = (worker_of(s, n) for n in ("190027", "160022", "180041", "X250031"))
        plan = make_plan(s, "T-PLAN-DY")
        w1 = set_dispatched(s, make_wo(s, plan, "T0000000501", "P50"), start=date(2027, 1, 21), end=date(2027, 1, 22))
        w2 = set_dispatched(s, make_wo(s, plan, "T0000000502", "P50"), "WC151-A", status="진행")
        done = set_dispatched(s, make_wo(s, plan, "T0000000503", "P50"), status="완료")
        nde = set_dispatched(s, make_wo(s, plan, "T0000000504", "P70"), "WC170-A")
        make_assign(s, w1, park, lead=True)
        make_assign(s, w2, lim)
        a_rec = make_assign(s, w2, jang, "용접사", "자격만료", check="차단")
        make_assign(s, w1, song, "용접사", "해제")  # 해제는 대상이 아님
        make_assign(s, done, park)  # 완료 작업지시는 대상이 아님
        make_assign(s, nde, park)  # 용접 공정이 아님
        make_assign(s, w1, lim, "작업자")  # 용접사가 아님
        manual = principal(s, "170031").user_seq
    welder_fake(monkeypatch, {(lim, "GTAW"): "만료"})
    with clock.freeze(datetime(2027, 1, 18, 5, 20)):
        run_seq = run_task_now("WO.DAILY", manual_by=manual, params={"base_date": "2027-01-18"})
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert "검사 3명, 차단 1, 경고 0, 회복 1" in run.mes_detail and run.processed_count == 3
        rows = list(s.scalars(select(WoAssignCheck).where(WoAssignCheck.job_run_seq == run_seq)))
        assert len(rows) == 3 and all(code_name(r.trigger) == "매일재확인" for r in rows)
        assert all(r.checked_by is not None for r in rows)  # SYSTEM
        st = {a.worker_seq: code_name(a.assign_status) for a in s.scalars(select(WoAssign).where(WoAssign.wo_seq == w2.wo_seq))}
        assert st[lim] == "자격만료" and st[jang] == "배정" and a_rec.assign_seq
        assert nt_items(s, "WO-ASSIGN-BLOCKED") == []  # 7.11 5: 알림은 여기서 넣지 않는다
    with db() as s, bind_session(s):
        out = [r for r in wo_ext_assign_qual(D) if r[3].startswith("T00000005")]
        assert len(out) == 1 and out[0][3].startswith("T0000000502:") and out[0][2]["result"] == "차단"


def test_ext_not_dispatched(db):  # 02 7.12 WO-NOT-DISPATCHED: 접수이고 ERP 작업예정일 − 3일 ≤ 기준일
    with db() as s:
        plan = make_plan(s, "T-PLAN-ND")
        make_wo(s, plan, "T0000000511", "P50", erp_work_date=date(2027, 1, 21))
        make_wo(s, plan, "T0000000512", "P50", erp_work_date=date(2027, 1, 22))
        set_dispatched(s, make_wo(s, plan, "T0000000513", "P50", erp_work_date=date(2027, 1, 10)))
    with db() as s, bind_session(s):
        keys = [r[3] for r in wo_ext_not_dispatched(D) if r[3].startswith("T00000005")]
        assert keys == ["T0000000511"]
        r = [x for x in wo_ext_not_dispatched(D) if x[3] == "T0000000511"][0]
        assert r[1]["ref_table"] == "wo_workorder" and r[2]["work_date"] == date(2027, 1, 21)


def test_ext_late_and_importance(db):  # 02 7.10·7.12 WO-LATE: 시작늦음·종료늦음, 7일 이상 높음, dedup 번호 + 늦음구분
    with db() as s:
        plan = make_plan(s, "T-PLAN-LT")
        set_dispatched(s, make_wo(s, plan, "T0000000521", "P50"), start=date(2027, 1, 15), end=date(2027, 1, 20))
        set_dispatched(s, make_wo(s, plan, "T0000000522", "P50"), status="진행", start=date(2027, 1, 1), end=date(2027, 1, 10))
        set_dispatched(s, make_wo(s, plan, "T0000000523", "P50"), status="진행", start=date(2027, 1, 15), end=date(2027, 1, 20))
        set_dispatched(s, make_wo(s, plan, "T0000000524", "P50"), status="공정완료", start=date(2027, 1, 1), end=date(2027, 1, 2))
    with db() as s, bind_session(s):
        rows = {r[3]: r for r in wo_ext_late(D) if r[3].startswith("T00000005")}
        assert set(rows) == {"T0000000521:시작늦음", "T0000000522:종료늦음"}
        assert rows["T0000000521:시작늦음"][2]["days"] == 3 and rows["T0000000521:시작늦음"][4] is None
        assert rows["T0000000522:종료늦음"][4] == "높음" and rows["T0000000522:종료늦음"][2]["days"] == 8


def test_nt_daily_puts_items(db):  # 02 7.12: NT.DAILY가 추출 처리를 불러 알림을 넣는다
    from mes.modules.nt.services import nt_daily

    with db() as s:
        plan = make_plan(s, "T-PLAN-NT", plant_seq=s.scalars(select(type(plan_cls())).limit(1)).first().plant_seq
                         if False else make_plan.__defaults__ and None) if False else make_plan(s, "T-PLAN-NT")
        make_wo(s, plan, "T0000000531", "P50", erp_work_date=date(2027, 1, 19))
    with db() as s:
        nt_daily(D, session=s)
        assert any("T0000000531" in (i.dedup_key or "") for i in nt_items(s, "WO-NOT-DISPATCHED"))


def plan_cls():  # 위 시험의 자리 맞춤(쓰지 않음)
    return None
