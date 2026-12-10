"""예약 작업 `NT.DAILY`·`NT.MAIL.SEND`·`IF.OUTBOX.DISPATCH` (01 4.7·4.9절). 공용 `run_job`으로 한 번씩 돌려 실행 기록을 본다."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.integration.outbox import enqueue
from plant_common.jobs import JOBS, run_job
from plant_common.mail import mailer, set_mailer

from pms.modules.sy import notify
from pms.modules.sy.models import IfOutbox, NtItem, NtMail, NtRule, SyJob, SyJobRun
from pms.modules.sy.nt_mail import mail_text
from pms.modules.sy.notify import nt_put
from pms.modules.sy.services import group_members

from .test_nt_engine import DAY, NOON, FailingMailer, items, mails, put, rule

T = datetime(2027, 1, 12, 9, 0, 0)


def job_seq(db, task):
    with db() as s:
        return s.scalars(select(SyJob.job_seq).where(SyJob.task_name == task)).one()


def run(db, task, at=T, **kw):
    with clock.freeze(at):
        run_seq = run_job(job_seq(db, task), now=at, **kw)
    with db() as s:
        return s.get(SyJobRun, run_seq)


def test_jobs_are_registered_and_seeded(app):  # 4.9절 표
    for t in ("NT.DAILY", "NT.MAIL.SEND", "IF.OUTBOX.DISPATCH"):
        assert t in JOBS


def test_4_7_nt_daily_job_extracts_groups_and_sends_with_base_date_from_the_run(app, db, make_user, monkeypatch):
    rule(db, "T-D1", "일일 작업 규칙", extractor="t_daily_job")
    u = make_user("ntl1", ["GENERAL"], name="가시험")
    monkeypatch.setitem(notify.EXTRACTORS, "t_daily_job", lambda base: [([u], {}, {"task_name": f"{base}"}, "d1", None, None)])
    r = run(db, "NT.DAILY")
    assert r.base_date == DAY and code_name(r.pms_result_cd) == "성공" and r.run_kind_cd and code_name(r.run_kind_cd) == "예약"
    assert r.processed_count >= 1 and "넣은 알림" in r.pms_detail and "만든 메일" in r.pms_detail
    (it,) = items(db, "T-D1")
    assert it.base_date == DAY and it.message == "2027-01-12 확인"  # 기준일 = 실행 기록의 base_date
    (m,) = mails(db, u)
    assert code_name(m.status_cd) == "발송" and m.job_run_seq == r.run_seq and m.base_date == DAY


def test_4_7_nt_daily_extractor_failure_makes_the_run_a_warning_not_a_failure(app, db, make_user, monkeypatch):
    rule(db, "T-D2", "터지는 규칙", extractor="t_daily_boom")
    monkeypatch.setitem(notify.EXTRACTORS, "t_daily_boom", lambda base: 1 / 0)
    r = run(db, "NT.DAILY")
    assert code_name(r.pms_result_cd) == "경고" and r.warn_count >= 1 and r.error_count == 0
    assert "T-D2" in r.pms_detail and "ZeroDivisionError" in r.pms_detail


def test_4_7_rerun_uses_the_given_base_date_and_does_not_duplicate(app, db, make_user, monkeypatch):  # 5.10 다시 실행
    rule(db, "T-D3", "다시 실행 규칙", extractor="t_daily_re")
    u = make_user("ntl2", ["GENERAL"])
    monkeypatch.setitem(notify.EXTRACTORS, "t_daily_re", lambda base: [([u], {}, {"task_name": "재"}, "re1", None, None)])
    first = run(db, "NT.DAILY")
    again = run(db, "NT.DAILY", manual_by=1, params={"base_date": "2027-01-12"})
    assert code_name(again.run_kind_cd) == "수동" and again.run_by == 1 and again.base_date == DAY
    assert len(items(db, "T-D3")) == 1 and len(mails(db, u)) == 1  # 같은 알림은 중복 키로 걸러진다
    # 지난 날 기준으로 다시: 그날 기준의 알림이 새로 생긴다
    past = run(db, "NT.DAILY", manual_by=1, params={"base_date": "2027-01-11"})
    assert past.base_date == date(2027, 1, 11) and first.run_seq != past.run_seq
    assert sorted(i.base_date for i in items(db, "T-D3")) == [date(2027, 1, 11), DAY]


def test_4_7_nt_daily_header_clock_follows_the_job_time(app, db, make_user):
    rule(db, "T-D4", "기준 시각 규칙")
    u = make_user("ntl3", ["GENERAL"])
    put(db, "T-D4", [u])
    with db() as s:
        from datetime import time

        s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).one().run_time = time(8, 30)
    run(db, "NT.DAILY")
    assert mail_text(mails(db, u)[0].body_html).splitlines()[0].endswith("기준 2027-01-12 08:30")  # 01-15에서 바꾸면 머리도 바뀐다


def test_4_7_nt_mail_send_job_sends_single_mails_and_reports_retry_as_warning(app, db, make_user):
    rule(db, "T-D5", "단독 작업 규칙", timing="즉시", group="단독")
    u = make_user("ntl4", ["GENERAL"])
    put(db, "T-D5", [u])
    r = run(db, "NT.MAIL.SEND")
    assert code_name(r.pms_result_cd) == "성공" and r.processed_count >= 1 and mails(db, u)[0].job_run_seq == r.run_seq
    rule(db, "T-D6", "재시도 작업 규칙", timing="즉시", group="단독")
    put(db, "T-D6", [u])
    set_mailer(FailingMailer())
    r2 = run(db, "NT.MAIL.SEND", at=datetime(2027, 1, 12, 10, 0, 0))
    assert code_name(r2.pms_result_cd) == "경고" and r2.warn_count == 1 and "재시도 1" in r2.pms_detail  # 다시 보낼 메일이 있다


def test_7_8_nt_mail_send_final_failure_is_a_failed_run_and_notifies_admins(app, db, make_user):
    rule(db, "T-D7", "끝내 실패", timing="즉시", group="단독")
    u = make_user("ntl5", ["GENERAL"])
    put(db, "T-D7", [u])
    set_mailer(FailingMailer())
    last = None
    for minutes in (0, 5, 15, 35):
        last = run(db, "NT.MAIL.SEND", at=datetime(2027, 1, 12, 10, 0, 0) + timedelta(minutes=minutes))
    assert code_name(last.pms_result_cd) == "실패" and last.error_count == 1
    with db() as s:
        admins = set(group_members("SYSADMIN", session=s))
    got = items(db, "SY-MAIL-FAIL")
    assert got and {i.recipient_seq for i in got} == admins


def test_4_9_outbox_dispatch_notifies_if_failed_once_per_final_failure(app, db):
    with clock.freeze(T), db() as s:
        enqueue("IF-PMS-99", "KEY-1", {"a": 1}, session=s)  # 송신 경로가 없어 바로 실패하는 건
    r = run(db, "IF.OUTBOX.DISPATCH")
    assert r.processed_count == 1 and r.error_count == 1 and code_name(r.pms_result_cd) == "실패"
    assert code_name(r.peer_result_cd) == "실패" and "실패 1" in r.peer_detail
    with db() as s:
        ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-99")).one()
        assert code_name(ob.state_cd) == "실패"
        admins = set(group_members("SYSADMIN", session=s))
    got = items(db, "IF-FAILED")
    assert got and {i.recipient_seq for i in got} == admins and "IF-PMS-99 KEY-1" in got[0].message
    assert all(i.dedup_key == f"outbox:{ob.outbox_seq}" for i in got)
    again = run(db, "IF.OUTBOX.DISPATCH", at=datetime(2027, 1, 12, 9, 1, 0))  # 이미 실패한 건은 다시 알리지 않는다
    assert again.processed_count == 0 and len(items(db, "IF-FAILED")) == len(got)
