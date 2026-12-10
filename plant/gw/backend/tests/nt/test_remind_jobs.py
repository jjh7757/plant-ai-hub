"""01 4.8·7.12 리마인더(NT.REMIND), 4.7·7.15 알림 예약 작업(NT.REMIND·NT.DAILY·NT.MAIL.SEND), @nt_extractor·@nt_remind_check."""

from __future__ import annotations

import json
from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.jobs import run_task_now

from gw.modules.nt import services as nt
from gw.modules.nt.models import NtItem, NtMail, NtRule
from gw.modules.sy.models import SyJob, SyJobRun


def _run_remind(db, day: date):
    with db() as s:
        return nt.run_remind(s, day)


def _reminders(items):
    return [i for i in items("AP-TST") if i.remind_round > 0]


@pytest.fixture()
def reminding(make_user, rule, put, monday):
    """월요일(2027-01-11)에 결재자에게 리마인더가 걸린 알림 한 건. 확인 처리는 `state`로 조절한다."""
    approver = make_user("a1")
    admin_user = make_user("ap1", ["APPRADMIN"])
    rule(remind=True, remind_checker="chk_ap")
    state = {"open": True, "days": 2, "seen": []}

    @nt.nt_remind_check("AP-TST")
    def chk_ap(item):
        state["seen"].append(item.item_seq)
        return {"open": state["open"], "days_waiting": state["days"]}

    put("AP-TST", [(approver.user_seq, "결재자")])
    return approver, admin_user, state


def test_remind_not_due_before_first_business_days_7_12_1(db, items, reminding):  # 7.12 리마인더 1: next_remind_on ≤ 오늘인 첫 알림만 고른다
    _, _, state = reminding
    assert _run_remind(db, date(2027, 1, 12)) == {"checked": 0, "reminded": 0, "closed": 0, "limited": 0, "errors": []}
    assert state["seen"] == []


def test_remind_sends_numbered_reminder_card_7_12_3(db, items, reminding):  # 7.12 리마인더 3: 같은 카드에 "다시 알림 n회째 · 결재대기 d영업일" 줄을 붙여 새 알림(회차 n)
    approver, _, state = reminding
    r = _run_remind(db, date(2027, 1, 13))  # 월 + 2영업일 = 수
    assert (r["checked"], r["reminded"]) == (1, 1)
    first, rem = items("AP-TST")
    card = json.loads(rem.card_json)
    assert rem.remind_round == 1 and rem.remind_parent_seq == first.item_seq and rem.recipient_user_seq == approver.user_seq
    assert card["title"] == "(전자결재) 결재요청" and card["lines"][-1] == {"label": "다시 알림", "value": "1회째 · 결재대기 2영업일"}
    assert rem.link_url == first.link_url and rem.read_at is None and code_name(rem.mail_status) == "대기"
    assert first.next_remind_on == date(2027, 1, 14)  # 오늘 + 간격 1영업일


def test_remind_gives_up_after_max_and_escalates_once_7_12_4(db, items, reminding):  # 7.12 리마인더 3·4: 최대(3)까지 알리고, 다 쓰면 SY-REMIND-LIMIT을 결재관리자에게 한 번
    approver, boss, state = reminding
    for day in (13, 14, 15):  # 수·목·금
        assert _run_remind(db, date(2027, 1, day))["reminded"] == 1
    assert [i.remind_round for i in _reminders(items)] == [1, 2, 3]
    assert items("AP-TST")[0].next_remind_on == date(2027, 1, 18)  # 금 + 1영업일 = 월(주말 건너뜀)
    assert _run_remind(db, date(2027, 1, 16))["checked"] == 0  # 토요일에는 대상이 아니다
    r = _run_remind(db, date(2027, 1, 18))
    assert (r["reminded"], r["limited"]) == (0, 1)
    limit = items("SY-REMIND-LIMIT")
    assert boss.user_seq in {i.recipient_user_seq for i in limit} and all(code_name(i.role_cd) == "결재관리자" for i in limit)
    assert items("AP-TST")[0].next_remind_on is None
    assert _run_remind(db, date(2027, 1, 19))["checked"] == 0 and len(items("SY-REMIND-LIMIT")) == len(limit)  # 한 번뿐


def test_remind_ends_when_checker_says_closed_7_12_2(db, items, reminding):  # 7.12 리마인더 2: 확인 처리가 닫혔다고 하면 closed_at을 채우고 끝
    _, _, state = reminding
    state["open"] = False
    r = _run_remind(db, date(2027, 1, 13))
    assert (r["closed"], r["reminded"]) == (1, 0)
    first = items("AP-TST")[0]
    assert first.closed_at is not None and first.next_remind_on is None


