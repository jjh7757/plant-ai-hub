"""PWHT 차지 처리(04 7.14절, 5.22절, 6.7절, 7.17절). 계획 → 장입 → 가열 → 출로 → 차트 판독 → 판정."""

from __future__ import annotations

import re
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.ht import charge_services as cs
from mes.modules.ht.models import HtCharge, HtChargeItem, HtChargeLog, HtTc
from mes.modules.mt import services as mt_services
from mes.modules.nt.models import NtItem
from mes.modules.wd.models import WdJoint, WdJointHist

from ..wd.helpers import make_joint, make_wps
from ..wo.helpers import make_plan, make_wo
from .helpers import (
    COMBO, attempt, chart_file, fake_open, good_readings, load_all, plan_charge, ready_for_judge, run_through, scene, second_ht_wo,
)

T0 = datetime(2027, 1, 18, 9, 30, 0)


def _st(s, ch):
    return code_name(ch.status, session=s)


def _notes(s, rule_cd: str) -> list[str]:
    from mes.modules.nt.models import NtRule

    seq = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == rule_cd)).one()
    return [i.message for i in s.scalars(select(NtItem).where(NtItem.rule_seq == seq))]


# ---------------------------------------------------------------- 계획


def test_plan_creates_numbered_charge_and_log(db):  # 7.14 계획: 차지번호 next_no('HT_CHARGE', 계획일), 상태 계획, 기록 `계획`
    with db() as s:
        sc = scene(s, "P1")
        ch = plan_charge(s, sc, plan_at=datetime(2027, 1, 18, 9, 0))
        assert re.fullmatch(r"HT-2027-\d{4}", ch.charge_no)
        assert _st(s, ch) == "계획" and code_name(ch.ht_kind, session=s) == "노내전체"
        items = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
        assert [i.wo_seq for i in items] == [sc.ht.wo_seq] and items[0].item_seq == sc.ht.item_seq and items[0].pjt_no == "T-PJT-P1"
        logs = list(s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == ch.charge_seq)))
        assert [code_name(x.event, session=s) for x in logs] == ["계획"]
        second = plan_charge(s, scene(s, "P1b"), plan_at=datetime(2027, 1, 19, 9, 0))
        assert int(second.charge_no[-4:]) == int(ch.charge_no[-4:]) + 1


def test_plan_requires_fields_and_items(db):  # 5.22 머리 ★: 구분·계획 장입·열처리로·기록계 / 장입 행
    with db() as s:
        sc = scene(s, "P2")
        base = {"plant_seq": sc.plant_seq, "ht_kind": code("4515", "노내전체", session=s), "plan_load_at": T0,
                "furnace_gauge_no": sc.furnace, "recorder_gauge_no": sc.recorder}
        row = [{"_state": "A", "erp_wo_no": sc.ht.erp_wo_no}]
        for k in ("furnace_gauge_no", "recorder_gauge_no", "plan_load_at"):
            with pytest.raises(Invalid):
                cs.charge_save({**base, k: ""}, row, [], session=s)
        with pytest.raises(Invalid) as e:
            cs.charge_save(base, [], [], session=s)
        assert e.value.code == "no_items"
        with pytest.raises(Invalid) as e:
            cs.charge_save({**base, "furnace_gauge_no": "NO-SUCH-GAUGE"}, row, [], session=s)
        assert e.value.code == "no_such_gauge"


def test_target_is_strictest_of_combos(db):  # 7.14 목표 계산: 하한=최댓값, 상한=최솟값, 유지=최댓값, 속도·장입출로=최솟값
    combos = [dict(COMBO), dict(COMBO, pwht_temp_min_c=610, pwht_temp_max_c=630, pwht_hold_min=120, pwht_heat_rate_max=80,
                                pwht_cool_rate_max=150, pwht_load_max_c=350, pwht_rate_from_c=400)]
    with db() as s:
        sc = scene(s, "T1", combos=combos)
        j2 = make_joint(s, sc.wps.rev, sc.wps.combos[1], "THTT1-CW-701", wo=sc.weld, status="검사대기", pwht_req=True, welded_at=T0)
        assert j2.combo_seq == sc.wps.combos[1].combo_seq
        ch = plan_charge(s, sc)
        assert (ch.tgt_temp_min_c, ch.tgt_temp_max_c, ch.tgt_hold_min) == (610, 630, 150)
        assert (ch.tgt_rate_from_c, ch.tgt_heat_rate_max, ch.tgt_cool_rate_max, ch.tgt_load_max_c) == (400, 80, 120, 350)
        t = cs.calc_target("노내전체", [{"wo_seq": sc.ht.wo_seq, "item_seq": sc.ht.item_seq, "joint_seq": None}], session=s)
        assert t["joint_count"] == 3 and len(t["combos"]) == 2
        strict = {c["combo_no"]: c["strictest"] for c in t["combos"]}
        assert "유지 온도 하한" in strict[2] and "최소 유지(분)" in strict[1]  # 어느 조합이 가장 엄한지


