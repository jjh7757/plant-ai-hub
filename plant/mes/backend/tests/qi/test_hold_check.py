"""05 7.2절 `hold_check(wo_seq)` — 막는대상 갈래(이 공정 시작·다음 공정 시작·이음 단위), ITP 미확정, 재작업지시, 개정 중, 확정 뒤 받은 작업지시,
그리고 02 `wo_can_start`와의 맞물림."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock

from mes.modules.qi import itp_services as its
from mes.modules.qi import point_services as ps
from mes.modules.qi import services as qi
from mes.modules.wo import services as wo_s

from .helpers import act_of, flow_acts, make_flow_itp, make_flow_plan, make_rework_wo, make_wo_late, run_of


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def test_no_itp_waits_with_message(db):  # 7.2 1: ITP가 없으면 대기, "ITP 미확정 없음"
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0001")
        r = qi.hold_check(wos["P50"].wo_seq, session=s)
        assert r["waiting"] is True and r["points"] == [] and r["message"] == "ITP 미확정 없음"


def test_draft_itp_waits_with_number(db):  # 7.2 1, 5.10 규칙 ④: 확정 전에는 "ITP 미확정 {ITP번호}"
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0002")
        itp = make_flow_itp(s, plan, confirm=False)
        r = qi.hold_check(wos["P70"].wo_seq, session=s)
        assert r["waiting"] and r["message"] == f"ITP 미확정 {itp.itp_no}" and itp.itp_no == "ITP-T-QH-0002"


def test_this_proc_start_blocks_own_wo(db):  # 7.2 표 `이 공정 시작`: 그 활동의 작업지시를 막는다. 주체를 가리지 않는다(자체 H)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0003")
        make_flow_itp(s, plan)
        r = qi.hold_check(wos["P50"].wo_seq, session=s)
        assert r["waiting"] and r["message"].startswith("H 포인트 대기: 착수 서류 검토(자체)")
        p = r["points"][0]
        assert set(p) >= {"run_seq", "act_no", "act_name", "point_kind", "insp_party", "proc_cd", "wo_no", "status", "req_no", "req_at"}
        assert p["act_no"] == 10 and p["proc_cd"] == "P50" and p["wo_no"] == wos["P50"].erp_wo_no and p["status_name"] == "미도래"


def test_next_proc_start_blocks_next_wo_only(db):  # 7.2 표 `다음 공정 시작`: 같은 계획의 다음 순서 작업지시를 막는다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0004")
        acts = flow_acts(s, a10=("없음", "R", "R", None), a20=("다음 공정 시작", "H", "R", None), a30=("없음", "R", None, None), a40=None)
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QH4")
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False
        r = qi.hold_check(wos["P70"].wo_seq, session=s)
        assert r["waiting"] and r["points"][0]["act_name"] == "용접부 육안" and r["points"][0]["wo_no"] == wos["P50"].erp_wo_no
        run = run_of(s, itp, 20, "자체", wos["P50"])
        assert run.block_wo_seq == wos["P70"].wo_seq
        ps.point_complete(run_seq=run.run_seq, insp_seq=None, basis="시험", session=s)
        assert qi.hold_check(wos["P70"].wo_seq, session=s)["waiting"] is False


def test_joint_unit_does_not_block(db):  # 7.2 표 `이음 단위`: 작업지시 단위로 막지 않는다(시연 0003의 활동 50이 0004를 막지 않음)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0005")
        acts = flow_acts(s, a10=("없음", "R", None, None), a20=("이음 단위", "H", "R", None), a30=("없음", "R", None, None), a40=None)
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QH5")
        assert run_of(s, itp, 20, "자체", wos["P50"]).block_wo_seq is None
        for w in wos.values():
            assert qi.hold_check(w.wo_seq, session=s) == {"waiting": False, "points": [], "message": "", "itp_no": itp.itp_no}


def test_last_step_next_proc_has_no_block(db):  # 7.2 표: 다음이 없으면 NULL(마지막 공정의 H는 06 데이터북이 본다)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0006")
        itp = make_flow_itp(s, plan)
        assert run_of(s, itp, 30, "자체", wos["P70"]).block_wo_seq is None


def test_completed_or_exempt_releases(db):  # 7.2 2: 진행이 완료·면제면 막지 않는다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0007")
        itp = make_flow_itp(s, plan)
        ps.point_complete(run_seq=run_of(s, itp, 10, "자체", wos["P50"]).run_seq, basis="서류 검토 끝", session=s)
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False


def test_rework_wo_waits_for_repair_hold_until_consent(db):  # 7.2 4, 7.13 7: 재작업지시는 `보수(발생 시)` 활동의 H가 막고, 동의로 완료된다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0008")
        itp = make_flow_itp(s, plan)
        ps.point_complete(run_seq=run_of(s, itp, 10, "자체", wos["P50"]).run_seq, basis="끝", session=s)
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False  # 원작업지시는 보수 활동이 막지 않는다
        rw = make_rework_wo(s, plan, wos["P50"], "TWQH0008R1")
        r = qi.hold_check(rw.wo_seq, session=s)  # 행이 아직 없어도(부적합 연결 전) 있어야 할 행을 미도래로 본다
        assert r["waiting"] and r["points"][0]["act_name"] == "보수 용접(발생 시)" and r["points"][0]["insp_party_name"] == "공인검사원"
        rows = ps.point_add_rework(plan.plan_seq, rw.wo_seq, consent_at=datetime(2027, 1, 12, 14, 5), consent_basis="동의 NCR-T", session=s)
        assert [x["status_name"] for x in rows] == ["완료"] and rows[0]["done_at"] == datetime(2027, 1, 12, 14, 5)
        assert qi.hold_check(rw.wo_seq, session=s)["waiting"] is False


def test_wo_received_after_confirm_still_checked(db):  # 7.2: 확정 뒤에 받은 작업지시도 막는다(행이 없으면 미도래로 판정)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0009", procs=(("P50", 10),))
        acts = flow_acts(s, a10=("없음", "R", None, None), a20=("다음 공정 시작", "H", None, None), a30=("없음", "R", None, None), a40=None)
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QH9")
        late = make_wo_late(s, plan, "TWQH0009P70", "P70", 20)
        r = qi.hold_check(late.wo_seq, session=s)
        assert r["waiting"] and r["points"][0]["run_seq"] is not None  # 확정 때 만든 행(막는 작업지시는 계산)
        assert ps.point_sync(itp.itp_seq, session=s)["updated"] >= 1
        assert run_of(s, itp, 20, "자체", wos["P50"]).block_wo_seq == late.wo_seq


def test_revision_keeps_previous_rev_valid(db):  # 7.1 개정: 개정 중에도 앞 Rev가 유효하다 → ITP 미확정이 아니다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0010")
        itp = make_flow_itp(s, plan)
        ps.point_complete(run_seq=run_of(s, itp, 10, "자체", wos["P50"]).run_seq, basis="끝", session=s)
        its.itp_revise(itp.itp_seq, "시험 개정", session=s)
        assert its.status_name(itp, s) == "개정중"
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False


def _revise_save(s, itp, sort_no: int, **cols):
    from plant_common.codes import code

    a = act_of(s, itp, sort_no)
    vals = {k: (code("5502", v, session=s) if v else None) if k.startswith("pt_") else v for k, v in cols.items()}
    its.itp_revise(itp.itp_seq, "시험 개정", session=s)
    its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a.act_seq, **vals}], session=s)
    return a


def _confirm_revision(s, itp):
    from datetime import date

    from .helpers import make_attach, make_witness

    its.itp_submit(itp.itp_seq, session=s)
    its.itp_approve(itp.itp_seq, session=s)
    if its.status_name(itp, s) == "공인검사원검토":
        its.itp_ai_review(itp.itp_seq, make_witness(s, "T검토H"), date(2027, 1, 12), None, make_attach(s, "qi_itp"), session=s)
    assert its.status_name(itp, s) == "확정"


def test_revision_clearing_h_keeps_blocking_until_confirmed(db):  # 7.1·7.2: 개정 중 H 칸을 비워도 새 Rev가 확정되기 전에는 앞 Rev의 H가 막는다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0012")
        itp = make_flow_itp(s, plan)
        _revise_save(s, itp, 10, pt_self=None)  # 10 착수 서류 검토의 자체 H를 비움(이 공정 시작)
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is True
        assert wo_s.wo_can_start(wos["P50"].wo_seq, session=s)["code"] == "hold_wait"  # 02 연결
        _confirm_revision(s, itp)  # 내림 → 공인검사원 검토까지 거쳐 확정
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False
        assert wo_s.wo_can_start(wos["P50"].wo_seq, session=s)["code"] != "hold_wait"


def test_revision_h_to_w_and_delete_keep_blocking_until_confirmed(db):  # H → W, 활동 삭제도 마찬가지
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0013")
        itp = make_flow_itp(s, plan)
        a10 = _revise_save(s, itp, 10, pt_self="W")
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is True
        its.itp_save(itp.itp_seq, None, [{"_state": "D", "act_seq": a10.act_seq}], session=s)
        r = qi.hold_check(wos["P50"].wo_seq, session=s)
        assert r["waiting"] is True and r["points"][0]["act_no"] == 10
        _confirm_revision(s, itp)
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False


def test_revision_raising_point_applies_only_when_confirmed(db):  # 올리는 변경(R → H)도 확정 때 함께 반영된다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0014")
        itp = make_flow_itp(s, plan)
        ps.point_complete(run_seq=run_of(s, itp, 10, "자체", wos["P50"]).run_seq, basis="끝", session=s)
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False
        _revise_save(s, itp, 10, pt_ai="H")
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False  # 아직 앞 Rev
        _confirm_revision(s, itp)
        r = qi.hold_check(wos["P50"].wo_seq, session=s)
        assert r["waiting"] is True and r["points"][0]["insp_party_name"] == "공인검사원"


def test_missing_wo_raises(db):  # 서명의 정함: 없는 작업지시는 QiReject
    with db() as s:
        with pytest.raises(qi.QiReject):
            qi.hold_check(99999999, session=s)


# ---------------------------------------------------------------- 02와의 맞물림 (02 7.9절 순서 7)


def test_real_hold_check_blocks_wo_can_start(db):  # 진짜 hold_check로 02 wo_can_start가 hold_wait를 낸다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QH-0011")
        r = wo_s.wo_can_start(wos["P50"].wo_seq, session=s)
        assert r["ok"] is False and r["code"] == "hold_wait" and r["message"] == "ITP 미확정 없음" and r["warn"] is None
        make_flow_itp(s, plan)
        r = wo_s.wo_can_start(wos["P50"].wo_seq, session=s)
        assert r["code"] == "hold_wait" and r["message"].startswith("H 포인트 대기: 착수 서류 검토")
        r = wo_s.wo_can_start(wos["P70"].wo_seq, session=s)
        assert r["ok"] is True and "미구현" not in (r["warn"] or "")
        rows = wo_s.wo_list_for_pop(wos["P50"].crew_seq, datetime(2027, 1, 18), session=s)
        mine = {x["wo_seq"]: x for x in rows}
        assert mine[wos["P50"].wo_seq]["hold_wait"] is True and "H 대기" in (mine[wos["P50"].wo_seq]["remark_text"] or "")
        assert act_of(s, its.itp_of_plan(plan.plan_seq, s), 10).step_no == 10
