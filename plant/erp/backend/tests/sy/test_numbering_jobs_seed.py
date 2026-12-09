"""ERP 01 7.5절 채번(seed 규칙), 4.8절 예약 작업, 3절 seed."""

import re
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import run_due, run_task_now
from plant_common.numbering import next_no

from erp.db import Base
from erp.modules.sy.seed.s100_codes import MAJORS as ERP01_MAJORS
from erp.modules.sy.seed.s120_menus import PROGRAMS as ERP01_PROGRAMS
from erp.modules.sy.seed.s130_groups import GROUPS as ERP01_GROUPS
from erp.modules.sy.seed.s180_jobs import JOBS as ERP01_JOBS
from erp.modules.sy.models import (
    SyCodeInitial, SyJob, SyJobRun, SyMajorCode, SyMinorCode, SyProgram, SyUser, SyUserGroup,
)


def test_seed_rules(db):
    with db() as s:
        assert next_no("HR_ORDER", date(2026, 12, 4), session=s) == "202612040001"
        assert next_no("HR_EMP", date(2026, 3, 1), session=s) == "260001"
        assert next_no("HR_EXT_EMP", date(2026, 3, 1), session=s) == "X260001"
        assert next_no("PU_PO", date(2026, 12, 5), session=s) == "PUPO202612050001"
        # 거래처코드는 시연 seed가 이미 썼으므로 형식(C + 5자리)과 하나씩 오르는 것만 본다
        first = next_no("DA_CUST", session=s)
        assert re.fullmatch(r"C\d{5}", first) and next_no("DA_CUST", session=s) == f"C{int(first[1:]) + 1:05d}"
        # 프로젝트번호: (D) 프로젝트유형 이니셜(7.5절 예)
        # (02 seed가 이미 프로젝트유형 이니셜을 넣어 두었을 수 있으니 있으면 HRS로 맞춘다)
        cur = s.get(SyCodeInitial, (code("1016", "프로젝트유형"), 1))
        if cur is None:
            s.add(SyCodeInitial(initial_kind=code("1016", "프로젝트유형"), ref_seq=1, initial="HRS"))
        else:
            cur.initial = "HRS"
        s.flush()
        assert next_no("PJT_NO", date(2026, 12, 4), d=1, session=s) == "HRS-261204-001"
        # 전표: 회계단위·전표관리단위를 정의했으므로 단위마다 따로(3.5절)
        assert next_no("AC_SLIP", date(2026, 12, 4), c=1, d=1, session=s) == "20261204-0001"
        assert next_no("AC_SLIP", date(2026, 12, 4), c=2, d=2, session=s) == "20261204-0001"
        assert next_no("AC_SLIP", date(2026, 12, 4), c=1, d=1, session=s) == "20261204-0002"


def test_seed_counts(db):
    with db() as s:
        # 다른 모듈(02~06)이 seed를 더해도 깨지지 않도록 ERP 01이 소유한 범위만 센다
        own = [t for t in Base.metadata.tables if t.startswith(("sy_", "da_", "hr_", "if_"))]
        assert len(own) == 69
        majors = {m.major_cd for m in s.scalars(select(SyMajorCode))}
        assert len(ERP01_MAJORS) == 51 and {m[0] for m in ERP01_MAJORS} <= majors
        assert s.get(SyMinorCode, "1010001").minor_name == "대기"
        progs = {p.program_id: p for p in s.scalars(select(SyProgram))}
        assert len(ERP01_PROGRAMS) == 64 and {p[2] for p in ERP01_PROGRAMS} <= set(progs)
        assert sum(1 for p in ERP01_PROGRAMS if progs[p[2]].phase == 1) == 47
        groups = [g.group_name for g in s.scalars(select(SyUserGroup).order_by(SyUserGroup.group_seq))]
        assert groups[:len(ERP01_GROUPS)] == [g[0] for g in ERP01_GROUPS] and len(ERP01_GROUPS) == 10
        assert s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().emp_seq is None
        jobs = {j.task_name for j in s.scalars(select(SyJob))}
        assert len(ERP01_JOBS) == 9 and {j[1] for j in ERP01_JOBS} <= jobs


def test_jobs_run_due(app, db):
    t = datetime(2026, 12, 9, 10, 0, 0)
    with clock.freeze(t):
        run_due(t)  # 처음 실행: next_run_at을 정한다
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "IF.OUTBOX.DISPATCH")).one()
        assert j.next_run_at == t + timedelta(minutes=1)
        hr = s.scalars(select(SyJob).where(SyJob.task_name == "HR.ORDER.APPLY")).one()
        assert hr.next_run_at == datetime(2026, 12, 10, 0, 5)
    with clock.freeze(t + timedelta(minutes=1)):
        runs = run_due(t + timedelta(minutes=1))
    assert len(runs) == 1
    with db() as s:
        r = s.get(SyJobRun, runs[0])
        assert r.erp_result == "성공" and r.run_kind == "예약"
    # 등록되지 않은 처리는 실패로 남는다([지금실행]). seed의 작업은 모두 처리가 등록됐으므로 시험용 행을 더한다
    with db() as s:
        s.add(SyJob(job_name="시험", task_name="TT.NOT.REGISTERED", job_kind=code("1011", "매일"), use_yn=False))
    rs = run_task_now("TT.NOT.REGISTERED", manual_by=1)
    with db() as s:
        r = s.get(SyJobRun, rs)
        assert r.erp_result == "실패" and r.run_kind == "수동" and "등록되지 않은" in r.erp_detail


def test_user_expire_and_dormant_jobs(app, db, make_user):
    make_user("tmp", ["생산"])
    make_user("idle", ["생산"])
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "tmp")).one()
        u.login_status, u.use_to = code("1001", "기간사용"), clock.today() - timedelta(days=1)
        i = s.scalars(select(SyUser).where(SyUser.user_id == "idle")).one()
        i.last_login_at = clock.now() - timedelta(days=91)
    run_task_now("SY.USER.EXPIRE")
    run_task_now("SY.USER.DORMANT")
    with db() as s:
        assert s.scalars(select(SyUser).where(SyUser.user_id == "tmp")).one().login_status == code("1001", "영구중지")
        assert s.scalars(select(SyUser).where(SyUser.user_id == "idle")).one().login_status == code("1001", "휴면")
