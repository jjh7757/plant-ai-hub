"""05 7.6절 자주·순회검사와 초·중·종: 시점 필수, 주체 자체, 필수 항목(그 검사주체 줄), 용접 육안 요약, 기능, 그리고 QI_POINT 공정완료 막음이 풀리는 맞물림."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Forbidden, Invalid

from mes.modules.qi import insp_services as ins
from mes.modules.qi import panel_services as pan
from mes.modules.qi.common import Actor

from .helpers import item_seq, make_reader, rec_scene


def _a(worker=None, who=None):
    return Actor(who=who, user_seq=1, worker_seq=worker)


def test_stage_required(db, d0118):  # 7.6 뜻: 자주·순회는 초물·중물·종물 중 하나
    with db() as s:
        sc = rec_scene(s, "S1", n_joints=0)
        w = make_reader(s, "TQSP01")
        with pytest.raises(Invalid) as e:
            ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "해당없음"}, actor=_a(w), session=s)
        assert e.value.errors[0].field == "stage"


def test_default_items_self_party(db, d0118):  # 7.6 항목: 그 공정의 공정별검사항목 중 검사주체 자체(P50: VT). 판정이 없으면 저장 못 함
    with db() as s:
        sc = rec_scene(s, "S2", n_joints=0)
        w = make_reader(s, "TQSP02")
        items = ins.default_self_items(sc.wos["P50"], s)
        assert [i["insp_item_seq"] for i in items] == [item_seq(s, "VT")]
        with pytest.raises(Invalid):
            ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "종물"}, actor=_a(w), session=s)


def test_weld_vt_summary_default(db, d0118):  # 7.6 용접 공정: P50 용접부 육안 기본값 = 04 이음 육안 요약(모두 합격이면 합격)
    from mes.modules.wd.models import WdWeld

    with db() as s:
        sc = rec_scene(s, "S3", n_joints=2)
        w = make_reader(s, "TQSP03")
        for j in sc.joints:
            wd = s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq)).one()
            wd.vt_judge = code("6034", "합격", session=s)
        s.flush()
        r = ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "종물"}, actor=_a(w), session=s)
        assert r["judge_name"] == "합격"
        wd = s.scalars(select(WdWeld).where(WdWeld.joint_seq == sc.joints[0].joint_seq)).one()
        wd.vt_judge = code("6034", "불합격", session=s)
        s.flush()
        items = ins.default_self_items(sc.wos["P50"], s)
        assert items[0]["item_judge"] == "불합격" and sc.joints[0].joint_no in items[0]["note"]


def test_required_items_by_party(db, d0118):  # 7.6 항목(2026-12-09): 필수 여부는 그 기록의 검사주체 줄로 본다 — 빠지면 확정을 막는다
    from mes.modules.md.models import MdProcInspItem

    with db() as s:
        sc = rec_scene(s, "S4", n_joints=0)
        w = make_reader(s, "TQSP04")
        wo = sc.wos["P50"]
        # P50에 DIM(자체, 필수)을 더하고 FIN(공인검사원, 필수)을 더한다 — 자체 기록에는 DIM만 필수
        s.add(MdProcInspItem(proc_seq=wo.proc_seq, insp_item_seq=item_seq(s, "DIM"), insp_party=code("6032", "자체", session=s), sort_no=90,
                             is_required=True, erp_changed_at=wo.first_recv_at, if_request_id="TEST", erp_deleted=False))
        s.add(MdProcInspItem(proc_seq=wo.proc_seq, insp_item_seq=item_seq(s, "FIN"), insp_party=code("6032", "공인검사원", session=s),
                             sort_no=91, is_required=True, erp_changed_at=wo.first_recv_at, if_request_id="TEST", erp_deleted=False))
        s.flush()
        r = ins.self_check_save({"wo_seq": wo.wo_seq, "mode": "순회", "stage": "중물",
                                 "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        with pytest.raises(Invalid) as e:
            ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        assert e.value.code == "item_missing" and e.value.extra["items"] == ["치수"]
        ins.insp_save({"insp_seq": r["insp_seq"], "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"},
                                                             {"insp_item_seq": item_seq(s, "DIM"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        assert ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)["status_name"] == "확정"


def test_funcs(db, d0118, make_user):  # 7.6 ①·8.2: 자주 = QI.SELF(작업자·반장), 순회 = QI.INSPECT(검사원)
    u = make_user("tqspw", ["WORKER"])
    with db() as s:
        sc = rec_scene(s, "S5", n_joints=0)
        a = Actor(who=u.worker_seq, user_seq=u.user_seq, worker_seq=u.worker_seq)
        items = [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]
        ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "초물", "items": items}, actor=a, session=s)
        with pytest.raises(Forbidden):
            ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "순회", "stage": "초물", "items": items}, actor=a, session=s)


def test_self_check_unblocks_qi_point(db, d0118):  # 맞물림(7.10 QI_POINT ①): 종물 자주검사를 확정하면 공정완료 막음(QI_SELF_CHECK_MISSING)이 풀린다
    with db() as s:
        sc = rec_scene(s, "S6", n_joints=0)
        w = make_reader(s, "TQSP06")
        wo = sc.wos["P50"]
        ctx = {"wo": {"wo_seq": wo.wo_seq}}
        st = pan.panel_state(ctx, session=s)
        assert "QI_SELF_CHECK_MISSING" in st["block_codes"] and "QI_ITEM_MISSING" in st["block_codes"]
        r = ins.self_check_save({"wo_seq": wo.wo_seq, "mode": "자주", "stage": "종물",
                                 "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        assert pan.panel_state(ctx, session=s)["pending_input"] is True
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        st = pan.panel_state(ctx, session=s)
        assert "QI_SELF_CHECK_MISSING" not in st["block_codes"] and "QI_ITEM_MISSING" not in st["block_codes"]
        assert st["progress"]["done"] == st["progress"]["total"]
