"""05 7.3절 검사 요청·접수·통지 (5.2·5.12절 규칙): 번호, 대상 활동, 중복, 통지 기한 경고, 접수 때 통지 행, 통지 기록·입회 확정, 반려·취소, 교정 재검사 후속."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.qi import request_services as rs
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiItpPointRun, QiNotice, QiReq, QiReqTarget

from .helpers import act_of, flow_acts, make_attach, make_flow_itp, make_flow_plan, make_insp, make_witness, nt_count, run_of


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _st(s, obj) -> str:
    from plant_common.codes import code_name

    return code_name(obj.status, session=s)


def test_create_number_runs_and_alert(db):  # 7.3 요청: QR+YYYYMMDD+4, 미도래 → 요청, QI-REQ-NEW. 5.2 ②: 통지 기한 부족 경고(막지 않음)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0001")
        itp = make_flow_itp(s, plan)
        a30 = act_of(s, itp, 30)
        before = nt_count(s, "QI-REQ-NEW")
        r = rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": a30.act_seq, "want_at": "2027-01-18T20:00", "note": "RT 요청"}, session=s)
        assert re.fullmatch(r"QR20270118\d{4}", r["req_no"]) and r["status_name"] == "요청"
        assert r["wo_seq"] == wos["P70"].wo_seq  # 다음 공정 활동의 요청은 그 작업지시의 것(7.20 QR202701080002)
        assert r["warnings"] == ["외부 입회 통지 기한 부족 — 검사원과 일정 조정"]  # 공인검사원 W(24시간)
        for p in ("자체", "공인검사원", "발주처"):
            run = run_of(s, itp, 30, p, wos["P70"])
            assert _st(s, run) == "요청" and run.req_seq == r["req_seq"]
        assert nt_count(s, "QI-REQ-NEW") > before


def test_create_rejections(db):  # 5.2 ①·③: ITP 확정 전 409, 요청할 수 없는 활동 422, 같은 대상의 열린 요청 409, 희망 일시★
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0002")
        itp = make_flow_itp(s, plan, confirm=False)
        with pytest.raises(Conflict) as e:
            rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": act_of(s, itp, 20).act_seq, "want_at": "2027-01-20T09:00"}, session=s)
        assert e.value.code == "itp_not_confirmed"
        plan2, wos2 = make_flow_plan(s, "T-QR-0003")
        acts = flow_acts(s, a10=("없음", None, "R", None))  # 10: 공인검사원 R만 → 요청할 수 없음
        itp2 = make_flow_itp(s, plan2, acts, tpl_cd="TT-QR3")
        with pytest.raises(Invalid):
            rs.req_create({"wo_seq": wos2["P50"].wo_seq, "act_seq": act_of(s, itp2, 10).act_seq, "want_at": "2027-01-20T09:00"}, session=s)
        with pytest.raises(Invalid):
            rs.req_create({"wo_seq": wos2["P50"].wo_seq, "act_seq": act_of(s, itp2, 20).act_seq}, session=s)
        rs.req_create({"wo_seq": wos2["P50"].wo_seq, "act_seq": act_of(s, itp2, 20).act_seq, "want_at": "2027-01-20T09:00"}, session=s)
        with pytest.raises(Conflict) as e:
            rs.req_create({"wo_seq": wos2["P50"].wo_seq, "act_seq": act_of(s, itp2, 20).act_seq, "want_at": "2027-01-21T09:00"}, session=s)
        assert e.value.code == "duplicate"


def test_joint_targets_and_overlap(db):  # 6.4 qi_req_target, 5.2 ③: 이음이 겹치면 같은 대상
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0004")
        itp = make_flow_itp(s, plan)
        a30 = act_of(s, itp, 30)
        j = [{"joint_seq": 900001, "joint_no": "T-CW-001", "repair_rev": 0}, {"joint_seq": 900002, "joint_no": "T-CW-002", "repair_rev": 0}]
        r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a30.act_seq, "target_kind": "이음", "joints": j, "want_at": "2027-01-25T08:30"},
                          session=s)
        assert s.get(QiReqTarget, (r["req_seq"], 900001)).stage == code("4508", "용접뒤", session=s)
        assert rs.req_row(s.get(QiReq, r["req_seq"]), s)["target_text"] == "T-CW-001, T-CW-002 R0"
        with pytest.raises(Conflict):
            rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a30.act_seq, "target_kind": "이음", "joints": j[1:],
                           "want_at": "2027-01-26T08:30"}, session=s)
        r2 = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a30.act_seq, "target_kind": "이음",
                            "joints": [{"joint_seq": 900003, "joint_no": "T-CW-003", "repair_rev": 0}], "want_at": "2027-01-26T08:30"}, session=s)
        assert r2["req_no"] != r["req_no"]


def test_accept_creates_notices(db):  # 7.3 접수: 외부 H·W·SW 실행 행마다 통지(기한 = 희망 − 48·24시간, 상대 기본), R은 없음. 기한 지남 → QI-NOTICE-DUE
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0005")
        acts = flow_acts(s, a30=("다음 공정 시작", "H", "H", "W"))
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QR5")
        wit = make_witness(s, "T단독공인", "공인검사원", pjt_no="T-PJT")
        a30 = act_of(s, itp, 30)
        r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a30.act_seq, "want_at": "2027-01-19T08:30"}, session=s)
        before = nt_count(s, "QI-NOTICE-DUE")
        out = rs.req_accept(r["req_seq"], actor=Actor(worker_seq=1234, user_seq=None), session=s)
        rq = s.get(QiReq, r["req_seq"])
        assert _st(s, rq) == "접수" and rq.accepted_by == 1234 and len(out["notices"]) == 2
        ns = {code_of(s, n.insp_party): n for n in s.query(QiNotice).filter(QiNotice.req_seq == rq.req_seq)}
        assert ns["공인검사원"].due_at == datetime(2027, 1, 17, 8, 30) and ns["발주처"].due_at == datetime(2027, 1, 18, 8, 30)
        assert out["overdue"] == 2 and nt_count(s, "QI-NOTICE-DUE") > before
        assert ns["공인검사원"].witness_seq in (wit, None)  # 후보가 하나면 기본(시연 seed의 입회자가 있으면 비움)
        with pytest.raises(Conflict):
            rs.req_accept(r["req_seq"], session=s)


def code_of(s, cd):
    from plant_common.codes import code_name

    return code_name(cd, session=s)


def test_notice_record_and_appoint(db):  # 7.3 통지(실행 행 통지, 요청 통지중, 통지문 초안)·응답(입회 확정, 통지 먼저)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0006")
        acts = flow_acts(s, a30=("다음 공정 시작", "H", "H", None))
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QR6")
        r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": act_of(s, itp, 30).act_seq, "want_at": "2027-01-25T08:30"}, session=s)
        rs.req_accept(r["req_seq"], session=s)
        n = s.query(QiNotice).filter(QiNotice.req_seq == r["req_seq"]).one()
        with pytest.raises(Conflict) as e:
            rs.notice_appoint(n.notice_seq, "2027-01-25T10:30", session=s)
        assert e.value.code == "not_notified"
        with pytest.raises(Invalid):
            rs.notice_record(n.notice_seq, {"method": "메일"}, session=s)
        wit = make_witness(s, "T공인통지", "공인검사원")
        out = rs.notice_record(n.notice_seq, {"method": "메일", "witness_seq": wit, "notice_at": "2027-01-20T14:00"}, session=s)
        assert out["late"] is False and "[입회 통지]" in out["notice_text"] and "T공인통지" in out["notice_text"]
        run = s.get(QiItpPointRun, n.run_seq)
        assert _st(s, run) == "통지" and _st(s, s.get(QiReq, r["req_seq"])) == "통지중"
        rs.notice_appoint(n.notice_seq, "2027-01-25T10:30", session=s)
        assert _st(s, run) == "입회확정" and n.appoint_at == datetime(2027, 1, 25, 10, 30)


def test_reject_and_cancel(db, make_worker):  # 4.3: 접수 전 요청자 [취소], 검사원 [반려](사유) → 실행 행 미도래
    w = make_worker("TQR901", groups=("WORKER",))
    other = make_worker("TQR902", groups=("WORKER",))
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0007")
        itp = make_flow_itp(s, plan)
        a20 = act_of(s, itp, 20)
        from mes.modules.md.models import MdCrew

        s.query(MdCrew).filter(MdCrew.crew_cd == "WC150-A").update({"leader_worker_seq": w})  # 8.2 QI.REQ 행 조건: 자기가 반장인 작업반
        with pytest.raises(Forbidden) as e:
            rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": a20.act_seq, "want_at": "2027-01-20T09:00"}, actor=Actor(who=other, worker_seq=other),
                          session=s)
        assert e.value.code == "other_crew"
        r = rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": a20.act_seq, "want_at": "2027-01-20T09:00"},
                          actor=Actor(who=w, worker_seq=w), session=s)
        with pytest.raises(Forbidden):
            rs.req_cancel(r["req_seq"], actor=Actor(who=other, worker_seq=other), session=s)
        rs.req_cancel(r["req_seq"], actor=Actor(who=w, worker_seq=w), session=s)
        assert _st(s, run_of(s, itp, 20, "자체", wos["P50"])) == "미도래"
        r2 = rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": a20.act_seq, "want_at": "2027-01-20T09:00"}, session=s)
        rs.req_accept(r2["req_seq"], session=s)
        with pytest.raises(Conflict):
            rs.req_cancel(r2["req_seq"], session=s)
        with pytest.raises(Invalid):
            rs.req_reject(r2["req_seq"], "", session=s)
        rs.req_reject(r2["req_seq"], "대상 이음 미완료", session=s)
        assert _st(s, s.get(QiReq, r2["req_seq"])) == "반려" and run_of(s, itp, 20, "자체", wos["P50"]).req_seq is None


def test_reject_keeps_recorded_notices(db):  # 7.3·7.4: 반려는 보내지 않았고 입회 기록도 없는 통지만 지운다 — 입회·서명본이 남은 통지는 둔다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0013")
        itp = make_flow_itp(s, plan, flow_acts(s, a30=("다음 공정 시작", "H", "H", "W")), tpl_cd="TT-QR13")
        r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": act_of(s, itp, 30).act_seq, "want_at": "2027-01-25T08:30"}, session=s)
        rs.req_accept(r["req_seq"], session=s)
        ns = {code_of(s, n.insp_party): n for n in s.query(QiNotice).filter(QiNotice.req_seq == r["req_seq"])}
        assert set(ns) == {"공인검사원", "발주처"}
        kept = ns["공인검사원"]  # 통지 없이 입회 기록(서명본)만 있는 통지(witness_save가 남기는 모양)
        kept.outcome, kept.outcome_at, kept.attach_group_seq = code("5508", "입회", session=s), datetime(2027, 1, 18, 8, 0), make_attach(s, "qi_notice")
        s.flush()
        rs.req_reject(r["req_seq"], "대상 이음 미완료", session=s)
        left = s.query(QiNotice).filter(QiNotice.req_seq == r["req_seq"]).all()
        assert [n.notice_seq for n in left] == [kept.notice_seq] and left[0].attach_group_seq
        assert _st(s, run_of(s, itp, 30, "발주처", wos["P70"])) == "미도래"


def test_mark_inspecting_and_done(db):  # 4.3: (첫 기록 작성) 검사중, 기록 확정으로 요청 완료(검사 기록 에이전트가 부르는 자리)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0008")
        itp = make_flow_itp(s, plan)
        r = rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": act_of(s, itp, 20).act_seq, "want_at": "2027-01-20T09:00"}, session=s)
        rs.req_accept(r["req_seq"], session=s)
        rs.req_mark_inspecting(r["req_seq"], session=s)
        assert _st(s, s.get(QiReq, r["req_seq"])) == "검사중"
        rs.req_mark_done(r["req_seq"], session=s)
        assert _st(s, s.get(QiReq, r["req_seq"])) == "완료"


def test_oot_retest_followup_registered(db):  # 05-15 영향 조사 조치 `재검사` → 검사 요청(cl register_oot_followup)
    from types import SimpleNamespace

    from mes.modules.cl.calib_services import OOT_FOLLOWUPS

    assert OOT_FOLLOWUPS["재검사"] is rs._oot_retest
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0009")
        itp = make_flow_itp(s, plan)
        i = make_insp(s, wos["P50"], act_of(s, itp, 20), no="QI-T-QR09")
        seq = rs._oot_retest(s, SimpleNamespace(), SimpleNamespace(insp_seq=i.insp_seq))
        rq = s.get(QiReq, seq)
        assert rq.wo_seq == wos["P50"].wo_seq and "QI-T-QR09" in rq.note
        assert rs._oot_retest(s, SimpleNamespace(), SimpleNamespace(insp_seq=i.insp_seq)) == seq  # 열린 요청이 있으면 그것
        assert rs._oot_retest(s, SimpleNamespace(), SimpleNamespace(insp_seq=None)) is None


def test_req_form(db):  # 5.2 위: 이 공정과 다음 공정의 요청할 수 있는 활동, 희망 일시 기본값(외부 포인트의 통지 기한)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QR-0010")
        make_flow_itp(s, plan)
        f = rs.req_form(wos["P50"].wo_seq, session=s)
        assert [a["sort_no"] for a in f["acts"]] == [10, 20, 30] and f["itp_ok"] is True
        a30 = next(a for a in f["acts"] if a["sort_no"] == 30)
        assert a30["next_proc"] is True and a30["wo_no"] == wos["P70"].erp_wo_no and a30["lead_h"] == 24
        assert a30["want_at_default"] == datetime(2027, 1, 19, 9, 0)
        assert next(a for a in f["acts"] if a["sort_no"] == 10)["want_at_default"] == datetime(2027, 1, 18, 9, 0) + timedelta(hours=0)
