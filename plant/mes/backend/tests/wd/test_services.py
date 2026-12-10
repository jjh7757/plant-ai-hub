"""04 용접관리가 다른 문서에 주는 처리 검사(9.3절). 단순 조회(`joint_count`·`joint_list`·`joint_get`)는 구현했고, 판정·상태 전이·저장이 들어가는
처리는 2026-12-09에 구현했다(본문 시험은 각 시험 파일)."""

from __future__ import annotations

import inspect
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdInspItem, MdItem
from mes.modules.wd import services as wd
from mes.modules.wd.models import (
    WdJoint, WdJointNde, WdJointType, WdRepair, WdWeld, WdWeldPass, WdWelder, WdWeldmap, WdWps, WdWpsCombo, WdWpsLayer, WdWpsRev,
)

from ..wo.helpers import make_plan, make_wo

NOW = datetime(2027, 1, 18, 9, 0, 0)


def _make_wps(s, wps_no="T-WPS-001"):
    """GTAW 층 넷(가용접·루트·필러·캡)과 SMAW 층 하나를 가진 WPS 한 개정과 조합 하나."""
    wps = WdWps(wps_no=wps_no, title="시험 WPS", use_yn=True, remark="")
    s.add(wps)
    s.flush()
    rev = WdWpsRev(wps_seq=wps.wps_seq, rev_no="2", status=code("1510", "유효", session=s), processes="GTAW,SMAW", joint_design="맞대기",
                   positions="1G,6G", written_by=1, written_at=NOW, attach_group_seq=0, sec_grade=code("1511", "사내", session=s),
                   data_origin=code("1512", "자사", session=s))
    s.add(rev)
    s.flush()
    for n, (kind, proc) in enumerate([("가용접", "GTAW"), ("루트", "GTAW"), ("필러", "GTAW"), ("캡", "SMAW")], start=1):
        s.add(WdWpsLayer(wps_rev_seq=rev.wps_rev_seq, sort_no=n, layer_kind=code("4505", kind, session=s),
                         process=code("4501", proc, session=s), filler_dia_text="2.4", current_range="80~130A",
                         voltage_range="10~14V", polarity="DCEN"))
    combo = WdWpsCombo(wps_rev_seq=rev.wps_rev_seq, combo_no=1, p_no_a="1", p_no_b="1", thk_min_mm=Decimal("1"), thk_max_mm=Decimal("10"),
                       filler_spec="SFA-5.18", filler_class="ER70S-2", f_no="6", preheat_min_c=10, interpass_max_c=250, pqr_seq=0)
    s.add(combo)
    s.flush()
    return wps, rev, combo


def _make_joint(s, plan, wo, rev, combo, joint_no, jt_abbr="CW", **kw):
    jt = s.scalars(select(WdJointType).where(WdJointType.jt_abbr == jt_abbr)).one()
    wm = s.scalars(select(WdWeldmap).where(WdWeldmap.wo_seq == wo.wo_seq)).first()
    if wm is None:
        wm = WdWeldmap(plant_seq=plan.plant_seq, wo_seq=wo.wo_seq, item_seq=plan.item_seq, drawing_no="T-DWG", dwg_rev_no="0",
                       status=code("4520", "확정", session=s), joint_cnt=0, pjt_no="T-PJT", unit_no="T-U1",
                       sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s))
        s.add(wm)
        s.flush()
    values = dict(joint_no=joint_no, plant_seq=plan.plant_seq, map_seq=wm.map_seq, item_seq=plan.item_seq, wo_seq=wo.wo_seq,
                  jt_seq=jt.jt_seq, location="시험 위치", weld_position="6G", thk_mm=Decimal("4"), wps_rev_seq=rev.wps_rev_seq,
                  combo_seq=combo.combo_seq, status=code("4504", "미착수", session=s), repair_rev=0, is_void=False,
                  sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s))
    values.update(kw)
    j = WdJoint(**values)
    s.add(j)
    s.flush()
    return j