def test_target_conflict_blocks_save(db):  # 7.14 목표 계산·5.22 ③: 하한 > 상한이면 저장을 막는다
    combos = [dict(COMBO), dict(COMBO, pwht_temp_min_c=660, pwht_temp_max_c=700)]
    with db() as s:
        sc = scene(s, "T2", combos=combos)
        make_joint(s, sc.wps.rev, sc.wps.combos[1], "THTT2-CW-701", wo=sc.weld, status="검사대기", pwht_req=True, welded_at=T0)
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc)
        assert e.value.code == "target_conflict" and "함께 열처리할 수 없는 조건" in e.value.message


def test_no_covered_joint_warns_but_saves(db):  # 7.14 목표 계산: 덮는 이음이 없으면 경고 "PWHT 요구 이음 없음", 계획은 받는다
    with db() as s:
        sc = scene(s, "T3", joints=0)
        head = {"plant_seq": sc.plant_seq, "ht_kind": code("4515", "노내전체", session=s), "plan_load_at": T0,
                "furnace_gauge_no": sc.furnace, "recorder_gauge_no": sc.recorder}
        ch, warnings = cs.charge_save(head, [{"_state": "A", "erp_wo_no": sc.ht.erp_wo_no}], [], session=s)
        assert warnings == ["PWHT 요구 이음 없음"] and (ch.tgt_temp_min_c, ch.tgt_temp_max_c, ch.tgt_hold_min) == (0, 0, 0)


def test_covered_joints_whole_furnace(db):  # 7.14 덮는 이음: pwht_req=1이고 현재 차수 용접이 끝났고 무효가 아닌 것
    with db() as s:
        sc = scene(s, "C1")
        unwelded = make_joint(s, sc.wps.rev, sc.wps.combos[0], "THTC1-CW-801", wo=sc.weld, pwht_req=True)  # 아직 용접 안 됨
        voided = make_joint(s, sc.wps.rev, sc.wps.combos[0], "THTC1-CW-802", wo=sc.weld, pwht_req=True, welded_at=T0, is_void=True)
        nos = [j.joint_no for j in cs.covered_joints("노내전체", sc.ht.wo_seq, sc.ht.item_seq, None, session=s)]
        assert nos == [j.joint_no for j in sc.joints]
        assert unwelded.joint_no not in nos and voided.joint_no not in nos and sc.plain.joint_no not in nos


def test_covered_joints_include_lower_item_via_lineage(db, monkeypatch):  # 7.14 덮는 이음: 생산 Lot으로 투입된 하위 품목의 이음(mt_lineage_input)
    with db() as s:
        sc = scene(s, "C2")
        lower_plan = make_plan(s, "T-PLAN-HTC2L", plant_seq=sc.plant_seq)
        lower_wo = make_wo(s, lower_plan, "THTC2L01", "P50", "진행")
        low = make_joint(s, sc.wps.rev, sc.wps.combos[0], "THTC2-LO-001", wo=lower_wo, pwht_req=True, welded_at=T0)
        rows = [{"input_kind_name": "생산Lot", "prod_lot_plan_no": lower_plan.erp_plan_no, "status_name": "투입"},
                {"input_kind_name": "생산Lot", "prod_lot_plan_no": "T-PLAN-NONE", "status_name": "취소"}]
        monkeypatch.setattr(mt_services, "mt_lineage_input", lambda wo_seq, *, session=None: rows)
        nos = [j.joint_no for j in cs.covered_joints("노내전체", sc.ht.wo_seq, sc.ht.item_seq, None, session=s)]
        assert low.joint_no in nos and len(nos) == 3


def test_local_requires_joint_that_needs_pwht(db):  # 7.14 국부 PWHT: 장입 행마다 이음, 열처리 대상이 아닌 이음은 막는다
    with db() as s:
        sc = scene(s, "L1")
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc, kind="국부", joints=[""])
        assert e.value.code == "joint_required"
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc, kind="국부", joints=[sc.plain.joint_no])  # pwht_req = 0
        assert e.value.code == "joint_not_pwht"
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc, kind="국부", joints=["NO-SUCH"])
        assert e.value.code == "no_such_joint"
        voided = make_joint(s, sc.wps.rev, sc.wps.combos[0], "THTL1-CW-803", wo=sc.weld, pwht_req=True, is_void=True)
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc, kind="국부", joints=[voided.joint_no])
        assert e.value.code == "joint_void"
        ch = plan_charge(s, sc, kind="국부", joints=[sc.joints[0].joint_no])
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        assert it.joint_seq == sc.joints[0].joint_seq


def test_same_joint_cannot_be_in_two_open_charges(db):  # 7.14 계획 ②: 같은 이음의 중복 장입(열린 차지 사이, 같은 차지 안)
    with db() as s:
        sc = scene(s, "L2")
        wo2 = second_ht_wo(s, sc)
        first = plan_charge(s, sc, kind="국부", joints=[sc.joints[0].joint_no])
        with pytest.raises(Conflict) as e:
            attempt(s, lambda: plan_charge(s, sc, kind="국부", wos=[wo2], joints=[sc.joints[0].joint_no]))
        assert e.value.code == "joint_in_other_charge" and first.charge_no in e.value.message
        wo3 = second_ht_wo(s, sc, "03")
        with pytest.raises(Conflict) as e:  # 같은 차지에 같은 이음 두 번
            attempt(s, lambda: plan_charge(s, sc, kind="국부", wos=[wo2, wo3], joints=[sc.joints[1].joint_no, sc.joints[1].joint_no]))
        assert e.value.code == "joint_dup"
        # 한 작업지시가 국부에서 이음이 다르면 한 차지에 둘 이상의 행으로 실릴 수 있다 — 다른 열린 차지에 없다면
        cs.charge_cancel(first.charge_seq, "시험", by_user=1, session=s)
        two = plan_charge(s, sc, kind="국부", wos=[sc.ht, sc.ht], joints=[sc.joints[0].joint_no, sc.joints[1].joint_no])
        assert len(list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == two.charge_seq)))) == 2


