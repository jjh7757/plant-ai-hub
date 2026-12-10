"""03 7.13 IF-PMS-05 진척 통지 송신, 7.14 보고차수, 7.9 `WK.DELAY.JUDGE`, `WK.PERIOD.CLOSE`.

송신은 가짜 상대(`httpx.MockTransport`)로 본문 모양(ERP 키 그대로)과 422 `no_report_period` 처리를 본다.
"""

import json
from datetime import date, datetime

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.integration import accounts, client as ifclient
from plant_common.integration.outbox import dispatch_due
from plant_common.jobs import JobContext

from pms.modules.pj.models import PjProject, WbTask
from pms.modules.sy.models import IfAccount, IfOutbox
from pms.modules.sy.runner import JOB_PARAMS
from pms.modules.sy.services import set_config, system_user
from pms.modules.wk import actual, report
from pms.modules.wk import services as wk
from pms.modules.wk.jobs import delay_judge, period_close
from pms.modules.wk.models import WkProgressReport, WkProgressReportRow, WkTaskState

from .wkkit import D, NOW, baseline, build, fakes


@pytest.fixture()
def world(db, make_user, monkeypatch):
    u = dict(pm=make_user("wkrp_pm", ["PM"]), mem=make_user("wkrp_mem", ["GENERAL"]))
    fx = fakes(monkeypatch)
    with db() as s:
        send = s.scalars(select(IfAccount).where(IfAccount.account_id == "pms-to-erp")).one()
        accounts.input_key(send, "erp-issued-key-0123456789abcdef")
        demo = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "HRS-260302-001")).one()
        demo.mgmt_status_cd = code("2002", "종료", session=s)  # 시연 프로젝트는 배치·마감 대상에서 뺀다(이 시험은 자기 프로젝트만 본다)
        w = build(s, "WKRP-001", pm=u["pm"], member=u["mem"])
        baseline(s, w)
        ids = dict(pjt=w.pjt, a=w.t3.task_seq, akey=w.t3.task_key, b=w.t2.task_seq, bkey=w.t2.task_key, mod=w.mod.task_seq, modkey=w.mod.task_key,
                   t1=w.t1.task_seq, t4=w.t4.task_seq, rootkey=w.root.task_key)
    yield type("W", (), {**u, **ids, "fx": fx})
    ifclient.set_transport(None)


def approve_a(db, w, rate=40, at=None, user=None):
    with db() as s:
        out = actual.pm_input(s, task_seq=w.a, user_seq=w.pm, act_from=date(2026, 12, 21), act_to=at, rate=rate)
    return out["req_seq"]


