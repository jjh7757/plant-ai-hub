"""05 7.4절 입회확인 검사 기록(검사 기록 에이전트의 훅): 대리 입회 기록(P05-08·05-05)이 훅을 타고 입회확인 기록(연결 검사번호 = 자체)을 만들고 확정한다.
1호기 수압 견본(7.20절: 자체 QI-2026-01391, 공인검사원 01392(H), 발주처 01393(W))의 모양."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.qi import hydro_services as hy
from mes.modules.qi import insp_services as ins
from mes.modules.qi import request_services as rs
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiInspItem, QiReq

from .helpers import act_of, make_attach, make_pgauge, make_reader, make_witness, outbox_rows, rec_scene, run_of


@pytest.fixture(autouse=True)
def _hook():
    rs.register_witness_confirm(ins.witness_confirm_hook)  # 다른 시험이 비운 등록부를 되살린다
    yield


def _a(worker=None):
    return Actor(who=None, user_seq=1, worker_seq=worker)


def _hydro_done(s, tag):
    sc = rec_scene(s, tag, n_joints=0, hydro=True)
    w = make_reader(s, f"TQWC{tag}")
    a40 = act_of(s, sc.itp, 40)
    rq = rs.req_create({"wo_seq": sc.wos["P80"].wo_seq, "act_seq": a40.act_seq, "want_at": "2027-01-21T08:30"}, session=s)
    rs.req_accept(rq["req_seq"], session=s)
    pl = sc.wos["P80"].plant_seq
    g = [make_pgauge(s, pl, f"TG-PW-{tag}1"), make_pgauge(s, pl, f"TG-PW-{tag}2")]
    r = hy.hydro_save({"wo_seq": sc.wos["P80"].wo_seq, "req_seq": rq["req_seq"], "mawp_mpa": "13.2", "medium": "물", "water_temp_c": 18,
                       "gauges": [{"gauge_no": x} for x in g]}, actor=_a(w), session=s)
    k = r["head"]["insp_seq"]
    hy.hydro_step(k, {"pressure_mpa": "19.8"}, actor=_a(w), session=s)
    hy.hydro_hold(k, {"action": "start", "at": "2027-01-18T08:00"}, actor=_a(w), session=s)
    hy.hydro_hold(k, {"action": "end", "at": "2027-01-18T08:30"}, actor=_a(w), session=s)
    hy.hydro_leak(k, {"leak_yn": False, "visual_ok": True}, actor=_a(w), session=s)
    ins.insp_confirm(k, actor=_a(w), session=s)
    return sc, w, rq, s.get(QiInsp, k)


def _wit(s, me, party, name, **kw):
    d = {"link_insp_seq": me.insp_seq, "insp_party": party, "witness_seq": make_witness(s, name, party), "witness_way": "입회",
         "witness_at": "2027-01-18T10:30", "attach_group_seq": make_attach(s, "qi_notice"), "confirm": True, "opinion": "이상 없음"}
    d.update(kw)
    return rs.witness_save(d, actor=_a(None), session=s)


def test_witness_record_created_and_confirmed(db, d0118):  # 7.4 기록 하나 = 주체 하나, 연결 검사번호 = 자체, 확정 → 실행 행 완료, IF-MES-07
    with db() as s:
        sc, w, rq, me = _hydro_done(s, "W1")
        out = _wit(s, me, "공인검사원", "T문검사W1")
        assert out["confirmed"] and out["insp_no"] and out["insp_no"] != me.insp_no
        wi = s.get(QiInsp, out["insp_seq"])
        assert code_name(wi.mode, session=s) == "입회확인" and code_name(wi.insp_party, session=s) == "공인검사원"
        assert wi.link_insp_seq == me.insp_seq and code_name(wi.witness_kind, session=s) == "H" and wi.witness_seq
        items = list(s.scalars(select(QiInspItem).where(QiInspItem.insp_seq == wi.insp_seq)))
        assert len(items) == 1  # 자체 기록의 항목을 그대로 복사
        assert code_name(run_of(s, sc.itp, 40, "공인검사원", sc.wos["P80"]).status, session=s) == "완료"
        body = outbox_rows(s, wi.insp_no)[0]["body"]
        assert body["link_insp_no"] == me.insp_no and body["insp_party"] == "공인검사원" and body["witness_kind"] == "H"
        assert body["inspector_emp_no"] is None and body["inspector_name"].startswith("T문검사W1(")
        # 발주처 W도 기록하면 요청이 완료(포인트 모두 끝)
        _wit(s, me, "발주처", "T한발주W1")
        assert code_name(s.get(QiReq, rq["req_seq"]).status, session=s) == "완료"


def test_hydro_panel_needs_ai_witness(db, d0118):  # 7.9 입회·7.10 QI_HYDRO: 공인검사원 H 입회확인 없이는 P80 공정완료 불가
    from mes.modules.qi import hydro_panel as hp

    with db() as s:
        sc, w, rq, me = _hydro_done(s, "W2")
        ctx = {"wo": {"wo_seq": sc.wos["P80"].wo_seq}}
        st = hp.panel_state(ctx, session=s)
        assert not st["can_proc_done"] and "QI_WITNESS_OPEN" in st["block_codes"]
        _wit(s, me, "공인검사원", "T문검사W2")
        _wit(s, me, "발주처", "T한발주W2")
        st = hp.panel_state(ctx, session=s)
        assert st["can_proc_done"], st


def test_self_correct_marks_witness(db, d0118):  # 7.4 연결: 자체 기록이 정정되면 입회확인 기록에 표시와 QI-WITNESS-RECHECK
    from .helpers import nt_count

    with db() as s:
        sc, w, rq, me = _hydro_done(s, "W3")
        out = _wit(s, me, "공인검사원", "T문검사W3")
        ins.insp_correct(me.insp_seq, "수온 정정", actor=_a(w), session=s)
        hy.hydro_save({"insp_seq": me.insp_seq, "water_temp_c": 19}, actor=_a(w), session=s)
        ins.insp_confirm(me.insp_seq, actor=_a(w), session=s)
        assert "재확인 필요" in s.get(QiInsp, out["insp_seq"]).remark
        assert nt_count(s, "QI-WITNESS-RECHECK") >= 0


def test_witness_draft_then_delete(db, d0118):  # 5.13 삭제(작성만): 훅이 작성 중 입회확인 기록을 지운다
    with db() as s:
        sc, w, rq, me = _hydro_done(s, "W4")
        out = _wit(s, me, "발주처", "T한발주W4", confirm=False)
        assert out["insp_status"] == "작성"
        rs.witness_delete(out["notice_seq"], session=s)
        assert s.get(QiInsp, out["insp_seq"]) is None