def test_wo_in_only_one_open_charge(db):  # 7.14 계획: 한 작업지시는 열린 차지 하나에만 실린다(5.22 ②)
    with db() as s:
        sc = scene(s, "W1")
        first = plan_charge(s, sc)
        with pytest.raises(Conflict) as e:
            plan_charge(s, sc)
        assert e.value.code == "wo_in_other_charge" and first.charge_no in e.value.message
        cs.charge_cancel(first.charge_seq, "시험", by_user=1, session=s)  # 취소하면 다시 실을 수 있다
        assert _st(s, plan_charge(s, sc)) == "계획"


def test_wo_must_be_p60_and_active(db):  # 7.14 계획: 장입 행은 공정 P60의 배분·진행 작업지시
    with db() as s:
        sc = scene(s, "W2")
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc, wos=[sc.weld])
        assert e.value.code == "wo_not_p60"
        done = make_wo(s, sc.plan, "THTHW2X1", "P60", "접수")  # 접수 상태(배분 전)
        with pytest.raises(Invalid) as e:
            plan_charge(s, sc, wos=[done])
        assert e.value.code == "wo_status"
        with pytest.raises(Invalid) as e:
            cs.charge_save({"plant_seq": sc.plant_seq, "ht_kind": "노내전체", "plan_load_at": T0, "furnace_gauge_no": sc.furnace,
                            "recorder_gauge_no": sc.recorder}, [{"_state": "A", "erp_wo_no": "NOPE"}], [], session=s)
        assert e.value.code == "no_such_wo"


def test_update_items_and_tcs_by_state(db, monkeypatch):  # 7.14 계획: 장입 행 추가·빼기, 열전대. 가열 뒤에는 잠긴다
    with db() as s:
        sc = scene(s, "U1")
        wo2 = second_ht_wo(s, sc)
        ch = plan_charge(s, sc, tcs=2)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        head = {"plant_seq": sc.plant_seq}
        cs.charge_save(head, [{"_state": "A", "erp_wo_no": wo2.erp_wo_no, "position": "대차 2"}], [], charge_seq=ch.charge_seq, session=s)
        rows = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
        assert [r.line_no for r in rows] == [1, 2]
        cs.charge_save(head, [{"_state": "D", "ci_seq": rows[1].ci_seq}], [], charge_seq=ch.charge_seq, session=s)
        assert len(list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))) == 1
        tc1 = s.scalars(select(HtTc.tc_seq).where(HtTc.charge_seq == ch.charge_seq).order_by(HtTc.tc_seq)).first()
        cs.charge_save(head, [], [{"_state": "U", "tc_seq": tc1, "tc_no": "TC9", "location": "쉘 중앙", "ci_line_no": 1}],
                       charge_seq=ch.charge_seq, session=s)
        assert "TC9" in [t.tc_no for t in s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq))]
        with pytest.raises(Invalid):  # 열전대 번호 겹침
            attempt(s, lambda: cs.charge_save(head, [], [{"_state": "A", "tc_no": "TC9", "location": "x"}], charge_seq=ch.charge_seq, session=s))
        assert ch.tc_count == 2
        fake_open(monkeypatch, {sc.ht.wo_seq: 9001})
        load_all(s, ch)
        with pytest.raises(Conflict) as e:  # 장입된 행은 뺄 수 없다
            cs.charge_save(head, [{"_state": "D", "ci_seq": it.ci_seq}], [], charge_seq=ch.charge_seq, session=s)
        assert e.value.code == "ht_locked"
        cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)
        with pytest.raises(Conflict):  # 가열 중 장입 목록·열전대 추가 금지
            cs.charge_save(head, [{"_state": "A", "erp_wo_no": wo2.erp_wo_no}], [], charge_seq=ch.charge_seq, session=s)
        with pytest.raises(Conflict):
            cs.charge_save(head, [], [{"_state": "A", "tc_no": "TC7", "location": "x"}], charge_seq=ch.charge_seq, session=s)
        cs.charge_save(head, [], [{"_state": "U", "tc_seq": tc1, "tc_no": "TC9", "location": "쉘 중앙(정정)"}], charge_seq=ch.charge_seq, session=s)  # 위치 정정은 된다
        with pytest.raises(Invalid) as e:  # 판독값은 출로 뒤
            cs.charge_save(head, [], [{"_state": "U", "tc_seq": tc1, "tc_no": "TC9", "location": "x", "hold_min_c": 600, "hold_max_c": 620}],
                           charge_seq=ch.charge_seq, session=s)
        assert e.value.code == "not_unloaded"


# ---------------------------------------------------------------- 장입·가열 시작·출로


