"""05 소유·범위 검토(2026-12-10) 지적의 재현·고침 시험: S6(검사 기록 화면의 쓰기 공장·등급), S4(05-04 통지·포인트 키 소속, 처리 입구의 공장),
M3(05-02 ITP 등급), L2(요청번호의 공장). 정상 요청은 그대로 통과해야 한다."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Forbidden

from mes.modules.qi import point_services as ps
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp, QiItpPointRun

from ..md.helpers import grant_plants
from .helpers import flow_acts, item_seq, make_flow_itp, make_flow_plan, make_reader, rec_scene

P6, P4, P2 = "/api/v1/mes/qi/05-06", "/api/v1/mes/qi/05-04", "/api/v1/mes/qi/05-02"


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def _head(wo_no, w, **kw):
    h = {"wo_no": wo_no, "insp_date": "2027-01-18", "insp_form": code("5512", "공정검사"), "mode": code("5511", "순회"), "stage": code("5510", "중물"),
         "insp_party": code("6032", "자체"), "inspector_seq": w, "act_no": 20, "_state": "A"}
    h.update(kw)
    return h


def _draft(admin, db, tag):
    with db() as s:
        sc = rec_scene(s, tag, n_joints=0)
        plant, wo_no, w, vt = sc.wos["P50"].plant_seq, sc.wos["P50"].erp_wo_no, make_reader(s, f"TQSE{tag}"), item_seq(s, "VT")
    body = {"head": _head(wo_no, w), "sheets": {"items": [{"_state": "A", "insp_item_seq": vt, "item_judge": code("6034", "합격")}]}}
    r = admin.post(f"{P6}/save", json=body)
    assert r.status_code == 200, r.text
    return plant, wo_no, w, vt, r.json()["key"], body


# ---------------------------------------------------------------- S6


def test_s6_write_plant_for_existing_record(d0118, admin, db, make_user, login_as):
    plant, wo_no, w, vt, key, body = _draft(admin, db, "S1")
    ro = make_user("tqse61", ["INSPECTOR", "QAMGR"])
    grant_plants(db, ro.worker_seq, r=[plant])  # 읽기만
    c = login_as("tqse61")
    assert c.post(f"{P6}/query", json={"cond": {"plant_seq": plant}, "key": key}).status_code == 200  # 읽기는 된다
    edit = {"head": {**body["head"], "insp_seq": key["insp_seq"], "_state": "U"}, "sheets": {}}
    assert c.post(f"{P6}/save", json=edit).status_code == 403
    assert c.post(f"{P6}/actions/confirm", json={"key": key}).status_code == 403
    assert c.post(f"{P6}/delete", json={"key": key}).status_code == 403
    assert admin.post(f"{P6}/actions/confirm", json={"key": key}).status_code == 200
    assert c.post(f"{P6}/actions/correct", json={"key": key, "params": {"reason": "x"}}).status_code == 403
    assert c.post(f"{P6}/actions/cancel", json={"key": key, "params": {"reason": "x"}}).status_code == 403
    with db() as s:
        assert code_name(s.get(QiInsp, key["insp_seq"]).status, session=s) == "확정"
    rw = make_user("tqse62", ["INSPECTOR", "QAMGR"])  # 쓰기 범위가 있으면 정상
    grant_plants(db, rw.worker_seq, rw=[plant])
    c2 = login_as("tqse62")
    assert c2.post(f"{P6}/actions/correct", json={"key": key, "params": {"reason": "x"}}).status_code == 200
    assert c2.post(f"{P6}/actions/correct_confirm", json={"key": key}).status_code == 200
    assert c2.post(f"{P6}/actions/cancel", json={"key": key, "params": {"reason": "x"}}).status_code == 200


def test_s6_grade_ceiling_blocks_open_and_process(d0118, admin, db, make_user, login_as):
    from mes.modules.sy.seed.s120_groups import add_data_auth

    plant, wo_no, w, vt, key, body = _draft(admin, db, "S2")
    with db() as s:
        s.get(QiInsp, key["insp_seq"]).sec_grade = code("1511", "대외비", session=s)
    u = make_user("tqse63", ["INSPECTOR", "QAMGR"])
    grant_plants(db, u.worker_seq, rw=[plant])
    with db() as s:
        add_data_auth(s, "등급", worker_seq=u.worker_seq, max_grade="사내")
    c = login_as("tqse63")
    assert c.post(f"{P6}/query", json={"cond": {"plant_seq": plant}, "key": key}).status_code == 403
    assert c.post(f"{P6}/actions/confirm", json={"key": key}).status_code == 403
    assert c.post(f"{P6}/actions/report", json={"key": key}).status_code == 403
    assert admin.post(f"{P6}/actions/confirm", json={"key": key}).status_code == 200


def test_l2_req_no_other_plant(d0118, admin, db, make_plant):
    from mes.modules.qi import request_services as rs
    from mes.modules.qi.models import QiReq

    with db() as s:
        sc = rec_scene(s, "S3", n_joints=0)
        from .helpers import act_of

        rq = rs.req_create({"wo_seq": sc.wos["P50"].wo_seq, "act_seq": act_of(s, sc.itp, 20).act_seq, "want_at": "2027-01-21T08:30"}, session=s)
        s.get(QiReq, rq["req_seq"]).plant_seq = make_plant("TPOTHER")
        req_no = s.get(QiReq, rq["req_seq"]).req_no
        wo_no, w = sc.wos["P50"].erp_wo_no, make_reader(s, "TQSES3")
    r = admin.post(f"{P6}/save", json={"head": _head(wo_no, w, req_no=req_no), "sheets": {}})
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------- S4


def _notices(admin, db, no):
    with db() as s:
        plan, wos = make_flow_plan(s, no)
        make_flow_itp(s, plan, flow_acts(s, a30=("다음 공정 시작", "H", "W", "W")), tpl_cd=f"TT-{no[-3:]}")
        plant, wo_no = plan.plant_seq, wos["P70"].erp_wo_no
    r = admin.post(f"{P4}/actions/new_req", json={"params": {"wo_no": wo_no, "act_no": 30, "want_at": "2027-01-25 08:30"}})
    assert r.status_code == 200, r.text
    req = r.json()["result"]
    assert admin.post(f"{P4}/actions/accept", json={"rows": [{"req_seq": req["req_seq"]}]}).status_code == 200
    q = admin.post(f"{P4}/query", json={"cond": {"plant_seq": plant}, "key": {"req_seq": req["req_seq"]}, "from": "reqs"}).json()
    return plant, q["sheets"]["notices"]["rows"]


def test_s4_notice_and_run_must_belong_together(d0118, admin, db):
    plant, ns = _notices(admin, db, "T-QSE-001")
    a, b = ns[0], ns[1]
    mixed = {"notice_seq": a["notice_seq"], "run_seq": b["run_seq"]}
    assert admin.post(f"{P4}/actions/waive", json={"key": mixed, "params": {"reason": "x"}}).status_code == 403
    assert admin.post(f"{P4}/actions/exempt", json={"key": mixed, "params": {"reason": "x"}}).status_code == 403
    assert admin.post(f"{P4}/query", json={"cond": {"plant_seq": plant}, "key": mixed, "from": "notices"}).status_code == 403
    ok = {"notice_seq": a["notice_seq"], "run_seq": a["run_seq"]}
    assert admin.post(f"{P4}/query", json={"cond": {"plant_seq": plant}, "key": ok, "from": "notices"}).status_code == 200
    with db() as s:  # 둘 다 안 끝났다
        assert code_name(s.get(QiItpPointRun, b["run_seq"]).status, session=s) not in ("포기", "면제")


def test_s4_point_waive_exempt_check_actor_plant(d0118, admin, db, make_user):
    plant, ns = _notices(admin, db, "T-QSE-002")
    u = make_user("tqse41", ["QAMGR"])
    grant_plants(db, u.worker_seq, r=[plant])  # 쓰기 범위 없음
    a = Actor(who=u.worker_seq, user_seq=u.user_seq, worker_seq=u.worker_seq)
    with db() as s:
        with pytest.raises(Forbidden):
            ps.point_waive(ns[0]["run_seq"], "x", actor=a, session=s)
        with pytest.raises(Forbidden):
            ps.point_exempt(ns[0]["run_seq"], "x", None, actor=a, session=s)


# ---------------------------------------------------------------- M3


def test_m3_itp_screen_grade_ceiling(d0118, admin, db, make_user, login_as):
    from mes.modules.sy.seed.s120_groups import add_data_auth

    with db() as s:
        plan, wos = make_flow_plan(s, "T-QSE-0M3")
        plan.sec_grade = code("1511", "대외비", session=s)
        itp = make_flow_itp(s, plan, flow_acts(s), tpl_cd="TT-QM3", confirm=False)
        plant, plan_seq = plan.plant_seq, plan.plan_seq
    hi = make_user("tqse21", ["QAMGR"])
    lo = make_user("tqse22", ["QAMGR"])
    for u in (hi, lo):
        grant_plants(db, u.worker_seq, rw=[plant])
    with db() as s:
        add_data_auth(s, "등급", worker_seq=lo.worker_seq, max_grade="사내")
    key = {"plan_seq": plan_seq}
    cl = login_as("tqse22")
    assert cl.post(f"{P2}/query", json={"cond": {"plant_seq": plant}, "key": key}).status_code == 403
    assert cl.post(f"{P2}/actions/submit", json={"key": key}).status_code == 403
    assert login_as("tqse21").post(f"{P2}/query", json={"cond": {"plant_seq": plant}, "key": key}).status_code == 200