def test_joint_count_excludes_void(db):  # 04 9.3 joint_count: 무효 아닌 이음 수
    with db() as s:
        plan = make_plan(s, "T-PLAN-W01")
        wo = make_wo(s, plan, "TW00000001", "P50")
        _, rev, combo = _make_wps(s)
        assert wd.joint_count(plan.item_seq, session=s) == 0 and wd.joint_count(999999, session=s) == 0
        _make_joint(s, plan, wo, rev, combo, "TW-CW-001")
        _make_joint(s, plan, wo, rev, combo, "TW-CW-002")
        _make_joint(s, plan, wo, rev, combo, "TW-CW-003", is_void=True, void_reason="시험")
        assert wd.joint_count(plan.item_seq, session=s) == 2


def test_joint_list_original_wo(db):  # 04 7.12 joint_list: 원작업지시는 wo_seq가 그 작업지시인 무효 아닌 이음
    with db() as s:
        plan = make_plan(s, "T-PLAN-W02")
        wo = make_wo(s, plan, "TW00000002", "P50")
        wps, rev, combo = _make_wps(s, "T-WPS-002")
        j2 = _make_joint(s, plan, wo, rev, combo, "TW-CW-002")
        j1 = _make_joint(s, plan, wo, rev, combo, "TW-TH-001", jt_abbr="TH", status=code("4504", "취부", session=s))
        _make_joint(s, plan, wo, rev, combo, "TW-CW-009", is_void=True)
        rows = wd.joint_list(wo.wo_seq, session=s)
        assert [r["joint_no"] for r in rows] == ["TW-CW-002", "TW-TH-001"]  # 이음번호 순, 무효 제외
        r = rows[0]
        assert (r["joint_seq"], r["jt_abbr"], r["jt_name"]) == (j2.joint_seq, "CW", "원주 용접부")
        assert r["wps_no"] == "T-WPS-002" and r["wps_rev"] == "2" and r["combo_no"] == 1 and r["f_no"] == "6"
        assert r["weld_processes"] == ["GTAW", "SMAW"]  # 층 순서, 중복 없이
        assert r["status_name"] == "미착수" and r["repair_rev"] == 0 and rows[1]["status_name"] == "취부"
        assert j1.joint_seq == rows[1]["joint_seq"]
        assert wd.joint_list(999999, session=s) == []


def test_joint_list_rework_wo_uses_repair_wps(db):  # 04 7.12: 재작업지시면 보수 WPS·보수 차수, 취소된 보수는 뺀다
    with db() as s:
        plan = make_plan(s, "T-PLAN-W03")
        wo = make_wo(s, plan, "TW00000003", "P50")
        rw = make_wo(s, plan, "TW00000004", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq,
                     work_kind=code("6011", "재작업", session=s))
        _, rev, combo = _make_wps(s, "T-WPS-003")
        _, rev2, combo2 = _make_wps(s, "T-WPS-003B")
        j = _make_joint(s, plan, wo, rev, combo, "TW-CW-010", status=code("4504", "보수", session=s), repair_rev=1)
        k = _make_joint(s, plan, wo, rev, combo, "TW-CW-011")
        mk = lambda joint, status: WdRepair(joint_seq=joint.joint_seq, repair_rev=1, rework_wo_seq=rw.wo_seq,  # noqa: E731
                                           repair_wps_rev_seq=rev2.wps_rev_seq, repair_combo_seq=combo2.combo_seq,
                                           status=code("4510", status, session=s), opened_at=NOW)
        s.add_all([mk(j, "대기"), mk(k, "취소")])
        s.flush()
        rows = wd.joint_list(rw.wo_seq, session=s)
        assert [r["joint_no"] for r in rows] == ["TW-CW-010"]
        assert rows[0]["wps_no"] == "T-WPS-003B" and rows[0]["repair_rev"] == 1
        assert [r["joint_no"] for r in wd.joint_list(wo.wo_seq, session=s)] == ["TW-CW-010", "TW-CW-011"]  # 원작업지시는 이음 전부


