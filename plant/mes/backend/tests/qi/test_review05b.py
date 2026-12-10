"""05 검사 기록 설계서 대조 검토(2026-12-10) 지적의 재현·고침 시험. 항목 번호는 검토 지시문의 번호."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi import request_services as rs
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp
from mes.modules.wd.models import WdJoint, WdJointNde

from .helpers import act_of, item_seq, make_attach, make_reader, make_witness, outbox_rows, rec_scene


@pytest.fixture(autouse=True)
def _hook():
    rs.register_witness_confirm(ins.witness_confirm_hook)
    yield


def _sys(worker=None):
    return Actor(who=None, user_seq=1, worker_seq=worker)


def _batch(s, sc, reader, *, joints=None, **kw):
    return nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"),
                                 "joints": joints or [{"joint_seq": j.joint_seq} for j in sc.joints], "technique": "X선",
                                 "media_kind": "디지털(CR·DR)", **kw}, actor=_sys(reader), session=s)


def _shoot_all(s, b, sc, reader):
    rows = [{"joint_seq": j.joint_seq, "media_no": f"{j.joint_no[-3:]}-1", "files": [{"name": "img.png", "data_b64": "iVBORw0KGgo="}]}
            for j in sc.joints]
    return nde.nde_shots(b["head"]["insp_seq"], rows, actor=_sys(reader), session=s)


def _nde_done(s, tag, *, n=2, judges=None):
    """RT 묶음(요청 포함)을 판독·확정까지. (scene, reader, req, 검사번호)."""
    sc = rec_scene(s, tag, n_joints=n)
    reader = make_reader(s, f"TQ{tag}R")
    a30 = act_of(s, sc.itp, 30)
    rq = rs.req_create({"wo_seq": sc.wos["P70"].wo_seq, "act_seq": a30.act_seq, "want_at": "2027-01-21T08:30"}, session=s)
    rs.req_accept(rq["req_seq"], session=s)
    b = _batch(s, sc, reader, req_seq=rq["req_seq"])
    _shoot_all(s, b, sc, reader)
    k = b["head"]["insp_seq"]
    judges = judges or ["합격"] * n
    reads = [{"joint_seq": j.joint_seq, "judge": jd, **({"defect_type_cd": "DT01"} if jd == "불합격" else {})} for j, jd in zip(sc.joints, judges)]
    nde.nde_reads(k, reads, actor=_sys(reader), session=s)
    ins.insp_confirm(k, actor=_sys(reader), session=s)
    return sc, reader, rq, k


def _wit(s, k, party="공인검사원", name="T문검사", **kw):
    d = {"link_insp_seq": k, "insp_party": party, "witness_seq": make_witness(s, f"{name}{k}{party[:1]}", party), "witness_way": "입회",
         "witness_at": "2027-01-18T10:30", "attach_group_seq": make_attach(s, "qi_notice"), "confirm": True, "opinion": "이상 없음"}
    d.update(kw)
    return rs.witness_save(d, actor=_sys(None), session=s)


# ---------------------------------------------------------------- 1. 입회확인 기록의 비파괴 묶음 확정


def test_1_nde_witness_confirm(db, d0118):
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "N1")
        out = _wit(s, k)
        assert out["confirmed"], out
        w = s.get(QiInsp, out["insp_seq"])
        assert code_name(w.status, session=s) == "확정" and w.link_insp_seq == k
        # 이음 판정은 원 기록의 것(04는 그대로)
        assert [code_name(s.get(WdJoint, j.joint_seq).status, session=s) for j in sc.joints] == ["합격", "합격"]


# ---------------------------------------------------------------- 2. 입회확인 기록의 정정은 기한·QI.CORRECT를 지킨다


def test_2_witness_correct_deadline(db, d0118, make_user):
    insp = make_user("tqrv21", ["INSPECTOR"])
    other = make_user("tqrv22", ["INSPECTOR"])
    qa = make_user("tqrv23", ["QAMGR"])
    a_in = Actor(who=insp.worker_seq, user_seq=insp.user_seq, worker_seq=insp.worker_seq)
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "N2")
        out = _wit_by(s, k, a_in)
        nseq = out["notice_seq"]
        with pytest.raises(Forbidden):  # 남의 기록은 PROXY 기능만으로 정정하지 못한다
            rs.witness_correct(nseq, actor=Actor(who=other.worker_seq, user_seq=other.user_seq, worker_seq=other.worker_seq), session=s)
        clock.set_frozen(datetime(2027, 2, 10, 9, 0))  # 기한(7일) 지남
        with pytest.raises(Forbidden):
            rs.witness_correct(nseq, actor=a_in, session=s)
        r = rs.witness_correct(nseq, actor=Actor(who=qa.worker_seq, user_seq=qa.user_seq, worker_seq=qa.worker_seq), session=s)
        assert r["insp_status"] == "정정중"
        clock.set_frozen(datetime(2027, 1, 18, 9, 0))


def test_2_witness_correct_own_in_time(db, d0118, make_user):
    insp = make_user("tqrv24", ["INSPECTOR"])
    a_in = Actor(who=insp.worker_seq, user_seq=insp.user_seq, worker_seq=insp.worker_seq)
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "N3")
        out = _wit_by(s, k, a_in)
        r = rs.witness_correct(out["notice_seq"], actor=a_in, session=s)
        assert r["insp_status"] == "정정중"


def _wit_by(s, k, actor, party="공인검사원", name="T문검사"):
    d = {"link_insp_seq": k, "insp_party": party, "witness_seq": make_witness(s, f"{name}{k}{party[:1]}", party), "witness_way": "입회",
         "witness_at": "2027-01-18T10:30", "attach_group_seq": make_attach(s, "qi_notice"), "confirm": True, "opinion": "이상 없음"}
    return rs.witness_save(d, actor=actor, session=s)


# ---------------------------------------------------------------- 3. 일부 검사 면제는 04가 준 이음별 요구 범위로만


def _set_extent(s, joints, pct):
    from decimal import Decimal

    for j in joints:
        for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)):
            n.extent_pct = Decimal(str(pct))
    s.flush()


def _read_prep(s, tag, *, n=2, pct=None, **bkw):
    sc = rec_scene(s, tag, n_joints=n)
    if pct is not None:
        _set_extent(s, sc.joints, pct)
    reader = make_reader(s, f"TQ{tag}R")
    b = _batch(s, sc, reader, **bkw)
    _shoot_all(s, b, sc, reader)
    return sc, reader, b["head"]["insp_seq"], b


def test_3_exempt_needs_required_extent_below_100(db, d0118):  # 요구 100% 이음은 클라이언트가 묶음 범위를 낮춰도 면제할 수 없다
    with db() as s:
        sc, reader, k, b = _read_prep(s, "E1", n=2, extent_pct="10")
        assert b["head"]["extent_pct"] == 100  # 클라이언트 값은 믿지 않는다
        with pytest.raises(Invalid):
            nde.nde_reads(k, [{"joint_seq": sc.joints[0].joint_seq, "judge": "합격"},
                              {"joint_seq": sc.joints[1].joint_seq, "judge": "면제"}], actor=_sys(reader), session=s)
        with pytest.raises(Invalid):
            nde.nde_batch_update(k, {"extent_pct": "10"}, actor=_sys(reader), session=s)
            nde.nde_reads(k, [{"joint_seq": sc.joints[1].joint_seq, "judge": "면제"}], actor=_sys(reader), session=s)


def test_3_all_exempt_cannot_confirm(db, d0118):  # 판독된 이음이 하나도 없는 묶음은 확정할 수 없다
    with db() as s:
        sc, reader, k, b = _read_prep(s, "E2", n=2, pct=50)
        nde.nde_reads(k, [{"joint_seq": j.joint_seq, "judge": "면제"} for j in sc.joints], actor=_sys(reader), session=s)
        with pytest.raises(Conflict) as e:
            ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert e.value.code == "no_read_joint"
        assert code_name(s.get(QiInsp, k).status, session=s) == "작성"


def test_3_exempt_count_limited_by_extent(db, d0118):  # 요구 50%·이음 4개 → 2개는 판독해야 한다(3개 면제는 막음)
    with db() as s:
        sc, reader, k, b = _read_prep(s, "E3", n=4, pct=50)
        rd = [{"joint_seq": sc.joints[0].joint_seq, "judge": "합격"}] + [{"joint_seq": j.joint_seq, "judge": "면제"} for j in sc.joints[1:]]
        nde.nde_reads(k, rd, actor=_sys(reader), session=s)
        with pytest.raises(Conflict) as e:
            ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert e.value.code == "extent_short"
        nde.nde_reads(k, [{"joint_seq": sc.joints[1].joint_seq, "judge": "합격"}], actor=_sys(reader), session=s)
        out = ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert out["judge_name"] == "합격"


# ---------------------------------------------------------------- 4. 취소·정정이 04의 거절·open_repair를 받는다


def _fake_inspected(monkeypatch, *, reject_joint=None, open_repair=None):
    from mes.modules.wd import services as wd_s

    real = wd_s.joint_set_inspected
    state = {"on": False}

    def fake(joint_seq, insp, verdict, *, session=None):
        if not state["on"]:
            return real(joint_seq, insp, verdict, session=session)
        if joint_seq == reject_joint:
            return {"ok": False, "code": "repair_started", "message": "보수가 시작됐습니다"}
        res = real(joint_seq, insp, verdict, session=session)
        if open_repair and res.get("ok"):
            res["open_repair"] = {"repair_seq": 9001, "repair_rev": 1}
        return res

    monkeypatch.setattr(wd_s, "joint_set_inspected", fake)
    return state


def test_4_cancel_rejected_by_04_rolls_back(db, d0118, monkeypatch):
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "C1", n=2, judges=["합격", "합격"])
        tgt = sc.joints[1].joint_seq
    st = _fake_inspected(monkeypatch, reject_joint=tgt)
    st["on"] = True
    qa = Actor(who=None, user_seq=1)
    with pytest.raises(Conflict) as e:
        with db() as s:
            ins.insp_cancel(k, "대상 잘못", actor=qa, session=s)
    assert e.value.code == "joint_rejected" and e.value.extra["rejected"][0]["code"] == "repair_started"
    with db() as s:  # 아무것도 바뀌지 않았다
        assert code_name(s.get(QiInsp, k).status, session=s) == "확정"
        assert [code_name(s.get(WdJoint, j.joint_seq).status, session=s) for j in sc.joints] == ["합격", "합격"]
        assert len(outbox_rows(s, s.get(QiInsp, k).insp_no)) == 1


def test_4_open_repair_surfaces(db, d0118, monkeypatch):
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "C2", n=1, judges=["합격"])
    st = _fake_inspected(monkeypatch, open_repair=True)
    st["on"] = True
    with db() as s:
        out = ins.insp_cancel(k, "대상 잘못", actor=Actor(who=None, user_seq=1), session=s)
        assert out["open_repair"] and out["open_repair"][0]["repair_seq"] == 9001
        assert any("보수" in w for w in out["warnings"])


# ---------------------------------------------------------------- 5. 필수 항목은 공정검사(검사원)·수압·비파괴 묶음에도


def test_5_required_item_inspector_mode(db, d0118, make_user):
    with db() as s:
        sc = rec_scene(s, "R1", n_joints=0)
        a = _sys(make_reader(s, "TQR1R"))
        # P50 자체 필수 항목은 VT. 검사원 방식 공정검사가 다른 항목만 넣으면 확정이 막힌다.
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원", "items": [{"insp_item_seq": item_seq(s, "DIM"), "item_judge": "합격"}]},
                          actor=a, session=s)
        with pytest.raises(Invalid) as e:
            ins.insp_confirm(r["insp_seq"], actor=a, session=s)
        assert e.value.code == "item_missing"
        ins.insp_save({"insp_seq": r["insp_seq"], "items": [{"insp_item_seq": item_seq(s, "DIM"), "item_judge": "합격"},
                                                            {"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=a, session=s)
        assert ins.insp_confirm(r["insp_seq"], actor=a, session=s)["status_name"] == "확정"


def test_5_document_review_without_items_ok(db, d0118):
    with db() as s:
        sc = rec_scene(s, "R2", n_joints=0)
        a = _sys(make_reader(s, "TQR2R"))
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원", "insp_form": "서류검토", "judge": "합격"}, actor=a, session=s)
        assert ins.insp_confirm(r["insp_seq"], actor=a, session=s)["status_name"] == "확정"


def test_5_nde_batch_only_its_method(db, d0118):  # P70 필수는 RT·UT·MT·PT 모두지만 묶음은 그 방법만 본다
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "R3", n=1)
        assert code_name(s.get(QiInsp, k).status, session=s) == "확정"


# ---------------------------------------------------------------- 6. 검사일은 서버가 정한다(POP) / 관리 화면은 좁게


def _pop(worker=None):
    return Actor(who=None, user_seq=1, worker_seq=worker, channel="POP")


def test_6_pop_nde_batch_ignores_insp_date(db, d0118):  # 만료 계측기 + 과거 검사일로 우회할 수 없다
    from .helpers import make_xray

    with db() as s:
        sc = rec_scene(s, "D1", n_joints=1)
        reader = make_reader(s, "TQD1R")
        g = make_xray(s, sc.wos["P70"].plant_seq, "TG-XR-D1", valid=False)  # 2026-01-10 만료
        with pytest.raises(Conflict) as e:
            nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"), "joints": [{"joint_seq": sc.joints[0].joint_seq}],
                                  "gauge_no": g, "insp_date": "2026-01-05"}, actor=_pop(reader), session=s)
        assert e.value.code == "QI_GAUGE_INVALID"


def test_6_pop_insp_save_fixed_today(db, d0118):
    with db() as s:
        sc = rec_scene(s, "D2", n_joints=0)
        a = _pop(make_reader(s, "TQD2R"))
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "순회", "stage": "중물", "insp_date": "2027-01-01",
                           "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=a, session=s)
        assert str(r["insp_date"]) == "2027-01-18"


def test_6_admin_date_rules(db, d0118, make_user):
    u = make_user("tqrv61", ["INSPECTOR"])
    a = Actor(who=u.worker_seq, user_seq=u.user_seq, worker_seq=u.worker_seq)
    with db() as s:
        sc = rec_scene(s, "D3", n_joints=0)
        base = {"wo_seq": sc.wos["P50"].wo_seq, "mode": "순회", "stage": "중물", "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}
        with pytest.raises(Invalid) as e:  # 미래
            ins.insp_save({**base, "insp_date": "2027-01-19"}, actor=a, session=s)
        assert e.value.code == "date_future"
        with pytest.raises(Invalid) as e:  # qi.correct_days(7) 밖의 과거
            ins.insp_save({**base, "insp_date": "2027-01-05"}, actor=a, session=s)
        assert e.value.code == "date_old"
        r = ins.insp_save({**base, "insp_date": "2027-01-15"}, actor=a, session=s)  # 기한 안
        assert str(r["insp_date"]) == "2027-01-15"


def test_6_admin_nde_and_hydro_date(db, d0118, make_user):
    u = make_user("tqrv62", ["INSPECTOR", "QAMGR"])
    a = Actor(who=u.worker_seq, user_seq=u.user_seq, worker_seq=u.worker_seq)
    with db() as s:
        sc = rec_scene(s, "D4", n_joints=1)
        with pytest.raises(Invalid) as e:
            nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"), "joints": [{"joint_seq": sc.joints[0].joint_seq}],
                                  "insp_date": "2026-12-01"}, actor=a, session=s)
        assert e.value.code == "date_old"
        sh = rec_scene(s, "D5", n_joints=0, hydro=True)
        from mes.modules.qi import hydro_services as hy

        with pytest.raises(Invalid) as e:
            hy.hydro_save({"wo_seq": sh.wos["P80"].wo_seq, "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18, "insp_date": "2027-02-01"}, actor=a, session=s)
        assert e.value.code == "date_future"


# ---------------------------------------------------------------- 7. 묶음 수정도 다른 작성 중 묶음의 이음을 가져올 수 없다


def test_7_update_add_busy_joint(db, d0118):
    with db() as s:
        sc = rec_scene(s, "B1", n_joints=2)
        reader = make_reader(s, "TQB1R")
        b1 = _batch(s, sc, reader, joints=[{"joint_seq": sc.joints[0].joint_seq}])
        b2 = _batch(s, sc, reader, joints=[{"joint_seq": sc.joints[1].joint_seq}])
        with pytest.raises(Conflict) as e:
            nde.nde_batch_update(b2["head"]["insp_seq"], {"add_joints": [{"joint_seq": sc.joints[0].joint_seq}]}, actor=_sys(reader), session=s)
        assert e.value.code == "duplicate"


# ---------------------------------------------------------------- 8. 취소도 확인한 이동표를 푼다


def test_8_cancel_reopens_traveler(db, d0118):
    from mes.modules.qi.models import QiTrv

    with db() as s:
        sc = rec_scene(s, "T1", n_joints=0)
        a = _sys(make_reader(s, "TQT1R"))
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원", "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]},
                          actor=a, session=s)
        ins.insp_confirm(r["insp_seq"], actor=a, session=s)
        t = s.get(QiTrv, sc.itp.itp_seq)
        if t is None:
            t = QiTrv(itp_seq=sc.itp.itp_seq, trv_status="확인완료")
            s.add(t)
        t.trv_status = "확인완료"
        s.flush()
        ins.insp_cancel(r["insp_seq"], "잘못 입력", actor=_sys(None), session=s)
        assert s.get(QiTrv, sc.itp.itp_seq).trv_status == "진행"


# ---------------------------------------------------------------- 9. 수압의 시각은 서버가, 최소 유지는 기준이 있어야


def _hydro_rec(s, tag, *, itp=True, actor=None):
    from mes.modules.qi import hydro_services as hy

    from .helpers import make_pgauge

    sc = rec_scene(s, tag, n_joints=0, hydro=True, itp=itp)
    w = make_reader(s, f"TQH{tag}")
    pl = sc.wos["P80"].plant_seq
    g = [make_pgauge(s, pl, f"TG-PH-{tag}1"), make_pgauge(s, pl, f"TG-PH-{tag}2")]
    r = hy.hydro_save({"wo_seq": sc.wos["P80"].wo_seq, "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18,
                       "gauges": [{"gauge_no": x} for x in g]}, actor=actor or _sys(w), session=s)
    return sc, w, r["head"]["insp_seq"]


def test_9_pop_hold_uses_server_time(db, d0118):
    from mes.modules.qi import hydro_services as hy

    with db() as s:
        sc, w, k = _hydro_rec(s, "H1")
        pop = _pop(w)
        hy.hydro_hold(k, {"action": "start", "at": "2027-01-18T08:00"}, actor=pop, session=s)
        out = hy.hydro_hold(k, {"action": "end", "at": "2027-01-18T08:45"}, actor=pop, session=s)  # 클라이언트 시각은 무시
        assert out["head"]["hold_min"] == 0
        st = hy.hydro_step(k, {"pressure_mpa": "5", "at": "2020-01-01T00:00"}, actor=pop, session=s)
        assert str(st["steps"][-1]["at"]).startswith("2027-01-18")


def test_9_admin_time_rules(db, d0118, make_user):
    from mes.modules.qi import hydro_services as hy

    u = make_user("tqrv91", ["INSPECTOR", "QAMGR"])
    a = Actor(who=u.worker_seq, user_seq=u.user_seq, worker_seq=u.worker_seq)
    with db() as s:
        sc, w, k = _hydro_rec(s, "H2", actor=a)
        with pytest.raises(Invalid) as e:
            hy.hydro_hold(k, {"action": "start", "at": "2027-01-19T08:00"}, actor=a, session=s)
        assert e.value.code == "date_future"
        with pytest.raises(Invalid) as e:
            hy.hydro_step(k, {"pressure_mpa": "5", "at": "2027-01-01T08:00"}, actor=a, session=s)
        assert e.value.code == "date_old"


def test_9_unknown_min_hold_blocks_confirm(db, d0118):
    from mes.modules.qi import hydro_services as hy

    with db() as s:
        sc, w, k = _hydro_rec(s, "H3", itp=False)  # ITP 수압 활동이 없다 → 최소 유지 기준을 알 수 없다
        hy.hydro_hold(k, {"action": "start", "at": "2027-01-18T08:00"}, actor=_sys(w), session=s)
        hy.hydro_hold(k, {"action": "end", "at": "2027-01-18T08:01"}, actor=_sys(w), session=s)
        hy.hydro_leak(k, {"leak_yn": False, "visual_ok": True}, actor=_sys(w), session=s)
        with pytest.raises(Conflict) as e:
            ins.insp_confirm(k, actor=_sys(w), session=s)
        assert e.value.code == "QI_HOLD_UNKNOWN"


# ---------------------------------------------------------------- 10. 명부 밖 입회자는 접두어 문자열에 기대지 않는다


def test_10_free_witness_survives_recheck_mark(db, d0118):
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "W5", n=1)
        out = _wit(s, k, witness_seq=None, witness_name="한공인", witness_org="누리검사(주)")
        wk = out["insp_seq"]
        assert outbox_rows(s, s.get(QiInsp, wk).insp_no)[0]["body"]["inspector_name"] == "한공인(누리검사(주))"
        ins.insp_correct(k, "재판독", actor=_sys(reader), session=s)
        ins.insp_confirm(k, actor=_sys(reader), session=s)  # 자체 정정 확정 → 입회확인 기록에 재확인 표시
        assert "재확인 필요" in s.get(QiInsp, wk).remark
        ins.insp_correct(wk, "입회 정정", actor=_sys(None), session=s)
        ins.insp_confirm(wk, actor=_sys(None), session=s)  # 표시가 붙어도 입회자는 그대로 있다
        assert code_name(s.get(QiInsp, wk).status, session=s) == "확정"
        assert outbox_rows(s, s.get(QiInsp, wk).insp_no)[-1]["body"]["inspector_name"] == "한공인(누리검사(주))"


# ---------------------------------------------------------------- 11. 입회확인 기록의 불합격은 원 기록이 낸 QI-REJECT·부적합 초안을 다시 내지 않는다


def test_11_witness_reject_no_duplicate(db, d0118, monkeypatch):
    from mes.modules.nc import services as nc_s

    from .helpers import nt_count

    calls = []

    def fake_ncr(ctx, data, act, *, session=None):
        calls.append(ctx["found_insp_seq"])
        return {"ncr_seq": 7002, "ncr_no": None, "status": None, "detail_step": "초안"}

    monkeypatch.setattr(nc_s, "ncr_create", fake_ncr)
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "X1", n=2, judges=["합격", "불합격"])
        n0 = nt_count(s, "QI-REJECT")
        assert len(calls) == 1 and n0 >= 1
        out = _wit(s, k)
        w = s.get(QiInsp, out["insp_seq"])
        assert code_name(w.judge, session=s) == "불합격" and code_name(w.status, session=s) == "확정"
        assert len(calls) == 1 and nt_count(s, "QI-REJECT") == n0  # 다시 내지 않는다
        assert w.ncr_seq == 7002  # 원 기록의 부적합을 잇는다


# ---------------------------------------------------------------- 12. 확정이 계측기 때문에 거절되면 중간 쓰기가 남지 않는다


def test_12_gauge_reject_leaves_no_partial_write(db, d0118):
    from mes.modules.cl.models import ClGauge

    from .helpers import make_pgauge

    with db() as s:
        sc = rec_scene(s, "K1", n_joints=0)
        a = _sys(make_reader(s, "TQK1R"))
        g = make_pgauge(s, sc.wos["P50"].plant_seq, "TG-KW-1")
        r = ins.insp_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "검사원", "insp_form": "서류검토", "judge": "합격",
                           "gauges": [{"gauge_no": g}]}, actor=a, session=s)
        k = r["insp_seq"]
        cg = s.scalars(select(ClGauge).where(ClGauge.gauge_no == g)).one()
        from plant_common.codes import code

        cg.status = code("5526", "사용중지", session=s)  # 저장 뒤 사용중지 → 확정 때 막힘
        s.flush()
        with pytest.raises(Conflict) as e:
            ins.insp_confirm(k, judge="불합격", actor=a, session=s)
        assert e.value.code == "QI_GAUGE_INVALID"
        s.expire_all()
        assert code_name(s.get(QiInsp, k).judge, session=s) == "합격"  # `keep_writes`로 이어 커밋돼도 확정 중간 값은 없다


# ---------------------------------------------------------------- 13. 8.2절 행 조건: QI.HYDRO(FOREMAN)·QI.NDE.SHOOT


def _crew(s, cd):
    from mes.modules.md.models import MdCrew

    return s.scalars(select(MdCrew).where(MdCrew.crew_cd == cd)).one()


def test_13_hydro_foreman_workcenter_crew(db, d0118, make_user):
    from mes.modules.qi import hydro_services as hy

    fm = make_user("tqrv131", ["FOREMAN"])
    qa = make_user("tqrv132", ["INSPECTOR"])
    with db() as s:
        sc = rec_scene(s, "Y1", n_joints=0, hydro=True)
        mine, other = _crew(s, "WC150-A"), _crew(s, "WC170-A")  # 수압 작업지시의 작업반 = WC150-A
        from .helpers import make_pgauge

        pl = sc.wos["P80"].plant_seq
        body = {"wo_seq": sc.wos["P80"].wo_seq, "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18,
                "gauges": [{"gauge_no": make_pgauge(s, pl, "TG-PY-1")}, {"gauge_no": make_pgauge(s, pl, "TG-PY-2")}]}
        a_bad = Actor(who=fm.worker_seq, user_seq=fm.user_seq, worker_seq=fm.worker_seq, crew_seq=other.crew_seq, channel="POP")
        with pytest.raises(Forbidden) as e:
            hy.hydro_save(body, actor=a_bad, session=s)
        assert e.value.code == "other_crew"
        a_ok = Actor(who=fm.worker_seq, user_seq=fm.user_seq, worker_seq=fm.worker_seq, crew_seq=mine.crew_seq, channel="POP")
        r = hy.hydro_save(body, actor=a_ok, session=s)
        with pytest.raises(Forbidden):  # 단계·유지도 같다
            hy.hydro_hold(r["head"]["insp_seq"], {"action": "start"}, actor=a_bad, session=s)
        # 검사원은 조건이 없다
        a_q = Actor(who=qa.worker_seq, user_seq=qa.user_seq, worker_seq=qa.worker_seq, crew_seq=other.crew_seq, channel="POP")
        hy.hydro_hold(r["head"]["insp_seq"], {"action": "start"}, actor=a_q, session=s)


def test_13_nde_shoot_roster(db, d0118, make_user):
    from datetime import date

    from mes.modules.md.models import MdCrewMember

    sh = make_user("tqrv133", ["WORKER"])
    with db() as s:
        sc = rec_scene(s, "Y2", n_joints=1)
        reader = make_reader(s, "TQY2R")
        b = _batch(s, sc, reader)
        k = b["head"]["insp_seq"]
        rows = [{"joint_seq": sc.joints[0].joint_seq, "media_no": "A-1"}]
        a = Actor(who=sh.worker_seq, user_seq=sh.user_seq, worker_seq=sh.worker_seq, crew_seq=_crew(s, "WC150-A").crew_seq, channel="POP")
        with pytest.raises(Forbidden) as e:  # 비파괴검사 작업지시의 워크센터 작업반 명단에 없다
            nde.nde_shots(k, rows, actor=a, session=s)
        assert e.value.code == "other_crew"
        s.add(MdCrewMember(crew_seq=_crew(s, "WC150-A").crew_seq, worker_seq=sh.worker_seq, from_date=date(2026, 1, 1), is_primary=True))
        s.flush()
        nde.nde_shots(k, rows, actor=a, session=s)


# ---------------------------------------------------------------- 14. 부적합이 붙은 검사의 취소·정정


def _with_ncr(monkeypatch, state: dict):
    from mes.modules.nc import services as nc_s

    monkeypatch.setattr(nc_s, "ncr_create", lambda ctx, data, act, *, session=None: {"ncr_seq": 7003, "ncr_no": None, "status": None, "detail_step": "초안"})

    def get(ncr_seq, *, session=None):
        if state.get("raise"):
            raise NotImplementedError("미구현")
        return state.get("row")

    monkeypatch.setattr(nc_s, "ncr_get", get)


def test_14_cancel_blocked_by_open_ncr(db, d0118, monkeypatch):
    state = {"row": {"ncr_seq": 7003, "ncr_no": "NCR-T-1", "status": "9", "status_name": "발행", "detail_step_name": "결정대기"}}
    _with_ncr(monkeypatch, state)
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "Z1", n=1, judges=["불합격"])
        assert s.get(QiInsp, k).ncr_seq == 7003
        qa = Actor(who=None, user_seq=1)
        with pytest.raises(Conflict) as e:
            ins.insp_cancel(k, "대상 잘못", actor=qa, session=s)
        assert e.value.code == "ncr_open"
        state["raise"] = True  # 부적합 상태를 확인할 수 없으면 막는다
        with pytest.raises(Conflict) as e:
            ins.insp_cancel(k, "대상 잘못", actor=qa, session=s)
        assert e.value.code == "ncr_unknown"
        state["raise"] = False
        state["row"] = {**state["row"], "status_name": "종결", "detail_step_name": "종결"}
        assert ins.insp_cancel(k, "대상 잘못", actor=qa, session=s)["status_name"] == "취소"


def test_14_correct_fail_to_pass_flags_ncr_review(db, d0118, monkeypatch):
    _with_ncr(monkeypatch, {"row": {"ncr_seq": 7003, "ncr_no": None, "status": None, "status_name": None, "detail_step_name": "초안"}})
    with db() as s:
        sc, reader, rq, k = _nde_done(s, "Z2", n=1, judges=["불합격"])
        j = sc.joints[0]
        ins.insp_correct(k, "오판독", actor=_sys(reader), session=s)
        nde.nde_reads(k, [{"joint_seq": j.joint_seq, "judge": "합격"}], actor=_sys(reader), session=s)
        out = ins.insp_confirm(k, actor=_sys(reader), session=s)
        assert {k: out["ncr_review"][k] for k in ("ncr_seq", "reason")} == {"ncr_seq": 7003, "reason": "불합격 → 합격 정정"}  # 05 부적합이 `result`를 더함
        assert any("부적합" in w for w in out["warnings"])
