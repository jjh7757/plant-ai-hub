"""03 7.15 알림 규칙의 대상 추출(일일·주간)과 5.10 메일 양식 M1·M2. 기준일을 고정(`clock.freeze`)해 대상·수신자·`dedup_key`·`merge_key`를 본다.

기준일 2027-01-18(월요일). B = `4.5.2` 조립(계획 01-04 ~ 01-17, 실적 시작 없음) → 착수지연 14일. A = `4.5.3` 용접(40%, 실적 시작 12-21).
"""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.pj.models import PjProject, WbTask
from pms.modules.sy.models import NtItem, NtMail, NtRule
from pms.modules.sy.nt_mail import NtStats, find_extractor, run_daily, run_extractors
from pms.modules.sy.notify import EXTRACTORS
from pms.modules.wk import catchup, overrun
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkCatchupAction, WkOverrun, WkProjectDelay
from tests.pj.pjkit import assign, mk

from .cukit import REG_AT, items, make_world, task

BASE = date(2027, 1, 18)
AT = datetime(2027, 1, 18, 9, 0)


@pytest.fixture()
def world(db, make_user, monkeypatch):
    w = make_world(db, make_user, monkeypatch, "WKEX")
    with clock.freeze(AT), db() as s:
        wk.wk_rejudge(s, pjt_seq=w.pjt)
    return w


def extract(s, base=BASE, weekly=False):
    stats = NtStats()
    run_extractors(s, base, weekly=weekly, stats=stats)
    return stats


def cnt(s, rule_cd, user=None):
    return len(items(s, rule_cd, user))


# ---------------------------------------------------------------- 등록 (7.15)


def test_7_15_extractors_registered_under_the_seed_extractor_names(db):
    """# 03 7.15 일일 규칙 다섯(1차)의 대상 추출은 규칙의 `extractor` 칸 이름으로 등록되어 있고, 2차 규칙(`WK-MILESTONE`·`WK-WEEKLY-REPORT`)은 만들지 않는다."""
    with db() as s:
        rules = {r.rule_cd: r for r in s.scalars(select(NtRule).where(NtRule.rule_cd.like("WK-%")))}
        for rc, name in (("WK-DELAY-DAILY", "wk_delay_targets"), ("WK-PLAN-WEEK", "wk_plan_targets"), ("WK-PJT-DELAY", "wk_pjt_delay_targets"),
                         ("WK-OVERRUN-UNCONF", "wk_overrun_unconf_targets"), ("WK-CATCHUP-ACTION", "wk_catchup_action_targets")):
            assert rules[rc].extractor == name and name in EXTRACTORS and find_extractor(rules[rc]) is EXTRACTORS[name], rc
        for rc in ("WK-MILESTONE", "WK-WEEKLY-REPORT"):
            assert rules[rc].use_yn is False and find_extractor(rules[rc]) is None
        assert {"wk_milestone_targets", "wk_weekly_targets"}.isdisjoint(EXTRACTORS)


# ---------------------------------------------------------------- WK-DELAY-DAILY (M1)


def test_7_15_delay_daily_targets_assignees_of_delayed_leaves(db, world):
    """# 03 7.15 `WK-DELAY-DAILY`: 상태 지연인 말단의 담당자(개인별). 중복 키 `task_key`, 합치기 키 `TASK:{task_key}`(04 이슈 알림과 한 줄로). 줄 틀은 M1 문장."""
    w = world
    with clock.freeze(AT), db() as s:
        extract(s)
        got = items(s, "WK-DELAY-DAILY")
        b = task(s, w.b)
        assert [(i.recipient_seq, i.dedup_key, i.merge_key, i.task_key, i.pjt_seq, i.base_date) for i in got] == [(w.mem, b.task_key, f"TASK:{b.task_key}", b.task_key, w.pjt, BASE)]
        assert got[0].message == "[WKEX-001] 시험 WKEX-001 · 고압 모듈 조립 (헤더 취부)이 착수 14일 지연 중"  # 03 5.10 M1 줄 틀
        assert got[0].link_url == f"/projects/{w.pjt}/tasks?task={b.task_key}" and code_name(got[0].importance_cd) == "높음"
        assert code_name(got[0].mail_status_cd) == "대기" and got[0].screen_yn is True


