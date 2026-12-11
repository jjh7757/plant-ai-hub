"""05-02 ITP관리 화면 (5.10절): 조회조건 공장★, ☐ITP 없는 생산계획, [저장]으로 만들기, 활동 저장, 확정의 길 버튼, 권한(8.2절)·데이터 권한(8.3절)·422·409."""

from __future__ import annotations

import pytest

from plant_common.codes import code

from ..attach_help import own_attach
from ..md.helpers import grant_plants
from .helpers import act_of, make_attach, make_flow_plan, make_witness, plant_of_crew

P = "/api/v1/mes/qi/05-02"


@pytest.fixture()
def who(make_user, login_as, db):
    def _make(uid: str, groups):
        u = make_user(uid, list(groups))
        with db() as s:
            pl = plant_of_crew(s)
        grant_plants(db, u.worker_seq, rw=[pl])
        return login_as(uid), u

    return _make


def _plan(db, no):
    with db() as s:
        plan, wos = make_flow_plan(s, no)
        return plan.plan_seq, plan.plant_seq


def test_query_requires_plant_and_lists_missing(admin, db):  # 5.10 조회조건: 공장★, ☐ITP 없는 생산계획(작업지시가 있는데 ITP가 없는 것)
    plan_seq, plant = _plan(db, "T-QS2-001")
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422
    r = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant, "no_itp": True}})
    assert r.status_code == 200, r.text
    rows = r.json()["sheets"]["itps"]["rows"]
    assert any(x["plan_seq"] == plan_seq and x["itp_no"] is None for x in rows)


def test_save_creates_itp_and_opens(admin, db):  # 5.10 [신규(생산계획에서)] → ITP-{생산계획번호}, 템플릿(기본 ITPT-CWELD)
    plan_seq, plant = _plan(db, "T-QS2-002")
    r = admin.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-002", "_state": "A"}, "sheets": {}})
    assert r.status_code == 200, r.text
    q = admin.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": r.json()["key"]}).json()
    h = q["head"]
    assert h["itp_no"] == "ITP-T-QS2-002" and h["tpl_cd"] == "ITPT-CWELD" and h["status_nm"] == "작성"
    acts = q["sheets"]["acts"]["rows"]
    assert {a["sort_no"] for a in acts} >= {10, 60} and next(a for a in acts if a["sort_no"] == 60)["step_no"] == 20
    r = admin.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-002"}, "sheets": {}})
    assert r.status_code == 200  # 있는 ITP의 머리 저장
    bad = admin.post(f"{P}/save", json={"head": {"erp_plan_no": "NO-SUCH", "_state": "A"}, "sheets": {}})
    assert bad.status_code == 422


def test_flow_buttons_and_permissions(admin, db, who):  # 5.10 버튼, 8.2: 승인은 QI.ITP.APPROVE(작성자 아님), 검사원은 승인 못 함
    plan_seq, plant = _plan(db, "T-QS2-003")
    insp, _ = who("tqs2insp", ["INSPECTOR"])
    qa, _ = who("tqs2qa", ["QAMGR"])
    r = insp.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-003", "tpl_cd": "ITPT-CWELD", "_state": "A"}, "sheets": {}})
    assert r.status_code == 200, r.text
    key = {"plan_seq": plan_seq}
    assert insp.post(f"{P}/actions/submit", json={"key": key}).status_code == 200
    assert insp.post(f"{P}/actions/approve", json={"key": key}).status_code == 403
    # 검토 중에는 활동을 고칠 수 없다(409)
    with db() as s:
        from mes.modules.qi.itp_services import itp_of_plan

        a10 = act_of(s, itp_of_plan(plan_seq, s), 10).act_seq
    r = qa.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-003"},
                                    "sheets": {"acts": [{"_state": "U", "act_seq": a10, "sort_no": 10, "act_name": "바꿈",
                                                                "act_kind": code("5503", "서류검토"), "block_target": code("5504", "이 공정 시작")}]}})
    assert r.status_code == 409
    assert qa.post(f"{P}/actions/approve", json={"key": key}).status_code == 200
    with db() as s:
        wit = make_witness(s, "T화면공인", "공인검사원")
        g = make_attach(s, "qi_itp")
    r = qa.post(f"{P}/actions/ai_review", json={"key": key, "params": {"witness_seq": wit, "review_at": "2027-01-10", "note": "hold 지정"}})
    assert r.status_code == 422  # 서명본 없음(첨부파일관리 탭)
    own_attach(qa, g)  # 이 사람이 올린 묶음(올린 사람의 붙지 않은 묶음은 서명본으로도 읽히므로 위 확인 뒤에 맞춘다)
    r = qa.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-003", "attach_group_seq": g}, "sheets": {}})
    assert r.status_code == 200, r.text
    r = qa.post(f"{P}/actions/ai_review", json={"key": key, "params": {"witness_seq": wit, "review_at": "2027-01-10", "note": "hold 지정"}})
    assert r.status_code == 200, r.text
    h = qa.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert h["head"]["status_nm"] == "발주처승인대기"  # ITPT-CWELD 30번 발주처 A
    runs = h["sheets"]["runs"]["rows"]
    assert runs == []  # 확정 전에는 실행 행이 없다
    with db() as s:
        own = make_witness(s, "T화면발주", "발주처")
        g2 = make_attach(s, "qi_itp")
    own_attach(qa, g2)
    qa.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-003", "attach_group_seq": g2}, "sheets": {}})
    r = qa.post(f"{P}/actions/owner_approve", json={"key": key, "params": {"witness_seq": own, "approved_at": "2027-01-11"}})
    assert r.status_code == 200, r.text
    h = qa.post(f"{P}/query", json={"cond": {"plant_seq": plant}, "key": key}).json()
    assert h["head"]["status_nm"] == "확정" and h["sheets"]["runs"]["rows"] and h["sheets"]["revs"]["rows"][0]["rev_no"] == 0
    r = qa.post(f"{P}/actions/revise", json={"key": key, "params": {"reason": "시험 개정"}})
    assert r.status_code == 200 and qa.post(f"{P}/actions/revise", json={"key": key, "params": {"reason": "또"}}).status_code == 409
    assert qa.post(f"{P}/actions/print", json={"key": key}).json()["open_url"].endswith("/print")


def test_data_scope_on_other_plant(db, make_user, login_as, make_plant):  # 8.3: 공장 데이터 권한이 없으면 403
    plan_seq, plant = _plan(db, "T-QS2-004")
    u = make_user("tqs2far", ["QAMGR"])
    grant_plants(db, u.worker_seq, rw=[make_plant("TP1")])
    c = login_as("tqs2far")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": plant}}).status_code == 403
    assert c.post(f"{P}/save", json={"head": {"plan_seq": plan_seq, "erp_plan_no": "T-QS2-004", "_state": "A"}, "sheets": {}}).status_code == 403
