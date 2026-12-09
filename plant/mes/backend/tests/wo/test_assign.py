"""배정과 용접사 자격 검사(02 7.8절, 8.2절 반장 범위). 04 `joint_list`·`welder_check`는 가짜(시연: 송지호 GTAW 만료 → 차단)."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.wo import dispatch_services as ds
from mes.modules.wo.models import WoAssign, WoAssignCheck

from .helpers import (
    joints_fake, make_plan, make_wo, nt_items, principal, set_dispatched, user_seq_of, welder_fake, worker_of,
)

NOW = datetime(2027, 1, 12, 15, 31)


@pytest.fixture(autouse=True)
def frozen():
    with clock.freeze(NOW):
        yield


def _rework_wo(s, proc="P50", status="접수", crew="WC150-A", *, no="T0000000400", plan="T-PLAN-AS"):
    w = make_wo(s, make_plan(s, plan), no, proc, status, step_no=None, rework_step=10,
                work_kind=code("6011", "재작업", session=s))
    if crew:
        set_dispatched(s, w, crew, start=date(2027, 1, 21), end=date(2027, 1, 22), status=status)
    return w


def _checks(s, w):
    return list(s.scalars(select(WoAssignCheck).where(WoAssignCheck.wo_seq == w.wo_seq).order_by(WoAssignCheck.check_seq)))


def test_demo_song_blocked_park_allowed(db, monkeypatch):  # 02 7.8, 7.13 시연: 송지호 GTAW 만료 → 차단, 박서준 허용·대표
    joints_fake(monkeypatch)
    calls: list = []
    with db() as s:
        song, park = worker_of(s, "X250031"), worker_of(s, "190027")
    welder_fake(monkeypatch, {(song, "GTAW"): "만료", (park, "GTAW"): "유효"}, calls=calls)
    with db() as s:
        w = _rework_wo(s)
        u = principal(s, "170031")
        r = ds.wo_assign_add(w.wo_seq, song, "용접사", u, session=s)
        assert r["ok"] is False and r["result"] == "차단" and "배정할 수 없습니다" in r["message"]
        assert s.scalars(select(WoAssign).where(WoAssign.wo_seq == w.wo_seq)).first() is None
        c = _checks(s, w)[0]
        assert code_name(c.result) == "차단" and c.assign_seq is None and c.weld_process == "GTAW" and c.wps_no == "WPS-GT-012"
        assert c.wps_rev == "2" and c.joint_count == 1 and c.welder_result == "만료" and c.welder_result_end == "만료"
        assert (c.check_from, c.check_to) == (date(2027, 1, 21), date(2027, 1, 22)) and code_name(c.trigger) == "배정"
        assert calls[:2] == [(song, "GTAW", "WPS-GT-012", date(2027, 1, 21)), (song, "GTAW", "WPS-GT-012", date(2027, 1, 22))]
        rec = {i.recipient_user_seq for i in nt_items(s, "WO-ASSIGN-BLOCKED")}
        assert {u.user_seq, user_seq_of(s, "190027"), user_seq_of(s, "130027")} <= rec  # 배정한 사람, 반장, WELDENG
        r2 = ds.wo_assign_add(w.wo_seq, park, "용접사", u, session=s)
        assert r2["ok"] is True and r2["result"] == "허용"
        a = s.get(WoAssign, r2["assign_seq"])
        assert a.is_lead is True and code_name(a.assign_status) == "배정" and code_name(a.check_result) == "허용"
        assert _checks(s, w)[-1].assign_seq == a.assign_seq and a.last_check_seq == _checks(s, w)[-1].check_seq


def test_d1_is_today_when_plan_start_passed(db, monkeypatch):  # 02 7.8 d1 = max(오늘, 예정 시작), 예정이 비면 오늘
    joints_fake(monkeypatch)
    calls: list = []
    welder_fake(monkeypatch, calls=calls)
    with db() as s:
        w = _rework_wo(s, crew=None)
        ds.wo_assign_check(w.wo_seq, worker_of(s, "190027"), "용접사", session=s)
        assert {c[3] for c in calls} == {NOW.date()}
        w2 = make_wo(s, make_plan(s, "T-PLAN-AS2"), "T0000000401", "P50", "배분")
        set_dispatched(s, w2, start=date(2027, 1, 1), end=date(2027, 1, 30))
        calls.clear()
        ds.wo_assign_check(w2.wo_seq, worker_of(s, "190027"), "용접사", session=s)
        assert [c[3] for c in calls] == [NOW.date(), date(2027, 1, 30)]


@pytest.mark.parametrize("r1,r2,env,result", [
    ("유효", "만료", "1", "경고"), ("유효", "만료", "0", "허용"), ("만료임박", "만료임박", "1", "허용"),
    ("취소", "유효", "1", "차단"), ("자격없음", "자격없음", "1", "차단"), ("유효", "유효", "1", "허용"),
    ("만료임박", "만료", "1", "경고"), ("유효", "취소", "1", "허용"), ("유효", "자격없음", "1", "허용"),  # 경고는 d2 `만료`만
])
def test_judgement_table(db, monkeypatch, r1, r2, env, result):  # 02 7.8 결과 표, wo.qual_warn_in_period
    from mes.modules.sy.models import SyEnv

    joints_fake(monkeypatch)
    from mes.modules.wd import services as wd_s

    monkeypatch.setattr(wd_s, "welder_check", lambda wseq, p, wps=None, d=None, *, session=None: {
        "result": r1 if d == date(2027, 1, 21) else r2, "qual_no": None, "expire_date": date(2027, 1, 22),
        "last_used_date": None, "message": "m"})
    with db() as s:
        env_row = s.scalars(select(SyEnv).where(SyEnv.env_key == "wo.qual_warn_in_period")).one()
        env_row.env_value = env
        w = _rework_wo(s)
        chk = ds.wo_assign_check(w.wo_seq, worker_of(s, "190027"), "용접사", session=s)
        assert chk["subject"] and chk["result"] == result
        if result == "경고":
            assert "예정 기간 안 만료 2027-01-22" in chk["message"]
        if r1 == "만료임박" and result == "허용":
            assert "만료임박 2027-01-22" in chk["message"]


def test_worst_of_processes_and_no_joints(db, monkeypatch):  # 02 7.8 한 사람의 결과는 가장 나쁜 것, 이음 없음 → 경고
    joints_fake(monkeypatch, [{"wps_no": "WPS-GS-021", "wps_rev": "1", "weld_processes": ["GTAW", "SMAW"]},
                              {"wps_no": "WPS-GS-021", "wps_rev": "1", "weld_processes": ["GTAW", "SMAW"]}])
    with db() as s:
        lim = worker_of(s, "160022")
    welder_fake(monkeypatch, {(lim, "SMAW"): "만료"})
    with db() as s:
        w = _rework_wo(s)
        chk = ds.wo_assign_check(w.wo_seq, lim, "용접사", session=s)
        assert chk["result"] == "차단" and [(x["process"], x["joint_count"], x["result"]) for x in chk["lines"]] == [
            ("GTAW", 2, "허용"), ("SMAW", 2, "차단")]
    joints_fake(monkeypatch, [])
    with db() as s:
        w = _rework_wo(s, no="T0000000404", plan="T-PLAN-AS5")
        chk = ds.wo_assign_check(w.wo_seq, lim, "용접사", session=s)
        assert chk["result"] == "경고" and "이음 미등록" in chk["message"] and len(_checks(s, w)) == 1


def test_welder_check_not_implemented_is_warning(db, monkeypatch):  # 04 welder_check 미구현 → 조용히 허용하지 않고 경고
    joints_fake(monkeypatch)
    from mes.modules.wd import services as wd_s

    def not_impl(*a, **k):
        raise NotImplementedError

    monkeypatch.setattr(wd_s, "welder_check", not_impl)  # 04 welder_check가 NotImplementedError를 내는 경우
    with db() as s:
        w = _rework_wo(s)
        r = ds.wo_assign_add(w.wo_seq, worker_of(s, "190027"), "용접사", principal(s), session=s)
        assert r["ok"] is True and r["result"] == "경고" and "자격 검사 미구현(04)" in r["message"]
        assert _checks(s, w)[0].welder_result == "미구현"


def test_non_subject_roles_and_procs(db, monkeypatch, make_worker):  # 02 7.8 검사 대상: 용접 공정의 용접사만
    joints_fake(monkeypatch)
    welder_fake(monkeypatch, default="만료")
    wk = make_worker("TWO-AS1", plant="P1")
    with db() as s:
        w = _rework_wo(s)
        r = ds.wo_assign_add(w.wo_seq, wk, "작업자", principal(s), session=s)
        assert r["ok"] and r["result"] is None and r["from_other_crew"] is True  # 작업반 명단 밖
        nde = make_wo(s, make_plan(s, "T-PLAN-AS3"), "T0000000402", "P70", "배분")
        set_dispatched(s, nde, "WC170-A")
        r2 = ds.wo_assign_add(nde.wo_seq, wk, "용접사", principal(s), session=s)
        assert r2["ok"] and r2["result"] is None and _checks(s, nde) == []


def test_duplicate_status_and_release(db, monkeypatch, make_worker):  # 02 7.8: 같은 (사람, 역할) 중복 막음, 해제, 대표 넘김
    joints_fake(monkeypatch)
    welder_fake(monkeypatch)
    a1, a2 = make_worker("TWO-AS2", plant="P1"), make_worker("TWO-AS3", plant="P1")
    with db() as s:
        w, u = _rework_wo(s), principal(s)
        r1 = ds.wo_assign_add(w.wo_seq, a1, "작업자", u, session=s)
        r2 = ds.wo_assign_add(w.wo_seq, a2, "작업자", u, session=s)
        with pytest.raises(Invalid, match="이미"):
            ds.wo_assign_add(w.wo_seq, a1, "작업자", u, session=s)
        assert s.get(WoAssign, r1["assign_seq"]).is_lead and not s.get(WoAssign, r2["assign_seq"]).is_lead
        ds.wo_assign_release(r1["assign_seq"], "다른 일", u, session=s)
        x1, x2 = s.get(WoAssign, r1["assign_seq"]), s.get(WoAssign, r2["assign_seq"])
        assert code_name(x1.assign_status) == "해제" and x1.release_reason == "다른 일" and x2.is_lead is True
        assert ds.wo_assign_add(w.wo_seq, a1, "작업자", u, session=s)["ok"]  # 해제된 행은 중복이 아니다
        set_dispatched(s, w, status="완료", start=date(2027, 1, 21), end=date(2027, 1, 22))
        with pytest.raises(Conflict):
            ds.wo_assign_add(w.wo_seq, a2, "보조", u, session=s)


def test_recheck_expired_and_recovered(db, monkeypatch):  # 02 7.8 이미 있는 배정: 차단 → 자격만료, 돌아오면 배정
    joints_fake(monkeypatch)
    state = {"r": "유효"}
    from mes.modules.wd import services as wd_s

    monkeypatch.setattr(wd_s, "welder_check", lambda *a, session=None, **k: {
        "result": state["r"], "qual_no": None, "expire_date": None, "last_used_date": None, "message": state["r"]})
    with db() as s:
        w, u = _rework_wo(s), principal(s)
        aseq = ds.wo_assign_add(w.wo_seq, worker_of(s, "190027"), "용접사", u, session=s)["assign_seq"]
        state["r"] = "만료"
        r = ds.wo_assign_recheck(w.wo_seq, user=u, session=s)
        assert r == {"checked": 1, "blocked": 1, "warned": 0, "recovered": 0}
        assert code_name(s.get(WoAssign, aseq).assign_status) == "자격만료"
        state["r"] = "유효"
        assert ds.wo_assign_recheck(w.wo_seq, user=u, session=s)["recovered"] == 1
        assert code_name(s.get(WoAssign, aseq).assign_status) == "배정"


def test_foreman_scope(db, monkeypatch, make_worker):  # 02 8.2 WO.ASSIGN: 반장은 자기가 반장인 작업반의 작업지시만
    joints_fake(monkeypatch)
    welder_fake(monkeypatch)
    wk = make_worker("TWO-AS4", plant="P1")
    with db() as s:
        mine = _rework_wo(s)
        other = make_wo(s, make_plan(s, "T-PLAN-AS4"), "T0000000403", "P50", "배분")
        set_dispatched(s, other, "WC151-A")
        park = principal(s, "190027")
        assert ds.wo_assign_add(mine.wo_seq, wk, "작업자", park, session=s)["ok"]
        with pytest.raises(Forbidden):
            ds.wo_assign_add(other.wo_seq, wk, "작업자", park, session=s)
        assert ds.crew_scope(principal(s, "170031"), session=s) is None