def test_load_needs_open_result(db, monkeypatch):  # 5.7 ① 장입은 이 작업지시의 열린 실적에 묶인다
    with db() as s:
        sc = scene(s, "O1")
        ch = plan_charge(s, sc, tcs=2)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        table = fake_open(monkeypatch, {})
        with pytest.raises(Conflict) as e:
            cs.charge_load(it.ci_seq, position="대차 1", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "no_open_result"
        table[sc.ht.wo_seq] = 9101
        r = cs.charge_load(it.ci_seq, position="대차 1", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)
        assert r["status_name"] == "장입" and r["result_seq"] == 9101 and it.load_result_seq == 9101 and it.loaded_by == 1
        fake_open(monkeypatch, {sc.ht.wo_seq: 9101}, paused=True)
        with pytest.raises(Conflict):
            cs.charge_load(it.ci_seq, position="x", load_temp_c=1, worker_seq=1, term_seq=None, now=T0, session=s)  # 이미 장입(상태 우선) 또는 정지


def test_load_validations(db, monkeypatch):  # 5.7 [장입]: 위치★·장입 온도★, 이미 장입한 행, 정지 중 실적
    with db() as s:
        sc = scene(s, "O2")
        ch = plan_charge(s, sc, tcs=2)
        ch2 = s.get(HtCharge, ch.charge_seq)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        it.position = ""
        fake_open(monkeypatch, {sc.ht.wo_seq: 9102}, paused=True)
        with pytest.raises(Invalid) as e:
            cs.charge_load(it.ci_seq, position=" ", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "missing_field"
        with pytest.raises(Invalid):
            cs.charge_load(it.ci_seq, position="대차", load_temp_c=None, worker_seq=1, term_seq=None, now=T0, session=s)
        with pytest.raises(Conflict) as e:  # 정지 중
            cs.charge_load(it.ci_seq, position="대차", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "paused"
        fake_open(monkeypatch, {sc.ht.wo_seq: 9102})
        cs.charge_load(it.ci_seq, position="대차", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)
        with pytest.raises(Conflict) as e:
            cs.charge_load(it.ci_seq, position="대차", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "already_loaded" and ch2.load_start_at == T0 and ch2.load_end_at == T0


def test_load_blocked_by_expired_gauge_with_notice(db, monkeypatch):  # 7.14 장입: 05 gauge_valid가 거짓이면 막는다(ht.gauge_check), HT-GAUGE-INVALID
    with db() as s:
        sc = scene(s, "G1", valid=False)
        ch = plan_charge(s, sc, tcs=2)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        fake_open(monkeypatch, {sc.ht.wo_seq: 9103})
        with pytest.raises(cs.HtGaugeBlocked) as e:
            cs.charge_load(it.ci_seq, position="대차", load_temp_c=180, worker_seq=1, term_seq=None, crew_seq=sc.ht.crew_seq, now=T0, session=s)
        assert e.value.code == "HT_GAUGE_INVALID" and sc.furnace in e.value.message and sc.recorder in e.value.message
        msgs = _notes(s, "HT-GAUGE-INVALID")
        assert any(ch.charge_no in m and sc.furnace in m and "교정 만료" in m for m in msgs)
        assert it.loaded_at is None and _st(s, ch) == "계획"
        assert any(sc.furnace in m for m in _notes(s, "CL-BLOCKED"))  # 05 CL-BLOCKED: 막은 직후 알린다


def test_load_blocked_when_gauge_unknown(db, monkeypatch):  # 계측기 유효를 판정하지 못하면(예외·None) 막는다(fail-closed) + CL-BLOCKED
    with db() as s:
        sc = scene(s, "G1X", valid=True)
        ch = plan_charge(s, sc, tcs=2)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        fake_open(monkeypatch, {sc.ht.wo_seq: 9104})

        def boom(*a, **k):
            raise RuntimeError("05 down")

        monkeypatch.setattr(cs, "gauge_valid", boom)
        assert cs.gauge_state(sc.furnace, T0, session=s)["valid"] is None
        with pytest.raises(cs.HtGaugeBlocked) as e:
            cs.charge_load(it.ci_seq, position="대차", load_temp_c=180, worker_seq=1, term_seq=None, crew_seq=sc.ht.crew_seq, now=T0, session=s)
        assert e.value.code == "HT_GAUGE_INVALID" and it.loaded_at is None
        assert any(sc.furnace in m for m in _notes(s, "CL-BLOCKED"))


def test_gauge_check_setting_off_allows_load(db, monkeypatch):  # 3.2 `ht.gauge_check`를 끄면 막지 않는다
    from mes.modules.sy.models import SyEnv

    with db() as s:
        sc = scene(s, "G2", valid=False)
        env = s.scalars(select(SyEnv).where(SyEnv.env_key == "ht.gauge_check")).one()
        env.env_value = "0"
        s.flush()
        ch = plan_charge(s, sc, tcs=2)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        fake_open(monkeypatch, {sc.ht.wo_seq: 9104})
        assert cs.charge_load(it.ci_seq, position="대차", load_temp_c=180, worker_seq=1, term_seq=None, now=T0, session=s)["status_name"] == "장입"


def test_load_temperature_over_limit_only_marks(db, monkeypatch):  # 7.14 장입: 목표 장입 상한을 넘으면 표시만 한다
    with db() as s:
        sc = scene(s, "H1")
        ch = plan_charge(s, sc, tcs=2)
        it = s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)).one()
        fake_open(monkeypatch, {sc.ht.wo_seq: 9105})
        r = cs.charge_load(it.ci_seq, position="대차", load_temp_c=450, worker_seq=1, term_seq=None, now=T0, session=s)
        assert r["load_over"] is True and "상한을 넘었" in r["message"]
        log = s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == ch.charge_seq).order_by(HtChargeLog.log_seq.desc())).first()
        assert "초과" in log.detail and log.result_seq == 9105 and code_name(log.event, session=s) == "장입"
        assert cs.charge_view(ch, session=s)["items"][0]["load_over"] is True


