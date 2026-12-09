"""POP 용접 기록 저장(04 7.9절, 5.2~5.4절): 취부 → 패스 → 용접 완료와 이음 상태 전이(4.2절), 연속성 갱신, 이력, 모재 투입(7.9절 15)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Invalid

from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdFitup, WdJoint, WdJointHist, WdWeld, WdWeldPass, WdWelderLog

from ..pp.helpers import at, freeze
from .helpers import actor, fake_inputs, fitup_body, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


@pytest.fixture()
def sc(db, pop_worker, weld_env):
    s = weld_scene(db, pop_worker, "S1")
    s.result = start_weld_result(db, s)
    return s


def _joint(db, seq):
    with db() as s:
        j = s.get(WdJoint, seq)
        s.expunge(j)
        return j


def _st(db, seq) -> str:
    with db() as s:
        return code_name(s.get(WdJoint, seq).status)


def _events(db, seq) -> list[str]:
    with db() as s:
        return [code_name(h.event) for h in s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == seq).order_by(WdJointHist.hist_seq))]


def test_full_flow_fitup_pass_complete(db, sc, monkeypatch):  # 4.2 미착수 → 취부 → (패스) 취부 → 용접 완료 → 검사대기, 7.9 16
    calls = fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        r = ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, tack={"layer_kind": "가용접", "cons_issue_seq": sc.issue_seq, "preheat_c": 18}), a,
                          session=s)
        assert r["joint_status_name"] == "취부" and r["tack_pass_seq"] and not r["is_refit"]
    assert [c[1] for c in calls] == [{"piece_seq": sc.pieces[0][0]}, {"piece_seq": sc.pieces[0][1]}]  # 7.9 15: 투입 안 된 모재 둘
    j = _joint(db, sc.joints[0])
    assert j.base_a_p_no == "1" and j.base_b_p_no == "1" and j.fitup_at is not None
    freeze(at(8, 30))
    with db() as s:
        p1 = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
        assert p1["pass_no"] == 1 and p1["status_name"] == "진행" and p1["qual"]["state"] == "유효"
    freeze(at(8, 50))
    with db() as s:
        ws.pass_end(p1["pass_seq"], a, session=s)
        p2 = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, layer="필러"), a, session=s)
        ws.pass_end(p2["pass_seq"], a, session=s)
        p3 = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, layer="캡"), a, session=s)
        ws.pass_end(p3["pass_seq"], a, session=s)
        assert code_name(s.get(WdJoint, sc.joints[0]).status) == "취부"  # 4.2: 패스가 쌓여도 취부
        w = s.get(WdWeld, p3["weld_seq"])
        r = ws.weld_complete(w.weld_seq, sc.wo, {"vt_judge": "합격", "vt_checks": ["비드 외관"], "stamp_marked": True}, a, session=s)
        assert r["completed"] and r["joint_status_name"] == "검사대기" and r["nde"][0]["insp_item_cd"] == "RT"
        assert code_name(s.get(WdWeld, w.weld_seq).status) == "완료"
        logs = list(s.scalars(select(WdWelderLog).where(WdWelderLog.welder_seq == sc.welder_seq, WdWelderLog.used_date == date(2027, 1, 19))))
        assert logs and logs[0].pass_count == 4  # 가용접 + 패스 셋, 7.4 연속성
    assert _events(db, sc.joints[0]) == ["용접시작", "취부", "용접완료"]


def test_complete_without_nde_ends_in_weld(db, sc, monkeypatch):  # 7.10 용접 완료 때 검사 요구가 없으면 `용접`(끝)
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        from mes.modules.wd.models import WdJointNde

        for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == sc.joints[1])):
            s.delete(n)
        ws.fitup_save(sc.wo, sc.joints[1], fitup_body(sc, 1), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[1], pass_body(sc, 1), a, session=s)
        ws.pass_end(p["pass_seq"], a, session=s)
        with pytest.raises(Conflict) as e:  # 5.4 ②: 캡 층 없으면 확인 창
            ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격"}, a, session=s)
        assert e.value.code == "confirm_required" and e.value.extra["detail"]["kind"] == "no_cap"
        r = ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격", "confirm_no_cap": True}, a, session=s)
        assert r["joint_status_name"] == "용접"


def test_fitup_fail_keeps_state_and_refit(db, sc, monkeypatch):  # 5.2 ③ 불합격은 기록만, ④ 재취부 표시·패스가 있으면 막음
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        r = ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, judge="불합격"), a, session=s)
        assert r["joint_status_name"] == "미착수"
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        r = ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        assert r["is_refit"] is True
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
        with pytest.raises(Conflict) as e:
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        assert e.value.code == "WD_JOINT_STATE"
        assert p["pass_seq"]


def test_fitup_required_inputs(db, sc, monkeypatch):  # 5.2 ★ 칸
    fake_inputs(monkeypatch)
    with db() as s:
        with pytest.raises(Invalid):
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, gap_mm=None), actor(sc), session=s)
        with pytest.raises(Invalid) as e:
            ws.fitup_save(sc.wo, sc.joints[0], {**fitup_body(sc), "base_a": None}, actor(sc), session=s)
        assert e.value.code == "need_base_a"


def test_base_input_confirm_and_reject(db, sc, monkeypatch):  # 7.9 15: 확인 창 뒤 mt_input_add, 03이 거절하면 WD_BASE_INPUT_REJECTED
    fake_inputs(monkeypatch)
    with db() as s:
        with pytest.raises(Conflict) as e:
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, confirm_input=False), actor(sc), session=s)
        assert e.value.code == "confirm_required" and e.value.extra["detail"]["kind"] == "base_input"
    fake_inputs(monkeypatch, reject="not_issued")
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), actor(sc), session=s)
    assert e.value.code == "WD_BASE_INPUT_REJECTED" and e.value.extra["detail"]["mt_code"] == "not_issued"
    assert _st(db, sc.joints[0]) == "미착수"
    with db() as s:
        assert s.scalars(select(WdFitup).where(WdFitup.joint_seq == sc.joints[0])).first() is None


def test_base_already_input_not_inputted_again(db, sc, monkeypatch):  # 7.9 15 끝: 이미 이 작업지시에 투입된 피스는 다시 투입하지 않는다
    calls = fake_inputs(monkeypatch)
    monkeypatch.setattr(ws, "base_inputted", lambda s, b, wo_seq: True)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, confirm_input=False), actor(sc), session=s)
    assert calls == []


def test_pass_cancel_pop_within_10min(db, sc, monkeypatch):  # 5.3 [취소]: 10분 안·같은 사람, 행은 취소로, 연속성 되돌림
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
    freeze(at(8, 5))
    with db() as s:
        assert ws.pass_cancel_pop(p["pass_seq"], a, session=s)["status_name"] == "취소"
        assert code_name(s.get(WdWeldPass, p["pass_seq"]).status) == "취소"
        lg = s.scalars(select(WdWelderLog).where(WdWelderLog.welder_seq == sc.welder_seq, WdWelderLog.used_date == date(2027, 1, 19))).one()
        assert lg.is_corrected is True
        p2 = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
    freeze(at(8, 30))
    with db() as s:
        with pytest.raises(Conflict) as e:
            ws.pass_cancel_pop(p2["pass_seq"], a, session=s)
        assert e.value.code == "time_over"


def test_pass_end_requires_open(db, sc, monkeypatch):  # 패스 끝은 진행 중 패스만
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), a, session=s)
        ws.pass_end(p["pass_seq"], a, session=s)
        with pytest.raises(Conflict) as e:
            ws.pass_end(p["pass_seq"], a, session=s)
        assert e.value.code == "bad_status"


def test_vt_fail_records_only(db, sc, monkeypatch):  # 5.4 ③ 육안 불합격이면 완료로 하지 않는다
    fake_inputs(monkeypatch)
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, layer="캡", interpass_c=100), a, session=s)
        with pytest.raises(Conflict) as e:  # 5.4 ① 진행 중 패스
            ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격"}, a, session=s)
        assert e.value.code == "WD_PASS_OPEN"
        ws.pass_end(p["pass_seq"], a, session=s)
        r = ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "불합격", "vt_note": "언더컷"}, a, session=s)
        assert r["completed"] is False and r["joint_status_name"] == "취부"
        assert code_name(s.get(WdWeld, p["weld_seq"]).status) == "진행"
        with pytest.raises(Conflict) as e:
            ws.weld_complete(None, sc.wo, {"vt_judge": "합격"}, a, joint_seq=sc.joints[1], session=s)
        assert e.value.code == "WD_NO_PASS"