def sent(db):
    with db() as s:
        return [(o.outbox_seq, code_name(o.state_cd), o.if_key, json.loads(o.payload)) for o in
                s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-05", IfOutbox.if_key.not_like("HRS-260302-001%")).order_by(IfOutbox.outbox_seq))]  # 시연 seed의 통지는 거른다


# ---------------------------------------------------------------- 7.14 보고차수


@pytest.mark.parametrize("d, no, frm", [
    (date(2027, 1, 4), "2027-01W", date(2027, 1, 4)), (date(2027, 1, 10), "2027-01W", date(2027, 1, 4)),
    (date(2027, 1, 18), "2027-03W", date(2027, 1, 18)),  # 시연 기준일(월)
    (date(2026, 12, 28), "2026-53W", date(2026, 12, 28)), (date(2027, 1, 3), "2026-53W", date(2026, 12, 28)),  # 2026년은 53주
    (date(2025, 12, 29), "2026-01W", date(2025, 12, 29)), (date(2026, 1, 5), "2026-02W", date(2026, 1, 5)),
])
def test_7_14_period_number(db, d, no, frm):
    """# 03 7.14 보고차수 `YYYY-nW`: 2025-12-29부터 7일씩, 연도는 목요일이 속한 해, 시연 기준일 2027-01-18은 `2027-03W`."""
    with db() as s:
        p = report.period_of(s, d)
        assert p["period_no"] == no and p["period_from"] == frm and (p["period_to"] - frm).days == 6


# ---------------------------------------------------------------- 7.13 송신


def test_7_13_immediate_notice_body_is_erp_shape_and_dispatched(db, world):
    """# 03 7.13 즉시 통지: ERP 구현의 본문 키 그대로(`erp_pjt_no … rows[{task_key, plan_rate, rate, done_yn, act_from, act_to}]`), 연동 키 `번호|보고차수`, 보냄 계정으로 `POST /if/v1/erp/pms-progress`."""
    seen = []

    def handler(req: httpx.Request):
        seen.append((req.method, req.url.path, json.loads(req.content)))
        return httpx.Response(200, json={"result": "ok", "processed": 2, "warnings": []})

    ifclient.set_transport(httpx.MockTransport(handler))
    with clock.freeze(NOW):
        approve_a(db, world)
        assert dispatch_due().success == 1
    (method, path, body), = seen
    assert (method, path) == ("POST", "/if/v1/erp/pms-progress")
    assert set(body) == {"erp_pjt_no", "period_no", "report_date", "reporter_emp_no", "close_yn", "pjt_rate", "current_stage", "rows"}
    assert body["erp_pjt_no"] == "WKRP-001" and body["period_no"] == "2027-01W" and body["report_date"] == "2027-01-08" and body["close_yn"] is False
    rows = {r["task_key"]: r for r in body["rows"]}
    assert set(rows) == {world.akey, world.modkey}  # 말단과 위 모듈 행. PROJECT 행은 없다
    assert set(rows[world.akey]) == {"task_key", "plan_rate", "rate", "done_yn", "act_from", "act_to"}
    assert rows[world.akey] == {"task_key": world.akey, "plan_rate": 33.3, "rate": 40.0, "done_yn": False, "act_from": "2026-12-21", "act_to": None}
    assert rows[world.modkey]["rate"] == 48.8 and rows[world.modkey]["plan_rate"] == 50.0  # 7.13절 견본의 모듈 행 값
    assert body["pjt_rate"] == 48.8  # PROJECT 행의 진척률(02가 계산)


def test_7_13_second_approval_carries_all_rows_of_the_period(db, world):
    """# 03 7.13 같은 차수·같은 연동 키의 안 보낸 옛 건은 대기열이 취소하므로 새 건이 그 차수의 모든 줄을 담는다(ERP는 같은 작업 키를 덮어쓴다)."""
    with clock.freeze(NOW):
        approve_a(db, world, rate=40)
        with db() as s:
            actual.pm_input(s, task_seq=world.b, user_seq=world.pm, act_from=date(2027, 1, 5), act_to=None, rate=20)
    rows = sent(db)
    assert [r[1] for r in rows] == ["취소", "대기"] and rows[0][2] == rows[1][2] == "WKRP-001|2027-01W"
    assert {r["task_key"] for r in rows[1][3]["rows"]} == {world.akey, world.bkey, world.modkey}


def test_7_13_erp_rejects_unknown_period_as_failure_without_retry(db, world):
    """# 03 7.13 끝: ERP가 422 `no_report_period`로 거절하면 대기열이 실패로 둔다(재시도 없음). ERP 담당자가 보고차수를 만든 뒤 재전송한다."""
    ifclient.set_transport(httpx.MockTransport(lambda r: httpx.Response(422, json={"code": "no_report_period", "message": "보고차수 2027-01W가 ERP에 없습니다."})))
    with clock.freeze(NOW):
        approve_a(db, world)
        st = dispatch_due()
    assert st.failed == 1 and st.retry == 0
    (_, state, _, _), = sent(db)
    assert state == "실패"
    with db() as s:
        assert "보고차수 2027-01W가 ERP에 없습니다" in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-05", IfOutbox.if_key.not_like("HRS-260302-001%"))).one().last_error


def test_7_13_self_invest_projects_are_not_sent(db, world):
    """# 03 7.13 대상: PMS 자체 프로젝트(2차)는 보내지 않는다. 보고 행은 남는다."""
    with clock.freeze(NOW):
        with db() as s:
            s.get(PjProject, world.pjt).kind_cd = code("2003", "자체 투자", session=s)
        approve_a(db, world)
    assert sent(db) == []
    with db() as s:
        assert s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == world.pjt)).one().last_queued_at is None


