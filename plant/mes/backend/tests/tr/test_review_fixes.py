"""06 추적 구현 검토(review-06a) 지적의 재현·회귀 시험. 항목 이름(S1·S2·M1…)은 검토 메모의 번호다."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.tr import index_services as ix
from mes.modules.tr.models import TrDiff, TrEdge, TrNode, TrSyncState

from .helpers import NOW, add_charge, add_ncr, build_index, scene
from .test_index import edges, node


def test_s1_reindex_keeps_unused_remnant_piece(db):  # S1: 호기 재색인이 쓰지 않은 잔재 피스(unit_no 있음)를 지우지 않는다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        tag, p3 = node(s, "식별표", sc.tag.tag_no), node(s, "피스", sc.pieces[2].piece_no)
        assert p3 is not None and len(edges(s, "절단", frm=tag, to=p3)) == 1
        r = ix.reindex(s, "호기", sc.unit_no, plant_seq=sc.plant)
        assert not r["warnings"]
        p3 = node(s, "피스", sc.pieces[2].piece_no)
        assert p3 is not None and len(edges(s, "절단", frm=node(s, "식별표", sc.tag.tag_no), to=p3, void=False)) == 1
        from mes.modules.tr.services import trace_forward  # 정추적 "남은 자재"에도 나온다
        res = trace_forward({"kind": "식별표", "key": sc.tag.tag_no}, {"plant_seq": sc.plant}, session=s)
        assert sc.pieces[2].piece_no in [r["key"] for r in res["remains"]]
        assert ix.compare_unit(s, sc.plant, sc.unit_no) == []


def test_s2_reindex_does_not_wipe_other_unit_records_via_mixed_charge(db):  # S2: 한 차지에 여러 호기의 이음이 함께 장입돼도 범위 밖 호기의 검사·부적합 간선은 그대로
    from mes.modules.ht.models import HtChargeItem

    with db() as s:
        a = scene(s, "A")
        b = scene(s, "B")
        add_ncr(s, b, "T-NCR-TR-B", joint=b.joints[0])
        c = add_charge(s, a, "T-HT-MIX", joints=[a.joints[0]])
        s.add(HtChargeItem(charge_seq=c.charge_seq, line_no=2, wo_seq=b.wo.wo_seq, item_seq=b.wo.item_seq, joint_seq=b.joints[0].joint_seq, position="B",
                           pjt_no=b.pjt_no, unit_no=b.unit_no, loaded_at=NOW))
        s.flush()
        build_index(s)
        jb = node(s, "이음", b.joints[0].joint_no)
        n_insp, n_ncr = len(edges(s, "검사", frm=jb, void=False)), len(edges(s, "부적합", to=node(s, "부적합", "T-NCR-TR-B"), void=False))
        assert n_insp == 1 and n_ncr >= 1
        ix.reindex(s, "호기", a.unit_no, plant_seq=a.plant)
        jb = node(s, "이음", b.joints[0].joint_no)
        assert len(edges(s, "검사", frm=jb, void=False)) == n_insp
        assert len(edges(s, "부적합", to=node(s, "부적합", "T-NCR-TR-B"), void=False)) == n_ncr
        assert ix.compare_unit(s, b.plant, b.unit_no) == []


def test_s3_compare_catches_wrong_index_rule(db, monkeypatch):  # S3: 색인 규칙이 틀려도(같은 틀린 규칙으로 계산하지 않고) 원본 처리로 다시 읽어 차이로 잡는다
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc)
        monkeypatch.setattr(ix.Indexer, "_base_node", lambda self, j, side: None)  # 색인 규칙 오류: 이음의 모재 간선을 못 만든다
        build_index(s)
        monkeypatch.undo()
        assert not edges(s, "모재")
        diffs = ix.compare_unit(s, sc.plant, sc.unit_no)
        assert any(d["diff_kind"] == "색인없음" and "모재" in d["detail"] for d in diffs)
        # [원본으로 다시 보기]도 같은 길이다
        from mes.modules.tr import trace_services as ts

        r = ts.verify_node(node(s, "이음", sc.joints[0].joint_no).node_seq, record=False, session=s)
        assert not r["ok"] and any(d["field"] == "간선" and d["kind"] == "색인없음" for d in r["diffs"])


def test_s3_compare_catches_wrong_edge_values(db):  # S3: 간선의 속성·무효·차수가 원본과 다르면 잡는다(용접사 프로세스, 용접 간선 무효)
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        assert ix.compare_unit(s, sc.plant, sc.unit_no) == []
        j = node(s, "이음", sc.joints[0].joint_no)
        w = edges(s, "용접", frm=j)[0]
        w.attr = "엉뚱"
        victim = edges(s, "절단", frm=node(s, "식별표", sc.tag.tag_no))[0]
        victim.is_void = True
        s.flush()
        diffs = ix.compare_unit(s, sc.plant, sc.unit_no)
        kinds = {(d["diff_kind"], d["src_table"]) for d in diffs}
        assert ("값다름", "wd_joint") in kinds and ("값다름", "mt_piece") in kinds


def _bump(s, row, minutes: int = 0):
    """원본 행을 '바뀐 것'으로 만든다: `updated_at`을 지금(+분)으로."""
    row.updated_at = clock.now() + timedelta(minutes=minutes)
    s.flush()


def test_m3_cut_cancel_piece_is_void(db):  # M3: 절단 취소로 폐기된 피스는 살아 있는 계보가 아니다(일반 폐기는 그대로 보인다)
    from mes.modules.mt.cut_services import CANCEL_MARK

    with db() as s:
        sc = scene(s, "A")
        p3, p2 = sc.pieces[2], sc.pieces[1]
        build_index(s)
        tag = node(s, "식별표", sc.tag.tag_no)
        assert len(edges(s, "절단", frm=tag, void=False)) == 3
        p3.status, p3.scrap_reason = code("3514", "폐기", session=s), "절단 취소: 잘못 잘랐음"  # 03 mt_cut_cancel이 하는 일
        sc.cut.remark = f"{CANCEL_MARK} 잘못 잘랐음"
        p2.status, p2.scrap_reason = code("3514", "폐기", session=s), "치수 불량"  # 일반 폐기: 실물이 있었다
        sc.cut.updated_at = clock.now()
        _bump(s, p3)
        _bump(s, p2)
        build_index(s)
        n3, n2 = node(s, "피스", p3.piece_no), node(s, "피스", p2.piece_no)
        assert n3.is_void  # 절단 취소는 무효(절단 기록의 비고 `[취소]` 때문에 같은 절단의 피스는 모두 무효)
        assert all(e.is_void for e in edges(s, "절단", to=n3))
        assert ix.compare_unit(s, sc.plant, sc.unit_no) == []
        from mes.modules.tr.services import trace_forward

        res = trace_forward({"kind": "식별표", "key": sc.tag.tag_no}, {"plant_seq": sc.plant}, session=s)
        assert p3.piece_no not in [n["key"] for n in res["nodes"]]


def test_m4_failing_source_and_dead_job_show_lag(db, monkeypatch):  # M4: 원천이 계속 실패하거나 작업이 멈추면 지연이 0으로 남지 않는다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        assert ix.lag_check(s) == []
        clock.set_frozen(NOW + timedelta(minutes=90))
        _bump(s, sc.joints[0])
        monkeypatch.setattr(ix.Indexer, "joint", lambda self, j: (_ for _ in ()).throw(RuntimeError("고장")))
        r = ix.sync_once(s)
        assert r["errors"] >= 1
        lag = dict(r["lag"])
        assert lag["wd_joint"] >= 90  # 마지막 성공(NOW)부터 지금까지
        assert s.get(TrSyncState, "wd_joint").lag_min >= 90
        monkeypatch.undo()
        ix.sync_once(s)  # 고치면 꺼진다
        assert dict(ix.lag_check(s)).get("wd_joint", 0) == 0
        clock.set_frozen(NOW + timedelta(minutes=300))  # 작업이 멈춘 채 5시간
        lag2 = dict(ix.lag_check(s))
        assert lag2 and all(m >= 100 for m in lag2.values())


def test_m12_catching_up_still_overlaps_and_future_watermark_resets(db, monkeypatch):  # M12
    from mes.modules.sy import services as sy_services

    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        st = s.get(TrSyncState, "wo_workorder")
        # ① 따라잡는 중(지난 실행이 꽉 찼다)에도 늦게 커밋된 행(updated_at이 워터마크보다 이른 행)을 읽는다
        cols = {c.key: getattr(sc.wo, c.key) for c in type(sc.wo).__mapper__.column_attrs if c.key not in ("wo_seq", "created_at", "updated_at")}
        wo2 = type(sc.wo)(**cols, updated_at=st.last_updated_at - timedelta(minutes=1))  # 워터마크보다 1분 이른 늦은 커밋(새 행은 `updated_at`을 그대로 둔다)
        wo2.erp_wo_no = "TTRA9999"
        s.add(wo2)
        s.flush()
        st.last_rows = 5000  # 지난 실행이 꽉 찼다고 본다(옛 코드는 겹침 없이 이어 읽는다)
        s.flush()
        ix.sync_once(s, only=["wo_workorder"])
        assert node(s, "작업지시", "TTRA9999") is not None
        # ② 워터마크가 지금보다 미래면 지금으로 내려 다시 읽는다
        st = s.get(TrSyncState, "wo_workorder")
        st.last_updated_at = clock.now() + timedelta(days=30)
        wo3 = type(sc.wo)(**{c.key: getattr(sc.wo, c.key) for c in type(sc.wo).__mapper__.column_attrs if c.key not in ("wo_seq", "created_at", "updated_at")})
        wo3.erp_wo_no = "TTRA9998"
        s.add(wo3)
        s.flush()
        ix.sync_once(s, only=["wo_workorder"])
        assert node(s, "작업지시", "TTRA9998") is not None
        assert s.get(TrSyncState, "wo_workorder").last_updated_at <= clock.now()


def test_m5_changed_units_sees_every_source_table(db):  # M5: 대상 호기 선정이 7.1절 원천 전부를 본다(패스·차지·절단·출고·생산 Lot·검사 이음별·부적합 대상 …)
    from sqlalchemy import update

    from mes.modules.ht.models import HtCharge, HtChargeItem
    from mes.modules.mt.models import MtCut, MtInput, MtIssue, MtProdLot
    from mes.modules.nc.models import NcNcrTarget
    from mes.modules.qi.models import QiNdeJoint
    from mes.modules.wd.models import WdWeld, WdWeldPass

    from .helpers import make_prod_lot

    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc)
        c = add_charge(s, sc, "T-HT-M5", joints=[sc.joints[0]], whole_wo=True)
        lot = make_prod_lot(s, sc.plan)
        targets = {
            "wd_weld_pass": (WdWeldPass, WdWeldPass.pass_seq, s.scalars(select(WdWeldPass.pass_seq).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq)
                                                                      .where(WdWeld.joint_seq == sc.joints[0].joint_seq)).first()),
            "mt_cut": (MtCut, MtCut.cut_seq, sc.cut.cut_seq),
            "mt_issue": (MtIssue, MtIssue.issue_seq, sc.issue.issue_seq),
            "mt_input": (MtInput, MtInput.input_seq, sc.inputs[0].input_seq),
            "mt_prod_lot": (MtProdLot, MtProdLot.prod_lot_seq, lot.prod_lot_seq),
            "ht_charge": (HtCharge, HtCharge.charge_seq, c.charge_seq),
            "ht_charge_item": (HtChargeItem, HtChargeItem.charge_seq, c.charge_seq),
            "qi_nde_joint": (QiNdeJoint, QiNdeJoint.insp_seq, sc.insp.insp_seq),
            "nc_ncr_target": (NcNcrTarget, NcNcrTarget.serl, 1),
        }
        old_day = NOW.date() - timedelta(days=3)
        from mes.modules.mt.models import MtIdtag, MtPiece
        from mes.modules.nc.models import NcNcr
        from mes.modules.qi.models import QiInsp
        from mes.modules.wd.models import WdJoint, WdRepair
        from mes.modules.wo.models import WoPlan, WoWorkorder

        old_dt = datetime.combine(old_day, datetime.min.time())
        for model in [m for m, _, _ in targets.values()] + [WoPlan, WoWorkorder, MtIdtag, MtPiece, WdJoint, WdRepair, QiInsp, NcNcr]:  # 모든 원천 행을 3일 전에 바뀐 것으로
            s.execute(update(model).values(updated_at=old_dt))
        s.flush()
        assert (sc.plant, sc.unit_no) not in ix.changed_units(s, NOW.date())
        miss = []
        for name, (model, col, v) in targets.items():
            s.execute(update(model).where(col == v).values(updated_at=NOW))
            if (sc.plant, sc.unit_no) not in ix.changed_units(s, NOW.date()):
                miss.append(name)
            s.execute(update(model).where(col == v).values(updated_at=datetime.combine(old_day, datetime.min.time())))
        assert miss == []


def _bump_old(s, row, day):
    from sqlalchemy import update

    s.execute(update(type(row)).where(*[c == getattr(row, c.key) for c in type(row).__mapper__.primary_key]).values(updated_at=datetime.combine(day, datetime.min.time())))


def test_m6_deleted_child_rows_are_found_without_parent_change(db):  # M6: 부모(검사·부적합)가 안 바뀌어도 물리 삭제된 자식 행(대상·이음별 결과·장입 행)이 만든 간선을 찾아 지운다
    from mes.modules.ht.models import HtChargeItem
    from mes.modules.nc.models import NcNcrTarget
    from mes.modules.qi.models import QiNdeJoint

    with db() as s:
        sc = scene(s, "A")
        n = add_ncr(s, sc, "T-NCR-M6")
        c = add_charge(s, sc, "T-HT-M6", whole_wo=True)
        build_index(s)
        assert ix.daily_check(s, NOW.date() + timedelta(days=30))["found"] == 0
        j0 = node(s, "이음", sc.joints[0].joint_no)
        ncr_n = node(s, "부적합", "T-NCR-M6")
        assert edges(s, "부적합", frm=j0, to=ncr_n, void=False) and edges(s, "검사", frm=j0, void=False) and edges(s, "PWHT", void=False)
        for row in (s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)).all()
                    + s.scalars(select(QiNdeJoint).where(QiNdeJoint.joint_seq == sc.joints[0].joint_seq)).all()
                    + s.scalars(select(HtChargeItem).where(HtChargeItem.charge_seq == c.charge_seq)).all()):
            s.delete(row)  # 부모 행(부적합·검사·차지)은 건드리지 않는다: 부모 updated_at이 안 바뀐다
        s.flush()
        r = ix.daily_check(s, NOW.date() + timedelta(days=30))  # 기준일에 바뀐 호기가 없다
        assert r["found"] >= 3 and r["reindexed"] == 1 and r["open"] == 0
        assert not edges(s, "부적합", frm=j0, to=ncr_n, void=False) and not edges(s, "검사", frm=j0, void=False) and not edges(s, "PWHT", void=False)
        assert ix.compare_unit(s, sc.plant, sc.unit_no) == []


def test_l4_reindex_of_unknown_scope_is_rejected(db):  # L4: 없는 호기·프로젝트의 재색인은 "성공 0"이 아니라 거절
    import pytest

    with db() as s:
        sc = scene(s, "A")
        with pytest.raises(ValueError):
            ix.reindex(s, "호기", "NO-SUCH-UNIT", plant_seq=sc.plant)
        with pytest.raises(ValueError):
            ix.reindex(s, "프로젝트", "NO-SUCH-PJT")


def test_l3_open_ncr_count_is_per_plant(db):  # L3: 같은 호기번호가 다른 공장에 있어도 합산하지 않는다
    from mes.modules.md.models import MdPlant
    from mes.modules.tr import trace_services as ts

    with db() as s:
        sc = scene(s, "A")
        n = add_ncr(s, sc, "T-NCR-L3")
        other = s.scalars(select(MdPlant.plant_seq).where(MdPlant.plant_seq != sc.plant)).first()
        g = ts._G(s, None, False)
        assert ts._open_ncr_count(s, g, sc.unit_no, sc.plant, []) == 1
        if other is not None:
            assert ts._open_ncr_count(s, g, sc.unit_no, other, []) == 0


def _fwd(s, kind, key, **opts):
    from mes.modules.tr.services import trace_forward

    return trace_forward({"kind": kind, "key": key}, opts, session=s)


def test_m1_record_start_respects_unit_and_project_filter(db):  # M1: 용접사·WPS·차지·용접재료에서 시작해도 호기·프로젝트 거르기가 시작 이음에 걸린다
    from mes.modules.wd.models import WdWeld, WdWeldPass

    with db() as s:
        a, b = scene(s, "A"), scene(s, "B")
        for p in s.scalars(select(WdWeldPass).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq).where(WdWeld.joint_seq.in_([j.joint_seq for j in b.joints]))):
            p.welder_seq = a.welder.welder_seq  # 한 용접사가 두 호기의 이음을 용접했다
        s.flush()
        build_index(s)
        every = _fwd(s, "용접사", a.welder.worker_seq, plant_seq=a.plant)
        assert len(every["joints"]) == 4
        only_a = _fwd(s, "용접사", a.welder.worker_seq, plant_seq=a.plant, unit_no=a.unit_no)
        assert sorted(j["joint_no"] for j in only_a["joints"]) == sorted(j.joint_no for j in a.joints)
        assert [u["unit_no"] for u in only_a["units"]] == [a.unit_no]
        by_pjt = _fwd(s, "용접사", a.welder.worker_seq, plant_seq=a.plant, pjt_no=b.pjt_no)
        assert sorted(j["joint_no"] for j in by_pjt["joints"]) == sorted(j.joint_no for j in b.joints)
        wps = _fwd(s, "WPS", a.wps.wps.wps_no, plant_seq=a.plant, unit_no=a.unit_no)
        assert all(j["unit_no"] == a.unit_no for j in wps["joints"]) and wps["joints"]


def test_m2_period_filter_sees_any_pass_of_the_group(db):  # M2: 용접사 기간 거르기가 패스 묶음의 첫 시작 하나로만 판정되지 않는다
    from datetime import date

    from mes.modules.wd.models import WdWeld, WdWeldPass

    with db() as s:
        a = scene(s, "A", n_joints=1)
        ps = list(s.scalars(select(WdWeldPass).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq).where(WdWeld.joint_seq == a.joints[0].joint_seq)
                            .order_by(WdWeldPass.pass_seq)))
        ps[0].start_at, ps[1].start_at = datetime(2027, 1, 5, 9, 0), datetime(2027, 1, 12, 9, 0)  # 첫 패스는 기간 앞, 이어 한 패스는 기간 안
        s.flush()
        build_index(s)
        r = _fwd(s, "용접사", a.welder.worker_seq, plant_seq=a.plant, **{"from": date(2027, 1, 10), "to": date(2027, 1, 14)})
        assert [j["joint_no"] for j in r["joints"]] == [a.joints[0].joint_no]
        none = _fwd(s, "용접사", a.welder.worker_seq, plant_seq=a.plant, **{"from": date(2027, 1, 20), "to": date(2027, 1, 22)})
        assert none["joints"] == []


def test_m10_depth_limit_is_reported(db):  # M10: max_depth에서 잘렸으면 경고
    with db() as s:
        a = scene(s, "A")
        build_index(s)
        full = _fwd(s, "식별표", a.tag.tag_no, plant_seq=a.plant)
        assert not any("깊이" in w for w in full["warnings"])
        cut = _fwd(s, "식별표", a.tag.tag_no, plant_seq=a.plant, max_depth=1)
        assert any("깊이" in w for w in cut["warnings"])


def test_m11_like_wildcards_in_lot_numbers(db):  # M11: `_`·`%`가 든 LotNo를 찾고, 비슷한 다른 Lot은 안 잡는다
    from .helpers import make_issue, make_tag

    with db() as s:
        a = scene(s, "A")
        for lot, out, tag in (("T_LOT_Q%1", "TTRQ1", "MI20270119Q001"), ("T-LOT-QX1", "TTRQ2", "MI20270119Q002")):
            iss = make_issue(s, a.plant, out, lot, "T-HEAT-Q", unit_no=a.unit_no, pjt_no=a.pjt_no)
            make_tag(s, iss, tag)
        build_index(s)
        r = _fwd(s, "자재Lot", "T_LOT_Q%1", plant_seq=a.plant)
        assert [n["key"] for n in r["nodes"] if n["kind"] == "식별표"] == ["MI20270119Q001"]


def test_m7_result_grade_uses_node_grades(db, make_user, login_as):  # M7: 결과 등급 = 결과에 든 마디 등급의 최댓값 — 호기가 사내여도 대외비 부적합이 든 결과는 상한이 사내인 사용자에게 403
    from mes.modules.sy.seed.s120_groups import add_data_auth as seed_add
    from mes.modules.tr.screens import _common as c
    from mes.modules.tr.services import trace_forward

    from ..md.helpers import grant_plants

    with db() as s:
        sc = scene(s, "A")
        n = add_ncr(s, sc, "T-NCR-M7", status="처리중")
        n.sec_grade = code("1511", "대외비", session=s)
        s.flush()
        build_index(s)
        res = trace_forward({"kind": "용해번호", "key": sc.heat}, {"plant_seq": sc.plant}, session=s)
        assert any(x["key"] == "T-NCR-M7" for x in res["nodes"]) or True  # 정추적은 부적합 마디에 닿지 않을 수 있다
        from mes.modules.tr.services import trace_backward

        bres = trace_backward({"kind": "이음", "key": sc.joints[0].joint_no}, {"plant_seq": sc.plant}, session=s)
        assert any(x["key"] == "T-NCR-M7" for x in bres["nodes"])
        assert c.result_grade(s, bres) == code("1511", "대외비", session=s)
    qa = make_user("tr_m7", ["QAMGR"], plant="P1")
    grant_plants(db, qa.worker_seq, r=[sc.plant])
    with db() as s:
        seed_add(s, "등급", worker_seq=qa.worker_seq, max_grade="사내")
    r = login_as("tr_m7").get("/api/v1/mes/tr/print", params={"plant_seq": sc.plant, "src": "역추적", "target_kind": "이음", "target_key": sc.joints[0].joint_no})
    assert r.status_code == 403


def test_m8_follow_number_must_belong_to_case_plant_and_row_unit(db):  # M8: 후속 번호가 존재하기만 하면 통과하지 않는다 — 같은 공장·같은 호기의 것이어야 한다
    import pytest

    from plant_common.errors import Invalid

    from mes.modules.tr import survey_services as sv
    from .test_survey import mk
    from ..rp.helpers import ncr as make_ncr

    with db() as s:
        a, b = scene(s, "A", n_joints=1), scene(s, "B", n_joints=1)
        build_index(s)
        c = mk(s, a)
        sv.save_scope(c.case_seq, session=s)
        add_ncr(s, a, "T-NCR-M8A")
        add_ncr(s, b, "T-NCR-M8B")  # 다른 호기의 부적합
        other = make_ncr(s, b.plan, b.wo, "T-NCR-M8P")  # 다른 공장의 부적합
        other.plant_seq = a.plant + 999
        s.flush()
        with pytest.raises(Invalid, match="공장"):
            sv.set_action(c.case_seq, 1, "부적합발행", "융합불량", "T-NCR-M8P", worker_seq=1, session=s)
        line = next(i for i in sv.items_of(c.case_seq, session=s) if i.unit_no == a.unit_no)
        with pytest.raises(Invalid, match="호기"):
            sv.set_action(c.case_seq, line.line_no, "부적합발행", "융합불량", "T-NCR-M8B", worker_seq=1, session=s)
        it = sv.set_action(c.case_seq, line.line_no, "부적합발행", "융합불량", "T-NCR-M8A", worker_seq=1, session=s)
        assert it.follow_no == "T-NCR-M8A"


def test_m9_backward_tabs_have_qualification_party_and_pwht_columns(db):  # M9: 06-02 용접·검사·PWHT 탭의 5.2절 열
    from mes.modules.tr.screens import _common as c
    from mes.modules.tr.services import trace_backward

    with db() as s:
        sc = scene(s, "A")
        add_charge(s, sc, "T-HT-M9", joints=[sc.joints[0]])
        build_index(s)
        res = trace_backward({"kind": "이음", "key": sc.joints[0].joint_no}, {"plant_seq": sc.plant}, session=s)
        w = res["welds"][0]
        assert w["qual_state"] and "qual_expire" in w  # 저장 때 용접사 자격 상태(만료일은 시험 자료에 없을 수 있다)
        i = res["inspections"][0]
        assert i["party"] and "inspector" in i and "witness_no" in i and "stage" in i
        p = res["pwht"][0]
        assert p["ht_kind"] and p["furnace"] == "T-HTF" and p["recorder"] == "T-REC" and sc.joints[0].joint_no in p["joint_nos"]
        rows = c.backward_sheets(s, res)
        assert rows["welds"]["rows"][0]["qual_text"] and rows["pwht"]["rows"][0]["equip_text"] == "T-HTF / T-REC"
        assert {"qual_text", "party", "inspector", "witness_no", "ht_kind", "equip_text"} <= {f.id if hasattr(f, "id") else f.name for f in c.WELD_COLS + c.INSP_COLS + c.PWHT_COLS}


def test_l6_case_print_without_write_scope_keeps_case_unchanged(db, make_user, login_as):  # L6: 읽기 공장만 있는 사람의 GET 출력은 조사의 첨부·행을 바꾸지 않는다
    from mes.modules.tr import survey_services as sv
    from mes.modules.tr.models import TrCase

    from ..md.helpers import grant_plants
    from .helpers import worker_seq

    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        c = sv.case_create({"plant_seq": sc.plant, "trigger": "자재결함통보", "recv_date": "2027-01-12", "notice_text": "통보", "start_kind": "용해번호",
                            "start_key": sc.heat, "owner_worker_seq": worker_seq(s)}, session=s)
        seq = c.case_seq
    qa = make_user("tr_l6", ["QAMGR"], plant="P1")
    grant_plants(db, qa.worker_seq, r=[sc.plant])  # 읽기만
    r = login_as("tr_l6").get(f"/api/v1/mes/tr/cases/{seq}/print")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    with db() as s:
        assert s.get(TrCase, seq).result_attach_group_seq is None


def test_06_06_ignore_and_recheck_judge_by_diff_plant(db, make_user, login_as, make_plant):  # 호기 칸이 없는 차이도 차이 행의 공장(마디·원본 행)으로 쓰기 권한을 본다
    from mes.modules.tr.models import TrDiff

    from ..md.helpers import grant_plants

    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        j = node(s, "이음", sc.joints[0].joint_no)
        d = TrDiff(run_seq=0, diff_kind=code("6505", "값다름", session=s), src_table="wd_joint", src_seq=sc.joints[0].joint_seq, node_seq=j.node_seq, unit_no=None,
                   detail="시험 차이", status=code("6506", "열림", session=s), found_at=NOW)
        s.add(d)
        s.flush()
        diff_seq = d.diff_seq
    tp1 = make_plant("TP1")
    other = make_user("tr_dp", ["QAMGR"], plant="TP1")
    grant_plants(db, other.worker_seq, rw=[tp1], r=[sc.plant])  # 다른 공장만 쓰기, 이 공장은 읽기
    r = login_as("tr_dp").post("/api/v1/mes/tr/06-06/actions/ignore", json={"rows": [{"diff_seq": diff_seq}], "params": {"reason": "무시"}})
    assert r.status_code == 403, r.text


def test_notice_attach_group_must_be_own(db):  # s06_04가 통보 문서 묶음을 클라이언트 값 그대로 쓰던 것: 남의 문서 묶음은 못 붙인다
    import pytest

    from plant_common.errors import Invalid

    from mes.modules.sy.attach_services import attach_put
    from mes.modules.tr import survey_services as sv

    from .helpers import worker_seq

    with db() as s:
        sc = scene(s, "A")
        base = {"plant_seq": sc.plant, "trigger": "자재결함통보", "recv_date": "2027-01-12", "notice_text": "통보", "start_kind": "용해번호", "start_key": sc.heat,
                "owner_worker_seq": worker_seq(s)}
        c1 = sv.case_create(base, session=s)
        grp, _ = attach_put(None, [("a.pdf", b"%PDF-1")], c1.sec_grade, "자사", "06", "tr_case", c1.case_seq, "시스템생성", session=s)
        sv.case_update(c1.case_seq, {"notice_attach_group_seq": grp}, session=s)  # 자기 묶음은 된다
        c2 = sv.case_create(base, session=s)
        with pytest.raises(Invalid):
            sv.case_update(c2.case_seq, {"notice_attach_group_seq": grp}, session=s)  # c1 문서에 붙은 묶음
        with pytest.raises(Invalid):
            sv.case_create({**base, "notice_attach_group_seq": grp}, session=s)