def test_heat_start_rules(db, monkeypatch):  # 7.14 가열 시작: 모든 행 장입 + 열전대 수 ≥ ht.tc_min, 열린 실적
    with db() as s:
        sc = scene(s, "H2")
        wo2 = second_ht_wo(s, sc)
        ch = plan_charge(s, sc, wos=[sc.ht, wo2], tcs=1)
        its = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
        fake_open(monkeypatch, {sc.ht.wo_seq: 9106, wo2.wo_seq: 9107})
        with pytest.raises(Conflict) as e:  # 장입 전
            cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "bad_state"
        cs.charge_load(its[0].ci_seq, position="대차 1", load_temp_c=100, worker_seq=1, term_seq=None, now=T0, session=s)
        with pytest.raises(Conflict) as e:  # 모든 행이 장입되지 않음
            cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "not_all_loaded"
        cs.charge_load(its[1].ci_seq, position="대차 2", load_temp_c=100, worker_seq=1, term_seq=None, now=T0 + timedelta(minutes=5), session=s)
        with pytest.raises(Conflict) as e:  # 열전대 1개 < 2
            cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "tc_short"
        cs.charge_save({}, [], [{"_state": "A", "tc_no": "TC2", "location": "노즐"}], charge_seq=ch.charge_seq, session=s)
        fake_open(monkeypatch, {})
        with pytest.raises(Conflict) as e:  # 열린 실적 없음
            cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "no_open_result"
        fake_open(monkeypatch, {wo2.wo_seq: 9107})  # 장입한 작업지시 중 하나의 열린 실적이면 된다
        r = cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0 + timedelta(minutes=10), session=s)
        assert r["status_name"] == "가열" and ch.heat_start_at == T0 + timedelta(minutes=10) and ch.load_end_at == T0 + timedelta(minutes=5)
        with pytest.raises(Conflict):  # 이미 가열
            cs.charge_heat_start(ch.charge_seq, wo_seq=None, worker_seq=1, term_seq=None, now=T0, session=s)


def test_unload_flow_and_abort(db, monkeypatch):  # 7.14 출로: 첫 출로에서 상태 출로. 가열 전 중단은 상태 그대로(취소할 수 있게)
    with db() as s:
        sc = scene(s, "X1")
        wo2 = second_ht_wo(s, sc)
        ch = plan_charge(s, sc, wos=[sc.ht, wo2], tcs=2)
        its = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
        fake_open(monkeypatch, {sc.ht.wo_seq: 9108, wo2.wo_seq: 9109})
        with pytest.raises(Conflict) as e:
            cs.charge_unload(its[0].ci_seq, unload_temp_c=200, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "bad_state"  # 계획 상태
        cs.charge_load(its[0].ci_seq, position="a", load_temp_c=100, worker_seq=1, term_seq=None, now=T0, session=s)
        with pytest.raises(Conflict) as e:  # 장입하지 않은 행
            cs.charge_unload(its[1].ci_seq, unload_temp_c=200, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "not_loaded"
        with pytest.raises(Conflict) as e:  # 장입돼 있으면 취소 전에 출로를 먼저
            cs.charge_cancel(ch.charge_seq, "중단", by_user=1, session=s)
        assert e.value.code == "loaded_items"
        cs.charge_unload(its[0].ci_seq, unload_temp_c=200, worker_seq=1, term_seq=None, now=T0, session=s)  # 가열 전 중단
        assert _st(s, ch) == "장입"
        assert _st(s, cs.charge_cancel(ch.charge_seq, "중단", by_user=1, session=s)) == "취소"


def test_unload_after_heat_sets_unloaded_status(db, monkeypatch):  # 7.14 출로: 가열 뒤 첫 출로 → 출로, 마지막 출로의 시각이 unload_end_at
    with db() as s:
        sc = scene(s, "X2")
        wo2 = second_ht_wo(s, sc)
        ch = plan_charge(s, sc, wos=[sc.ht, wo2], tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9110, wo2.wo_seq: 9111})
        load_all(s, ch)
        cs.charge_heat_start(ch.charge_seq, wo_seq=sc.ht.wo_seq, worker_seq=1, term_seq=None, now=T0 + timedelta(minutes=5), session=s)
        its = list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq).order_by(HtChargeItem.line_no)))
        r = cs.charge_unload(its[0].ci_seq, unload_temp_c=450, worker_seq=1, term_seq=None, now=T0 + timedelta(hours=20), session=s)
        assert r["status_name"] == "출로" and r["unload_over"] is True and ch.unload_end_at is None
        with pytest.raises(Conflict) as e:
            cs.charge_unload(its[0].ci_seq, unload_temp_c=200, worker_seq=1, term_seq=None, now=T0, session=s)
        assert e.value.code == "already_unloaded"
        cs.charge_unload(its[1].ci_seq, unload_temp_c=200, worker_seq=1, term_seq=None, now=T0 + timedelta(hours=21), session=s)
        assert ch.unload_end_at == T0 + timedelta(hours=21) and its[1].unload_result_seq == 9111


