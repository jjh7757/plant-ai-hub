"""POP 패스 저장의 막는 조건(04 7.9절 표 1~14, 7.2·7.3·7.7절, 8.4절)과 저장 전 검사 `passes/check`의 줄, `WD-WELD-BLOCKED`(7.17절)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict

from mes.modules.md.models import MdWorker
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdConsIssue, WdJoint, WdWeldmap, WdWelder, WdWpq, WdWpsLayer, WdWpsRev
from mes.modules.wo.models import WoWorkorder

from ..pp.helpers import FOREMAN, at, freeze, make_leader, set_env, worker_seq
from .helpers import actor, add_wpq, fake_inputs, fitup_body, make_welder, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401


@pytest.fixture()
def people(pop_worker):
    """같은 작업반의 다른 사람들: 만료 용접사, 취소 용접사, SMAW만, 미등록, 보조."""
    return {k: pop_worker(f"TPC-{k}", groups=("WORKER",), name=k) for k in ("expired", "canceled", "smaw", "noreg", "helper", "inactive")}


@pytest.fixture()
def sc(db, pop_worker, weld_env, people, monkeypatch):
    s = weld_scene(db, pop_worker, "C1", n_joints=3)
    with db() as x:
        e = make_welder(x, people["expired"], "W-QCE")
        add_wpq(x, e, "GTAW", date(2026, 1, 5), wpq_no="WQ-PCE")
        c = make_welder(x, people["canceled"], "W-QCC")
        p = add_wpq(x, c, "GTAW", date(2026, 12, 1), wpq_no="WQ-PCC")
        p.status, p.canceled_at, p.cancel_reason = code("4519", "취소", session=x), datetime(2027, 1, 2), "시험 취소"
        sm = make_welder(x, people["smaw"], "W-QCS")
        add_wpq(x, sm, "SMAW", date(2026, 12, 1), wpq_no="WQ-PCS")
        i = make_welder(x, people["inactive"], "W-QCI")
        add_wpq(x, i, "GTAW", date(2026, 12, 1), wpq_no="WQ-PCI")
    workers = [{"worker_seq": s.worker, "role": "용접사"}] + [{"worker_seq": people[k], "role": "용접사"} for k in
                                                           ("expired", "canceled", "smaw", "noreg", "inactive")]
    workers.append({"worker_seq": people["helper"], "role": "보조"})
    s.result = start_weld_result(db, s, workers=workers)
    fake_inputs(monkeypatch)
    with db() as x:
        ws.fitup_save(s.wo, s.joints[0], fitup_body(s), actor(s), session=x)
    return s


def check(db, sc, i=0, **kw) -> dict:
    with db() as s:
        return ws.pass_check(sc.wo, sc.joints[i], pass_body(sc, i, **kw), actor(sc), session=s)


def blocked(db, sc, i=0, **kw) -> str:
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.pass_start(sc.wo, sc.joints[i], pass_body(sc, i, **kw), actor(sc), session=s)
    return e.value.code


def test_check_lines_ok(db, sc):  # 5.3 검사 결과 줄: 자격·범위·WPS·재료·예열
    r = check(db, sc)
    assert r["ok"] and r["block_code"] is None and r["wpq_no"] == "WQ-PC1-GT" and r["process"] == "GTAW"
    assert [x["item"] for x in r["lines"]] == ["용접사", "용접사 등록", "자격", "자격 범위", "WPS", "재료", "예열·층간"]


def test_1_no_open_result_and_paused(db, sc, monkeypatch):  # 7.9 1: 03 틀(열린 실적 없음·정지 중) — 03의 코드
    from mes.modules.pp.result_services import PpReject
    from mes.modules.pp import services as pp_s

    def none(*a, **k):
        raise PpReject("no_open_result", "작업 시작 먼저")

    monkeypatch.setattr(pp_s, "pp_require_open", none)
    assert blocked(db, sc) == "no_open_result"
    assert check(db, sc)["block_code"] == "no_open_result"


def test_1_stopped(db, sc):  # 7.9 1: ERP 중단
    with db() as s:
        s.get(WoWorkorder, sc.wo).is_stopped = True
    assert blocked(db, sc) == "stopped"


def test_2_weldmap_not_confirmed(db, sc):  # 7.9 2
    with db() as s:
        s.get(WdWeldmap, sc.map_seq).status = code("4520", "작성", session=s)
    assert blocked(db, sc) == "WD_WELDMAP_NOT_CONFIRMED"


def test_3_joint_not_in_wo_and_void(db, sc, pop_worker):  # 7.9 3
    other = weld_scene(db, pop_worker, "C2", n_joints=1, issue=False)
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.pass_start(sc.wo, other.joints[0], pass_body(sc), actor(sc), session=s)
    assert e.value.code == "WD_JOINT_NOT_IN_WO"
    with db() as s:
        j = s.get(WdJoint, sc.joints[0])
        j.is_void, j.void_reason = True, "시험"
    assert blocked(db, sc) == "WD_JOINT_VOID"


def test_4_joint_state(db, sc):  # 7.9 4: 원작업지시의 불합격 이음은 "보수는 재작업지시에서"
    with db() as s:
        s.get(WdJoint, sc.joints[0]).status = code("4504", "불합격", session=s)
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), actor(sc), session=s)
    assert e.value.code == "WD_JOINT_STATE" and "재작업지시" in e.value.message


def test_6_fitup_missing_and_setting(db, sc):  # 7.9 6: 합격 취부 없음(`wd.fitup_required`)
    assert blocked(db, sc, 1) == "WD_FITUP_MISSING"
    set_env(db, "wd.fitup_required", "0")
    assert check(db, sc, 1)["ok"]


def test_7_not_in_result_and_helper_role(db, sc, people):  # 7.9 7, 8.4: 보조·작업자 역할은 패스의 용접사가 될 수 없다
    assert blocked(db, sc, welder_worker_seq=people["helper"]) == "WD_WELDER_NOT_IN_RESULT"
    with db() as s:
        x = s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == FOREMAN)).one()
    assert blocked(db, sc, welder_worker_seq=x) == "WD_WELDER_NOT_IN_RESULT"


def test_8_not_registered_and_inactive(db, sc, people):  # 7.9 8
    assert blocked(db, sc, welder_worker_seq=people["noreg"]) == "WD_WELDER_NOT_REGISTERED"
    with db() as s:
        s.get(MdWorker, people["inactive"]).contract_to = date(2027, 1, 10)
    assert blocked(db, sc, welder_worker_seq=people["inactive"]) == "WD_WELDER_INACTIVE"
    with db() as s:
        s.scalars(select(WdWelder).where(WdWelder.worker_seq == people["inactive"])).one().status = code("4517", "정지", session=s)
    assert blocked(db, sc, welder_worker_seq=people["inactive"]) == "WD_WELDER_NOT_REGISTERED"


def test_9_qual_states(db, sc, people):  # 7.9 9, 8.4: 만료·취소·자격없음
    assert blocked(db, sc, welder_worker_seq=people["expired"]) == "WD_QUAL_EXPIRED"
    assert blocked(db, sc, welder_worker_seq=people["canceled"]) == "WD_QUAL_CANCELED"
    assert blocked(db, sc, welder_worker_seq=people["smaw"]) == "WD_QUAL_NONE"
    r = check(db, sc, welder_worker_seq=people["expired"])
    assert "연속성 만료(2026-07-05" in r["message"]


def test_10_qual_range(db, sc):  # 7.9 10, 7.3: 자격 범위 밖(자세)
    assert blocked(db, sc, position="4G") == "WD_QUAL_RANGE"


def test_10_qual_range_empty_is_out_of_range(db, sc):  # 7.3: 자세·F번호 범위가 비면 범위 밖(두께·외경만 NULL이 무제한)
    assert check(db, sc)["ok"]
    with db() as s:
        s.scalars(select(WdWpq).where(WdWpq.wpq_no == "WQ-PC1-GT")).one().rng_positions = ""
    assert blocked(db, sc) == "WD_QUAL_RANGE"
    with db() as s:
        w = s.scalars(select(WdWpq).where(WdWpq.wpq_no == "WQ-PC1-GT")).one()
        w.rng_positions, w.rng_f_nos = "1G,2G,5G,6G", ""
    assert blocked(db, sc) == "WD_QUAL_RANGE"
    with db() as s:
        w = s.scalars(select(WdWpq).where(WdWpq.wpq_no == "WQ-PC1-GT")).one()
        w.rng_f_nos, w.rng_thk_max_mm, w.rng_od_min_mm = "6", None, None
    assert check(db, sc)["ok"]  # 두께·외경 NULL = 제한 없음


def test_11_wps_checks(db, sc):  # 7.9 11, 7.2: 자세·층·개정
    with db() as s:
        s.scalars(select(WdWpq).where(WdWpq.wpq_no == "WQ-PC1-GT")).one().rng_positions = "1G,2G,4G,5G,6G"
    assert blocked(db, sc, position="4G") == "WD_WPS_POSITION"
    assert blocked(db, sc, layer="이면") == "WD_WPS_LAYER"
    with db() as s:
        s.get(WdWpsRev, sc.wps).status = code("1510", "승인", session=s)
    assert blocked(db, sc) == "WD_WPS_NOT_EFFECTIVE"
    set_env(db, "wd.wps_rev_block", "0")
    assert check(db, sc)["ok"]


def test_11_purge_not_ready(db, pop_worker, weld_env, monkeypatch):  # 7.2 퍼지: 취부 저장과 패스 시작
    sc = weld_scene(db, pop_worker, "C3", purge=True)
    sc.result = start_weld_result(db, sc)
    fake_inputs(monkeypatch)
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, purge_ok=False), actor(sc), session=s)
    assert e.value.code == "WD_PURGE_NOT_READY"
    with db() as s:
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), actor(sc), session=s)
        assert ws.pass_check(sc.wo, sc.joints[0], pass_body(sc), actor(sc), session=s)["ok"]


def test_11_fitup_pno(db, pop_worker, weld_env, monkeypatch):  # 7.2 P번호 짝(취부): 모재 재질 P5A ↔ WPS 조합 P1-P1
    sc = weld_scene(db, pop_worker, "C4", material="SA-213 T22")
    sc.result = start_weld_result(db, sc)
    fake_inputs(monkeypatch)
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), actor(sc), session=s)
    assert e.value.code == "WD_WPS_PNO"


def test_12_consumables(db, sc, pop_worker, people):  # 7.9 12, 7.7 패스에서 Lot 고르기
    assert blocked(db, sc, cons_issue_seq=None) == "WD_CONS_NOT_ISSUED"  # 재료가 필요한 층
    assert blocked(db, sc, cons_issue_seq=None, tag_no="T-NONE") == "WD_CONS_NOT_ISSUED"
    with db() as s:
        iss = s.get(WdConsIssue, sc.issue_seq)
        iss.limit_at = datetime(2027, 1, 19, 7, 0)
    assert blocked(db, sc) == "WD_CONS_EXPOSED"
    with db() as s:
        iss = s.get(WdConsIssue, sc.issue_seq)
        iss.limit_at, iss.pjt_no = None, "T-OTHER"
    assert blocked(db, sc) == "WD_CONS_PROJECT"
    with db() as s:
        s.get(WdConsIssue, sc.issue_seq).pjt_no = None
        from mes.modules.wd.models import WdConsumable

        s.get(WdConsumable, s.get(WdConsIssue, sc.issue_seq).cons_seq).aws_class = "ER90S-B3"
    assert blocked(db, sc) == "WD_WPS_FILLER"


def test_12_issue_without_project_is_not_common_stock(db, sc):  # 7.7: 불출에 프로젝트·호기가 비어 있어도 대조를 건너뛰지 않는다(공용 재료 문장 없음)
    with db() as s:
        iss = s.get(WdConsIssue, sc.issue_seq)
        iss.pjt_no = iss.unit_no = None
    assert blocked(db, sc) == "WD_CONS_PROJECT"


def test_12_tag_lookup_and_other_wo_confirm(db, sc, pop_worker):  # 7.7: 식별표로 고르기, 다른 작업지시 불출은 확인 창 뒤
    assert check(db, sc, cons_issue_seq=None, tag_no=sc.cons_tag_no)["ok"]
    with db() as s:
        s.get(WdConsIssue, sc.issue_seq).wo_seq = 0
    r = check(db, sc)
    assert r["ok"] and r["confirm"]["kind"] == "other_wo"
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), actor(sc), session=s)
    assert e.value.code == "confirm_required"
    with db() as s:
        assert ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, confirm_other_wo=True), actor(sc), session=s)["pass_seq"]


def test_12_lot_required_for_combo_only_layer(db, sc):  # 7.2·7.7: 층의 분류가 비면 조합 분류를 쓰는 층 — 재료 Lot 없이 패스를 시작할 수 없다
    with db() as s:
        for x in s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == sc.wps)):
            x.filler_class = x.filler_form = None
    assert blocked(db, sc, cons_issue_seq=None) == "WD_CONS_NOT_ISSUED"
    assert check(db, sc)["ok"]  # Lot을 주면 조합의 분류로 대조해 통과


def test_13_preheat_interpass(db, sc):  # 7.9 13, 7.2 예열·층간, 3.2 필수 입력
    assert blocked(db, sc, preheat_c=5) == "WD_PREHEAT_LOW"
    assert blocked(db, sc, preheat_c=None) == "WD_PREHEAT_MISSING"
    assert blocked(db, sc, layer="필러", interpass_c=300) == "WD_INTERPASS_HIGH"
    assert blocked(db, sc, layer="필러", interpass_c=None) == "WD_INTERPASS_MISSING"
    set_env(db, "wd.preheat_required", "0")
    assert check(db, sc, preheat_c=None)["ok"]


def test_14_pass_open(db, sc):  # 7.9 14: 한 이음에서 한 용접사의 진행 중 패스는 하나
    with db() as s:
        ws.pass_start(sc.wo, sc.joints[0], pass_body(sc), actor(sc), session=s)
    assert blocked(db, sc, layer="필러") == "WD_PASS_OPEN"


def test_gauge_invalid(db, sc):  # 온도계(05 gauge_valid): 등록되지 않은 계측기는 교정 무효 — `cl.block_expired`면 막고 아니면 경고
    r = check(db, sc, gauge_no="T-NO-GAUGE")
    assert (not r["ok"] and r["block_code"] == "WD_GAUGE_INVALID") or any("온도계" in w for w in r["warnings"])


def test_gauge_invalid_notifies_cl_blocked(db, sc):  # 12: 온도계로 막으면 CL-BLOCKED가 나간다(같은 계측기·날·자리는 수신자마다 한 번)
    set_env(db, "cl.block_expired", "1")
    with db() as s:
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "CL-BLOCKED")).one()
        counts = []
        for _ in range(2):
            sc2 = ws.scene(s, sc.wo, sc.joints[0], actor(sc), "pass")
            ev = ws.evaluate_pass(s, sc2, pass_body(sc, gauge_no="T-NO-GAUGE"), actor(sc))
            assert ev["block_code"] == "WD_GAUGE_INVALID"
            with pytest.raises(ws.WdBlocked):
                ws._raise_eval(s, sc2, ev, actor(sc))
            items = list(s.scalars(select(NtItem).where(NtItem.rule_seq == rule)))
            assert items and all("T-NO-GAUGE" in i.message for i in items)
            counts.append(len(items))
        assert counts[0] == counts[1]


def test_blocked_notice(db, sc, people, make_user):  # 7.9 머리말·7.17: 자격·WPS·재료 막힘 → WD-WELD-BLOCKED(반장, 용접관리), merge JOINT:
    make_leader(db, worker_seq(db, FOREMAN))
    make_user("tpc_weldeng", groups=["WELDENG"], plant="P1")
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, welder_worker_seq=people["expired"]), actor(sc), session=s)
    assert e.value.code == "WD_QUAL_EXPIRED" and e.value.notified is True
    # 서비스 시험에서는 블록이 되돌려지므로(POP은 keep_writes) 같은 트랜잭션 안에서 본다
    with db() as s:
        sc2 = ws.scene(s, sc.wo, sc.joints[0], actor(sc), "pass")
        assert ws.notify_blocked(s, sc2, "WD_QUAL_EXPIRED", "만료", None, actor(sc)) is True
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-WELD-BLOCKED")).one()
        assert s.scalars(select(NtItem).where(NtItem.rule_seq == rule)).first() is not None
        assert ws.notify_blocked(s, sc2, "WD_FITUP_MISSING", "x", None, actor(sc)) is False  # 자격·WPS·재료가 아닌 막힘은 알리지 않음


def test_tack_setting_skips_qual(db, pop_worker, weld_env, people, monkeypatch):  # 3.2 wd.tack_qual_check 해제면 가용접은 자격 검사를 하지 않는다
    sc = weld_scene(db, pop_worker, "C5")
    with db() as x:
        e = make_welder(x, people["expired"], "W-QC5")
        add_wpq(x, e, "GTAW", date(2026, 1, 5), wpq_no="WQ-PC5")
        from mes.modules.wd import cons_services as cs

        iss = cs.cons_issue(sc.cons_tag, people["expired"], sc.wo, "1", session=x).issue_seq
    sc.result = start_weld_result(db, sc, workers=[{"worker_seq": sc.worker, "role": "용접사"}, {"worker_seq": people["expired"], "role": "용접사"}])
    fake_inputs(monkeypatch)
    tack = {"welder_worker_seq": people["expired"], "preheat_c": 18, "cons_issue_seq": iss}
    with pytest.raises(Conflict) as e:
        with db() as s:
            ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, tack=tack), actor(sc), session=s)
    assert e.value.code == "WD_QUAL_EXPIRED"
    set_env(db, "wd.tack_qual_check", "0")
    with db() as s:
        r = ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc, tack=tack), actor(sc), session=s)
        assert r["tack_pass_seq"] and any("tack_qual_check" in w for w in r["warnings"])
