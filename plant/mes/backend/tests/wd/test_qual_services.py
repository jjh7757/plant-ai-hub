"""용접사·WPQ·연속성 판정 처리(04 7.3·7.4·7.6절, 개요 4.6절): 만료일 계산, 프로세스별 독립, 사슬, 범위 대조, 등록·취소·해제·재시험."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.sy.models import SyEnv
from mes.modules.wd import qual_services as qs
from mes.modules.wd.models import WdQualHist, WdQualState, WdWelder, WdWelderLog, WdWpq

from ..md.docs_util import principal
from .helpers import add_log, add_wpq, make_welder, qual_file


@pytest.fixture()
def scene(db, make_worker):
    wk = make_worker("TQ-S1", plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-S1")
        return {"worker": wk, "welder": w.welder_seq}


def judge(s, welder, proc, d):
    return qs.qual_judge(welder, proc, d, session=s)


def test_add_months_month_end():  # 04 7.4: 같은 날짜, 없으면 그 달 말일(2026-08-31 + 6개월 = 2027-02-28)
    assert qs.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert qs.add_months(date(2026, 7, 8), 6) == date(2027, 1, 8)
    assert qs.add_months(date(2027, 8, 31), 6) == date(2028, 2, 29)


def test_expiry_is_start_plus_six_months_and_day_of_is_expired(db, scene):  # 04 7.4 2·5, 개요 4.6: 만료일 당일부터 만료
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        assert judge(s, w.welder_seq, "GTAW", date(2026, 7, 8))["state"] == "유효"
        j = judge(s, w.welder_seq, "GTAW", date(2027, 1, 7))
        assert j["state"] == "만료임박" and j["expire_date"] == date(2027, 1, 8)
        assert judge(s, w.welder_seq, "GTAW", date(2027, 1, 8))["state"] == "만료"
        assert judge(s, w.welder_seq, "GTAW", date(2027, 2, 1))["last_used_date"] == date(2026, 7, 8)


def test_warn_window_30_days(db, scene):  # 04 4.3: 만료일 − 오늘 ≤ 30일이면 만료임박, 31일이면 유효
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "SMAW", date(2026, 7, 8))
        assert judge(s, w.welder_seq, "SMAW", date(2026, 12, 8))["state"] == "유효"
        assert judge(s, w.welder_seq, "SMAW", date(2026, 12, 9))["state"] == "만료임박"


def test_settings_drive_period(db, scene):  # 04 3.2·7.4: 기간·임박 일수는 설정값(코드에 박지 않는다)
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        s.scalars(select(SyEnv).where(SyEnv.env_key == "wd.continuity_months")).one().env_value = "12"
        s.scalars(select(SyEnv).where(SyEnv.env_key == "wd.qual_warn_days")).one().env_value = "10"
        s.flush()
        j = judge(s, w.welder_seq, "GTAW", date(2027, 1, 8))
        assert j["state"] == "유효" and j["expire_date"] == date(2027, 7, 8)
        assert judge(s, w.welder_seq, "GTAW", date(2027, 6, 28))["state"] == "만료임박"


def test_processes_are_independent(db, scene):  # 04 4.3: 자격 상태는 용접사 × 프로세스. 한 프로세스의 사용이 다른 프로세스를 잇지 않는다
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        add_wpq(s, w, "SMAW", date(2026, 7, 8))
        add_log(s, w, "SMAW", date(2026, 12, 22))
        d = date(2027, 1, 8)
        assert judge(s, w.welder_seq, "GTAW", d)["state"] == "만료"
        j = judge(s, w.welder_seq, "SMAW", d)
        assert j["state"] == "유효" and j["expire_date"] == date(2027, 6, 22) and j["last_used_src"] == code("4506", "용접기록")


def test_no_wpq_and_failed_wpq_are_no_qual(db, scene):  # 04 7.4 1: WPQ가 없거나 모두 불합격 → 자격없음
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        assert judge(s, w.welder_seq, "FCAW", date(2027, 1, 1))["state"] == "자격없음"
        add_wpq(s, w, "FCAW", date(2026, 7, 8), status="불합격")
        j = judge(s, w.welder_seq, "FCAW", date(2027, 1, 1))
        assert j["state"] == "자격없음" and j["gov_wpq_no"] is None


def test_chain_extends_expiry_and_gap_breaks_it(db, scene):  # 04 7.4 3: 만료일 전의 사용은 사슬을 잇고, 만료일 이후의 사용은 잇지 못한다
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 1, 10))
        add_log(s, w, "GTAW", date(2026, 6, 1))  # 만료일 2026-07-10 이전 → 만료일 2026-12-01
        add_log(s, w, "GTAW", date(2026, 11, 30))  # 2026-12-01 이전 → 2027-05-30
        add_log(s, w, "GTAW", date(2027, 6, 1))  # 만료일 2027-05-30 이후 → 사슬이 아니다
        j = judge(s, w.welder_seq, "GTAW", date(2027, 6, 15))
        assert j["expire_date"] == date(2027, 5, 30) and j["last_used_date"] == date(2026, 11, 30) and j["state"] == "만료"
        j2 = judge(s, w.welder_seq, "GTAW", date(2026, 8, 1))  # 그날까지의 기록만 본다
        assert j2["expire_date"] == date(2026, 12, 1) and j2["state"] == "유효"


def test_pending_rejected_and_corrected_logs_are_ignored(db, scene):  # 04 7.5·5.14: 승인 전·반려·정정된 기록은 판정에 들어가지 않는다
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        add_log(s, w, "GTAW", date(2026, 12, 1), src="수동기록", approval="대기")
        add_log(s, w, "GTAW", date(2026, 12, 2), src="수동기록", approval="반려")
        add_log(s, w, "GTAW", date(2026, 12, 3), is_corrected=True, correct_reason="오입력")
        assert judge(s, w.welder_seq, "GTAW", date(2027, 1, 9))["expire_date"] == date(2027, 1, 8)


def test_wpq_match_ranges(db, scene):  # 04 7.3: 두께·외경·자세·F번호·백킹. 비운 범위는 제한 없음, P번호는 대조하지 않음
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        p = add_wpq(s, w, "GTAW", date(2026, 7, 8), thk_max="8.0", od_min="25", rng_f="6", rng_pos="1G,5G", rng_backing="없음")
        ok = {"thk_mm": "8.0", "od_mm": "30", "position": "5g", "f_no": "6", "backing": "없음"}
        assert qs.wpq_match(p, ok)["ok"]
        assert qs.wpq_match(p, {})["ok"]
        codes = lambda c: [f["code"] for f in qs.wpq_match(p, {**ok, **c})["fails"]]  # noqa: E731
        assert codes({"thk_mm": "8.1"}) == ["WD_QUAL_THK"] and codes({"od_mm": "20"}) == ["WD_QUAL_OD"]
        assert codes({"position": "2G"}) == ["WD_QUAL_POSITION"] and codes({"f_no": "4"}) == ["WD_QUAL_FNO"]
        assert codes({"backing": "있음"}) == ["WD_QUAL_BACKING"]
        p.rng_thk_max_mm = p.rng_od_min_mm = p.rng_backing = None
        p.rng_positions = p.rng_f_nos = ""
        assert qs.wpq_match(p, {"thk_mm": "99", "od_mm": "1", "backing": "x"})["ok"]  # 두께·외경·백킹의 빈 범위 = 제한 없음
        # 자세·F번호는 빈 범위 = 범위 밖(7.3절)
        assert [f["code"] for f in qs.wpq_match(p, {"position": "9G", "f_no": "9"})["fails"]] == ["WD_QUAL_POSITION", "WD_QUAL_FNO"]
        assert qs.wpq_covers(scene["worker"], "GTAW", {"thk_mm": "99"}, date(2026, 8, 1), session=s).wpq_seq == p.wpq_seq


def test_register_welder_stamp_unique(db, scene, make_worker, make_user):  # 04 5.12: 스탬프 중복 불가, 작업자는 한 번만
    other = make_worker("TQ-S2", plant="P1")
    with db() as s:
        u = principal(make_user("tq_edit", groups=["WELDENG"], plant="P1"))
        w = qs.welder_register({"worker_seq": other, "stamp_no": "T-S9"}, u, session=s)
        assert code_name(w.status) == "사용" and w.registered_at == clock.today()
        with pytest.raises(Invalid):
            qs.welder_register({"worker_seq": other, "stamp_no": "T-S10"}, u, session=s)  # 이미 등록
        third = make_worker("TQ-S3", plant="P1")
        with pytest.raises(Invalid):
            qs.welder_register({"worker_seq": third, "stamp_no": "T-S9"}, u, session=s)
        qs.welder_set_status(w.welder_seq, "정지", session=s)
        assert code_name(w.status) == "정지"
        with pytest.raises(Conflict):
            qs.welder_set_status(w.welder_seq, "정지", session=s)


def _wpq_data(**kw):
    d = {"wpq_no": "WQ-T-NEW-01", "process": "GTAW", "test_kind": "최초", "test_date": date(2026, 7, 8), "cp_thk_mm": "4.0", "result": "합격",
         "witness": "감독", "rng_positions": "1G,6G", "rng_f_nos": "6"}
    d.update(kw)
    return d


def test_wpq_pass_creates_valid_state_and_log(db, scene, make_user):  # 04 7.6·5.12 ②: 합격 → WPQ 유효 + 자격시험 줄 + 상태 다시 판정 + 이력(시험합격)
    with db() as s:
        u = principal(make_user("tq_edit2", groups=["WELDENG"], plant="P1"))
        grp = qual_file(s)
        with clock.freeze(datetime(2026, 7, 8, 9, 0)):
            p = qs.wpq_create(scene["welder"], _wpq_data(), u, attach_group_seq=grp, session=s)
        assert code_name(p.status) == "유효" and p.attach_group_seq == grp
        st = s.get(WdQualState, (scene["welder"], p.process))
        assert code_name(st.qual_state) == "유효" and st.expire_date == date(2027, 1, 8) and st.gov_wpq_seq == p.wpq_seq
        lg = s.scalars(select(WdWelderLog).where(WdWelderLog.wpq_seq == p.wpq_seq)).one()
        assert code_name(lg.src_kind) == "자격시험" and code_name(lg.approval) == "승인" and lg.used_date == date(2026, 7, 8)
        h = s.scalars(select(WdQualHist).where(WdQualHist.welder_seq == scene["welder"])).one()
        assert code_name(h.event) == "시험합격" and code_name(h.to_state) == "유효" and h.ref_seq == p.wpq_seq


def test_wpq_fail_keeps_state_and_requires_file_and_unique_no(db, scene, make_user):  # 04 7.6: 불합격은 불합격 WPQ로 남고 상태 그대로. 파일★, 번호 고유
    with db() as s:
        u = principal(make_user("tq_edit3", groups=["WELDENG"], plant="P1"))
        with pytest.raises(Invalid) as e:
            qs.wpq_create(scene["welder"], _wpq_data(), u, session=s)  # 파일 없음
        assert e.value.errors[0].field == "attach_group_seq"
        grp = qual_file(s)
        p = qs.wpq_create(scene["welder"], _wpq_data(result="불합격", wpq_no="WQ-T-F1"), u, attach_group_seq=grp, session=s)
        assert code_name(p.status) == "불합격"
        assert s.scalars(select(WdWelderLog).where(WdWelderLog.wpq_seq == p.wpq_seq)).first() is None
        assert code_name(s.get(WdQualState, (scene["welder"], p.process)).qual_state) == "자격없음"
        with pytest.raises(Invalid):
            qs.wpq_create(scene["welder"], _wpq_data(wpq_no="WQ-T-F1"), u, attach_group_seq=grp, session=s)  # 번호 중복
        with pytest.raises(Invalid):
            qs.wpq_create(scene["welder"], _wpq_data(wpq_no="WQ-T-F2", test_date=date(2099, 1, 1)), u, attach_group_seq=grp, session=s)


def test_retest_after_expiry_restarts_chain(db, scene, make_user):  # 04 7.6: 재시험 합격 → 시작점이 시험일로 바뀌어 유효로 돌아온다
    with db() as s:
        u = principal(make_user("tq_edit4", groups=["WELDENG"], plant="P1"))
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2025, 3, 10), refresh=False)
        assert judge(s, w.welder_seq, "GTAW", date(2027, 1, 12))["state"] == "만료"
        with clock.freeze(datetime(2027, 1, 12, 9, 0)):
            qs.wpq_create(w.welder_seq, _wpq_data(wpq_no="WQ-T-RT", test_kind="재시험", test_date=date(2027, 1, 11)), u,
                          attach_group_seq=qual_file(s), session=s)
            j = judge(s, w.welder_seq, "GTAW", clock.today())
        assert j["state"] == "유효" and j["expire_date"] == date(2027, 7, 11)


def test_cancel_release_and_permission(db, scene, make_user):  # 04 7.6: 취소(품질책임자, 사유★) → 취소, 해제 → 다시 판정(그 사이 만료일이 지났으면 만료)
    with db() as s:
        qa = principal(make_user("tq_qa", groups=["QAMGR"], plant="P1"))
        weld = principal(make_user("tq_weld", groups=["WELDENG"], plant="P1"))
        w = s.get(WdWelder, scene["welder"])
        p1 = add_wpq(s, w, "GTAW", date(2026, 7, 8))
        p2 = add_wpq(s, w, "GTAW", date(2026, 7, 9), wpq_no="WQ-T-2")
        with pytest.raises(Forbidden):
            qs.wpq_cancel([p1.wpq_seq], "사유", weld, session=s)
        with pytest.raises(Invalid):
            qs.wpq_cancel([p1.wpq_seq], "  ", qa, session=s)
        with clock.freeze(datetime(2026, 8, 1, 9, 0)):
            r = qs.wpq_cancel([p1.wpq_seq], "불합격 연속 3건", qa, session=s)
            assert r[0]["state"] == "유효"  # 유효 WPQ가 하나 남아 있다
            r = qs.wpq_cancel([p2.wpq_seq], "불합격 연속 3건", qa, session=s)
            assert r[0]["state"] == "취소"
            with pytest.raises(Conflict):
                qs.wpq_cancel([p2.wpq_seq], "또", qa, session=s)
            assert judge(s, w.welder_seq, "GTAW", clock.today())["cancel"]["reason"] == "불합격 연속 3건"
        with clock.freeze(datetime(2027, 2, 1, 9, 0)):  # 취소 기간 중 만료일이 지났다
            r = qs.wpq_release_cancel([p1.wpq_seq, p2.wpq_seq], "잘못 취소", qa, session=s)
            assert r[0]["state"] == "만료"
        events = [code_name(h.event) for h in s.scalars(select(WdQualHist).where(WdQualHist.welder_seq == w.welder_seq).order_by(WdQualHist.hist_seq))]
        assert "취소" in events and "취소해제" in events
        with pytest.raises(Conflict):
            qs.wpq_release_cancel([p1.wpq_seq], "또", qa, session=s)


def test_continuity_touch_and_untouch(db, scene):  # 04 7.4: 패스 저장이 그날 그 프로세스 한 줄(용접기록)을 만들거나 패스 수를 올린다. 취소되면 정정
    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        with clock.freeze(datetime(2026, 12, 20, 9, 0)):
            a = qs.continuity_touch(scene["worker"], "GTAW", date(2026, 12, 20), joint_no="J-1", wo_no="W1", session=s)
            b = qs.continuity_touch(scene["worker"], "GTAW", date(2026, 12, 20), joint_no="J-2", wo_no="W2", session=s)
            assert a["log_seq"] == b["log_seq"] and b["pass_count"] == 2 and b["expire_date"] == date(2027, 6, 20)
            lg = s.get(WdWelderLog, a["log_seq"])
            assert (lg.first_joint_no, lg.last_joint_no, lg.wo_nos) == ("J-1", "J-2", "W1,W2") and code_name(lg.approval) == "승인"
            qs.continuity_untouch(scene["worker"], "GTAW", date(2026, 12, 20), session=s)
            assert lg.pass_count == 1 and not lg.is_corrected
            r = qs.continuity_untouch(scene["worker"], "GTAW", date(2026, 12, 20), session=s)
            assert lg.is_corrected and lg.correct_reason == "패스 취소" and r["expire_date"] == date(2027, 1, 8)
        assert qs.continuity_touch(999999, "GTAW", date(2026, 12, 20), session=s) is None  # 용접사가 아니면 None


def test_welder_log_shape(db, scene):  # 04 9.3 welder_log: {stamp, states, logs}. 정정된 줄은 뺀다. 용접사가 아니면 빈 값
    from mes.modules.wd import services as wd

    with db() as s:
        w = s.get(WdWelder, scene["welder"])
        add_wpq(s, w, "GTAW", date(2026, 7, 8))
        add_log(s, w, "GTAW", date(2026, 8, 1), first_joint_no="J-1", last_joint_no="J-3", wo_nos="W1,W2")
        add_log(s, w, "GTAW", date(2026, 8, 2), is_corrected=True)
        r = wd.welder_log(scene["worker"], "GTAW", date(2026, 7, 1), date(2026, 12, 31), session=s)
        assert r["stamp"] == "T-S1" and r["states"][0]["process"] == "GTAW" and r["states"][0]["gov_wpq_no"]
        assert [(x["used_date"], x["src_kind"], x["joint_nos"], x["wo_nos"]) for x in r["logs"]] == [
            (date(2026, 8, 1), "용접기록", ["J-1", "J-3"], ["W1", "W2"]), (date(2026, 7, 8), "자격시험", [], [])]
        assert wd.welder_log(10**7, session=s) == {"stamp": None, "states": [], "logs": []}


def test_wpq_create_refuses_group_of_another_welder(db, scene, make_user, make_worker):  # 요청이 준 묶음 키: 다른 용접사의 WPQ가 쓰는 묶음은 받지 않는다(소유 확인)
    wk2 = make_worker("TQ-S2", plant="P1")
    with db() as s:
        u = principal(make_user("tq_edit_g", groups=["WELDENG"], plant="P1"))
        w2 = make_welder(s, wk2, "T-S2")
        grp = qual_file(s)
        with clock.freeze(datetime(2026, 7, 8, 9, 0)):
            mine = qs.wpq_create(scene["welder"], _wpq_data(), u, attach_group_seq=grp, session=s)
            # 같은 용접사의 둘째 WPQ는 그 묶음을 함께 쓴다(용접사마다 묶음 하나, 12절)
            second = qs.wpq_create(scene["welder"], _wpq_data(wpq_no="WQ-T-NEW-02", process="SMAW"), u, attach_group_seq=grp, session=s)
            assert second.attach_group_seq == grp
            # 다른 용접사가 그 묶음 키를 대면 거절
            with pytest.raises(Invalid, match="다른"):
                qs.wpq_create(w2.welder_seq, _wpq_data(wpq_no="WQ-T-NEW-03"), u, attach_group_seq=grp, session=s)
        assert mine.attach_group_seq == grp