# ---------------------------------------------------------------- 차트 판독 저장과 자동 대조


def test_chart_commit_requirements(db, monkeypatch):  # 7.14 차트 판독: 모든 행이 출로된 뒤 유지 시각·열전대별 판독·차트 파일
    with db() as s:
        sc = scene(s, "K1")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9120})
        with pytest.raises(Conflict) as e:  # 출로 전
            cs.charge_chart_commit(ch.charge_seq, by_user=7, session=s)
        assert e.value.code == "bad_state"
        run_through(s, ch)
        with pytest.raises(Invalid) as e:  # 유지 시각 없음
            cs.charge_chart_commit(ch.charge_seq, by_user=7, session=s)
        assert e.value.code == "missing_field"
        good_readings(s, ch)
        with pytest.raises(Invalid) as e:  # 차트 파일 없음
            cs.charge_chart_commit(ch.charge_seq, by_user=7, session=s)
        assert e.value.code == "chart_required"
        chart_file(s, ch)
        ch.hold_end_at = ch.hold_start_at - timedelta(minutes=1)
        with pytest.raises(Invalid):
            cs.charge_chart_commit(ch.charge_seq, by_user=7, session=s)
        good_readings(s, ch)
        first_tc = s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)).first()
        first_tc.hold_max_c = None
        with pytest.raises(Invalid):  # 열전대마다 판독
            cs.charge_chart_commit(ch.charge_seq, by_user=7, session=s)
        good_readings(s, ch)
        r = cs.charge_chart_commit(ch.charge_seq, by_user=7, now=datetime(2027, 1, 19, 10, 10), session=s)
        assert r["status_name"] == "판정대기" and r["auto_ok"] is True and ch.chart_by == 7 and ch.chart_at == datetime(2027, 1, 19, 10, 10)
        assert (ch.act_hold_min, ch.act_temp_min_c, ch.act_temp_max_c) == (180, 608, 631)
        assert any(ch.charge_no in m for m in _notes(s, "HT-CHARGE-JUDGE"))


def test_auto_check_each_item(db, monkeypatch):  # 7.14 자동 대조: 항목마다 적합·부적합이 auto_detail에 남는다
    with db() as s:
        sc = scene(s, "K2")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9121})
        run_through(s, ch, load_temp=180, unload_temp=280)
        chart_file(s, ch)
        good_readings(s, ch)
        ok, detail, rows = cs.auto_check(ch, session=s)
        assert ok is True and {r["name"] for r in rows} >= {"유지 최저", "유지 최고", "유지 시간", "최대 승온 속도", "최대 냉각 속도", "장입·출로 온도",
                                                          "열전대 수", "열처리로 교정", "기록계 교정"}
        assert "부적합" not in detail and "유지 최저 적합(608 / ≥ 600°C)" in detail
        cases = {  # (값을 바꾸는 법) → 부적합이 되는 항목
            "유지 최저": dict(lo=590), "유지 최고": dict(hi=650), "유지 시간": dict(hold_h=2), "최대 승온 속도": dict(heat=110),
            "최대 냉각 속도": dict(cool=130)}
        for name, kw in cases.items():
            good_readings(s, ch, **kw)
            ok, detail, rows = cs.auto_check(ch, session=s)
            bad = [r["name"] for r in rows if not r["ok"]]
            assert ok is False and bad == [name], (name, bad)
            assert f"{name} 부적합" in detail
        good_readings(s, ch)
        for it in s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)):
            it.unload_temp_c = 420  # 출로 온도 상한(400) 초과
        ok, detail, rows = cs.auto_check(ch, session=s)
        assert not ok and [r["name"] for r in rows if not r["ok"]] == ["장입·출로 온도"]
        s.delete(s.scalars(select(HtTc).where(HtTc.charge_seq == ch.charge_seq)).first())
        s.flush()
        ok, detail, rows = cs.auto_check(ch, session=s)
        assert "열전대 수" in [r["name"] for r in rows if not r["ok"]]


def test_auto_check_gauge_valid_on_unload_day(db, monkeypatch):  # 7.14 자동 대조: 출로일에도 두 계측기가 교정 유효(05 gauge_valid(…, 출로일))
    with db() as s:
        sc = scene(s, "K3")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9122})
        run_through(s, ch, t0=datetime(2027, 1, 18, 9, 30))
        good_readings(s, ch)
        ch.unload_end_at = datetime(2030, 1, 1, 8, 0)  # 교정 만료 뒤에 출로한 것으로
        ok, _detail, rows = cs.auto_check(ch, session=s)
        assert ok is False and [r["name"] for r in rows if not r["ok"]] == ["열처리로 교정", "기록계 교정"]