def test_remind_waits_when_days_waiting_below_first_7_12(db, items, reminding):  # 4.8: 열려 있어도 결재대기 영업일이 기준에 못 미치면 다시 알리지 않고 내일 다시 본다
    _, _, state = reminding
    state["days"] = 1
    assert _run_remind(db, date(2027, 1, 13))["reminded"] == 0
    assert items("AP-TST")[0].next_remind_on == date(2027, 1, 14)


def test_nt_close_stops_reminders_7_12_6(db, items, reminding):  # 7.12 리마인더 6: nt_close를 부르면 그 알림과 그 리마인더가 모두 닫혀 더 알리지 않는다
    approver, _, state = reminding
    _run_remind(db, date(2027, 1, 13))
    with db() as s:
        assert nt.nt_close("AP-TST", "D1", approver.user_seq, session=s) == 1
    rows = items("AP-TST")
    assert all(i.closed_at is not None for i in rows)
    state["seen"].clear()
    assert _run_remind(db, date(2027, 1, 14))["checked"] == 0 and state["seen"] == []


def test_remind_uses_rule_values_over_env_7_12(make_user, rule, put, db, items, monday):  # 3.4·6.8: 규칙의 첫 기준·간격·최대가 있으면 환경설정보다 앞선다
    u = make_user("a1")
    make_user("ap1", ["APPRADMIN"])
    rule(remind=True, remind_checker="chk_ap", remind_first_days=1, remind_interval_days=2, remind_max=1)

    @nt.nt_remind_check("AP-TST")
    def chk_ap(item):
        return {"open": True, "days_waiting": 5}

    put("AP-TST", [(u.user_seq, "결재자")])
    assert items()[0].next_remind_on == date(2027, 1, 12)
    assert _run_remind(db, date(2027, 1, 12))["reminded"] == 1
    assert items("AP-TST")[0].next_remind_on == date(2027, 1, 14)  # 간격 2
    r = _run_remind(db, date(2027, 1, 14))  # 최대 1회를 다 썼다
    assert r["limited"] == 1 and r["reminded"] == 0


def test_remind_without_checker_is_reported_7_12(make_user, rule, put, db, monday):  # 확인 처리가 등록되지 않은 규칙은 오류로 보고하고 다른 알림은 계속한다
    u = make_user("a1")
    rule(remind=True, remind_checker="none_registered")
    put("AP-TST", [(u.user_seq, "결재자")])
    r = _run_remind(db, date(2027, 1, 13))
    assert r["reminded"] == 0 and "등록되어 있지 않습니다" in r["errors"][0]


def test_checker_registry_rejects_duplicates_9_1(rule):  # 9.1 @nt_remind_check: 같은 규칙에 서로 다른 처리를 두 번 등록하면 오류
    @nt.nt_remind_check("AP-DUP")
    def first(item):
        return {"open": False}

    with pytest.raises(ValueError, match="이미 등록"):

        @nt.nt_remind_check("AP-DUP")
        def second(item):
            return {"open": False}


# ---------------------------------------------------------------- 예약 작업


def _job_run(db, run_seq):
    with db() as s:
        r = s.get(SyJobRun, run_seq)
        return code_name(r.gw_result), r.gw_detail, r.processed_count, r.warn_count


def test_nt_remind_job_runs_on_weekday_7_15(db, items, reminding):  # 4.7: NT.REMIND(월~금 08:00). 선행(AP.DAILY 등)이 끝나지 않았으면 "선행 미완료" 경고를 남기고 돈다(seed는 `실행`)
    clock.set_frozen(datetime(2027, 1, 13, 8, 0))
    res, detail, processed, warns = _job_run(db, run_task_now("NT.REMIND"))
    assert processed == 1 and warns == 1 and res == "경고" and "선행 미완료" in detail and "AP.DAILY" in detail
    assert len(_reminders(items)) == 1 and _reminders(items)[0].created_src == "NT.REMIND"


def test_nt_remind_job_no_warning_when_prereqs_done_7_15(db, items, reminding):  # 선행 작업이 그날 끝났으면(성공·경고·실패 모두) 경고 없이 돈다
    clock.set_frozen(datetime(2027, 1, 13, 8, 0))
    with db() as s:
        for name in ("SY.ORG.CHECK", "AP.DAILY"):
            j = s.scalars(select(SyJob).where(SyJob.task_name == name)).one()
            s.add(SyJobRun(job_seq=j.job_seq, run_kind=nt.code("1520", "예약", session=s), base_date=date(2027, 1, 13),
                           started_at=clock.now(), ended_at=clock.now(), gw_result=nt.code("1517", "실패", session=s)))
    res, detail, processed, warns = _job_run(db, run_task_now("NT.REMIND"))
    assert (res, warns) == ("성공", 0)


