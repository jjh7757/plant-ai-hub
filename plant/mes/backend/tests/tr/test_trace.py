"""06 7.4~7.6절: 정추적·역추적·영향 범위·계보도·[원본으로 다시 보기]. 진짜 원천(출고 → 식별표 → 피스 → 투입 → 이음 → 검사 → 부적합)으로 색인을 만들어 추적한다."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.tr import index_services as ix
from mes.modules.tr import services as tr
from mes.modules.tr import trace_services as ts
from mes.modules.tr.models import TrDiff, TrEdge, TrNode

from .helpers import NOW, add_charge, add_ncr, build_index, make_input, make_prod_lot, scene


def fwd(s, kind, key, **opts):
    start = {"kind": kind, "key": key}
    for k in ("rev", "process"):
        if k in opts:
            start[k] = opts.pop(k)
    return tr.trace_forward(start, opts, session=s)


def by_kind(res, kind):
    return [n for n in res["nodes"] if n["kind"] == kind]


def keys(res, kind):
    return sorted(n["key"] for n in by_kind(res, kind))


def test_forward_from_heat_no(db):  # 06 7.4: 용해번호 → 자재 Lot → 식별표 → 피스 → 이음·작업지시 → 생산계획 → 호기 → 프로젝트
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        r = fwd(s, "용해번호", sc.heat, plant_seq=sc.plant)
        assert r["as_of"] == NOW and [w for w in r["warnings"] if "부적합 미구현" not in w] == [] and len(r["start_nodes"]) == 1
        assert keys(r, "자재Lot") == [f"{sc.lot}@RM-TB-213T22-3840"] and keys(r, "식별표") == [sc.tag.tag_no]
        assert keys(r, "피스") == sorted(p.piece_no for p in sc.pieces)
        assert keys(r, "이음") == sorted(j.joint_no for j in sc.joints) and keys(r, "작업지시") == [sc.wo.erp_wo_no]
        assert keys(r, "생산계획") == ["T-TRP-A"] and keys(r, "호기") == [sc.unit_no] and keys(r, "프로젝트") == [sc.pjt_no]
        depth = {n["key"]: n["depth"] for n in r["nodes"]}
        assert depth[sc.heat] == 0 and depth[sc.tag.tag_no] == 2 and depth[sc.pieces[0].piece_no] == 3 and depth[sc.joints[0].joint_no] == 4
        assert depth[sc.wo.erp_wo_no] == 4 and depth["T-TRP-A"] == 5 and depth[sc.unit_no] == 6 and depth[sc.pjt_no] == 7  # 투입·모재 둘 다 닿아도 가장 짧은 길
        j = next(n for n in r["nodes"] if n["key"] == sc.joints[0].joint_no)
        assert j["path_text"] == f"{sc.heat} → {sc.lot}@RM-TB-213T22-3840 → {sc.tag.tag_no} → {sc.pieces[1].piece_no} → {sc.joints[0].joint_no}"
        assert {e["kind"] for e in r["edges"]} == {"출처", "절단", "투입", "모재", "소속"} and all(e["class"] == "계보" for e in r["edges"])
        assert sorted(x["joint_no"] for x in r["joints"]) == sorted(x.joint_no for x in sc.joints)
        jr = r["joints"][0]
        assert jr["state"] == "검사대기" and jr["repair_rev"] == 0 and jr["welders"] == [sc.welder.stamp_no] and jr["wps"] == f"{sc.wps.wps.wps_no} Rev.2"
        assert jr["last_insp_no"] == sc.insp.insp_no and jr["open_ncr_no"] is None
        u = r["units"][0]
        assert (u["unit_no"], u["unit_name"], u["item_cnt"], u["joint_cnt"], u["open_ncr"], u["book"]) == (sc.unit_no, "시험호기 A", 1, 2, 0, None)
        # 남은 자재: 사용가능 피스 -03과 남은 수량이 있는 식별표
        got = {(x["kind"], x["key"]): x for x in r["remains"]}
        assert set(got) == {("피스", sc.pieces[2].piece_no), ("식별표", sc.tag.tag_no)}
        assert got[("식별표", sc.tag.tag_no)]["location"] == "잔재 랙 R-2" and float(got[("식별표", sc.tag.tag_no)]["remain_qty"]) == 468
        assert got[("식별표", sc.tag.tag_no)]["issue_no"] == "TTROA1"


def test_forward_include_remain_off_and_lot_by_lotno_and_tag_piece(db):  # 06 7.4 1·6: 자재Lot은 LotNo만으로, 식별표·피스, 남은 자재 끄기
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        r = fwd(s, "자재Lot", sc.lot, include_remain=False)
        assert r["remains"] == [] and len(r["start_nodes"]) == 1 and keys(r, "이음") == sorted(j.joint_no for j in sc.joints)
        assert keys(fwd(s, "식별표", sc.tag.tag_no), "프로젝트") == [sc.pjt_no]
        rp = fwd(s, "피스", sc.pieces[2].piece_no)  # 잔재 피스는 어디에도 들어가지 않았다
        assert keys(rp, "이음") == [] and [x["key"] for x in rp["remains"]] == [sc.pieces[2].piece_no]
        rp = fwd(s, "피스", sc.pieces[1].piece_no)
        assert keys(rp, "이음") == sorted(j.joint_no for j in sc.joints)


def test_forward_max_depth_stops(db):  # 06 7.4 4: max_depth에서 멈춘다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        r = fwd(s, "용해번호", sc.heat, max_depth=3)
        assert keys(r, "피스") and not keys(r, "이음") and not keys(r, "프로젝트")


def test_forward_void_edges_are_skipped_unless_asked(db):  # 06 7.4 4: 무효 간선은 include_void가 아니면 건너뛴다. 취소된 투입이 그 예
    with db() as s:
        sc = scene(s, "A", n_joints=0)
        make_input(s, sc.wo, piece=sc.pieces[2], status="취소")
        build_index(s)
        r = fwd(s, "피스", sc.pieces[2].piece_no)
        assert keys(r, "작업지시") == [] and keys(r, "프로젝트") == []
        r = fwd(s, "피스", sc.pieces[2].piece_no, include_void=True)
        assert keys(r, "작업지시") == [sc.wo.erp_wo_no] and keys(r, "프로젝트") == [sc.pjt_no]


def test_forward_from_welder_wps_material_and_charge(db):  # 06 7.6: 용접사·WPS·용접재료·PWHT 차지에서 이음·품목·호기로
    with db() as s:
        sc = scene(s, "A")
        sc2 = scene(s, "B")
        ch = add_charge(s, sc, joints=[sc.joints[0]])
        build_index(s)
        every = sorted(j.joint_no for j in sc.joints)
        # 용접사: 스탬프 또는 worker_seq, 프로세스·기간으로 거른다
        r = fwd(s, "용접사", sc.welder.stamp_no)
        assert keys(r, "이음") == every and keys(r, "호기") == [sc.unit_no] and [n["key"] for n in r["nodes"] if n["depth"] == 0] == [sc.welder.stamp_no]
        assert next(n for n in r["nodes"] if n["key"] == every[0])["depth"] == 1
        assert keys(fwd(s, "용접사", str(sc.welder.worker_seq)), "이음") == every
        assert keys(fwd(s, "용접사", sc.welder.stamp_no, process="GTAW"), "이음") == every
        assert keys(fwd(s, "용접사", sc.welder.stamp_no, process="SMAW"), "이음") == []
        assert keys(fwd(s, "용접사", sc.welder.stamp_no, **{"from": "2027-01-06"}), "이음") == []  # 패스는 2027-01-05
        assert keys(fwd(s, "용접사", sc.welder.stamp_no, **{"from": "2027-01-05", "to": "2027-01-05"}), "이음") == every
        assert keys(fwd(s, "용접사", sc.welder.stamp_no, to="2027-01-04"), "이음") == []
        assert keys(fwd(s, "용접사", "W-없음"), "이음") == []
        # WPS: Rev를 주면 그 Rev, 안 주면 모든 Rev
        w = sc.wps.wps.wps_no
        assert keys(fwd(s, "WPS", w, rev="2"), "이음") == every and keys(fwd(s, "WPS", w), "이음") == every and keys(fwd(s, "WPS", w, rev="9"), "이음") == []
        # 용접재료: 제조 Lot(용해번호 칸) 또는 LotNo
        assert keys(fwd(s, "용접재료", sc.mfr), "이음") == every and keys(fwd(s, "용접재료", "T-CLOT-A"), "이음") == every
        assert sc2.mfr and keys(fwd(s, "용접재료", sc2.mfr), "이음") == sorted(j.joint_no for j in sc2.joints)  # 다른 장면의 재료는 섞이지 않는다
        # PWHT 차지
        r = fwd(s, "PWHT차지", ch.charge_no)
        assert keys(r, "이음") == [sc.joints[0].joint_no] and keys(r, "프로젝트") == [sc.pjt_no]
        # 이음 행 없는 노내전체 장입: 차지 → 작업지시
        ch2 = add_charge(s, sc, "T-HT-TR-2", whole_wo=True)
        build_index(s)
        clock.set_frozen(NOW + timedelta(minutes=10))
        ix.sync_once(s)
        r = fwd(s, "PWHT차지", ch2.charge_no)
        assert keys(r, "작업지시") == [sc.wo.erp_wo_no]


def test_forward_opts_unit_and_project_filter(db):  # 06 7.4 opts: 프로젝트·호기로 거른다(다른 호기의 마디는 따라가지 않는다)
    with db() as s:
        sc = scene(s, "A")
        sc2 = scene(s, "B")
        # 같은 용해번호가 두 호기에 들어갔다
        make_input(s, sc2.wo, piece=sc.pieces[2])
        build_index(s)
        assert keys(fwd(s, "식별표", sc.tag.tag_no), "호기") == sorted([sc.unit_no, sc2.unit_no])
        assert keys(fwd(s, "식별표", sc.tag.tag_no, unit_no=sc.unit_no), "호기") == [sc.unit_no]
        assert keys(fwd(s, "식별표", sc.tag.tag_no, pjt_no=sc2.pjt_no), "프로젝트") == [sc2.pjt_no]


def test_forward_filters_by_plant(db, make_plant):  # 06 7.4 7·8.3: 행은 공장 데이터 권한으로 거른다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        other = make_plant("TQ9")
        assert keys(fwd(s, "용해번호", sc.heat, plant_seq=[sc.plant]), "이음")
        r = fwd(s, "용해번호", sc.heat, plant_seq=other)
        assert r["start_nodes"] == [] and r["nodes"] == [] and r["units"] == []
        assert keys(fwd(s, "용해번호", sc.heat, plant_seq=[other, sc.plant]), "호기") == [sc.unit_no]


def _not_implemented(scope, *, session=None):
    raise NotImplementedError("05 open_ncr: 아직 구현 전")


def test_forward_open_ncr_uses_05(db):  # 05 open_ncr가 구현돼 있다: 미결 부적합 수는 05의 값이고(종결 제외), 이음마다 미결 부적합 번호가 붙는다
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc, "T-NCR-TR-9", status="처리중")
        add_ncr(s, sc, "T-NCR-TR-8", status="종결", joint=sc.joints[1])
        build_index(s)
        r = fwd(s, "용해번호", sc.heat)
        assert not any("미구현" in w for w in r["warnings"])
        assert r["units"][0]["open_ncr"] == 1  # 종결은 빠진다
        by = {x["joint_no"]: x for x in r["joints"]}
        assert by[sc.joints[0].joint_no]["open_ncr_no"] == "T-NCR-TR-9" and by[sc.joints[1].joint_no]["open_ncr_no"] is None


def test_forward_open_ncr_value_is_05s(db, monkeypatch):  # 05 open_ncr가 주는 목록의 길이를 그대로 쓴다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        monkeypatch.setattr(ts, "open_ncr", lambda scope, *, session=None: [{"ncr_no": "X"}, {"ncr_no": "Y"}])
        r = fwd(s, "용해번호", sc.heat)
        assert r["units"][0]["open_ncr"] == 2 and not any("부적합 미구현" in w for w in r["warnings"])


def test_forward_reports_stale_and_behind_index(db):  # 06 5.1 규칙 ⑤: 색인 기준 시각이 15분보다 오래되면 경고, 원본이 앞서면 알린다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        clock.set_frozen(NOW + timedelta(minutes=20))
        sc.joints[0].status = code("4504", "합격", session=s)
        s.flush()
        r = fwd(s, "용해번호", sc.heat)
        assert r["as_of"] == NOW and any("20분 전" in w for w in r["warnings"]) and any("wd_joint" in w for w in r["warnings"])
        assert next(x for x in r["joints"] if x["joint_no"] == sc.joints[0].joint_no)["state"] == "검사대기"  # 색인은 앞 상태를 보인다


def test_forward_units_include_book(db):  # 06 7.4 5: 닿은 호기마다 `book_of_unit`
    with db() as s:
        sc = scene(s, "A")
        from mes.modules.book.models import DbBook

        s.add(DbBook(book_no=f"DB-{sc.unit_no}", plant_seq=sc.plant, pjt_no=sc.pjt_no, unit_no=sc.unit_no, pjt_name="p", cust_name="c", unit_name="u", tmpl_seq=0,
                     status=code("6510", "발행", session=s), cur_rev=0, base_date=date(2027, 1, 1), sec_grade=code("1511", "사내", session=s),
                     data_origin=code("1512", "자사", session=s), created_kind="수동", block_cnt=0, warn_cnt=0, changed_after_issue=False))
        s.flush()
        build_index(s)
        b = fwd(s, "용해번호", sc.heat)["units"][0]["book"]
        assert b["book_no"] == f"DB-{sc.unit_no}" and b["status_name"] == "발행" and b["cur_rev"] == 0


# ---------------------------------------------------------------- 역추적


def test_backward_from_joint(db):  # 06 7.5: 이음 → 모재(피스·식별표·Lot·용해번호·성적서), 용접(용접사·WPS·재료), 검사, 부적합
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc, "T-NCR-TR-1", status="처리중")
        build_index(s)
        j = sc.joints[0]
        r = tr.trace_backward({"kind": "이음", "key": j.joint_no}, {"plant_seq": sc.plant}, session=s)
        assert r["as_of"] == NOW and r["target"]["key"] == j.joint_no and r["target"]["kind"] == "이음"
        a, b = r["materials"]
        assert (a["role"], a["piece_no"], a["tag_no"], a["lot_no"], a["heat_no"], a["cert_no"]) == ("A", sc.pieces[1].piece_no, sc.tag.tag_no, sc.lot, sc.heat, f"MTC-{sc.lot}")
        assert (b["role"], b["piece_no"]) == ("B", sc.pieces[0].piece_no) and a["joint_no"] == j.joint_no and a["plan_no"] == "T-TRP-A"
        assert a["issue_no"] == "TTROA1" and a["issue_line"] == 1 and a["item_no"] == "RM-TB-213T22-3840"
        assert [w["pass_no"] for w in r["welds"]] == [1, 2] and r["welds"][0]["welder_stamp"] == sc.welder.stamp_no and r["welds"][0]["process"] == "GTAW"
        assert r["welds"][0]["wps_no"] == sc.wps.wps.wps_no and r["welds"][0]["mfr_lot"] == sc.mfr and r["welds"][0]["repair_rev"] == 0
        assert [(i["insp_no"], i["method"], i["judge"]) for i in r["inspections"] if i["joint_no"]] == [(sc.insp.insp_no, "공정검사", "합격")]
        assert [(n["ncr_no"], n["open"]) for n in r["ncrs"]] == [("T-NCR-TR-1", True)] and r["pwht"] == [] and r["sub_lots"] == []
        assert {n["kind"] for n in r["nodes"]} >= {"이음", "피스", "식별표", "자재Lot", "용해번호", "용접사", "WPS", "검사", "부적합"}


def test_backward_from_unit_plan_and_prod_lot_with_sub_lots(db):  # 06 7.5 1·3: 호기·생산계획·생산 Lot에서 시작, 투입된 생산 Lot의 아래 품목까지
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        from ..wo.helpers import make_plan, make_wo

        low = make_plan(s, "T-TRP-A-LOW", plant_seq=sc.plant, pjt_no=sc.pjt_no, unit_no=sc.unit_no)
        lwo = make_wo(s, low, "TTRALOW01", "P50", "완료")
        lot = make_prod_lot(s, low, status="상위투입")
        from .helpers import make_issue, make_tag

        iss = make_issue(s, sc.plant, "TTRO-LOW", "T-LOT-LOW", "T-HEAT-LOW", unit_no=sc.unit_no, pjt_no=sc.pjt_no)
        tg = make_tag(s, iss, "MI202701190999")
        make_input(s, lwo, tag=tg)
        make_input(s, sc.wo, prod_lot=lot)
        build_index(s)
        r = tr.trace_backward({"kind": "호기", "key": sc.unit_no}, {}, session=s)
        assert r["target"]["kind"] == "호기" and r["target"]["key"] == sc.unit_no
        heats = sorted({m["heat_no"] for m in r["materials"] if m["heat_no"]})
        assert heats == ["T-HEAT-A", "T-HEAT-LOW"]  # 하위 품목의 자재까지
        assert [(x["lot_no"], x["plan_no"], x["status"]) for x in r["sub_lots"]] == [(lot.lot_no, "T-TRP-A-LOW", "상위투입")]
        lotrow = next(m for m in r["materials"] if m["prod_lot_no"])
        assert lotrow["role"] == "투입" and lotrow["wo_no"] == sc.wo.erp_wo_no
        r2 = tr.trace_backward({"kind": "생산계획", "key": "T-TRP-A"}, {"sub_lots": False}, session=s)  # 호기는 그 호기의 계획 모두가 시작이라 하위 계획도 시작이다
        assert r2["sub_lots"] == [] and "T-HEAT-LOW" not in {m["heat_no"] for m in r2["materials"]}
        r3 = tr.trace_backward({"kind": "생산계획", "key": "T-TRP-A-LOW"}, {}, session=s)
        assert {m["heat_no"] for m in r3["materials"]} == {"T-HEAT-LOW"}
        r4 = tr.trace_backward({"kind": "생산Lot", "key": lot.lot_no}, {}, session=s)  # 생산 Lot = 그 Lot을 만든 생산계획에서 시작
        assert r4["target"]["kind"] == "생산Lot" and {m["heat_no"] for m in r4["materials"]} == {"T-HEAT-LOW"}


def test_backward_all_repairs_and_pwht(db):  # 06 7.5 4: 보수 차수 모두(기본), 거짓이면 현재 차수만. PWHT 차지
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        j = sc.joints[0]
        from mes.modules.wd.models import WdRepair
        from ..wo.helpers import make_wo
        from .helpers import make_cut

        rw = make_wo(s, sc.plan, "TTRA-RW1", "P50", "배분", rework_step=1, orig_wo_seq=sc.wo.wo_seq, work_kind=code("6011", "재작업", session=s))
        s.add(WdRepair(joint_seq=j.joint_seq, repair_rev=1, rework_wo_seq=rw.wo_seq, repair_wps_rev_seq=j.wps_rev_seq, repair_combo_seq=j.combo_seq or 0,
                       status=code("4510", "보수중", session=s), opened_at=NOW))
        j.repair_rev = 1
        add_charge(s, sc, joints=[j])
        build_index(s)
        r = tr.trace_backward({"kind": "이음", "key": j.joint_no}, {}, session=s)
        assert [p["pwht"] if False else p["charge_no"] for p in r["pwht"]] == ["T-HT-TR-1"] and r["pwht"][0]["judge"] == "합격"
        assert any(n["key"] == "TTRA-RW1" for n in r["nodes"]) and any(e["kind"] == "보수" and e["repair_rev"] == 1 for e in r["edges"])
        cur = tr.trace_backward({"kind": "이음", "key": j.joint_no}, {"all_repairs": False}, session=s)
        assert not any(e["kind"] == "보수" for e in cur["edges"] if e["repair_rev"] == 0) and any(e["kind"] == "보수" for e in cur["edges"])
        assert [w["repair_rev"] for w in cur["welds"]] == [] or all(w["repair_rev"] == 1 for w in cur["welds"])  # 현재 차수(1)에는 패스가 아직 없다


def test_backward_filters_by_plant_and_unknown_target(db, make_plant):  # 06 7.5·8.3: 공장 밖 대상은 빈 결과
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        other = make_plant("TQ9")
        r = tr.trace_backward({"kind": "이음", "key": sc.joints[0].joint_no}, {"plant_seq": other}, session=s)
        assert r["target"] is None and r["materials"] == [] and r["welds"] == []
        assert tr.trace_backward({"kind": "호기", "key": "없는호기"}, session=s)["target"] is None


# ---------------------------------------------------------------- 계보도·원본으로 다시 보기


def test_graph_up_down_and_records(db):  # 06 5.3: 중심 마디에서 위·아래·둘 다, 기록 간선 보이기
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        g = ts.graph("식별표", sc.tag.tag_no, direction="둘 다", depth=2, session=s)
        by = {n["key"]: n for n in g["nodes"]}
        assert g["center"] == by[sc.tag.tag_no]["node_seq"] and by[sc.tag.tag_no]["side"] == "중심"
        assert by[f"{sc.lot}@RM-TB-213T22-3840"]["depth"] == -1 and by[sc.heat]["depth"] == -2 and by[sc.pieces[0].piece_no]["depth"] == 1
        assert by[sc.joints[0].joint_no]["depth"] == 2 and by[sc.welder.stamp_no]["side"] == "기록"  # 기록 간선 보이기: 이음의 용접사
        up = ts.graph("식별표", sc.tag.tag_no, direction="위로", depth=1, show_records=False, session=s)
        assert {n["key"] for n in up["nodes"]} == {sc.tag.tag_no, *(p.piece_no for p in sc.pieces)} and all(n["depth"] >= 0 for n in up["nodes"])
        down = ts.graph("식별표", sc.tag.tag_no, direction="아래로", depth=1, session=s)
        assert {n["key"] for n in down["nodes"]} == {sc.tag.tag_no, f"{sc.lot}@RM-TB-213T22-3840"}
        assert ts.graph("이음", "없는이음", session=s)["center"] is None
        with pytest.raises(tr.TrReject):
            ts.graph("계측기", "X", session=s)
        with pytest.raises(tr.TrReject):
            ts.graph("이음", "X", direction="옆으로", session=s)


def test_graph_from_record_node_and_cap(db, monkeypatch):  # 06 5.3: 기록 마디(용접사)가 중심이면 그가 용접한 이음에서 위로. 500개 넘으면 줄인다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        g = ts.graph("용접사", sc.welder.stamp_no, direction="위로", depth=3, session=s)
        assert {n["key"] for n in g["nodes"] if n["kind"] == "이음"} == {j.joint_no for j in sc.joints} and any(n["kind"] == "호기" for n in g["nodes"])
        monkeypatch.setattr(ts, "MAX_GRAPH_NODES", 5)
        g = ts.graph("용해번호", sc.heat, direction="위로", depth=8, session=s)
        assert g["truncated"] and len(g["nodes"]) == 5 and "깊이" in g["message"]
        assert all(e["from"] in {n["node_seq"] for n in g["nodes"]} for e in g["edges"])


def test_verify_node_detects_difference_and_records_diff(db):  # 06 5.1 규칙 ③: 고른 마디를 원본으로 다시 읽어 다르면 tr_diff 한 줄
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        jn = s.scalars(select(TrNode).where(TrNode.node_key == sc.joints[0].joint_no)).one()
        assert ts.verify_node(jn.node_seq, session=s)["ok"] is True
        sc.joints[0].status = code("4504", "합격", session=s)  # 원본이 앞서 갔다
        s.flush()
        r = ts.verify_node(jn.node_seq, session=s)
        assert r["ok"] is False and r["diffs"] == [{"field": "상태", "source": "합격", "index": "검사대기", "kind": "값다름"}]
        assert len(list(s.scalars(select(TrDiff)))) == 1
        ts.verify_node(jn.node_seq, session=s)
        assert len(list(s.scalars(select(TrDiff)))) == 1  # 같은 차이를 다시 넣지 않는다
        heat = s.scalars(select(TrNode).where(TrNode.node_key == sc.heat)).one()
        assert ts.verify_node(heat.node_seq, session=s)["note"] == "원본 행이 없는 값 마디입니다."
        # 사라진 원본: 식별표 마디
        from mes.modules.wd.models import WdWeldPass

        for p in list(s.scalars(select(WdWeldPass))):
            p.tag_seq = None
        s.flush()
        s.delete(sc.cons_tag)
        s.flush()
        ctn = s.scalars(select(TrNode).where(TrNode.node_key == sc.cons_tag.tag_no)).one()
        r = ts.verify_node(ctn.node_seq, session=s)
        assert r["ok"] is False and r["diffs"][0]["kind"] == "원본없음"