def test_7_13_period_close_job_sends_full_closing_notice_once(db, world):
    """# 03 7.13 `WK.PERIOD.CLOSE`(월 06:30): 지난 보고차수를 마감(`마감`, 보고일 = 일요일, 보고자 = PM)하고 모든 작업 행(PROJECT 제외)을 `close_yn` true로 보낸다. 마감한 차수는 다시 열지 않는다."""
    with clock.freeze(NOW):
        approve_a(db, world)
    with db() as s:  # 같은 주(일요일 01-10)에는 마감하지 않는다
        ctx = lambda d: JobContext(s, 3, "보고차수 마감", "WK.PERIOD.CLOSE", 1, "예약", d)  # noqa: E731
        assert period_close.run(ctx(datetime(2027, 1, 10, 6, 30))).processed == 0
        with clock.freeze(datetime(2027, 1, 11, 6, 30)):
            assert period_close.run(ctx(datetime(2027, 1, 11, 6, 30))).processed == 1
            rep = s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == world.pjt)).one()
            assert rep.status == "마감" and rep.report_date == date(2027, 1, 10) and rep.reporter_seq == world.pm and rep.closed_at is not None
            assert period_close.run(ctx(datetime(2027, 1, 18, 6, 30))).processed == 0  # 다시 마감하지 않는다
    last = sent(db)[-1]
    assert last[1] == "대기" and last[3]["close_yn"] is True and last[3]["report_date"] == "2027-01-10"
    keys = {r["task_key"] for r in last[3]["rows"]}
    assert world.rootkey not in keys and {world.akey, world.bkey, world.modkey} <= keys and len(keys) == 5
    # 승인 이후의 승인은 이번 차수(새 차수)로 간다 — 마감한 차수는 다시 열리지 않는다
    with clock.freeze(datetime(2027, 1, 12, 10, 0)):
        with db() as s:
            actual.pm_input(s, task_seq=world.a, user_seq=world.pm, act_from=date(2026, 12, 21), act_to=None, rate=50)
    with db() as s:
        assert sorted(r.period_no for r in s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == world.pjt))) == ["2027-01W", "2027-02W"]