def test_nt_jobs_skip_on_weekend_4_7(db, items, reminding):  # 4.7: NT.REMIND·NT.DAILY는 토·일요일에 돌지 않는다(실행 기록에 건너뜀만)
    clock.set_frozen(datetime(2027, 1, 16, 8, 0))  # 토요일
    for task in ("NT.REMIND", "NT.DAILY"):
        res, detail, processed, _ = _job_run(db, run_task_now(task))
        assert res == "성공" and processed == 0 and "주말" in detail
    assert _reminders(items) == []


def test_nt_job_timeout_action_skip_when_prereq_unfinished_7_15(db, items, reminding):  # 7.15: 선행 미완료일 때 timeout_action이 `건너뜀`이면 건너뛴다
    clock.set_frozen(datetime(2027, 1, 13, 8, 0))
    with db() as s:
        s.scalars(select(SyJob).where(SyJob.task_name == "NT.REMIND")).one().timeout_action = "건너뜀"
    res, detail, processed, warns = _job_run(db, run_task_now("NT.REMIND"))
    assert processed == 0 and "건너뜀" in detail and _reminders(items) == []


def test_nt_daily_runs_extractor_and_mails_7_12(make_user, rule, db, items, mail_rows, monday):  # 7.12 일일 메일: NT.DAILY가 @nt_extractor를 불러 알림을 넣고 사람마다 한 통으로 묶는다
    u, v = make_user("a1"), make_user("a2")
    rule("AP-DLY", name="시험 일일", timing="일일", mail_group="일일 알림 메일", title="(전자결재) 오래된 보류",
         head="[보류] {doc_title}", lines=[("문서 제목", "{doc_title}")], link="/approval/docs/{doc_id}", subject="보류",
         params={"doc_title": "문서 제목", "doc_id": "문서 ID"}, extractor="hold_targets")
    seen = []

    @nt.nt_extractor("AP-DLY")
    def hold_targets(base_date):
        seen.append(base_date)
        return [([(u.user_seq, "결재자"), (v.user_seq, "결재자")], {"ref_table": "ap_doc", "ref_seq": 1},
                 {"doc_title": "문서 A", "doc_id": "A"}, "A", None, "DOC:A"),
                ([(u.user_seq, "결재자")], None, {"doc_title": "문서 B", "doc_id": "B"}, "B")]  # 뒤의 둘은 생략 가능

    clock.set_frozen(datetime(2027, 1, 11, 8, 10))
    res, detail, processed, _ = _job_run(db, (run_seq := run_task_now("NT.DAILY")))
    assert seen == [date(2027, 1, 11)]
    got = items("AP-DLY")
    assert len(got) == 3 and {i.created_src for i in got} == {"NT.DAILY"} and {i.merge_key for i in got} == {"DOC:A", None}
    rows = mail_rows()
    assert sorted(m.item_count for m in rows) == [1, 2] and {m.job_run_seq for m in rows} == {run_seq}
    assert {code_name(i.mail_status) for i in got} == {"기록만"}
    # 다시 돌려도(같은 날) 같은 알림이 두 번 생기지 않는다(중복 키)
    run_task_now("NT.DAILY")
    assert len(items("AP-DLY")) == 3 and len(mail_rows()) == 2


def test_nt_daily_extractor_error_is_isolated_7_12(make_user, rule, db, items, monday):  # 추출 처리 하나가 실패해도 다른 규칙은 계속하고 실패는 실행 기록에 남는다
    u = make_user("a1")
    for cd in ("AP-BAD", "AP-OK"):
        rule(cd, name=cd, timing="일일", mail_group="일일 알림 메일", title="t", head="h", lines=[], link="/x", subject="s",
             params={})

    @nt.nt_extractor("AP-BAD")
    def bad(base_date):
        raise RuntimeError("추출 실패")

    @nt.nt_extractor("AP-OK")
    def ok(base_date):
        return [([(u.user_seq, "결재자")], None, {}, "K")]

    clock.set_frozen(datetime(2027, 1, 11, 8, 10))
    res, detail, processed, _ = _job_run(db, run_task_now("NT.DAILY"))
    assert res == "실패" and "AP-BAD" in detail and len(items("AP-OK")) == 1


def test_job_rows_exist_and_names_match_seed_4_7(db):  # 4.7: 작업명은 seed 표와 글자 그대로. 세 작업이 모두 처리를 가진다
    from plant_common.jobs import JOBS

    for name in ("NT.MAIL.SEND", "NT.REMIND", "NT.DAILY"):
        assert name in JOBS
        with db() as s:
            assert s.scalars(select(SyJob).where(SyJob.task_name == name)).one().owner_doc == "01"
