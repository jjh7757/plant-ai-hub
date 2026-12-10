"""이음 일람표 처리 (MES 04 7.8절, 5.18절): 일람표 만들기·이음번호·기본 검사 요구·모재·P번호·WPS 대조·확정·확정 취소·확정 뒤 제한·무효·집계."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from mes.modules.md.models import MdInspItem
from mes.modules.wd import services as wd
from mes.modules.wd import weldmap_services as wm
from mes.modules.wd.models import WdJoint, WdJointHist, WdJointNde, WdJointType, WdRepair, WdWeldmap, WdWps

from ..md.docs_util import principal, set_env
from ..wo.helpers import make_plan, make_wo
from .helpers import NOW, make_item, make_pass, make_piece, make_tag, make_weld_scene, make_wps

BASE = dict(location="A-01", weld_position="5G", thk_mm="4.0", od_mm="38.1")


def jt_seq(s, abbr: str = "CW") -> int:
    return s.scalars(select(WdJointType).where(WdJointType.jt_abbr == abbr)).one().jt_seq


def row(s, sc, abbr: str = "CW", **kw) -> dict:
    return {"jt_seq": jt_seq(s, abbr), "wps_seq": sc.wps.wps.wps_seq, **BASE, **kw}


def new_map(s, sc, who=None):
    return wm.weldmap_create(sc.wo.wo_seq, who)


def err_fields(e: Invalid) -> set[tuple]:
    return {(x.block, x.row, x.field) for x in e.errors}


@pytest.fixture()
def editor(make_user):
    return principal(make_user("wm_edit", groups=["WELDENG"], plant="P1"))


@pytest.fixture()
def viewer(make_user):
    return principal(make_user("wm_view", groups=["VIEWER"], plant="P1"))


# ---------------------------------------------------------------- 일람표 만들기 (7.8절 하나의 일람표·품목 약호·도면)


def test_create_defaults_and_rules(db):  # 7.8 하나의 일람표, 도면 기본값(01 유효 도면), 작업지시 단위
    with db() as s:
        sc = make_weld_scene(s, "A")
        mp = wm.weldmap_create(sc.wo.erp_wo_no, None)
        assert (mp.wo_seq, mp.item_seq, mp.plant_seq, mp.drawing_no, mp.dwg_rev_no) == (sc.wo.wo_seq, sc.item.item_seq, sc.plant_seq, "T-WMD-A", "A")
        assert code("4520", "작성", session=s) == mp.status and mp.joint_cnt == 0
        assert (mp.pjt_no, mp.unit_no, mp.sec_grade) == ("T-PJT-A", "T-U-A", sc.wo.sec_grade) and mp.map_attach_group_seq
        with pytest.raises(Conflict):  # 작업지시 하나에 일람표 하나
            wm.weldmap_create(sc.wo.wo_seq, None)


def test_create_rejects_bad_work_orders(db):  # 5.18 규칙 ①·02 wo.weld_proc_cds, 재작업지시는 일람표를 갖지 않음
    with db() as s:
        sc = make_weld_scene(s, "B")
        other = make_wo(s, sc.plan, "TWMB0000002", "P40")  # 용접 공정이 아님
        with pytest.raises(Invalid) as e:
            wm.weldmap_create(other.wo_seq, None)
        assert err_fields(e.value) == {("head", None, "erp_wo_no")}
        rework = make_wo(s, sc.plan, "TWMB0000003", "P50", orig_wo_seq=sc.wo.wo_seq)
        with pytest.raises(Invalid, match="재작업"):
            wm.weldmap_create(rework.wo_seq, None)
        done = make_wo(s, sc.plan, "TWMB0000004", "P50", "취소")
        with pytest.raises(Invalid, match="취소"):
            wm.weldmap_create(done.wo_seq, None)
        with pytest.raises(NotFound):
            wm.weldmap_create("NO-SUCH-WO", None)


def test_create_needs_item_abbr_and_drawing(db):  # 7.8 품목 약호가 비어 있으면 저장을 막는다, 도면번호·Rev 필수
    with db() as s:
        sc = make_weld_scene(s, "C")
        sc.item.item_abbr = ""
        s.flush()
        with pytest.raises(Invalid, match="01-15") as e:
            wm.weldmap_create(sc.wo.wo_seq, None)
        assert err_fields(e.value) == {("head", None, "item_abbr")}
        sc.item.item_abbr = "TWC"
        with pytest.raises(Invalid) as e:
            wm.weldmap_create(sc.wo.wo_seq, None, drawing_no="NO-DWG")
        assert err_fields(e.value) == {("head", None, "drawing_no")}
        with pytest.raises(Invalid) as e:
            wm.weldmap_create(sc.wo.wo_seq, None, drawing_no="T-WMD-C", dwg_rev_no="Z")
        assert err_fields(e.value) == {("head", None, "dwg_rev_no")}
        mp = wm.weldmap_create(sc.wo.wo_seq, None, drawing_no="T-WMD-C", dwg_rev_no="A", remark="비고")
        assert mp.remark == "비고"


def test_create_needs_function_permission(db, editor, viewer):  # 8.2 WD.JOINT.EDIT(용접관리)
    with db() as s:
        sc = make_weld_scene(s, "D")
        with pytest.raises(Forbidden):
            wm.weldmap_create(sc.wo.wo_seq, viewer)
        assert wm.weldmap_create(sc.wo.wo_seq, editor).map_seq


# ---------------------------------------------------------------- 이음번호 (3.5절, 7.8절)


def test_joint_numbers_by_item_abbr_and_type(db):  # 7.8 이음번호 = 품목 약호-이음유형 약호-3자리, 줄기마다 1부터
    with db() as s:
        sc = make_weld_scene(s, "E")
        mp = new_map(s, sc)
        r = wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A", "location": f"L{n}"} for n in range(3)] +
                           [{**row(s, sc, "TH"), "_state": "A", "location": "H1"}], None)
        assert [a["joint_no"] for a in r["added"]] == ["TWE-CW-001", "TWE-CW-002", "TWE-CW-003", "TWE-TH-001"]  # 행 순서대로
        j = wm.joint_add(mp.map_seq, row(s, sc, location="L9"))
        assert j.joint_no == "TWE-CW-004" and j.status == code("4504", "미착수", session=s) and j.repair_rev == 0
        # 다른 품목 약호의 줄기는 다시 001
        sc2 = make_weld_scene(s, "F")
        j2 = wm.joint_add(wm.weldmap_create(sc2.wo.wo_seq, None).map_seq, row(s, sc2))
        assert j2.joint_no == "TWF-CW-001"
        assert wd.joint_count(sc.item.item_seq, session=s) == 5


def test_joint_fields_copied_from_map(db):  # 6.5 이음의 프로젝트·호기·등급·도면은 일람표에서
    with db() as s:
        sc = make_weld_scene(s, "G")
        mp = new_map(s, sc)
        j = wm.joint_add(mp.map_seq, row(s, sc, sheet_no="S1", remark="메모"))
        assert (j.plant_seq, j.map_seq, j.item_seq, j.wo_seq, j.pjt_no, j.unit_no, j.drawing_no, j.sheet_no, j.remark) == \
            (mp.plant_seq, mp.map_seq, mp.item_seq, mp.wo_seq, "T-PJT-G", "T-U-G", "T-WMD-G", "S1", "메모")
        assert (j.sec_grade, j.data_origin) == (mp.sec_grade, mp.data_origin) and not j.is_void
        assert j.od_mm == Decimal("38.1") and j.thk_mm == Decimal("4.0") and j.weld_position == "5G"
        h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq)).all()
        assert [code_name(x.event) for x in h] == ["등록"] and h[0].to_status == j.status


def code_name(c):
    from plant_common.codes import code_name as cn

    return cn(c)


# ---------------------------------------------------------------- 기본 검사 요구 (7.8절 기본값)


def test_default_nde_copied_from_joint_type(db):  # 7.8 검사 요구는 이음유형의 기본 요구를 차수 0으로 복사, 3.3절 값
    with db() as s:
        sc = make_weld_scene(s, "H")
        mp = new_map(s, sc)
        cw = wm.joint_add(mp.map_seq, row(s, sc, "CW"))
        ls = wm.joint_add(mp.map_seq, row(s, sc, "LS", location="L2"))
        insp = {i.insp_item_seq: i.insp_item_cd for i in s.scalars(select(MdInspItem))}

        def nde(j):
            return [(insp[n.insp_item_seq], n.extent_pct, code_name(n.stage), code_name(n.req_status), n.repair_rev, n.src_note, n.is_extra)
                    for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq).order_by(WdJointNde.nde_seq))]

        assert nde(cw) == [("RT", Decimal("100.0"), "용접뒤", "대기", 0, "일람표", False)]
        assert nde(ls) == [("RT", Decimal("100.0"), "용접뒤", "대기", 0, "일람표", False), ("UT", Decimal("100.0"), "PWHT뒤", "대기", 0, "일람표", False)]


def test_nde_save_rules(db):  # 5.18 탭 [검사 요구]: 방법★·범위★·시점★, 기록 없는 미착수 이음만, 같은 방법·시점 중복 금지
    with db() as s:
        sc = make_weld_scene(s, "I")
        mp = new_map(s, sc)
        j = wm.joint_add(mp.map_seq, row(s, sc))
        ut = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == "UT")).one()
        r = wm.nde_save(mp.map_seq, [{"_state": "A", "joint_seq": j.joint_seq, "insp_item_seq": ut.insp_item_seq, "extent_pct": "10", "stage": "PWHT뒤"}], None)
        assert r["added"] == 1
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq).order_by(WdJointNde.nde_seq)).all()
        assert len(n) == 2 and n[1].extent_pct == Decimal("10") and n[1].src_note == "일람표"
        with pytest.raises(Invalid) as e:  # 범위·방법 오류는 행·칸까지
            wm.nde_save(mp.map_seq, [{"_state": "A", "joint_seq": j.joint_seq, "insp_item_seq": None, "extent_pct": "0", "stage": "용접뒤"}], None)
        assert err_fields(e.value) == {("nde", 0, "insp_item_seq"), ("nde", 0, "extent_pct")}
        with pytest.raises(Invalid, match="같은 방법"):
            wm.nde_save(mp.map_seq, [{"_state": "A", "joint_seq": j.joint_seq, "insp_item_seq": ut.insp_item_seq, "extent_pct": "5", "stage": "PWHT뒤"}], None)
        wm.nde_save(mp.map_seq, [{"_state": "D", "nde_seq": n[1].nde_seq}], None)
        assert len(s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)).all()) == 1
        make_pass(s, j)  # 기록이 생기면 막는다
        with pytest.raises(Conflict):
            wm.nde_save(mp.map_seq, [{"_state": "D", "nde_seq": n[0].nde_seq}], None)


# ---------------------------------------------------------------- 모재 A·B (7.8절 모재, P번호)


def test_base_material_three_kinds_and_pno(db):  # 7.8 모재 지정 세 갈래(피스·식별표·생산 Lot) + 재질의 P번호(04-17)
    from mes.modules.mt.models import MtProdLot

    with db() as s:
        sc = make_weld_scene(s, "J")
        tube = make_item(s, "T-TUBE-J1", "TTJ1", "SA-210 Gr.A1")  # P1
        t22 = make_item(s, "T-TUBE-J2", "TTJ2", "SA-213 T22")  # P5A
        piece = make_piece(s, tube.item_seq, "TMI-PC-J1-01", plant_seq=sc.plant_seq, heat_no="HEAT-J1")
        tag = make_tag(s, t22.item_seq, "TMI-TAG-J2", heat_no="HEAT-J2")
        tag.plant_seq = sc.plant_seq
        lot = MtProdLot(lot_no="T-PLAN-WMJ-01", plant_seq=sc.plant_seq, plan_seq=sc.plan.plan_seq, item_seq=tube.item_seq, qty=Decimal("1"), is_default=True,
                        status=code("3517", [c["name"] for c in __import__("mes.modules.sy.services", fromlist=["x"]).code_list("3517", session=s)][0], session=s))
        s.add(lot)
        s.flush()
        mp = new_map(s, sc)
        # 두 조합: (1-1) 과 (1-5A), 두께 3~25
        sc2 = make_weld_scene(s, "J2", wps_combos=[{}, {"p_no_b": "5A"}])
        wm_mp = wm.weldmap_create(sc2.wo.wo_seq, None)
        a = wm.joint_add(wm_mp.map_seq, row(s, sc2, base_a_kind="피스", base_a_no="TMI-PC-J1-01", base_b_kind="식별표", base_b_no="TMI-TAG-J2"))
        assert (a.base_a_kind, a.base_a_seq, a.base_a_no, a.base_a_heat, a.base_a_p_no) == (code("3515", "피스", session=s), piece.piece_seq, "TMI-PC-J1-01", "HEAT-J1", "1")
        assert (a.base_b_kind, a.base_b_seq, a.base_b_no, a.base_b_heat, a.base_b_p_no) == (code("3515", "식별표", session=s), tag.tag_seq, "TMI-TAG-J2", "HEAT-J2", "5A")
        assert a.combo_seq is not None  # 모재가 정해지면 조합이 자동(1-5A 조합 = 조합 2)
        assert s.get(__import__("mes.modules.wd.models", fromlist=["WdWpsCombo"]).WdWpsCombo, a.combo_seq).combo_no == 2
        # 생산 Lot(키로도 지정)
        b = wm.joint_add(mp.map_seq, row(s, sc, base_a_kind="생산Lot", base_a_seq=lot.prod_lot_seq, location="L2"))
        assert (b.base_a_no, b.base_a_seq, b.base_a_p_no) == ("T-PLAN-WMJ-01", lot.prod_lot_seq, "1")
        # 비워 둔 모재는 그대로 비어 있다(절단 전)
        c = wm.joint_add(mp.map_seq, row(s, sc, location="L3"))
        assert c.base_a_kind is None and c.base_a_p_no is None and c.combo_seq is not None


def test_base_errors_and_unmapped_material_warning(db):  # 7.8 재질의 대응이 없으면 경고하고 확정을 막는다. 없는 번호·다른 공장 모재는 422
    with db() as s:
        sc = make_weld_scene(s, "K")
        odd = make_item(s, "T-ODD-K", "TOK", "XX-UNKNOWN")
        piece = make_piece(s, odd.item_seq, "TMI-PC-K-01", plant_seq=sc.plant_seq)
        mp = new_map(s, sc)
        r = wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A", "base_a_kind": "피스", "base_a_no": piece.piece_no}], None)
        assert len(r["warnings"]) == 1 and "P번호 대응이 없습니다" in r["warnings"][0] and "XX-UNKNOWN" in r["warnings"][0]
        with pytest.raises(Invalid) as e:  # 확정을 막는다(행·칸까지)
            wm.weldmap_confirm(mp.map_seq, None)
        assert ("joints", 0, "base_a_no") in err_fields(e.value)
        with pytest.raises(Invalid) as e:
            wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A", "base_a_kind": "피스", "base_a_no": "NO-PIECE"}], None)
        assert err_fields(e.value) == {("joints", 0, "base_a_no")}
        with pytest.raises(Invalid) as e:  # 구분만 있고 번호가 없음 / 번호만 있고 구분이 없음
            wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A", "base_a_kind": "피스"}, {**row(s, sc), "_state": "A", "base_b_no": "X"}], None)
        assert err_fields(e.value) == {("joints", 0, "base_a_no"), ("joints", 1, "base_b_kind")}
        other = make_piece(s, odd.item_seq, "TMI-PC-K-02", plant_seq=sc.plant_seq + 999)
        with pytest.raises(Invalid) as e:
            wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A", "base_a_kind": "피스", "base_a_no": other.piece_no}], None)
        assert "다른 공장" in e.value.errors[0].message


# ---------------------------------------------------------------- WPS·조합·PWHT (7.8절 기본값, 7.2절)


def test_wps_default_rev_and_validation_at_save(db):  # 7.8 WPS는 유효 개정이 기본. 7.2 자세·두께·외경 대조는 저장 때
    with db() as s:
        sc = make_weld_scene(s, "L")
        mp = new_map(s, sc)
        j = wm.joint_add(mp.map_seq, row(s, sc))
        assert j.wps_rev_seq == sc.wps.rev.wps_rev_seq and j.combo_seq == sc.wps.combos[0].combo_seq  # 모재가 없어도 조합이 하나뿐이면 자동
        with pytest.raises(Invalid) as e:  # WD_WPS_POSITION
            wm.joint_add(mp.map_seq, row(s, sc, weld_position="3F", location="X1"))
        assert err_fields(e.value) == {("joints", 0, "weld_position")}
        with pytest.raises(Invalid) as e:  # WD_WPS_THK (조합 3~25)
            wm.joint_add(mp.map_seq, row(s, sc, thk_mm="40", location="X2"))
        assert err_fields(e.value) == {("joints", 0, "thk_mm")}
        with pytest.raises(Invalid) as e:  # 필수 칸: 이음유형·위치·자세·두께
            wm.joints_save(mp.map_seq, [{"_state": "A", "wps_seq": sc.wps.wps.wps_seq}], None)
        assert err_fields(e.value) == {("joints", 0, "jt_seq"), ("joints", 0, "location"), ("joints", 0, "weld_position"), ("joints", 0, "thk_mm")}
        with pytest.raises(Invalid) as e:  # WPS 필수
            wm.joints_save(mp.map_seq, [{"_state": "A", "jt_seq": jt_seq(s), **BASE}], None)
        assert err_fields(e.value) == {("joints", 0, "wps_seq")}
        old = make_wps(s, wps=sc.wps.wps, rev_no="9", status="작성", pqr=sc.wps.pqr)  # 유효가 아닌 개정은 고르지 못한다
        with pytest.raises(Invalid) as e:
            wm.joint_add(mp.map_seq, row(s, sc, rev_no="9", location="X3"))
        assert err_fields(e.value) == {("joints", 0, "rev_no")} and "유효하지 않습니다" in e.value.errors[0].message
        with pytest.raises(Invalid) as e:
            wm.joint_add(mp.map_seq, row(s, sc, rev_no="77", location="X4"))
        assert err_fields(e.value) == {("joints", 0, "rev_no")}
        assert old.rev.status != sc.wps.rev.status


def test_combo_choice_and_pwht_default(db):  # 7.8 조합은 wps_combo_match, 여럿이면 사람이 고른다. PWHT 요구는 조합의 값(고칠 수 있음)
    with db() as s:
        sc = make_weld_scene(s, "M", wps_combos=[{"thk_min_mm": Decimal("3"), "thk_max_mm": Decimal("25"), "pwht_req": True},
                                                 {"thk_min_mm": Decimal("3"), "thk_max_mm": Decimal("25"), "pwht_req": False}])
        mp = new_map(s, sc)
        r = wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A"}], None)  # 후보 둘 → 조합 미정 + 경고
        j = s.get(WdJoint, r["added"][0]["joint_seq"])
        assert j.combo_seq is None and not j.pwht_req and "조합" in r["warnings"][0]
        with pytest.raises(Invalid) as e:  # 확정을 막는다
            wm.weldmap_confirm(mp.map_seq, None)
        assert ("joints", 0, "combo_no") in err_fields(e.value)
        r = wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": j.joint_seq, "combo_no": 1}], None)
        assert j.combo_seq == sc.wps.combos[0].combo_seq and j.pwht_req is True and not r["warnings"]  # 조합 1의 PWHT 요구
        wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": j.joint_seq, "combo_no": 1, "pwht_req": False}], None)
        assert j.pwht_req is False  # 용접관리가 고친 값
        with pytest.raises(Invalid) as e:
            wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": j.joint_seq, "combo_no": 9}], None)
        assert err_fields(e.value) == {("joints", 0, "combo_no")}
        k = wm.joint_add(mp.map_seq, row(s, sc, location="L2", combo_no=2, pwht_req=None))
        assert k.combo_seq == sc.wps.combos[1].combo_seq and k.pwht_req is False


# ---------------------------------------------------------------- 확정 (7.8절 확정)


def test_confirm_success_and_history(db, editor):  # 7.8 확정: 상태·확정한 사람·일시, 이음마다 wd_joint_hist(확정), 무효 이음 제외
    with db() as s:
        sc = make_weld_scene(s, "N")
        mp = new_map(s, sc, editor)
        a = wm.joint_add(mp.map_seq, row(s, sc), editor)
        b = wm.joint_add(mp.map_seq, row(s, sc, location="A-02"), editor)
        wm.joint_void(b.joint_seq, "잘못 등록", editor)
        with clock.freeze(NOW):
            wm.weldmap_confirm(mp.map_seq, editor)
        assert mp.status == code("4520", "확정", session=s) and mp.confirmed_by == editor.user_seq and mp.confirmed_at == NOW
        ev = lambda j: [code_name(h.event) for h in s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq).order_by(WdJointHist.hist_seq))]  # noqa: E731
        assert ev(a) == ["등록", "확정"] and ev(b) == ["등록", "무효"]
        assert mp.joint_cnt == 1
        with pytest.raises(Conflict):
            wm.weldmap_confirm(mp.map_seq, editor)


def test_confirm_blocked_lists_rows_and_fields(db):  # 7.8 확정 실패 목록을 행·칸까지(WPS 대조 7.2 P번호 짝)
    with db() as s:
        sc = make_weld_scene(s, "O")
        t22 = make_item(s, "T-T22-O", "TTO", "SA-213 T22")  # P5A
        pc = make_piece(s, t22.item_seq, "TMI-PC-O-01", plant_seq=sc.plant_seq)
        mp = new_map(s, sc)
        # 첫 행은 정상, 둘째 행은 P번호 5A 모재(조합은 1-1뿐)
        wm.joints_save(mp.map_seq, [{**row(s, sc), "_state": "A"}, {**row(s, sc, location="A-02"), "_state": "A", "base_a_kind": "피스", "base_a_no": pc.piece_no}], None)
        with pytest.raises(Invalid) as e:
            wm.weldmap_confirm(mp.map_seq, None)
        errs = {(x.block, x.row, x.field) for x in e.value.errors}
        assert ("joints", 1, "combo_no") in errs and ("joints", 1, "base_a_no") in errs and not any(r == 0 for _, r, _ in errs)
        assert all("TWO-CW-002" in x.message for x in e.value.errors)
        assert mp.status == code("4520", "작성", session=s)


def test_confirm_requires_joints_drawing_and_func(db, viewer, editor):  # 7.8 확정 조건: 이음 있음, 도면번호, 기능 WD.WELDMAP.CONFIRM
    with db() as s:
        sc = make_weld_scene(s, "P")
        mp = new_map(s, sc)
        with pytest.raises(Invalid) as e:
            wm.weldmap_confirm(mp.map_seq, None)
        assert ("head", None, "erp_wo_no") in err_fields(e.value)
        wm.joint_add(mp.map_seq, row(s, sc))
        mp.drawing_no = ""
        with pytest.raises(Invalid) as e:
            wm.weldmap_confirm(mp.map_seq, None)
        assert ("head", None, "drawing_no") in err_fields(e.value)
        mp.drawing_no = sc.drawing_no
        with pytest.raises(Forbidden):
            wm.weldmap_confirm(mp.map_seq, viewer)
        assert wm.weldmap_confirm(mp.map_seq, editor).confirmed_by == editor.user_seq


def test_confirm_checks_wps_rev_effective_by_setting(db):  # 7.2 개정 대조 + 설정 wd.wps_rev_block(부르는 쪽이 읽어 넘긴다)
    with db() as s:
        sc = make_weld_scene(s, "Q")
        mp = new_map(s, sc)
        wm.joint_add(mp.map_seq, row(s, sc))
        sc.wps.rev.status = code("1510", "폐지", session=s)  # 저장 뒤에 개정이 폐지됨
        s.flush()
        with pytest.raises(Invalid) as e:
            wm.weldmap_confirm(mp.map_seq, None)
        assert ("joints", 0, "rev_no") in err_fields(e.value)
        set_env(s, "wd.wps_rev_block", "0")
        assert wm.weldmap_confirm(mp.map_seq, None).status == code("4520", "확정", session=s)


def test_weldmap_issues_readonly(db):  # 확정을 막는 것 목록은 읽기만 한다
    with db() as s:
        sc = make_weld_scene(s, "R")
        mp = new_map(s, sc)
        assert wm.weldmap_issues(mp.map_seq, session=s)["head"][0]["field"] == "erp_wo_no"
        wm.joint_add(mp.map_seq, row(s, sc))
        assert wm.weldmap_issues(mp.map_seq, session=s) == {"head": [], "joints": []}
        assert mp.status == code("4520", "작성", session=s)


# ---------------------------------------------------------------- 확정 취소 (7.8절·5.18 ④)


def test_confirm_cancel_only_without_records(db, editor):  # 5.18 ④ 기록이 있는 이음이 하나도 없을 때만
    with db() as s:
        sc = make_weld_scene(s, "S")
        mp = new_map(s, sc)
        a = wm.joint_add(mp.map_seq, row(s, sc))
        b = wm.joint_add(mp.map_seq, row(s, sc, location="A-02"))
        with pytest.raises(Conflict):  # 확정 전에는 취소할 것이 없다
            wm.weldmap_confirm_cancel(mp.map_seq, None)
        wm.weldmap_confirm(mp.map_seq, None)
        make_pass(s, b)  # 패스 기록이 생김
        with pytest.raises(Conflict, match=b.joint_no):
            wm.weldmap_confirm_cancel(mp.map_seq, editor)
        assert mp.status == code("4520", "확정", session=s)
        b.status = code("4504", "미착수", session=s)
        s.query(__import__("mes.modules.wd.models", fromlist=["WdWeldPass"]).WdWeldPass).delete()
        s.query(__import__("mes.modules.wd.models", fromlist=["WdWeld"]).WdWeld).delete()
        s.flush()
        wm.weldmap_confirm_cancel(mp.map_seq, editor, "도면 개정")
        assert mp.status == code("4520", "작성", session=s) and mp.confirmed_by is None and mp.confirmed_at is None
        last = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == a.joint_seq).order_by(WdJointHist.hist_seq.desc())).first()
        assert code_name(last.event) == "변경" and "확정 취소: 도면 개정" in last.detail


def test_confirm_cancel_blocked_by_status_even_without_rows(db):  # 상태가 미착수가 아니면 기록으로 본다
    with db() as s:
        sc = make_weld_scene(s, "T")
        mp = new_map(s, sc)
        j = wm.joint_add(mp.map_seq, row(s, sc))
        wm.weldmap_confirm(mp.map_seq, None)
        j.status = code("4504", "취부", session=s)
        with pytest.raises(Conflict):
            wm.weldmap_confirm_cancel(mp.map_seq, None)


# ---------------------------------------------------------------- 확정 뒤 (7.8절 확정 뒤, 5.18 ③·⑤)


def test_after_confirm_add_edit_delete_void(db):  # 5.18 ③ 확정 뒤 추가는 되고(바로 확정), 바꾸기는 미착수·기록 없는 이음만, 삭제는 무효로
    with db() as s:
        sc = make_weld_scene(s, "U")
        mp = new_map(s, sc)
        a = wm.joint_add(mp.map_seq, row(s, sc))
        b = wm.joint_add(mp.map_seq, row(s, sc, location="A-02"))
        wm.weldmap_confirm(mp.map_seq, None)
        c = wm.joint_add(mp.map_seq, row(s, sc, location="A-03"))  # 추가 이음
        assert c.joint_no == "TWU-CW-003" and mp.joint_cnt == 3
        assert [code_name(h.event) for h in s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == c.joint_seq).order_by(WdJointHist.hist_seq))] == ["등록", "확정"]
        with pytest.raises(Invalid) as e:  # 추가 이음도 확정 검사를 통과해야 한다(자세가 WPS 밖)
            wm.joint_add(mp.map_seq, row(s, sc, location="A-04", weld_position="3F"))
        assert err_fields(e.value) == {("joints", 0, "weld_position")}
        wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": a.joint_seq, "location": "A-01R"}], None)  # 미착수 이음은 바꿀 수 있다
        assert a.location == "A-01R"
        make_pass(s, b)
        b.status = code("4504", "취부", session=s)
        with pytest.raises(Conflict, match="바꿀 수 없습니다"):  # 기록이 있으면 못 바꾼다
            wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": b.joint_seq, "location": "ZZ"}], None)
        with pytest.raises(Conflict, match="무효로"):  # 확정 뒤 삭제 없음
            wm.joints_save(mp.map_seq, [{"_state": "D", "joint_seq": a.joint_seq}], None)
        wm.joint_void(b.joint_seq, "절단 보수로 대체")  # 무효는 기록이 있어도 된다
        assert b.is_void and b.void_reason == "절단 보수로 대체" and mp.joint_cnt == 2
        with pytest.raises(Invalid):
            wm.joint_void(a.joint_seq, "  ")
        with pytest.raises(Conflict):
            wm.joint_void(b.joint_seq, "또")
        assert wd.joint_count(sc.item.item_seq, session=s) == 2  # 무효는 수에서 빠진다


def test_void_number_not_reused_and_type_not_changeable(db):  # 3.5 무효 번호는 다시 쓰지 않는다. 이음유형은 번호에 쓰였으므로 못 바꾼다
    with db() as s:
        sc = make_weld_scene(s, "V")
        mp = new_map(s, sc)
        a = wm.joint_add(mp.map_seq, row(s, sc))
        wm.joint_void(a.joint_seq, "잘못")
        b = wm.joint_add(mp.map_seq, row(s, sc))
        assert (a.joint_no, b.joint_no) == ("TWV-CW-001", "TWV-CW-002")
        with pytest.raises(Invalid) as e:
            wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": b.joint_seq, "jt_seq": jt_seq(s, "TH")}], None)
        assert err_fields(e.value) == {("joints", 0, "jt_seq")}
        with pytest.raises(Conflict, match="무효"):  # 무효 이음은 바꿀 수 없다
            wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": a.joint_seq, "location": "Q"}], None)


def test_delete_in_draft_only_unstarted(db):  # 5.18 행삭제(미착수·기록 없음만), 작성 중에만. 지운 번호는 이력에 남고 다시 쓰지 않는다
    with db() as s:
        sc = make_weld_scene(s, "W")
        mp = new_map(s, sc)
        a = wm.joint_add(mp.map_seq, row(s, sc))
        b = wm.joint_add(mp.map_seq, row(s, sc, location="A-02"))
        make_pass(s, b)
        with pytest.raises(Conflict):
            wm.joints_save(mp.map_seq, [{"_state": "D", "joint_seq": b.joint_seq}], None)
        r = wm.joints_save(mp.map_seq, [{"_state": "D", "joint_seq": a.joint_seq}], None)
        assert r["deleted"] == [{"joint_seq": a.joint_seq, "joint_no": "TWW-CW-001"}] and s.get(WdJoint, a.joint_seq) is None and mp.joint_cnt == 1
        assert not s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == a.joint_seq)).all()
        assert wm.joint_add(mp.map_seq, row(s, sc, location="A-09")).joint_no == "TWW-CW-003"


def test_update_recomputes_from_changed_values(db):  # 7.8 이음 행을 고치면 P번호·조합을 다시 채우고 이력(변경)을 남긴다
    with db() as s:
        sc = make_weld_scene(s, "X")
        tube = make_item(s, "T-TUBE-X", "TTX", "SA-210 Gr.A1")
        pc = make_piece(s, tube.item_seq, "TMI-PC-X-01", plant_seq=sc.plant_seq, heat_no="HX1")
        mp = new_map(s, sc)
        j = wm.joint_add(mp.map_seq, row(s, sc))
        wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": j.joint_seq, "base_a_kind": "피스", "base_a_no": pc.piece_no, "thk_mm": "6"}], None)
        assert (j.base_a_p_no, j.base_a_heat, j.thk_mm) == ("1", "HX1", Decimal("6"))
        h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq).order_by(WdJointHist.hist_seq.desc())).first()
        assert code_name(h.event) == "변경" and "thk_mm" in h.detail
        with pytest.raises(Invalid):  # 두께가 조합 밖이 되는 수정은 막는다
            wm.joints_save(mp.map_seq, [{"_state": "U", "joint_seq": j.joint_seq, "thk_mm": "99"}], None)
        with pytest.raises(Invalid):  # 다른 일람표의 이음
            sc2 = make_weld_scene(s, "X2")
            mp2 = wm.weldmap_create(sc2.wo.wo_seq, None)
            wm.joints_save(mp2.map_seq, [{"_state": "U", "joint_seq": j.joint_seq, "location": "Q"}], None)


# ---------------------------------------------------------------- 범위 추가 (5.18 [범위 추가])


def test_add_range(db):  # 5.18 [범위 추가]: 같은 값의 이음을 개수만큼, 위치는 시작 위치에서 차례로, 번호는 차례로
    with db() as s:
        sc = make_weld_scene(s, "Y")
        mp = new_map(s, sc)
        r = wm.joints_add_range(mp.map_seq, jt_seq(s), 5, {"weld_position": "5G", "thk_mm": "4", "od_mm": "38.1", "wps_seq": sc.wps.wps.wps_seq, "sheet_no": "S1"},
                                None, start_loc="A-08")
        assert [a["joint_no"] for a in r["added"]] == [f"TWY-CW-00{n}" for n in range(1, 6)]
        locs = [s.get(WdJoint, a["joint_seq"]).location for a in r["added"]]
        assert locs == ["A-08", "A-09", "A-10", "A-11", "A-12"]
        assert mp.joint_cnt == 5
        with pytest.raises(Invalid) as e:
            wm.joints_add_range(mp.map_seq, jt_seq(s), 0, {}, None)
        assert err_fields(e.value) == {("params", None, "count")}
        with pytest.raises(Invalid):
            wm.joints_add_range(mp.map_seq, jt_seq(s), 501, {}, None)
        with pytest.raises(Invalid) as e:  # 필수 값이 빠졌으면 첫 행에서 막힌다
            wm.joints_add_range(mp.map_seq, jt_seq(s), 2, {"weld_position": "5G"}, None)
        assert ("params", 0, "thk_mm") in err_fields(e.value)


def test_next_location():
    assert [wm._next_location("A-01", n) for n in range(3)] == ["A-01", "A-02", "A-03"]
    assert [wm._next_location("", n) for n in range(2)] == ["1", "2"]
    assert [wm._next_location("W", n) for n in range(3)] == ["W", "W-2", "W-3"]


# ---------------------------------------------------------------- 집계 (04-11)


def test_status_summary_excludes_void_and_shows_repair_wait(db):  # 5.19 위 시트 작업지시별 상태별 수(무효 제외)·진척(%), 아래 시트 "보수 대기 R1"
    with db() as s:
        sc = make_weld_scene(s, "Z")
        mp = new_map(s, sc)
        js = [wm.joint_add(mp.map_seq, row(s, sc, location=f"A-0{n}")) for n in range(1, 6)]
        wm.weldmap_confirm(mp.map_seq, None)
        js[1].status = code("4504", "취부", session=s)
        js[2].status = code("4504", "합격", session=s)
        js[3].status = code("4504", "불합격", session=s)
        js[3].repair_rev = 1
        rep = WdRepair(joint_seq=js[3].joint_seq, repair_rev=1, ncr_no="NCR-T-1", rework_wo_seq=0, repair_wps_rev_seq=js[3].wps_rev_seq, repair_combo_seq=0,
                       status=code("4510", "대기", session=s), opened_at=NOW)
        s.add(rep)
        s.flush()
        js[3].repair_seq = rep.repair_seq
        wm.joint_void(js[4].joint_seq, "잘못 등록")
        rows = wm.status_wo_rows(sc.plant_seq, session=s)
        r = next(x for x in rows if x["wo_seq"] == sc.wo.wo_seq)
        assert (r["joint_cnt"], r["cnt_not_started"], r["cnt_fitup"], r["cnt_pass"], r["cnt_fail"], r["repair_open"]) == (4, 1, 1, 1, 1, 1)
        assert r["progress_pct"] == Decimal("50.0")  # 4개 중 합격·불합격 둘이 용접을 마쳤다
        det = {x["joint_no"]: x for x in wm.status_joint_rows(sc.plant_seq, session=s, wo_seq=sc.wo.wo_seq)}
        assert set(det) == {j.joint_no for j in js[:4]}  # 무효 이음은 뺀다
        assert det[js[3].joint_no]["status_text"] == "보수 대기 R1" and det[js[3].joint_no]["ncr_no"] == "NCR-T-1"
        assert det[js[0].joint_no]["status_text"] == "미착수" and det[js[0].joint_no]["nde_text"] == "RT 100% 대기"
        only = wm.status_joint_rows(sc.plant_seq, session=s, wo_seq=sc.wo.wo_seq, statuses=["불합격", "합격"])
        assert sorted(x["status_text"] for x in only) == ["보수 대기 R1", "합격"]
        assert len(wm.status_joint_rows(sc.plant_seq, session=s, wo_seq=sc.wo.wo_seq, has_repair=True)) == 1
        assert wm.status_joint_rows(sc.plant_seq, session=s, wo_seq=sc.wo.wo_seq, pwht_pending=True) == []


# ---------------------------------------------------------------- 알림 (7.17절 WD-WELDMAP-MISSING)


def test_weldmap_missing_extractor(db, make_user):  # 7.17: 배분·진행 P50 작업지시 중 예정 시작 − 기준일 ≤ wd.weldmap_lead_days인데 확정 일람표가 없는 것
    from plant_common.db.engine import bind_session

    from mes.modules.wd.jobs.weldmap_extractors import wd_ext_weldmap_missing

    we, pc = make_user("wm_we", groups=["WELDENG"], plant="P1"), make_user("wm_pc", groups=["PRODCTL"], plant="P1")
    base = date(2027, 1, 18)
    with db() as s:
        a = make_weld_scene(s, "N1")
        a.wo.status, a.wo.plan_start = code("2501", "배분", session=s), date(2027, 1, 21)  # 3일 뒤: 대상
        b = make_weld_scene(s, "N2")
        b.wo.status, b.wo.plan_start = code("2501", "진행", session=s), date(2027, 1, 25)  # 7일 뒤: 아직 아님
        c = make_weld_scene(s, "N3")
        c.wo.status, c.wo.plan_start = code("2501", "배분", session=s), date(2027, 1, 19)  # 확정 일람표가 있다
        d = make_weld_scene(s, "N4")
        d.wo.status, d.wo.plan_start = code("2501", "접수", session=s), date(2027, 1, 19)  # 접수 상태는 대상이 아님
        e = make_weld_scene(s, "N5")
        e.wo.status, e.wo.plan_start = code("2501", "배분", session=s), date(2027, 1, 10)  # 이미 지났어도 대상
        mp = wm.weldmap_create(c.wo.wo_seq, None)
        wm.joint_add(mp.map_seq, row(s, c))
        wm.weldmap_confirm(mp.map_seq, None)
        wm.weldmap_create(e.wo.wo_seq, None)  # 작성 중이면 확정 전이므로 대상
        with bind_session(s):
            out = wd_ext_weldmap_missing(base)
        assert sorted(o[3] for o in out) == [f"wo:{a.wo.erp_wo_no}", f"wo:{e.wo.erp_wo_no}"]
        first = next(o for o in out if o[3] == f"wo:{a.wo.erp_wo_no}")
        assert {we.user_seq, pc.user_seq} <= {u for _, u in first[0]} and all(k == "U" for k, _ in first[0]) and first[2] == {"wo_no": a.wo.erp_wo_no, "plan_start": "2027-01-21"}
        assert first[1]["ref_table"] == "wo_workorder" and first[1]["ref_seq"] == a.wo.wo_seq
        set_env(s, "wd.weldmap_lead_days", "10")  # 설정값을 따른다
        with bind_session(s):
            assert len(wd_ext_weldmap_missing(base)) == 3
