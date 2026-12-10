"""05 7.7절 비파괴검사의 묶음과 확정, 7.8절 판독 자격, 5.4·5.5절 규칙. 04 `joint_set_inspected`는 진짜(가짜 아님)로 맞물림을 본다."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.nc import services as nc_s
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiInspItem, QiItpPointRun, QiNde
from mes.modules.wd.models import WdJoint, WdJointNde

from .helpers import item_seq, make_reader, make_xray, outbox_rows, rec_scene, run_of


def _sys(worker=None):
    return Actor(who=None, user_seq=1, worker_seq=worker)


def _batch(s, sc, reader, *, joints=None, gauge=None, **kw):
    return nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"),
                                 "joints": joints or [{"joint_seq": j.joint_seq} for j in sc.joints], "technique": "X선 이중벽 단일상",
                                 "gauge_no": gauge, "media_kind": "디지털(CR·DR)", **kw}, actor=_sys(reader), session=s)


def _shoot_all(s, b, sc, reader):
    rows = [{"joint_seq": j.joint_seq, "media_no": f"{j.joint_no[-3:]}-1,{j.joint_no[-3:]}-2",
             "files": [{"name": "img.png", "data_b64": "iVBORw0KGgo="}]} for j in sc.joints]
    return nde.nde_shots(b["head"]["insp_seq"], rows, actor=_sys(reader), session=s)


def test_demo_rt_30_joints(db, d0118, monkeypatch):  # 시연(개요 10.3절, 7.20절): 이음 30개 RT → 017 불합격(융합불량), 29 합격 → 확정
    calls = []

    def fake_ncr(ctx, data, act, *, session=None):  # 부적합 발행 자리(가짜)
        calls.append((ctx, data, act))
        return {"ncr_seq": 7001, "ncr_no": None, "status": None, "detail_step": "초안"}

    monkeypatch.setattr(nc_s, "ncr_create", fake_ncr)
    with db() as s:
        sc = rec_scene(s, "DEMO", n_joints=30)
        reader = make_reader(s, "TQRD01")
        gauge = make_xray(s, sc.wos["P70"].plant_seq, "TG-XR-DEMO")
        b = _batch(s, sc, reader, gauge=gauge)
        assert b["head"]["joint_cnt"] == 30 and b["head"]["status_name"] == "작성" and b["head"]["insp_no"].startswith("QI-2027-")
        _shoot_all(s, b, sc, reader)
        j17 = sc.joints[16]
        reads = [{"joint_seq": j.joint_seq, "judge": "합격"} for j in sc.joints if j is not j17]
        reads.append({"joint_seq": j17.joint_seq, "judge": "불합격", "defect_type_cd": "DT03", "ind_location": "루트, 3시 방향",
                      "ind_size_mm": "6.0", "ind_cnt": 1})
        nde.nde_reads(b["head"]["insp_seq"], reads, actor=_sys(reader), session=s)
        out = ins.insp_confirm(b["head"]["insp_seq"], actor=_sys(reader), session=s)
        assert out["status_name"] == "확정" and out["judge_name"] == "불합격"
        # 04 이음 상태(진짜 joint_set_inspected): 합격 29, 불합격 1
        names = [code_name(s.get(WdJoint, j.joint_seq).status, session=s) for j in sc.joints]
        assert names.count("합격") == 29 and names.count("불합격") == 1
        assert code_name(s.get(WdJoint, j17.joint_seq).status, session=s) == "불합격"
        nde_row = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j17.joint_seq)).one()
        assert nde_row.insp_no == out["insp_no"] and code_name(nde_row.req_status, session=s) == "불합격"
        # 항목 줄 하나(방법) + 이음 요약
        it = s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == out["insp_seq"])).one()
        assert (it.joint_pass, it.joint_fail, it.joint_exempt) == (29, 1, 0) and code_name(it.item_judge, session=s) == "불합격"
        # 판독 근거 자격(7.8절)
        n = s.get(QiNde, out["insp_seq"])
        assert n.reader_seq == reader and n.reader_cert_seq and code_name(n.reader_level, session=s) == "Level II"
        # 포인트 실행 완료(자체 H)
        run = run_of(s, sc.itp, 30, "자체", sc.wos["P70"])
        assert code_name(run.status, session=s) == "완료" and run.insp_seq == out["insp_seq"]
        # IF-MES-07 본문
        ob = outbox_rows(s, out["insp_no"])
        assert len(ob) == 1 and ob[0]["seq_no"] == 1 and ob[0]["path"].endswith("/inspections")
        body = ob[0]["body"]
        assert body["judge"] == "불합격" and body["insp_party"] == "자체" and body["witness_kind"] == "H" and body["repair_rev"] == "R0"
        assert body["items"] == [{"insp_item_cd": "RT", "result_value": "29/1/0", "item_judge": "불합격"}]
        # 부적합 발행 자리(가짜)가 017로 불렸다
        assert len(calls) == 1 and calls[0][2] == "초안"
        ctx, data, _ = calls[0]
        assert ctx["found_insp_seq"] == out["insp_seq"] and ctx["src"] == "QI"
        assert ctx["targets"] == [{"target_kind": "이음", "joint_seq": j17.joint_seq, "target_no": j17.joint_no, "defect_rev": 0, "qty": 1}]
        assert "융합불량" in data["content"] and data["defect_type_seq"]
        assert s.get(QiInsp, out["insp_seq"]).ncr_seq == 7001


def test_ncr_not_implemented_is_warning(db, d0118):  # 7.5: 부적합 자동 초안이 미구현이면 경고만, 확정은 그대로
    with db() as s:
        sc = rec_scene(s, "NI", n_joints=2)
        reader = make_reader(s, "TQRD02")
        b = _batch(s, sc, reader)
        _shoot_all(s, b, sc, reader)
        nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": sc.joints[0].joint_seq, "judge": "불합격", "defect_type_cd": "DT01"},
                                              {"joint_seq": sc.joints[1].joint_seq, "judge": "합격"}], actor=_sys(reader), session=s)
        out = ins.insp_confirm(b["head"]["insp_seq"], actor=_sys(reader), session=s)
        if out["ncr_drafts"] and out["ncr_drafts"][0].get("pending"):
            assert any("미구현" in w for w in out["warnings"])
        assert out["status_name"] == "확정"


def test_targets_only(db, d0118):  # 7.7 대상: joint_nde_targets의 이음만(용접 미완료 이음은 대상 아님)
    from mes.modules.wd.models import WdWeld

    with db() as s:
        sc = rec_scene(s, "TG", n_joints=2)
        w = s.scalars(select(WdWeld).where(WdWeld.joint_seq == sc.joints[1].joint_seq)).one()
        w.status = code("4522", "진행", session=s)
        s.flush()
        reader = make_reader(s, "TQRD03")
        with pytest.raises(Invalid) as e:
            _batch(s, sc, reader)
        assert e.value.code == "not_target"
        with pytest.raises(Invalid) as e:
            _batch(s, sc, reader, joints=[])
        b = _batch(s, sc, reader, joints=[{"joint_seq": sc.joints[0].joint_seq}])
        assert b["head"]["joint_cnt"] == 1
        with pytest.raises(Conflict) as e:  # 다른 작성 중 묶음에 든 이음
            _batch(s, sc, reader, joints=[{"joint_seq": sc.joints[0].joint_seq}])
        assert e.value.code == "duplicate"


def test_gauge_expired_blocks(db, d0118):  # 7.7 촬영·8.4: 장비 계측기가 만료면 막는다(QI_GAUGE_INVALID)
    with db() as s:
        sc = rec_scene(s, "GX", n_joints=1)
        reader = make_reader(s, "TQRD04")
        g = make_xray(s, sc.wos["P70"].plant_seq, "TG-XR-OLD", valid=False)
        with pytest.raises(Conflict) as e:
            _batch(s, sc, reader, gauge=g)
        assert e.value.code == "QI_GAUGE_INVALID"


def test_reader_qualification(db, d0118):  # 7.8: 자격 없는 사람(Level I)은 판독·확정 못 함
    with db() as s:
        sc = rec_scene(s, "RQ", n_joints=1)
        lv1 = make_reader(s, "TQRD05", level="Level I")
        b = _batch(s, sc, lv1)
        _shoot_all(s, b, sc, lv1)
        a = Actor(who=lv1, user_seq=None, worker_seq=lv1)
        with pytest.raises(Forbidden) as e:
            nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": sc.joints[0].joint_seq, "judge": "합격"}], actor=a, session=s)
        assert e.value.code in ("QI_READER_NOT_QUALIFIED", "forbidden")
        nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": sc.joints[0].joint_seq, "judge": "합격"}], actor=_sys(lv1), session=s)
        with pytest.raises(Forbidden) as e:  # 확정 때 판독자 자격
            ins.insp_confirm(b["head"]["insp_seq"], actor=_sys(lv1), session=s)
        assert e.value.code == "QI_READER_NOT_QUALIFIED" and "판독 레벨 부족" in e.value.message


def test_read_rules(db, d0118):  # 5.5 ②: 영상·필름 기록 없는 RT 판독 막음, 불합격이면 불량유형★, 면제는 범위 < 100%만
    with db() as s:
        sc = rec_scene(s, "RR", n_joints=2)
        reader = make_reader(s, "TQRD06")
        b = _batch(s, sc, reader)
        k = b["head"]["insp_seq"]
        with pytest.raises(Invalid) as e:
            nde.nde_reads(k, [{"joint_seq": sc.joints[0].joint_seq, "judge": "합격"}], actor=_sys(reader), session=s)
        assert e.value.errors[0].field == "media_no"
        _shoot_all(s, b, sc, reader)
        with pytest.raises(Invalid) as e:
            nde.nde_reads(k, [{"joint_seq": sc.joints[0].joint_seq, "judge": "불합격"}], actor=_sys(reader), session=s)
        assert e.value.errors[0].field == "defect_type_seq"
        with pytest.raises(Invalid):
            nde.nde_reads(k, [{"joint_seq": sc.joints[0].joint_seq, "judge": "면제"}], actor=_sys(reader), session=s)
        with pytest.raises(Conflict) as e:  # 7.7 묶음 확정: 미판독 이음이 있으면 막음
            ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert e.value.code == "unread"


def test_partial_extent_exempt(db, d0118):  # 7.7 일부 검사: 범위 < 100%면 뽑히지 않은 이음은 면제로 04에 넘긴다
    with db() as s:
        sc = rec_scene(s, "EX", n_joints=2)
        for n_ in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq.in_([j.joint_seq for j in sc.joints]))):
            n_.extent_pct = 50  # 04 요구 범위가 50%여야 면제할 수 있다(7.7절)
        s.flush()
        reader = make_reader(s, "TQRD07")
        b = _batch(s, sc, reader)
        assert b["head"]["extent_pct"] == 50
        _shoot_all(s, b, sc, reader)
        nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": sc.joints[0].joint_seq, "judge": "합격"},
                                              {"joint_seq": sc.joints[1].joint_seq, "judge": "면제"}], actor=_sys(reader), session=s)
        out = ins.insp_confirm(b["head"]["insp_seq"], actor=_sys(reader), session=s)
        assert out["judge_name"] == "합격"
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == sc.joints[1].joint_seq)).one()
        assert code_name(n.req_status, session=s) == "면제"


def test_joint_reject_rolls_back(db, d0118, monkeypatch):  # 7.7 ①: 04가 거절하면 확정 전체를 되돌리고 거절 이음을 보인다
    from mes.modules.wd import services as wd_s

    real = wd_s.joint_set_inspected

    def fake(joint_seq, insp, verdict, *, session=None):
        if joint_seq == target:
            return {"ok": False, "code": "void_joint", "message": "무효"}
        return real(joint_seq, insp, verdict, session=session)

    with db() as s:
        sc = rec_scene(s, "RJ", n_joints=2)
        target = sc.joints[1].joint_seq
        reader = make_reader(s, "TQRD08")
        b = _batch(s, sc, reader)
        _shoot_all(s, b, sc, reader)
        nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": j.joint_seq, "judge": "합격"} for j in sc.joints], actor=_sys(reader), session=s)
        k = b["head"]["insp_seq"]
    monkeypatch.setattr(wd_s, "joint_set_inspected", fake)
    with pytest.raises(Conflict) as e:
        with db() as s:
            ins.insp_confirm(k, actor=_sys(reader), session=s)
    assert e.value.code == "joint_rejected" and e.value.extra["rejected"][0]["code"] == "void_joint"
    with db() as s:  # 되돌려짐: 기록은 작성, 첫 이음도 04에 반영되지 않음
        assert code_name(s.get(QiInsp, k).status, session=s) == "작성"
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == sc.joints[0].joint_seq)).one()
        assert code_name(n.req_status, session=s) == "대기"
        assert outbox_rows(s) == []


def test_correct_and_cancel_joints(db, d0118):  # 7.5 정정: 04에 같은 insp_seq로 다시 반영 / 취소: 보류로 빼고 IF-MES-07 0줄
    with db() as s:
        sc = rec_scene(s, "CC", n_joints=1)
        reader = make_reader(s, "TQRD09")
        b = _batch(s, sc, reader)
        _shoot_all(s, b, sc, reader)
        k = b["head"]["insp_seq"]
        j = sc.joints[0]
        nde.nde_reads(k, [{"joint_seq": j.joint_seq, "judge": "불합격", "defect_type_cd": "DT01"}], actor=_sys(reader), session=s)
        ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert code_name(s.get(WdJoint, j.joint_seq).status, session=s) == "불합격"
        ins.insp_correct(k, "오판독", actor=_sys(reader), session=s)
        nde.nde_reads(k, [{"joint_seq": j.joint_seq, "judge": "합격"}], actor=_sys(reader), session=s)
        out = ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert out["correct_cnt"] == 1 and out["insp_no"] == b["head"]["insp_no"]
        assert code_name(s.get(WdJoint, j.joint_seq).status, session=s) == "합격"
        assert len(list(s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)))) == 1  # 같은 요구 행을 고쳤다
        ins.insp_cancel(k, "대상 잘못", actor=_sys(reader), session=s)
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)).one()
        assert code_name(n.req_status, session=s) == "보류"
        ob = outbox_rows(s, out["insp_no"])
        assert [o["body"]["items"] for o in ob][-1] == [] and ob[-1]["seq_no"] == 3
        run = run_of(s, sc.itp, 30, "자체", sc.wos["P70"])
        assert code_name(run.status, session=s) == "미도래"
