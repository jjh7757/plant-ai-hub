"""시연 사례 재현(개요 10.3·10.4절, 05 7.20절 `NCR-2026-0031`): 가짜 없이 진짜 처리로 끝까지.

용접(04) → 1차 RT 묶음 확정(05, `…-CW-017` 불합격 융합불량) → 부적합 자동 초안(`qi_insp.ncr_seq`) → 발행(IF-MES-07 순번 1, 처리유형 보수 제안·확정 0)
→ 처리유형 결정 보수 R1(동의대기, 쌓지 않음) → 공인검사원 조건부동의(서명본) → 처리중/재작업지시대기(IF-MES-07 순번 2, 확정 1, R1)
→ ERP IF-MES-08 재작업지시 수신(02 진짜 받는 처리) → `ncr_rework_linked` → 04 보수 R1(대기) → `ncr_repair_allowed` 허락
→ 04 결함 제거 확인·보수 패스·보수 완료(진짜) → `NC.WATCH` → 재검사대기(IF-MES-07 순번 3) → 재검사 RT 합격(진짜 묶음 확정) → 종결대기
→ [종결] → 종결(IF-MES-07 순번 4) → 이음 합격, `open_ncr` 0.  맞물림: 이동표 확인이 미결 부적합으로 막히는 것(05-03), 03 [부적합관리]의 맥락."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.nc import ncr_services as ns
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcNcr, NcNcrTarget
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi.common import Actor as QiActor
from mes.modules.qi.models import QiInsp
from mes.modules.wd import repair_services as rp
from mes.modules.wd import services as wd
from mes.modules.wd import weld_services as ws
from mes.modules.wd.models import WdJoint, WdRepair
from mes.modules.wo.models import WoWorkorder

from ..pp.helpers import at, freeze, pctx, save, setup_wo
from ..qi.helpers import item_seq, make_attach, make_reader, make_witness, make_xray, outbox_rows
from ..wd.helpers import actor, fake_inputs, fitup_body, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401
from ..wo.helpers import recv, set_dispatched
from .helpers import SYS


def _rt(s, p70: int, joint_seq: int, rev: int, judge: str, reader_actor, gauge: str):
    b = nde.nde_batch_create({"wo_seq": p70, "insp_item_seq": item_seq(s, "RT"), "joints": [{"joint_seq": joint_seq, "repair_rev": rev}],
                              "technique": "X선 이중벽 단일상", "gauge_no": gauge, "media_kind": "디지털(CR·DR)"}, actor=reader_actor, session=s)
    seq = b["head"]["insp_seq"]
    nde.nde_shots(seq, [{"joint_seq": joint_seq, "media_no": "017-1,017-2", "files": [{"name": "017.png", "data_b64": "iVBORw0KGgo="}]}],
                  actor=reader_actor, session=s)
    read = {"joint_seq": joint_seq, "judge": judge}
    if judge == "불합격":
        read.update(defect_type_cd="DT03", ind_location="루트, 3시 방향", ind_size_mm="6.0", ind_cnt=1)
    nde.nde_reads(seq, [read], actor=reader_actor, session=s)
    return ins.insp_confirm(seq, actor=reader_actor, session=s)


def test_demo_ncr_2027_0031(db, pop_worker, weld_env, monkeypatch, erp_call):  # 개요 10.3, 05 7.20 시연 사례 전체
    sc = weld_scene(db, pop_worker, "N1", n_joints=1, stamp="W-TN1")
    checker = pop_worker("TN1-QC", groups=("FOREMAN",), name="반장시험N1")
    fake_inputs(monkeypatch)
    a = actor(sc)
    # 1) 04 용접 R0(진짜)
    r0 = start_weld_result(db, sc)
    with db() as s:
        s.get(WdJoint, sc.joints[0]).joint_no = "TNHPEV-CW-017"
        ws.fitup_save(sc.wo, sc.joints[0], fitup_body(sc), a, session=s)
        for layer in ("루트", "캡"):
            p = ws.pass_start(sc.wo, sc.joints[0], pass_body(sc, 0, layer), a, session=s)
            ws.pass_end(p["pass_seq"], a, session=s)
        assert ws.weld_complete(p["weld_seq"], sc.wo, {"vt_judge": "합격", "stamp_marked": True}, a, session=s)["joint_status_name"] == "검사대기"
    freeze(at(11))
    save(db, "종료", pctx(sc.worker), {"result_seq": r0})
    p70, _ = setup_wo(db, "TWPN10070", plan_seq=sc.plan, proc="P70")
    with db() as s:
        reader = make_reader(s, "TNREAD1")
        gauge = make_xray(s, sc.plant_seq, "TG-XR-N1")
        ra = QiActor(who=None, user_seq=1, worker_seq=reader)
        # 2) 1차 RT 확정 → 불합격 → 자동 초안
        out = _rt(s, p70, sc.joints[0], 0, "불합격", ra, gauge)
        assert out["judge_name"] == "불합격" and len(out["ncr_drafts"]) == 1
        ncr_seq = out["ncr_drafts"][0]["ncr_seq"]
        assert s.get(QiInsp, out["insp_seq"]).ncr_seq == ncr_seq
        found_insp_no = out["insp_no"]
        # 3) 발행(검사원) — 제안 처리유형 보수
        ns.ncr_update(ncr_seq, {"proposed_disp": "보수", "content": f"RT 결과 루트부 3시 방향 융합불량 6mm({found_insp_no} 영상 017-1)"},
                      QiActor(who=reader, worker_seq=reader), session=s)
        r = ns.ncr_issue(ncr_seq, QiActor(who=reader, worker_seq=reader), session=s)
        ncr_no = r["ncr_no"]
        n = s.get(NcNcr, ncr_seq)
        assert n.target_text.endswith("TNHPEV-CW-017") and n.wo_seq == sc.wo and n.found_wo_seq == p70
        ob = outbox_rows(s, ncr_no)
        assert ob[-1]["seq_no"] == 1 and ob[-1]["body"]["disp_kind"] == "보수" and ob[-1]["body"]["disp_confirmed"] == 0
        # 4) 결정 보수 R1 → 동의대기(쌓지 않음) → 공인검사원 조건부동의 → 처리중/재작업지시대기(순번 2, 확정 1)
        ns.ncr_decide(ncr_seq, {"disp_kind": "보수", "defect_cause_cd": "DC01", "disp_basis": "결함 제거 후 보수 용접, 보수부 RT 100%"}, SYS, session=s)
        assert code_name(n.detail_step) == "동의대기" and len(outbox_rows(s, ncr_no)) == 1
        w_ai = make_witness(s, "T문해성", "공인검사원")
        ns.ncr_refer(ncr_seq, {"witness_seq": w_ai, "ask_method": "메일", "note": "대상·결함·보수 절차"}, SYS, session=s)
        assert nc.ncr_repair_allowed(ncr_seq, session=s)["ok"] is False
        ns.ncr_consent(ncr_seq, {"answer": "조건부동의", "conditions": "보수 뒤 RT 영상 공인검사원 R", "attach_group_seq": make_attach(s, "nc_consent")},
                       SYS, session=s)
        assert (code_name(n.status), code_name(n.detail_step)) == ("처리중", "재작업지시대기")
        b2 = outbox_rows(s, ncr_no)[-1]
        assert b2["seq_no"] == 2 and b2["body"]["disp_confirmed"] == 1 and b2["body"]["repair_rev"] == "R1" and b2["body"]["status"] == "처리중"
        orig_no = s.get(WoWorkorder, sc.wo).erp_wo_no
        from mes.modules.md.models import MdItem
        from mes.modules.wo.models import WoPlan

        plan = s.get(WoPlan, sc.plan)
        item_no = s.get(MdItem, plan.item_seq).item_no
        plan_no, pjt_unit = plan.erp_plan_no, {"pjt_no": plan.pjt_no, "unit_no": plan.unit_no}
    # 5) ERP IF-MES-08 재작업지시 → 02 받는 처리(진짜) → ncr_rework_linked → 04 R1
    resp = recv(erp_call, "TNRW0000001", rework=True, orig_wo_no=orig_no, ncr_no=ncr_no, plan_no=plan_no, item_no=item_no, proc_cd="P50", **pjt_unit)
    assert resp.status_code == 200, resp.text
    with db() as s:
        rw = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == "TNRW0000001")).one()
        n = s.get(NcNcr, ncr_seq)
        assert rw.ncr_seq == ncr_seq and code_name(n.detail_step) == "보수대기" and n.rework_wo_seq == rw.wo_seq
        t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == ncr_seq)).one()
        rep = s.get(WdRepair, t.repair_seq)
        assert rep.repair_rev == 1 and rep.ncr_no == ncr_no and len(outbox_rows(s, ncr_no)) == 2
        assert nc.ncr_repair_allowed(ncr_seq, session=s)["ok"] is True
        set_dispatched(s, rw, "WC150-A", date(2026, 12, 19), date(2026, 12, 19))
        rw_seq, rep_seq = rw.wo_seq, rep.repair_seq
    # 6) 04 보수(진짜): 결함 제거 확인 → 보수 패스 → 보수 완료
    start_weld_result(db, sc, wo_seq=rw_seq, h=13)
    with db() as s:
        rp.repair_excavate(rep_seq, rw_seq, {"exc_method": "그라인딩", "exc_check": "PT", "exc_judge": "합격"}, a, checker, session=s)
        for layer in ("루트", "캡"):
            p = ws.pass_start(rw_seq, sc.joints[0], pass_body(sc, 0, layer, confirm_other_wo=True), a, session=s)
            ws.pass_end(p["pass_seq"], a, session=s)
        assert ws.weld_complete(p["weld_seq"], rw_seq, {"vt_judge": "합격", "stamp_marked": True}, a, session=s)["joint_status_name"] == "검사대기"
        # 7) NC.WATCH → 재검사대기(순번 3)
        res = ns.watch_run(session=s)
        n = s.get(NcNcr, ncr_seq)
        assert (code_name(n.status), code_name(n.detail_step)) == ("재검사대기", "재검사대기"), res
        assert outbox_rows(s, ncr_no)[-1]["seq_no"] == 3
        # 8) 재검사 RT(R1) 합격(진짜 확정) → 종결대기
        out2 = _rt(s, p70, sc.joints[0], 1, "합격", QiActor(who=None, user_seq=1, worker_seq=reader), gauge)
        assert out2["judge_name"] == "합격" and code_name(n.detail_step) == "종결대기"
        t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == ncr_seq)).one()
        assert t.retest_insp_seq == out2["insp_seq"] and code_name(t.retest_judge) == "합격"
        # 9) 종결 → 순번 4, 이음 합격, 미결 0
        ns.ncr_close(ncr_seq, "처리완료", None, SYS, session=s)
        assert code_name(n.status) == "종결" and outbox_rows(s, ncr_no)[-1]["seq_no"] == 4
        assert code_name(s.get(WdJoint, sc.joints[0]).status) == "합격"
        assert nc.open_ncr({"plan_seq": sc.plan}, session=s) == [] and nc.open_ncr({"joint_seq": sc.joints[0]}, session=s) == []
        g = nc.ncr_get(ncr_no, session=s)
        assert [h["event_name"] for h in g["hist"]] == ["초안", "수정", "발행", "결정", "회부", "동의", "재작업지시연결", "보수시작", "재검사요청",
                                                         "재검사", "종결"]
        assert nc.ncr_report_group(ncr_seq, session=s)  # 06 데이터북 출력 묶음


def test_trv_confirm_blocked_by_open_ncr(db, d0118):  # 05-03 이동표 확인(7.17): 미결 부적합이 있으면 막힘(open_ncr 미구현 분기를 지움)
    from mes.modules.qi import trv_services as tv
    from plant_common.errors import Conflict

    from .helpers import issued, scene

    with db() as s:
        x = scene(s, "D2")
        issued(s, x)
        with pytest.raises(Conflict) as e:
            tv.trv_confirm(x.sc.itp.itp_seq, actor=None, session=s)
        assert any("미결 부적합 1건" in r for r in e.value.extra["reasons"])


def test_pp_ncr_ctx_creates_draft(db, d0118):  # 03 ⑤ [부적합관리]: ⑥ 패널 selection의 맥락 그대로 초안(04 stamps 키는 무시)
    from .helpers import scene

    with db() as s:
        x = scene(s, "D3", fail=(), confirm=False)
        ctx = {"channel": "POP", "wo_seq": x.sc.wos["P50"].wo_seq, "result_seq": None, "worker_seq": None, "term_seq": None,
               "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq, "target_no": x.joints[0].joint_no, "defect_rev": 0, "qty": 1,
                            "stamps": ["W-1"]}], "found_insp_seq": None, "src": "MANUAL"}
        r = nc.ncr_create(ctx, {"defect_type_cd": "DT01", "content": "용접 중 기공", "found_via": "공정중"}, "초안", session=s)
        assert r["detail_step_name"] == "초안" and r["ncr_no"] is None