def test_chart_correction_in_waiting_state_logs_correction(db, monkeypatch):  # 정정: 판정대기에서 판독을 다시 저장하면 사건 `정정`, 자동 대조 다시
    with db() as s:
        sc = scene(s, "K4")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9123})
        ready_for_judge(s, sc, ch, by_user=7)
        assert ch.auto_ok is True
        head = {"plant_seq": sc.plant_seq, "act_heat_rate_max": 150}
        cs.charge_save(head, [], [], charge_seq=ch.charge_seq, session=s)  # 판정대기에서 속도 판독 정정
        assert ch.auto_ok is False and "최대 승온 속도 부적합" in ch.auto_detail
        assert _st(s, ch) == "판정대기"
        events = [code_name(x.event, session=s) for x in s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == ch.charge_seq).order_by(HtChargeLog.log_seq))]
        assert events == ["계획", "장입", "가열시작", "출로", "차트입력", "차트입력", "정정"]  # 첨부 · 판독 저장 · 정정


# ---------------------------------------------------------------- 판정


def test_judge_pass_reflects_joints_with_history(db, monkeypatch):  # 7.14 판정·합격 반영: 같은 트랜잭션에서 이음마다 pwht_charge_seq·pwht_done_at, wd_joint_hist(PWHT반영)
    with db() as s:
        sc = scene(s, "J1")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9130})
        ready_for_judge(s, sc, ch, by_user=7)
        now = datetime(2027, 1, 20, 9, 30)
        r = cs.charge_judge(ch.charge_seq, "합격", by_user=8, note="차트 검토 완료", now=now, session=s)
        assert r["reflected"] == [j.joint_no for j in sc.joints] and _st(s, ch) == "합격"
        assert code_name(ch.judge, session=s) == "합격" and ch.judged_by == 8 and ch.judged_at == now and ch.judge_note == "차트 검토 완료"
        for j in sc.joints:
            row = s.get(WdJoint, j.joint_seq)
            assert row.pwht_charge_seq == ch.charge_seq and row.pwht_done_at == now and code_name(row.status, session=s) == "검사대기"  # PWHT뒤 검사는 05
            h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq).order_by(WdJointHist.hist_seq.desc())).first()
            assert code_name(h.event, session=s) == "PWHT반영" and h.ref_text == ch.charge_no and h.by_user == 8
        assert s.get(WdJoint, sc.plain.joint_seq).pwht_charge_seq is None  # PWHT 요구가 없는 이음은 건드리지 않는다
        assert code_name(s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == ch.charge_seq).order_by(HtChargeLog.log_seq.desc())).first().event,
                         session=s) == "판정"


def test_judge_local_reflects_only_the_row_joint(db, monkeypatch):  # 7.14 국부 PWHT: 그 행의 이음만 반영
    with db() as s:
        sc = scene(s, "J2")
        ch = plan_charge(s, sc, kind="국부", joints=[sc.joints[0].joint_no], tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9131})
        ready_for_judge(s, sc, ch, by_user=7)
        cs.charge_judge(ch.charge_seq, "합격", by_user=8, session=s)
        assert s.get(WdJoint, sc.joints[0].joint_seq).pwht_charge_seq == ch.charge_seq and s.get(WdJoint, sc.joints[1].joint_seq).pwht_charge_seq is None


def test_judge_must_differ_from_chart_entrant(db, monkeypatch):  # 5.22 ⑤ 판정한 사람은 차트 판독을 넣은 사람과 달라야 한다
    with db() as s:
        sc = scene(s, "J3")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9132})
        ready_for_judge(s, sc, ch, by_user=7)
        with pytest.raises(Forbidden) as e:
            cs.charge_judge(ch.charge_seq, "합격", by_user=7, session=s)
        assert e.value.code == "same_person" and _st(s, ch) == "판정대기"
        with pytest.raises(Invalid):
            cs.charge_judge(ch.charge_seq, "보류", by_user=8, session=s)


def test_judge_pass_with_failed_auto_check_needs_reason(db, monkeypatch):  # 5.22 ⑤ 자동 대조가 부적합인데 합격이면 사유★
    with db() as s:
        sc = scene(s, "J4")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9133})
        ready_for_judge(s, sc, ch, by_user=7, hi=645)  # 유지 최고 상한 640 초과
        assert ch.auto_ok is False
        with pytest.raises(Invalid) as e:
            cs.charge_judge(ch.charge_seq, "합격", by_user=8, session=s)
        assert e.value.code == "reason_required" and _st(s, ch) == "판정대기"
        cs.charge_judge(ch.charge_seq, "합격", by_user=8, reason="열전대 TC2 점검 결과 오차 확인", note="메모", session=s)
        assert _st(s, ch) == "합격" and "합격 사유: 열전대 TC2 점검 결과 오차 확인" in ch.judge_note and "메모" in ch.judge_note


def test_judge_fail_notifies_and_links_ncr(db, monkeypatch):  # 7.14 불합격: HT-CHARGE-FAIL, 05 부적합번호를 둔다. 이음은 반영하지 않는다
    with db() as s:
        sc = scene(s, "J5")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9134})
        ready_for_judge(s, sc, ch, by_user=7, lo=580)
        r = cs.charge_judge(ch.charge_seq, "불합격", by_user=8, note="유지 온도 미달", session=s)
        assert _st(s, ch) == "불합격" and r["reflected"] == [] and code_name(ch.judge, session=s) == "불합격"
        assert all(s.get(WdJoint, j.joint_seq).pwht_charge_seq is None for j in sc.joints)
        assert any(ch.charge_no in m and "유지 최저 부적합" in m for m in _notes(s, "HT-CHARGE-FAIL"))
        assert ch.ncr_no is None
        cs.charge_link_ncr(ch.charge_seq, "NCR-2027-0099", by_user=8, session=s)
        assert ch.ncr_no == "NCR-2027-0099"
        with pytest.raises(Conflict):  # 불합격이 아닌 차지에는 연결하지 않는다
            cs.charge_link_ncr(plan_charge(s, scene(s, "J5b")).charge_seq, "NCR-1", by_user=8, session=s)