def test_7_15_delay_daily_params_match_the_m1_table_columns(db, world):
    """# 03 5.10 M1 표 블록 열: 프로젝트 코드 · 프로젝트 명 · 작업 · 계획 시작일 · 계획 완료일 · 진행률 · 지연 구분 · 지연일수 · Over-run. `params`의 키가 `block_tpl`의 행 키와 맞는다."""
    import json

    w = world
    with clock.freeze(AT), db() as s:
        o = overrun.register(s, task_seq=w.b, user_seq=w.mem, days=5, cause="자재 입고 지연", cause_text="x")
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        extract(s)
        i = items(s, "WK-DELAY-DAILY")[0]
        params = json.loads(i.params)
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "WK-DELAY-DAILY")).one()
        spec = json.loads(rule.block_tpl)["blocks"][0]
        assert [c[0] for c in spec["columns"]] == ["프로젝트 코드", "프로젝트 명", "작업", "계획 시작일", "계획 완료일", "진행률", "지연 구분", "지연일수", "Over-run"]
        assert all(c[1] in params for c in spec["columns"])
        assert (params["plan_from"], params["plan_to"], params["rate"], params["delay_type"], params["delay_days"]) == ("2027-01-04", "2027-01-17", "0%", "착수지연", 14)
        assert params["overrun_text"] == "+5일 (01-22)"
        assert o.overrun_days == 5


