"""보수 차수(04 7.11절, 4.4절): `joint_start_repair`·`joint_cancel_repair`, P04-05 결함 제거 확인, 보수 패스·보수 완료·`pwht_reset`,
한도 초과 승인, 보수 WPS 바꾸기, 그리고 시연 사례(개요 10.3절, 04 7.18절 `HPEV-CW-017`) 재현."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.nc import services as nc_s
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.wd import repair_services as rp
from mes.modules.wd import services as wd
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdJoint, WdJointHist, WdJointNde, WdRepair, WdWpsRev
from mes.modules.wo.models import WoWorkorder

from ..pp.helpers import at, freeze, pctx, save, set_env, setup_wo
from .helpers import actor, add_wpq, fake_inputs, fitup_body, insp_item_seq, make_welder, make_wps, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401,E501


def weld_r0(db, sc, i: int = 0) -> None:
    """이음 i를 취부·루트·캡·용접 완료까지(검사대기)."""
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[i], fitup_body(sc, i), a, session=s)
        for layer in ("루트", "캡"):
            p = ws.pass_start(sc.wo, sc.joints[i], pass_body(sc, i, layer), a, session=s)
            ws.pass_end(p["pass_seq"], a, session=s)
        ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격", "stamp_marked": True}, a, session=s)


def fail_rt(db, sc, i: int = 0, rev: int = 0, no: str = "QI-T-R1") -> dict:
    with db() as s:
        return wd.joint_set_inspected(sc.joints[i], {"insp_seq": 7000 + rev, "insp_no": no, "insp_item_seq": insp_item_seq(s, "RT"),
                                                     "insp_date": date(2027, 1, 19), "repair_rev": rev}, "불합격", session=s)


def rework_wo(db, sc, no: str) -> int:
    return setup_wo(db, no, plan_seq=sc.plan, work_kind="재작업", orig_wo_seq=sc.wo, step_no=None, rework_step=1)[0]


def close_result(db, sc, result_seq: int) -> None:
    save(db, "종료", pctx(sc.worker), {"result_seq": result_seq})


@pytest.fixture()
def sc(db, pop_worker, weld_env, monkeypatch):
    s = weld_scene(db, pop_worker, "R1", n_joints=2)
    s.result = start_weld_result(db, s)
    fake_inputs(monkeypatch)
    weld_r0(db, s, 0)
    assert code_name(fail_rt(db, s)["to_status"]) == "불합격"
    freeze(at(10))
    close_result(db, s, s.result)
    s.rw = rework_wo(db, s, "TWPR10002")
    return s


def _j(s, sc, i=0) -> WdJoint:
    return s.get(WdJoint, sc.joints[i])


def test_start_repair_opens_r1(db, sc, make_user):  # 7.11 순서 1~7
    make_user("trp_weldeng", groups=["WELDENG"], plant="P1")
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-0031", sc.rw, session=s)
        assert r == {"ok": True, "repair_seq": r["repair_seq"], "repair_rev": 1, "over_limit": False}
        j = _j(s, sc)
        rep = s.get(WdRepair, r["repair_seq"])
        assert code_name(rep.status) == "대기" and rep.repair_wps_rev_seq == j.wps_rev_seq and rep.repair_combo_seq == j.combo_seq
        assert code_name(j.status) == "불합격" and j.repair_rev == 1 and j.repair_seq == rep.repair_seq  # 4.2: 첫 기록 전까지 불합격
        n1 = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.repair_rev == 1)).one()
        assert code_name(n1.req_status) == "대기" and n1.extent_pct == 100 and n1.src_note == "보수 복사"
        h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq).order_by(WdJointHist.hist_seq.desc())).first()
        assert code_name(h.event) == "보수열림" and "NCR-T-0031" in h.ref_text
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-REPAIR-OPEN")).one()
        it = s.scalars(select(NtItem).where(NtItem.rule_seq == rule)).first()
        assert it is not None and it.merge_key == "NCR:NCR-T-0031"
        assert wd.joint_list(sc.rw, session=s)[0]["repair_rev"] == 1


def test_start_repair_refusals(db, sc):  # 7.11 1·2: void_joint, repair_open, wo_mismatch
    with db() as s:
        assert wd.joint_start_repair(sc.joints[0], 31, "NCR-T-1", sc.wo, session=s)["code"] == "wo_mismatch"  # 재작업이 아님
        other = setup_wo(db, "TWPR10009", plan_no="TWP-PL-OTHER", work_kind="재작업")[0]
    with db() as s:
        assert wd.joint_start_repair(sc.joints[0], 31, "NCR-T-1", other, session=s)["code"] == "wo_mismatch"
        assert wd.joint_start_repair(sc.joints[0], 31, "NCR-T-1", sc.rw, session=s)["ok"]
        assert wd.joint_start_repair(sc.joints[0], 31, "NCR-T-1", sc.rw, session=s)["code"] == "repair_open"
        _j(s, sc, 1).is_void = True
        assert wd.joint_start_repair(sc.joints[1], 31, "NCR-T-1", sc.rw, session=s)["code"] == "void_joint"


def test_over_limit(db, sc, make_user):  # 7.11 4: 차수 > wd.repair_max → over_limit, WD-REPAIR-LIMIT, 승인 전 보수 준비·패스 막음
    set_env(db, "wd.repair_max", "0")
    make_user("trp_qa", groups=["QAMGR"], plant="P1")
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-2", sc.rw, session=s)
        assert r["over_limit"] is True and code_name(s.get(WdRepair, r["repair_seq"]).over_approval) == "대기"
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-REPAIR-LIMIT")).one()
        assert s.scalars(select(NtItem).where(NtItem.rule_seq == rule)).first() is not None
    start_weld_result(db, sc, wo_seq=sc.rw, h=10, m=30)
    with pytest.raises(Conflict) as e:
        with db() as s:
            rp.repair_excavate(r["repair_seq"], sc.rw, {"exc_method": "그라인딩", "exc_check": "PT", "exc_judge": "합격"}, actor(sc), 1, session=s)
    assert e.value.code == "WD_REPAIR_OVER_LIMIT"
    with db() as s:
        from types import SimpleNamespace

        rp.repair_over_decide(r["repair_seq"], True, "품질책임자 승인", SimpleNamespace(user_seq=1, emp_seq=None), session=s)
        assert code_name(s.get(WdRepair, r["repair_seq"]).over_approval) == "승인"


def test_cancel_repair(db, sc):  # 7.11 joint_cancel_repair: 기록이 없을 때만, 차수 되돌림, 요구 행은 무효 표시
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-3", sc.rw, session=s)
        assert wd.joint_cancel_repair(None, "재작업지시 취소", rework_wo_seq=sc.rw, session=s) == {"ok": True, "canceled": 1}
        j, rep = _j(s, sc), s.get(WdRepair, r["repair_seq"])
        assert code_name(rep.status) == "취소" and rep.cancel_reason == "재작업지시 취소" and j.repair_rev == 0 and j.repair_seq is None
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.repair_rev == 1)).one()
        assert n.src_note.startswith("보수 취소(무효)")
        assert wd.joint_list(sc.rw, session=s) == []
        r2 = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-3", sc.rw, session=s)
        assert r2["repair_rev"] == 2  # 취소된 차수 번호는 다시 쓰지 않는다
        s.get(WdRepair, r2["repair_seq"]).exc_at = s.get(WdRepair, r2["repair_seq"]).opened_at
        assert wd.joint_cancel_repair(r2["repair_seq"], "x", session=s)["code"] == "repair_started"


def test_limit_counts_only_live_repairs(db, sc):  # 12 보수 차수: 취소된 차수는 한도에 세지 않는다(번호는 다시 쓰지 않는다)
    set_env(db, "wd.repair_max", "1")
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-L1", sc.rw, session=s)
        assert r["over_limit"] is False
        wd.joint_cancel_repair(r["repair_seq"], "취소", session=s)
        r2 = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-L1", sc.rw, session=s)
        assert r2["repair_rev"] == 2 and r2["over_limit"] is False  # 번호는 R2, 한도(1)에는 걸리지 않는다
        assert s.get(WdRepair, r2["repair_seq"]).over_limit is False


def test_correct_previous_rev_judgement(db, sc):  # 12 검사 반영의 세부: 앞 차수(R0) 판정 정정
    corr = lambda s, v: wd.joint_set_inspected(sc.joints[0], {"insp_seq": 7000, "insp_no": "QI-T-R1", "insp_item_seq": insp_item_seq(s, "RT"),  # noqa: E731
                                                              "insp_date": date(2027, 1, 19)}, v, session=s)  # repair_rev 생략
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-C1", sc.rw, session=s)
        out = corr(s, "합격")  # R1이 열린 채 R0을 불합격 → 합격 정정
        assert out["ok"] and out["repair_rev"] == 0 and code_name(out["to_status"]) == "불합격"  # 이음 상태는 그대로
        assert out["open_repair"] == {"repair_seq": r["repair_seq"], "repair_rev": 1}
        n0 = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == sc.joints[0], WdJointNde.repair_rev == 0)).one()
        assert code_name(n0.req_status) == "합격"
        # 05가 부적합 취소로 보수를 닫으면 이음 상태를 R0 판정으로 다시 계산한다
        assert wd.joint_cancel_repair(r["repair_seq"], "정정으로 부적합 취소", session=s)["ok"]
        assert code_name(_j(s, sc).status) == "합격" and _j(s, sc).repair_rev == 0
    with db() as s:  # 보수에 기록이 생긴 뒤에는 정정 거절, 아무것도 바꾸지 않는다
        corr(s, "불합격")
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-C2", sc.rw, session=s)
        s.get(WdRepair, r["repair_seq"]).exc_at = s.get(WdRepair, r["repair_seq"]).opened_at
        out = corr(s, "합격")
        assert out["ok"] is False and out["code"] == "repair_started"
        n0 = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == sc.joints[0], WdJointNde.repair_rev == 0)).one()
        assert code_name(n0.req_status) == "불합격" and code_name(_j(s, sc).status) == "불합격"


def test_excavation_rules_and_repair_flow(db, sc, pop_worker, monkeypatch):  # 5.5 ①③④, 7.11 보수 준비·보수 용접·보수 완료·PWHT 다시 요구
    checker = pop_worker("TRP-CHK", groups=("FOREMAN",), name="확인반장")
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-4", sc.rw, session=s)
        j = _j(s, sc)
        from mes.modules.ht.models import HtCharge  # noqa: F401  PWHT가 반영돼 있던 이음(B-1-4)

        j.pwht_done_at = j.welded_at
    rs = start_weld_result(db, sc, wo_seq=sc.rw, h=10, m=30)
    a = actor(sc)
    body = {"exc_method": "그라인딩", "exc_depth_mm": "1.5", "exc_check": "PT", "exc_judge": "합격"}
    with pytest.raises(Conflict) as e:  # 보수 준비 전 패스
        with db() as s:
            ws.pass_start(sc.rw, sc.joints[0], pass_body(sc, 0, "루트"), a, session=s)
    assert e.value.code == "WD_REPAIR_NOT_PREPARED"
    monkeypatch.setattr(nc_s, "ncr_repair_allowed", lambda ncr_seq, *, session=None: {"ok": False, "message": "공인검사원 동의 대기 — NCR-T-4"})
    with pytest.raises(Conflict) as e:
        with db() as s:
            rp.repair_excavate(r["repair_seq"], sc.rw, body, a, checker, session=s)
    assert e.value.code == "WD_REPAIR_NOT_ALLOWED" and "동의 대기" in e.value.message
    monkeypatch.setattr(nc_s, "ncr_repair_allowed", lambda ncr_seq, *, session=None: {"ok": True, "message": ""})
    with db() as s:
        with pytest.raises(Forbidden) as e:
            rp.repair_excavate(r["repair_seq"], sc.rw, body, a, None, session=s)
        assert e.value.code == "need_foreman"
        with pytest.raises(Forbidden) as e:
            rp.repair_excavate(r["repair_seq"], sc.rw, body, a, sc.worker, session=s)
        assert e.value.code == "self_verify"
        with pytest.raises(Invalid) as e:  # 제거한 사람은 로그인 작업자로 고정: 본문으로 다른 사번을 적어도(확인한 반장 본인이라도) 통과하지 못한다
            rp.repair_excavate(r["repair_seq"], sc.rw, {**body, "exc_by": "TRP-CHK"}, a, checker, session=s)
        assert e.value.code == "exc_by_mismatch"
        x = rp.repair_excavate(r["repair_seq"], sc.rw, {**body, "exc_judge": "불합격"}, a, checker, session=s)
        assert x["prepared"] is False and code_name(_j(s, sc).status) == "불합격"
        x = rp.repair_excavate(r["repair_seq"], sc.rw, body, a, checker, session=s)
        assert x["prepared"] and x["status_name"] == "보수중" and code_name(_j(s, sc).status) == "보수"
        with pytest.raises(Conflict) as e:  # 보수중에는 다시 보수 준비 안 함
            rp.repair_excavate(r["repair_seq"], sc.rw, body, a, checker, session=s)
        assert e.value.code == "WD_JOINT_STATE"
        with pytest.raises(Conflict) as e:  # 보수 차수는 취부가 없다
            ws.fitup_save(sc.rw, sc.joints[0], fitup_body(sc), a, session=s)
        assert e.value.code == "WD_JOINT_STATE"
        assert wd.wo_weld_done(sc.rw, session=s)["pending_joints"] == [f"{sc.joint_nos[0]}(R1)"]
        p = ws.pass_start(sc.rw, sc.joints[0], pass_body(sc, 0, "루트", confirm_other_wo=True), a, session=s)  # 7.9 6: 보수 차수는 취부 대신 제거 확인
        ws.pass_end(p["pass_seq"], a, session=s)
        c = ws.weld_complete(p["weld_seq"], sc.rw, {"vt_judge": "합격", "confirm_no_cap": True}, a, session=s)
        assert c["joint_status_name"] == "검사대기" and c["pwht_reset"] is True
        rep, j = s.get(WdRepair, r["repair_seq"]), _j(s, sc)
        assert code_name(rep.status) == "용접완료" and rep.pwht_reset and j.pwht_done_at is None
        evs = [code_name(h.event) for h in s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq).order_by(WdJointHist.hist_seq))]
        assert evs[-3:] == ["용접시작", "PWHT해제", "보수완료"] and "보수시작" in evs
        assert wd.wo_weld_done(sc.rw, session=s)["done"] is True
        assert rs


def test_repair_wps_change(db, sc):  # 5.21 ① 보수 WPS 바꾸기: 시작 전에만, 유효 개정만
    from types import SimpleNamespace

    u = SimpleNamespace(user_seq=1, emp_seq=None)
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-5", sc.rw, session=s)
        w2 = make_wps(s, "WPS-TRP-NEW", layers=[("루트", "GTAW", "ER70S-2"), ("캡", "GTAW", "ER70S-2")])
        rp.repair_wps_change(r["repair_seq"], w2.rev.wps_rev_seq, None, "보수 WPS 지정", u, session=s)
        assert s.get(WdRepair, r["repair_seq"]).repair_wps_rev_seq == w2.rev.wps_rev_seq
        assert wd.joint_list(sc.rw, session=s)[0]["wps_no"] == "WPS-TRP-NEW"
        s.get(WdRepair, r["repair_seq"]).status = code("4510", "보수중", session=s)
        with pytest.raises(Conflict) as e:
            rp.repair_wps_change(r["repair_seq"], w2.rev.wps_rev_seq, None, "x", u, session=s)
        assert e.value.code == "repair_started"


def test_repair_uses_effective_rev(db, sc):  # 7.11 3: 이음 WPS 개정이 폐지됐으면 같은 WPS의 유효 개정, 조합 번호로 맞춤
    with db() as s:
        j = _j(s, sc)
        old = s.get(WdWpsRev, j.wps_rev_seq)
        old.status = code("1510", "폐지", session=s)
        from mes.modules.wd.models import WdWps

        w = s.get(WdWps, old.wps_seq)
        new = make_wps(s, rev_no="2", wps=w, layers=[("루트", "GTAW", "ER70S-2")])
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-6", sc.rw, session=s)
        rep = s.get(WdRepair, r["repair_seq"])
        assert rep.repair_wps_rev_seq == new.rev.wps_rev_seq and rep.repair_combo_seq == new.combos[0].combo_seq


def test_ncr_unknown_blocks_prep(db, sc, pop_worker, monkeypatch):  # 상-1: 05 허락 판정이 미구현이거나 예외면 막는다(fail-closed)
    checker = pop_worker("TRP-CHK2", groups=("FOREMAN",), name="확인반장2")
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-U1", sc.rw, session=s)
    start_weld_result(db, sc, wo_seq=sc.rw, h=10, m=30)
    body = {"exc_method": "그라인딩", "exc_depth_mm": "1.5", "exc_check": "PT", "exc_judge": "합격"}
    for fn in (None, lambda ncr_seq, *, session=None: (_ for _ in ()).throw(RuntimeError("boom"))):
        if fn is not None:
            monkeypatch.setattr(nc_s, "ncr_repair_allowed", fn)  # 아니면 지금 05의 NotImplementedError 그대로
        with pytest.raises(Conflict) as e:
            with db() as s:
                rp.repair_excavate(r["repair_seq"], sc.rw, body, actor(sc), checker, session=s)
        # 05 구현 뒤(2026-12-10): 진짜 판정은 없는 부적합(31)을 "부적합 없음"으로 막고, 예외는 "확인할 수 없음"으로 막는다
        assert e.value.code == "WD_REPAIR_NOT_ALLOWED" and ("확인할 수 없음" in e.value.message if fn else "부적합 없음" in e.value.message)


def test_demo_hpev_cw_017(db, pop_worker, weld_env, monkeypatch):  # 시연(개요 10.3, 04 7.18): 용접 → RT 불합격 → R1 → 만료 용접사 막힘 → 다른 용접사 보수 → 합격
    sc = weld_scene(db, pop_worker, "D7", n_joints=1, stamp="W-T07")
    song = pop_worker("TDEMO-19", groups=("WORKER",), name="송시험", ext=True)
    checker = pop_worker("TDEMO-QC", groups=("FOREMAN",), name="반장시험")
    with db() as s:
        j = s.get(WdJoint, sc.joints[0])
        j.joint_no = "TDHPEV-CW-017"
        w19 = make_welder(s, song, "W-T19")
        add_wpq(s, w19, "GTAW", date(2026, 1, 8), wpq_no="WQ-T19-GT")  # 연속성 만료 2026-07-08
        from mes.modules.wd import cons_services as cs

        song_issue = cs.cons_issue(sc.cons_tag, song, sc.wo, "1", session=s).issue_seq
    fake_inputs(monkeypatch)
    monkeypatch.setattr(nc_s, "ncr_repair_allowed", lambda ncr_seq, *, session=None: {"ok": True, "message": ""})  # 05 허락 판정(미구현이면 막힌다)
    # 2027-01-19 08:00 실적(박서준 역할 용접사, 송지호 보조) — 취부·가용접·루트·필러·캡·용접 완료
    r0 = start_weld_result(db, sc, workers=[{"worker_seq": sc.worker, "role": "용접사"}, {"worker_seq": song, "role": "보조"}])
    a = actor(sc)
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, tack={"cons_issue_seq": sc.issue_seq, "preheat_c": 18}), a, session=s)
        for layer in ("루트", "필러", "캡"):
            p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, 0, layer), a, session=s)
            ws.pass_end(p["pass_seq"], a, session=s)
        assert ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격", "stamp_marked": True}, a, session=s)["joint_status_name"] == "검사대기"
        assert wd.wo_weld_done(sc.wo, session=s) == {"done": True, "welded": 1, "total": 1, "pending_joints": [], "message": "이음 1개 용접 완료"}
    freeze(at(11))
    close_result(db, sc, r0)
    # 05 확정: RT 불합격
    assert code_name(fail_rt(db, sc, no="QI-T-00118")["to_status"]) == "불합격"
    # IF-MES-08 재작업지시 → 05 → joint_start_repair(R1)
    rw = rework_wo(db, sc, "TDEMO0012")
    with db() as s:
        r = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-0031", rw, session=s)
        assert r["repair_rev"] == 1
        assert wd.wo_weld_done(rw, session=s)["message"] == "보수 용접 안 된 이음 1개: TDHPEV-CW-017(R1)"
        assert wd.wo_weld_done(sc.wo, session=s)["done"] is True  # R0 용접은 끝났으므로 원작업지시는 센다
    # 보수 실적: 송지호(만료)와 박서준 모두 용접사로
    start_weld_result(db, sc, wo_seq=rw, h=13, workers=[{"worker_seq": song, "role": "용접사"}, {"worker_seq": sc.worker, "role": "용접사"}])
    with db() as s:
        rp.repair_excavate(r["repair_seq"], rw, {"exc_method": "그라인딩", "exc_check": "PT", "exc_judge": "합격"}, a, checker, session=s)
    with pytest.raises(Conflict) as e:  # 자격 만료 용접사의 보수 패스는 막힘
        with db() as s:
            ws.pass_start(rw, sc.joints[0], pass_body(sc, 0, "루트", welder_worker_seq=song, cons_issue_seq=song_issue), actor(sc, song), session=s)
    assert e.value.code == "WD_QUAL_EXPIRED" and "2026-07-08" in e.value.message
    with db() as s:
        for layer in ("루트", "캡"):
            p = ws.pass_start(rw, sc.joints[0], pass_body(sc, 0, layer, confirm_other_wo=True), a, session=s)
            ws.pass_end(p["pass_seq"], a, session=s)
        c = ws.weld_complete(p["weld_seq"], rw, {"vt_judge": "합격", "stamp_marked": True}, a, session=s)
        assert c["joint_status_name"] == "검사대기" and wd.wo_weld_done(rw, session=s)["done"] is True
        res = wd.joint_set_inspected(sc.joints[0], {"insp_seq": 9001, "insp_no": "QI-T-00200", "insp_item_seq": insp_item_seq(s, "RT"),
                                                    "insp_date": date(2027, 1, 25)}, "합격", session=s)
        assert res["repair_rev"] == 1 and res["to_status_name"] == "합격"
        assert code_name(s.get(WdRepair, r["repair_seq"]).status) == "합격"
        g = wd.joint_get(sc.joints[0], session=s)
        assert [(w["repair_rev"], w["stamp_no"]) for w in g["welders"]] == [(0, "W-T07"), (1, "W-T07")]