def test_judged_charge_is_locked(db, monkeypatch):  # 5.22·7.14: 판정 뒤 수정 금지(409 ht_locked), 이미 판정한 차지는 다시 판정하지 못한다
    with db() as s:
        sc = scene(s, "J6")
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: 9135})
        ready_for_judge(s, sc, ch, by_user=7)
        cs.charge_judge(ch.charge_seq, "합격", by_user=8, session=s)
        for call in (
            lambda: cs.charge_save({"plant_seq": sc.plant_seq}, [], [], charge_seq=ch.charge_seq, session=s),
            lambda: cs.charge_recalc(ch.charge_seq, session=s),
            lambda: cs.charge_chart_commit(ch.charge_seq, by_user=7, session=s),
            lambda: chart_file(s, ch),
            lambda: cs.charge_judge(ch.charge_seq, "불합격", by_user=9, session=s),
        ):
            with pytest.raises(Conflict) as e:
                call()
            assert e.value.code == "ht_locked"
        with pytest.raises(Conflict) as e:
            cs.charge_cancel(ch.charge_seq, "사유", by_user=1, session=s)
        assert e.value.code == "cannot_cancel"
        with pytest.raises(Conflict):
            cs.charge_delete(ch.charge_seq, session=s)


# ---------------------------------------------------------------- 취소·삭제·목표 다시 계산·권한 행 조건


def test_cancel_and_delete_rules(db):  # 4.5 계획·장입 ─[취소]─▶ 취소(사유), 삭제(계획만)
    with db() as s:
        sc = scene(s, "D1")
        ch = plan_charge(s, sc)
        with pytest.raises(Invalid) as e:
            cs.charge_cancel(ch.charge_seq, " ", by_user=1, session=s)
        assert e.value.code == "reason_required"
        no = ch.charge_no
        assert cs.charge_delete(ch.charge_seq, by_user=1, session=s) == no
        assert s.get(HtCharge, ch.charge_seq) is None and not list(s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == ch.charge_seq)))
        again = plan_charge(s, sc)
        cs.charge_cancel(again.charge_seq, "일정 변경", by_user=1, session=s)
        assert _st(s, again) == "취소"
        with pytest.raises(Conflict) as e:
            cs.charge_delete(again.charge_seq, session=s)
        assert e.value.code == "not_plan"
        last = s.scalars(select(HtChargeLog).where(HtChargeLog.charge_seq == again.charge_seq).order_by(HtChargeLog.log_seq.desc())).first()
        assert code_name(last.event, session=s) == "취소" and "일정 변경" in last.detail


def test_recalc_target_picks_up_wps_change(db):  # 5.22 [목표 다시 계산]
    with db() as s:
        sc = scene(s, "R1")
        ch = plan_charge(s, sc)
        assert ch.tgt_hold_min == 150
        sc.wps.combos[0].pwht_hold_min = 200
        s.flush()
        ch2, t = cs.charge_recalc(ch.charge_seq, session=s)
        assert ch2.tgt_hold_min == 200 and t["joint_count"] == 2


def test_foreman_row_condition(db, pop_worker):  # 8.2 HT.CHARGE.EDIT: FOREMAN은 P60 워크센터 작업반(작업지시의 작업반) 반장일 때만
    from mes.modules.md.models import MdCrew

    foreman = pop_worker("TF1001", crew="WC160-A", groups=("FOREMAN",))
    weldeng = pop_worker("TF1002", crew="WC150-A", groups=("WELDENG",))
    prodctl = pop_worker("TF1003", crew="WC150-A", groups=("PRODCTL",))
    worker = pop_worker("TF1004", crew="WC160-A", groups=("WORKER",))
    with db() as s:
        sc = scene(s, "F1")
        crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC160-A")).one()
        assert cs.can_edit_charge(foreman, [sc.ht.wo_seq], session=s) is False  # 반장이 아니다
        crew.leader_worker_seq = foreman
        s.flush()
        assert cs.can_edit_charge(foreman, [sc.ht.wo_seq], session=s) is True
        from ..wo.helpers import dispatch

        other = dispatch(s, make_wo(s, sc.plan, "THTHF102", "P60", "접수"), crew_cd="WC150-A", wc_cd="WC150")
        assert cs.can_edit_charge(foreman, [sc.ht.wo_seq, other.wo_seq], session=s) is False  # 다른 작업반의 작업지시가 섞임
        assert cs.can_edit_charge(weldeng, [other.wo_seq], session=s) is True and cs.can_edit_charge(prodctl, [other.wo_seq], session=s) is True
        assert cs.can_edit_charge(worker, [sc.ht.wo_seq], session=s) is False and cs.can_edit_charge(None, [sc.ht.wo_seq], session=s) is False
