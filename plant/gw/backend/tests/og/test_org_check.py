"""01 4.2·4.7·7.5 예약 작업 `SY.ORG.CHECK`(매일 05:00): 묶음마다 마지막 수신이 `og.missing_hours`(26시간)를 넘으면 `IF-ORG-MISSING`."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.jobs import run_task_now

from gw.modules.nt.models import NtItem, NtRule
from gw.modules.sy.models import SyJob, SyJobRun
from gw.modules.sy.services import env_set

from tests.ifhelp import signed_post


def _receive_all(client, row_bu, row_dept, row_emp):
    for bundle, row in (("biz-units", row_bu("TB9")), ("depts", row_dept("TD9", bu="TB9")),
                        ("employees", row_emp("T9100", dept="D310"))):
        assert signed_post(client, f"/gw/org/{bundle}", {"bundle": bundle, "batch_kind": "매일", "rows": [row]}).status_code == 200


def _run(db, hours: float):
    with clock.freeze(clock.now() + timedelta(hours=hours)):
        seq = run_task_now("SY.ORG.CHECK")
    with db() as s:
        r = s.get(SyJobRun, seq)
        return code_name(r.gw_result), r.warn_count, r.gw_detail


def _alerts(db, user_seq):
    with db() as s:
        rule = s.scalars(select(NtRule).where(NtRule.rule_cd == "IF-ORG-MISSING")).one()
        return [i.card_json for i in s.scalars(select(NtItem).where(NtItem.rule_seq == rule.rule_seq,
                                                                    NtItem.recipient_user_seq == user_seq))]


def test_job_registered_with_seed_name_4_7(db):  # 4.7: 작업명은 seed 표와 글자 그대로. 매일 05:00
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "SY.ORG.CHECK")).one()
        assert j.job_name == "조직 미수신 점검"


def test_never_received_alerts_each_bundle_7_5(db, make_user):  # 받은 적 없음: 묶음마다 IF-ORG-MISSING을 시스템관리자에게
    u = make_user("sysadm1", ["SYSADMIN"])
    result, warns, detail = _run(db, 0)
    assert (result, warns) == ("경고", 3) and "받은 적 없음" in detail
    cards = _alerts(db, u.user_seq)
    assert len(cards) == 3 and all("처음부터" in c for c in cards) and any("사원" in c for c in cards)


def test_stale_receipt_alerts_7_5(client, db, row_bu, row_dept, row_emp, make_user):  # 오래됨: 26시간을 넘으면 낸다
    u = make_user("sysadm1", ["SYSADMIN"])
    _receive_all(client, row_bu, row_dept, row_emp)
    result, warns, _ = _run(db, 27)
    assert (result, warns) == ("경고", 3)
    cards = _alerts(db, u.user_seq)
    assert len(cards) == 3
    assert all("오지 않았습니다" in c for c in cards)


def test_recent_receipt_is_normal_7_5(client, db, row_bu, row_dept, row_emp, make_user):  # 정상: 26시간 안이면 알리지 않는다
    u = make_user("sysadm1", ["SYSADMIN"])
    _receive_all(client, row_bu, row_dept, row_emp)
    result, warns, detail = _run(db, 25)
    assert (result, warns) == ("성공", 0) and "정상" in detail
    assert _alerts(db, u.user_seq) == []


def test_only_missing_bundle_alerts_7_5(client, db, row_bu, row_dept, make_user):  # 한 묶음만 안 왔으면 그 묶음만
    u = make_user("sysadm1", ["SYSADMIN"])
    signed_post(client, "/gw/org/biz-units", {"rows": [row_bu("TB9")]})
    signed_post(client, "/gw/org/depts", {"rows": [row_dept("TD9", bu="TB9")]})
    result, warns, detail = _run(db, 1)
    assert warns == 1 and "사원(받은 적 없음)" in detail
    assert len(_alerts(db, u.user_seq)) == 1


def test_threshold_follows_env_7_5(client, db, row_bu, row_dept, row_emp, make_user):  # og.missing_hours를 바꾸면 기준이 바뀐다
    u = make_user("sysadm1", ["SYSADMIN"])
    _receive_all(client, row_bu, row_dept, row_emp)
    with db() as s:
        env_set("og.missing_hours", "12")
    assert _run(db, 13)[1] == 3
    assert len(_alerts(db, u.user_seq)) == 3


def test_rejected_requests_do_not_count_as_receipt_7_5(client, db, row_dept):  # 서명이 틀려 거절된 요청은 수신으로 보지 않는다
    signed_post(client, "/gw/org/depts", {"rows": [row_dept("TD9")]}, key="wrong-key-0123456789abcdef0123456789abcdef")
    assert _run(db, 0)[1] == 3


def test_daily_alert_once_per_day_7_5(db, make_user):  # 같은 날 두 번 돌아도 알림은 묶음마다 한 장(dedup)
    u = make_user("sysadm1", ["SYSADMIN"])
    _run(db, 0)
    _run(db, 0)
    assert len(_alerts(db, u.user_seq)) == 3