def test_7_15_delay_daily_skips_gates_hold_and_nobody_assigned(db, world):
    """# 03 7.15 게이트 작업 제외. 홀드 프로젝트는 알림 대상에서 뺀다(7.16)."""
    w = world
    with clock.freeze(AT), db() as s:
        w.fx.gates.add(w.b)
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        extract(s)
        assert cnt(s, "WK-DELAY-DAILY") == 0
        w.fx.gates.clear()
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        s.get(PjProject, w.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
        extract(s)
        assert cnt(s, "WK-DELAY-DAILY") == 0


def test_7_15_delay_daily_one_item_per_assignee_and_rerun_is_idempotent(db, world):
    """# 03 7.15 지연 작업의 담당자마다 한 건. 같은 기준일에 두 번 돌려도 중복이 없고(`dedup_key`), 다음 날은 새로 쌓인다(일일)."""
    w = world
    with clock.freeze(AT), db() as s:
        assign(s, task(s, w.b), w.other, 50, False)
        extract(s)
        assert sorted(i.recipient_seq for i in items(s, "WK-DELAY-DAILY")) == sorted([w.mem, w.other])
        extract(s)
        assert cnt(s, "WK-DELAY-DAILY") == 2
        wk.wk_rejudge(s, pjt_seq=w.pjt, )  # 같은 날 판정
        extract(s, BASE)
        assert cnt(s, "WK-DELAY-DAILY") == 2
    with clock.freeze(datetime(2027, 1, 19, 9, 0)), db() as s:
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        extract(s, date(2027, 1, 19))
        assert cnt(s, "WK-DELAY-DAILY") == 4


def test_7_15_delay_merge_key_folds_with_04_issue_alert_in_one_mail_line(db, world):
    """# 03 7.15 합치기 키 `TASK:{task_key}`: 같은 키의 다른 규칙 알림(04 이슈)과 메일에서 한 줄로 합쳐진다(01 7.8절)."""
    from pms.modules.sy.nt_mail import make_lines
    from pms.modules.sy.models import SyUser

    w = world
    with clock.freeze(AT), db() as s:
        extract(s)
        delay = items(s, "WK-DELAY-DAILY")[0]
        other_rule = s.scalars(select(NtRule).where(NtRule.rule_cd != "WK-DELAY-DAILY", NtRule.timing_cd == code("1101", "일일", session=s))).first()
        twin = NtItem(rule_seq=other_rule.rule_seq, recipient_seq=w.mem, base_date=BASE, dedup_key="issue-1", merge_key=delay.merge_key, pjt_seq=w.pjt,
                      ref_table="is_issue", ref_seq=1, task_key=delay.task_key, sec_grade_cd=delay.sec_grade_cd, importance_cd=delay.importance_cd,
                      message="이슈", params="{}", link_url="/x", screen_yn=True, mail_status_cd=delay.mail_status_cd, is_test=False, created_src="t")
        s.add(twin)
        s.flush()
        lines = make_lines(s, s.get(SyUser, w.mem), [(delay, s.get(NtRule, delay.rule_seq)), (twin, other_rule)])
        assert len(lines) == 1 and len(lines[0].items) == 2


# ---------------------------------------------------------------- 메일 본문 (M1·M2)


def test_5_10_m1_and_m2_appear_as_sections_of_the_daily_mail(db, world):
    """# 03 5.10 일일 알림 메일: 절 `지연 작업 알림`(M1 표 블록)과 월요일의 절 `금주/차주 예정 작업`(M2 표 블록 `금주 작업`·`차주 작업`)."""
    w = world
    with clock.freeze(AT), db() as s:
        x = mk(s, w.pjt, "헤더 연결부 용접", task(s, w.mod), frm=date(2027, 1, 20), to=date(2027, 1, 27))
        assign(s, x, w.mem)
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        stats = run_daily(s, BASE)
        mail = s.scalars(select(NtMail).where(NtMail.recipient_seq == w.mem, NtMail.base_date == BASE)).one()
        text = mail.body_html
        assert "■ 지연 작업 알림" in text and "■ 금주/차주 예정 작업" in text
        assert "[WKEX-001] 시험 WKEX-001 · 고압 모듈 조립 (헤더 취부)이 착수 14일 지연 중" in text
        assert "프로젝트 코드 | 프로젝트 명 | 작업 | 계획 시작일 | 계획 완료일 | 진행률 | 지연 구분 | 지연일수 | Over-run" in text
        assert "WKEX-001 | 시험 WKEX-001 | 고압 모듈 조립 (헤더 취부) | 2027-01-04 | 2027-01-17 | 0% | 착수지연 | 14 |" in text
        assert "▸ 금주 작업" in text and "▸ 차주 작업" in text and "프로젝트 이름 | 작업 이름 | 시작일 | 종료일 | 진행률 | 승인자" in text
        assert "시험 WKEX-001 | 헤더 연결부 용접 | 2027-01-20 | 2027-01-27 | 0% | 김도윤" in text
        assert stats is not None


# ---------------------------------------------------------------- WK-PLAN-WEEK (M2)


def test_7_15_plan_week_only_on_monday_this_and_next_week(db, world):
    """# 03 7.15 `WK-PLAN-WEEK`: 월요일만 대상이 나온다. 금주·차주에 계획 시작 또는 완료가 있는 미완료 말단의 담당자. 중복 키 `task_key`."""
    w = world
    with clock.freeze(AT), db() as s:
        x = mk(s, w.pjt, "금주·차주 걸침", task(s, w.mod), frm=date(2027, 1, 20), to=date(2027, 1, 27))
        y = mk(s, w.pjt, "차주만", task(s, w.mod), frm=date(2027, 1, 26), to=date(2027, 1, 29))
        z = mk(s, w.pjt, "이미 끝난 것", task(s, w.mod), frm=date(2027, 1, 18), to=date(2027, 1, 19), rate=100, act=(date(2027, 1, 18), date(2027, 1, 18)))
        far = mk(s, w.pjt, "먼 것", task(s, w.mod), frm=date(2027, 2, 8), to=date(2027, 2, 9))
        for t in (x, y, z, far):
            assign(s, t, w.mem)
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        extract(s, BASE, weekly=True)
        got = {i.task_key: i for i in items(s, "WK-PLAN-WEEK")}
        assert set(got) == {x.task_key, y.task_key} and all(i.recipient_seq == w.mem and i.dedup_key == i.task_key and i.merge_key is None for i in got.values())
        import json

        px, py = json.loads(got[x.task_key].params), json.loads(got[y.task_key].params)
        assert px["week_text"] == "금주·차주" and len(px["this_week"]) == 1 and len(px["next_week"]) == 1
        assert py["week_text"] == "차주" and "this_week" not in py and py["next_week"][0]["approver_name"] == "김도윤"
        assert code_name(got[x.task_key].mail_status_cd) == "대기" and got[x.task_key].screen_yn is False  # 규칙은 메일만


def test_7_15_plan_week_gives_nothing_on_other_weekdays(db, world):
    """# 03 7.15 월요일이 아니면 대상이 없다."""
    w = world
    with clock.freeze(datetime(2027, 1, 19, 9, 0)), db() as s:
        x = mk(s, w.pjt, "화요일에도 없다", task(s, w.mod), frm=date(2027, 1, 20), to=date(2027, 1, 21))
        assign(s, x, w.mem)
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        extract(s, date(2027, 1, 19))
        assert cnt(s, "WK-PLAN-WEEK") == 0


# ---------------------------------------------------------------- WK-PJT-DELAY


def test_7_15_pjt_delay_pm_mail_and_screen_pmo_screen_only(db, world):
    """# 03 7.15·7.8 `WK-PJT-DELAY`(필수): 그날 `to_delay_yn`인 프로젝트. PM은 메일·화면, PMO는 화면만. 중복 키 `pjt_seq`. 지연이 이어지는 동안(`to_delay_yn` 0)은 다시 보내지 않는다."""
    w = world
    with clock.freeze(AT), db() as s:
        r = s.get(WkProjectDelay, (w.pjt, BASE))  # 세계를 만들 때 한 판정이 쓴 그날 줄을 고쳐 쓴다
        r.baseline_no, r.base_plan_rate, r.rate, r.gap, r.gap_threshold, r.judge_cd, r.to_delay_yn = "BL00", 58, 47.5, 10.5, 10, code("3120", "지연", session=s), True
        s.flush()
        extract(s)
        pm_i, pmo_i = items(s, "WK-PJT-DELAY", w.pm), items(s, "WK-PJT-DELAY", w.pmo)
        assert len(pm_i) == len(pmo_i) == 1 and pm_i[0].dedup_key == str(w.pjt)
        assert code_name(pm_i[0].mail_status_cd) == "대기" and code_name(pmo_i[0].mail_status_cd) == "메일없음" and pmo_i[0].screen_yn is True
        assert "10.5%p 지연" in pm_i[0].message and "계획 58.0% · 실적 47.5%" in pm_i[0].message
        extract(s)
        assert cnt(s, "WK-PJT-DELAY") == 2  # 같은 기준일 재실행은 겹치지 않는다
        r = s.get(WkProjectDelay, (w.pjt, BASE))
        r.to_delay_yn = False
    with clock.freeze(datetime(2027, 1, 19, 9, 0)), db() as s:
        s.add(WkProjectDelay(pjt_seq=w.pjt, base_date=date(2027, 1, 19), judge_cd=code("3120", "지연", session=s), to_delay_yn=False))
        s.flush()
        extract(s, date(2027, 1, 19))
        assert cnt(s, "WK-PJT-DELAY") == 2


def test_7_15_pjt_delay_skips_held_projects_and_is_mandatory(db, world):
    """# 03 7.15 홀드 프로젝트는 대상에서 뺀다. 이 규칙은 끌 수 없다(필수)."""
    w = world
    with clock.freeze(AT), db() as s:
        s.get(WkProjectDelay, (w.pjt, BASE)).to_delay_yn = True
        s.get(PjProject, w.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
        s.flush()
        extract(s)
        assert cnt(s, "WK-PJT-DELAY") == 0
        r = s.scalars(select(NtRule).where(NtRule.rule_cd == "WK-PJT-DELAY")).one()
        assert r.mandatory_yn is True and r.optout_yn is False and code_name(r.timing_cd) == "일일"


# ---------------------------------------------------------------- WK-OVERRUN-UNCONF


def test_7_15_overrun_unconf_after_three_days_once_only(db, world):
    """# 03 7.15·5.8 `WK-OVERRUN-UNCONF`: 2주 알림 뒤 `wk.overrun_unconfirmed_days`(3)일이 지나도 확인하지 않은 Over-run을 PM에게 한 번만. 중복 키 `overrun_seq`."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = overrun.register(s, task_seq=w.a, user_seq=w.mem, days=21, cause="자재 입고 지연", cause_text="x")
        small = overrun.register(s, task_seq=w.b, user_seq=w.mem, days=5, cause="자재 입고 지연", cause_text="x")  # 14일 미만: 알림 없음
        oid, sid = o.overrun_seq, small.overrun_seq
    for day, want in ((date(2027, 1, 14), 0), (date(2027, 1, 15), 1), (date(2027, 1, 15), 1), (date(2027, 1, 16), 1), (date(2027, 1, 20), 1)):
        with clock.freeze(datetime(day.year, day.month, day.day, 9, 0)), db() as s:
            extract(s, day)
            got = items(s, "WK-OVERRUN-UNCONF")
            assert len(got) == want, day
    with db() as s:
        i = items(s, "WK-OVERRUN-UNCONF", w.pm)[0]
        assert i.dedup_key == str(oid) and i.base_date == date(2027, 1, 15) and s.get(WkOverrun, oid).realert_on == date(2027, 1, 15)
        assert "Over-run +21일이 3일째 확인되지 않았습니다" in i.message and sid != oid


def test_7_15_overrun_unconf_skips_confirmed_and_catchup_held(db, world):
    """# 03 7.15 확인했거나(확인) Catch-Up에 든(만회계획) Over-run은 대상이 아니다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = overrun.register(s, task_seq=w.a, user_seq=w.mem, days=21, cause="자재 입고 지연", cause_text="x")
        overrun.confirm(s, overrun_seq=o.overrun_seq, user_seq=w.pm)
    with clock.freeze(datetime(2027, 1, 20, 9, 0)), db() as s:
        extract(s, date(2027, 1, 20))
        assert cnt(s, "WK-OVERRUN-UNCONF") == 0


# ---------------------------------------------------------------- WK-CATCHUP-ACTION


def test_7_15_catchup_action_overdue_owner_and_pm_every_day(db, world):
    """# 03 7.11·7.15 `WK-CATCHUP-ACTION`: 기한이 지나도 완료·취소가 아닌 조치를 매일 담당자와 PM에게. 중복 키 `catchup_seq:serl`. `overdue_alerted_on`에 그날을 남긴다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = catchup.create(s, pjt_seq=w.pjt, user_seq=w.pm, title="만회", head={"method_cd": "인력·교대 추가"},
                           tasks=[{"task_seq": w.a, "new_from": date(2026, 12, 21), "new_to": date(2027, 2, 25)}],
                           actions=[{"action_text": "용접 2교대 편성", "owner_seq": w.other, "due_date": date(2027, 1, 15)},
                                    {"action_text": "가공품 분할 납품 요청", "owner_seq": w.mem, "due_date": date(2027, 1, 15), "status_cd": "완료"},
                                    {"action_text": "RT 재검사 배정", "owner_seq": w.mem, "due_date": date(2027, 1, 25)}])
        cid = c.catchup_seq
    with clock.freeze(AT), db() as s:
        extract(s)
        got = items(s, "WK-CATCHUP-ACTION")
        assert sorted(i.recipient_seq for i in got) == sorted([w.other, w.pm]) and {i.dedup_key for i in got} == {f"{cid}:1"}
        assert "CU-001" in got[0].message and "용접 2교대 편성" in got[0].message and "3일 지났습니다" in got[0].message
        assert s.get(WkCatchupAction, (cid, 1)).overdue_alerted_on == BASE and s.get(WkCatchupAction, (cid, 2)).overdue_alerted_on is None
        extract(s)
        assert cnt(s, "WK-CATCHUP-ACTION") == 2
    with clock.freeze(datetime(2027, 1, 19, 9, 0)), db() as s:
        extract(s, date(2027, 1, 19))
        assert cnt(s, "WK-CATCHUP-ACTION") == 4  # 다음 날 또 알린다
        catchup.set_action_status(s, catchup_seq=cid, serl=1, user_seq=w.other, status="완료")
        extract(s, date(2027, 1, 20))
        assert cnt(s, "WK-CATCHUP-ACTION") == 4  # 완료하면 멈춘다
        assert code_name(s.get(WkCatchupAction, (cid, 1)).status_cd) == "완료"


def test_7_15_catchup_action_skips_cancelled_plans(db, world):
    """# 03 7.15 취소된 Catch-Up Plan의 조치는 알리지 않는다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = catchup.create(s, pjt_seq=w.pjt, user_seq=w.pm, title="만회", actions=[{"action_text": "x", "owner_seq": w.other, "due_date": date(2027, 1, 15)}])
        catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="접음")
    with clock.freeze(AT), db() as s:
        extract(s)
        assert cnt(s, "WK-CATCHUP-ACTION") == 0