def test_7_13_period_close_skips_hold_projects(db, world):
    """# 03 7.13 홀드·종료 프로젝트는 마감 통지를 보내지 않는다."""
    with clock.freeze(NOW):
        approve_a(db, world)
        with db() as s:
            s.get(PjProject, world.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
    with db() as s:
        with clock.freeze(datetime(2027, 1, 11, 6, 30)):
            assert period_close.run(JobContext(s, 3, "x", "WK.PERIOD.CLOSE", 1, "예약", datetime(2027, 1, 11, 6, 30))).processed == 0


# ---------------------------------------------------------------- 7.9 WK.DELAY.JUDGE


def run_judge(s, at, **params):
    with clock.freeze(at):
        return delay_judge.run(JobContext(s, 1, "작업 지연 판정", "WK.DELAY.JUDGE", 1, "예약", at, params=params))


def test_7_9_declares_job_param_and_registers_job():
    """# 03 7.9: 예약 작업 `WK.DELAY.JUDGE`와 [지금 실행]의 매개변수 `pjt_seq`."""
    from plant_common.jobs import JOBS

    assert "WK.DELAY.JUDGE" in JOBS and "WK.PERIOD.CLOSE" in JOBS
    assert [f.name for f in JOB_PARAMS["WK.DELAY.JUDGE"]] == ["pjt_seq"]


def test_7_9_batch_judges_and_creates_delay_issues(db, world):
    """# 03 7.9 3: 지연 말단마다 04 `issue_create`(구분 일정 지연, 제기자 시스템, 원천 작업 지연 + task_seq, 조치자 대표 담당자, GR 블로커 아니오). 착수지연은 `착수 n일 지연`."""
    with db() as s:
        out = run_judge(s, datetime(2027, 1, 18, 6, 0))
        sysu = system_user("시스템", session=s)
    assert out.processed >= 1 and out.errors == 0
    calls = {c["task_seq"]: c for c in world.fx.issue_create if c["pjt_seq"] == world.pjt}
    assert set(calls) == {world.b, world.a}  # 조립(4.5.2)과 용접(4.5.3). 설계(완료)·검사(계획 전)는 아니다
    c = calls[world.b]
    assert c["title"] == "[일정 지연] 고압 모듈 조립 (헤더 취부) — 착수 14일 지연" and c["type_cd"] == "일정 지연" and c["severity_cd"] == "긴급"  # 14일 ≥ 14
    assert c["src_cd"] == "작업 지연" and c["src_key"] == str(world.b) and c["delay_days"] == 14 and c["is_gr_blocker"] is False
    assert c["raised_by"] == sysu and c["action_user_seq"] == world.mem and c["want_date"] is None
    assert calls[world.a]["delay_days"] == 28  # 12-21 계획 시작 대비
    with db() as s:
        assert s.get(WkTaskState, world.b).delay_issue_seq == 900 + world.fx.issue_create.index(c) + 1
        assert s.get(WkTaskState, world.b).delay_days == 14


def test_7_9_severity_threshold_start_delay_threshold_gate_and_milestone_exclusions(db, world):
    """# 03 7.9 3: 지연일수 14 미만이면 `중요`, 착수지연은 `wk.start_delay_issue_days` 이상일 때만, 게이트 작업·마일스톤은 이슈를 만들지 않는다."""
    from tests.pj.pjkit import mk

    with db() as s:
        mod = s.get(WbTask, world.mod)
        ms = mk(s, world.pjt, "가공품 입고 ◆", mod, frm=date(2027, 1, 5), to=date(2027, 1, 5), ms=True)
        world.fx.gates.add(world.a)
        set_config("wk.start_delay_issue_days", 6, session=s)
    with db() as s:
        run_judge(s, datetime(2027, 1, 10, 6, 0))  # 조립 착수지연 6일(≥6), 마일스톤 5일(제외), 용접은 게이트라 제외
    calls = {c["task_seq"]: c for c in world.fx.issue_create}
    assert set(calls) == {world.b} and calls[world.b]["severity_cd"] == "중요" and calls[world.b]["delay_days"] == 6
    world.fx.issue_create.clear()
    with db() as s:
        run_judge(s, datetime(2027, 1, 9, 6, 0))  # 5일 < 6: 이슈 없음
    assert world.fx.issue_create == []


def test_7_9_overrun_hope_date_and_param_and_hold(db, world):
    """# 03 7.9: 조치희망일 = 유효 Over-run의 예상 완료일, 매개변수 `pjt_seq`로 한 프로젝트만, 홀드 프로젝트는 건너뜀."""
    from pms.modules.wk.models import WkOverrun

    with db() as s:
        s.add(WkOverrun(pjt_seq=world.pjt, task_seq=world.b, task_key=world.bkey, reg_by=world.mem, reg_at=NOW, plan_finish=date(2027, 1, 17),
                        overrun_days=10, expect_finish=date(2027, 1, 27), cause_cd=code("3060", "자재 입고 지연", session=s),
                        status_cd=code("3070", "등록", session=s)))
        s.flush()
        assert run_judge(s, datetime(2027, 1, 12, 6, 0), pjt_seq=world.pjt).processed == 1
        assert [c for c in world.fx.issue_create if c["task_seq"] == world.b][0]["want_date"] == date(2027, 1, 27)
        assert run_judge(s, datetime(2027, 1, 12, 6, 0), pjt_seq=999999).processed == 0
        world.fx.issue_create.clear()
        s.get(PjProject, world.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
        s.flush()
        assert run_judge(s, datetime(2027, 1, 13, 6, 0), pjt_seq=world.pjt).processed == 0 and world.fx.issue_create == []


def test_7_9_batch_error_in_one_project_does_not_stop_others(db, world, monkeypatch):
    """# 03 7.9 끝: 프로젝트마다 한 트랜잭션. 한 프로젝트가 실패해도 나머지는 계속하고 오류 수에 센다."""
    from pms.modules.wk import judge

    real = judge.rejudge_project

    def boom(s, pjt_seq, base_date=None):
        if pjt_seq == world.pjt:
            raise RuntimeError("실패")
        return real(s, pjt_seq, base_date)

    monkeypatch.setattr(judge, "rejudge_project", boom)
    with db() as s:
        out = run_judge(s, datetime(2027, 1, 12, 6, 0), pjt_seq=world.pjt)
    assert out.errors == 1