def test_joint_get_by_seq_and_no(db):  # 04 9.3 joint_get: 이음 행 + 이음유형 이름 + 차수별 작업지시·검사 요구·용접사·WPS·모재·열린 보수
    with db() as s:
        plan = make_plan(s, "T-PLAN-W04")
        wo = make_wo(s, plan, "TW00000005", "P50")
        rw = make_wo(s, plan, "TW00000006", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq,
                     work_kind=code("6011", "재작업", session=s))
        _, rev, combo = _make_wps(s, "T-WPS-004")
        j = _make_joint(s, plan, wo, rev, combo, "TW-CW-020", status=code("4504", "불합격", session=s), repair_rev=1,
                        base_a_kind=code("3515", "피스", session=s), base_a_seq=7, base_a_no="MI-T-01", base_a_heat="H1", base_a_p_no="1")
        rt = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == "RT")).one()
        s.add_all([
            WdJointNde(joint_seq=j.joint_seq, repair_rev=0, insp_item_seq=rt.insp_item_seq, extent_pct=Decimal("100"),
                       stage=code("4508", "용접뒤", session=s), req_status=code("4509", "불합격", session=s), insp_no="QI-T-1"),
            WdJointNde(joint_seq=j.joint_seq, repair_rev=1, insp_item_seq=rt.insp_item_seq, extent_pct=Decimal("100"),
                       stage=code("4508", "용접뒤", session=s), req_status=code("4509", "대기", session=s)),
        ])
        s.add(WdRepair(joint_seq=j.joint_seq, repair_rev=1, ncr_no="NCR-T-1", rework_wo_seq=rw.wo_seq, repair_wps_rev_seq=rev.wps_rev_seq,
                       repair_combo_seq=combo.combo_seq, status=code("4510", "대기", session=s), opened_at=NOW))
        welder = WdWelder(worker_seq=1, stamp_no="TW-01", status=code("4517", "사용", session=s), registered_at=date(2026, 1, 1),
                          stamp_assigned_by=1)
        s.add(welder)
        s.flush()
        w0 = WdWeld(joint_seq=j.joint_seq, repair_rev=0, wo_seq=wo.wo_seq, status=code("4522", "완료", session=s), started_at=NOW)
        s.add(w0)
        s.flush()
        layer = s.scalars(select(WdWpsLayer).where(WdWpsLayer.wps_rev_seq == rev.wps_rev_seq)).first()
        s.add(WdWeldPass(weld_seq=w0.weld_seq, pass_no=1, layer_kind=layer.layer_kind, welder_seq=welder.welder_seq, process=layer.process,
                         wps_rev_seq=rev.wps_rev_seq, combo_seq=combo.combo_seq, layer_seq=layer.layer_seq, position="6G", result_seq=0,
                         start_at=NOW, status=code("4523", "완료", session=s), qual_state_at_save=code("4503", "유효", session=s),
                         wpq_seq=0, recorded_by=1))
        s.flush()

        g = wd.joint_get(j.joint_seq, session=s)
        assert g["joint_no"] == "TW-CW-020" and g["status_name"] == "불합격" and g["jt_abbr"] == "CW" and g["jt_name"] == "원주 용접부"
        assert g["weld_form"] == "맞대기(튜브 원주)"
        assert wd.joint_get("TW-CW-020", session=s)["joint_seq"] == j.joint_seq  # str = 이음번호
        assert [(w["repair_rev"], w["erp_wo_no"], w["kind"]) for w in g["works"]] == [(0, "TW00000005", "용접"), (1, "TW00000006", "재작업")]
        assert [(n["repair_rev"], n["insp_item_cd"], n["req_status_name"]) for n in g["nde"]] == [(0, "RT", "불합격"), (1, "RT", "대기")]
        assert [(w["repair_rev"], w["stamp_no"]) for w in g["welders"]] == [(0, "TW-01")]
        assert g["wps"]["wps_no"] == "T-WPS-004" and g["wps"]["rev_no"] == "2" and g["combo"]["combo_no"] == 1
        assert g["base_a"]["kind_name"] == "피스" and g["base_a"]["no"] == "MI-T-01" and g["base_b"]["kind"] is None
        assert g["open_repair"]["repair_rev"] == 1 and g["open_repair"]["status_name"] == "대기" and g["pwht"] is None
        assert wd.joint_get(999999, session=s) is None and wd.joint_get("NOPE", session=s) is None and wd.joint_get(None, session=s) is None


def test_joint_get_ignores_canceled_repair(db):  # 04 7.11: 취소된 보수는 차수별 작업지시·열린 보수에 없다
    with db() as s:
        plan = make_plan(s, "T-PLAN-W05")
        wo = make_wo(s, plan, "TW00000007", "P50")
        rw = make_wo(s, plan, "TW00000008", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq,
                     work_kind=code("6011", "재작업", session=s))
        _, rev, combo = _make_wps(s, "T-WPS-005")
        j = _make_joint(s, plan, wo, rev, combo, "TW-CW-030")
        s.add(WdRepair(joint_seq=j.joint_seq, repair_rev=1, rework_wo_seq=rw.wo_seq, repair_wps_rev_seq=rev.wps_rev_seq,
                       repair_combo_seq=combo.combo_seq, status=code("4510", "취소", session=s), opened_at=NOW))
        s.flush()
        g = wd.joint_get("TW-CW-030", session=s)
        assert [w["repair_rev"] for w in g["works"]] == [0] and g["open_repair"] is None


def test_all_implemented_and_reject_as_result(db):  # 9.3: 일곱 처리는 구현됐다(본문 시험은 test_joint_inspected·test_repair·test_weld_done·test_lineage_book).
    # 없는 대상은 예외가 아니라 결과다(7.10·7.11절 "거절은 결과로")
    with db() as s:
        assert wd.joint_nde_targets(999999, None, None, session=s) == []
        assert wd.joint_set_inspected(999999, {"insp_seq": 1}, "합격", session=s)["code"] == "no_such_joint"
        assert wd.joint_start_repair(999999, 1, "NCR-1", 1, session=s)["code"] == "no_such_joint"
        assert wd.joint_cancel_repair(999999, "사유", session=s) == {"ok": True, "canceled": 0}
        assert wd.wo_weld_done(999999, session=s)["message"] == "작업지시 없음"
        assert wd.joint_lineage(999999, session=s) is None
        assert wd.weld_book_items(999999, session=s) == {"weld_maps": [], "wps": [], "pqr": [], "wpq": [], "repairs": [], "pwht": [], "missing": []}
        with pytest.raises(ValueError):
            wd.joint_nde_targets(None, session=s)


def test_signatures_match_design(db):  # 04 9.3: 이름·인자 이름·순서, 끝에 키워드 전용 session
    def params(fn):
        return [p.name for p in inspect.signature(fn).parameters.values()]

    assert params(wd.welder_check) == ["worker_seq", "weld_process", "wps_no", "d", "session"]
    assert params(wd.joint_list) == ["wo_seq", "session"] and params(wd.joint_count) == ["item_seq", "session"]
    assert params(wd.joint_get) == ["joint_seq", "session"]
    assert params(wd.joint_nde_targets) == ["wo_seq", "insp_item_seq", "stage", "item_seq", "session"]
    assert params(wd.joint_set_inspected) == ["joint_seq", "insp", "verdict", "session"]
    assert params(wd.joint_start_repair) == ["joint_seq", "ncr_seq", "ncr_no", "rework_wo_seq", "session"]
    assert params(wd.joint_cancel_repair) == ["repair_seq", "reason", "rework_wo_seq", "session"]
    assert params(wd.wo_weld_done) == ["wo_seq", "session"]
    assert params(wd.welder_log) == ["worker_seq", "process", "from_", "to", "session"]
    assert params(wd.joint_lineage) == ["joint_seq", "session"] and params(wd.weld_book_items) == ["item_seq", "session"]
    assert params(wd.cons_available) == ["tag_seq", "session"]
    for fn in (getattr(wd, n) for n in wd.__all__):
        assert inspect.signature(fn).parameters["session"].kind is inspect.Parameter.KEYWORD_ONLY
    assert set(wd.__all__) == {"welder_check", "joint_list", "joint_count", "joint_get", "joint_nde_targets", "joint_set_inspected",
                               "joint_start_repair", "joint_cancel_repair", "wo_weld_done", "welder_log", "joint_lineage",
                               "weld_book_items", "cons_available"}


def test_cons_available_is_implemented(db):  # 9.3: `cons_available`은 구현됐다(본문 시험은 test_cons_services.py). 식별표가 없으면 사유 하나
    with db() as s:
        assert wd.cons_available(999999, session=s) == {"qty": 0, "ok": False, "reasons": ["식별표 없음"]}
