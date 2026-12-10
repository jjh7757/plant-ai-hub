"""POP 용접 API(04 9.2절 `/api/v1/pop/wd/…`, 5.1~5.5절, 8.4절): 패널·이음 카드·스캔·취부·패스·완료·보수 준비, 기능 권한, 막힘 알림 남김."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code_name

from mes.modules.nc import services as nc_s
from mes.modules.nt.models import NtItem, NtRule
from mes.modules.wd import services as wd
from mes.modules.wd.models import WdJoint, WdWeldPass

from ..conftest import POP_PIN
from ..pp.helpers import at, freeze, pctx, save, setup_wo
from .helpers import add_wpq, fake_inputs, fitup_body, insp_item_seq, make_welder, pass_body, start_weld_result, weld_env, weld_scene  # noqa: F401

B = "/api/v1/pop/wd"


@pytest.fixture()
def sc(db, pop_worker, weld_env, monkeypatch):
    s = weld_scene(db, pop_worker, "Q1", n_joints=3)
    s.result = start_weld_result(db, s)
    fake_inputs(monkeypatch)
    return s


def test_login_required(pop_terminal):  # 01 7.5: POP 세션이 없으면 401
    c = pop_terminal()
    assert c.get(f"{B}/panel?wo=1").status_code == 401
    assert c.post(f"{B}/passes", json={}).status_code == 401


def test_panel_card_and_scan(db, sc, pop_login):  # 5.1 머리 줄·이음 목록(거르기)·고른 이음·용접사 줄, 9.2 scan
    c = pop_login(sc.emp)
    r = c.get(f"{B}/panel", params={"wo": sc.wo})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["head"]["erp_wo_no"] == "TWPQ10001" and d["head"]["weldmap"]["status_name"] == "확정" and d["head"]["progress"]["total"] == 3
    assert [j["next_action"] for j in d["joints"]] == ["취부", "취부", "취부"] and d["filter"] == "할 일"
    assert d["welders"][0]["stamp_no"] == "W-PQ1" and d["welders"][0]["quals"][0]["state_name"] == "유효"
    assert d["state"]["can_save"] is True and d["open_result"]["result_seq"] == sc.result
    d = c.get(f"{B}/panel", params={"wo": sc.wo, "joint": sc.joints[0], "filter": "모두"}).json()
    card = d["selected"]
    assert card["joint"]["joint_no"] == sc.joint_nos[0] and card["wps"]["combo_no"] == 1 and card["wps"]["filler_class"] == "ER70S-2"
    assert card["buttons"]["fitup"]["enabled"] is True and card["buttons"]["pass_start"]["enabled"] is False
    assert card["nde"][0]["insp_item_cd"] == "RT"
    assert c.get(f"{B}/joints/{sc.joints[1]}", params={"wo": sc.wo}).json()["joint"]["joint_seq"] == sc.joints[1]
    s1 = c.get(f"{B}/scan", params={"code": sc.joint_nos[2], "wo": sc.wo}).json()
    assert s1 == {"kind": "이음", "joint_seq": sc.joints[2], "joint_no": sc.joint_nos[2]}
    assert c.get(f"{B}/scan", params={"code": "2", "wo": sc.wo}).json()["joint_seq"] == sc.joints[1]  # 끝 세 자리
    with db() as s:
        from mes.modules.mt.models import MtPiece

        pno = s.get(MtPiece, sc.pieces[0][0]).piece_no
    p = c.get(f"{B}/scan", params={"code": pno, "wo": sc.wo}).json()
    assert p["kind"] == "피스" and p["p_no"] == "1" and p["inputted"] is False
    assert c.get(f"{B}/wps-view", params={"joint": sc.joints[0], "wo": sc.wo}).json()["mode"] in ("화면보기", "내려받기")


def test_fitup_pass_complete_api(db, sc, pop_login):  # 5.2~5.4 저장, 패스 줄 [정정]
    c = pop_login(sc.emp)
    r = c.post(f"{B}/fitups", json=fitup_body(sc, confirm_input=False))
    assert r.status_code == 409 and r.json()["code"] == "confirm_required" and r.json()["detail"]["kind"] == "base_input"
    r = c.post(f"{B}/fitups", json=fitup_body(sc))
    assert r.status_code == 200, r.text
    assert r.json()["joint_status_name"] == "취부"
    chk = c.post(f"{B}/passes/check", json=pass_body(sc)).json()
    assert chk["ok"] is True and len(chk["lines"]) == 7
    r = c.post(f"{B}/passes", json=pass_body(sc))
    assert r.status_code == 200, r.text
    ps = r.json()["pass_seq"]
    r = c.post(f"{B}/passes/{ps}/edit", json={"reason": "측정값 정정", "preheat_c": 20})
    assert r.status_code == 200 and r.json()["changes"][0]["after"] == 20
    assert c.post(f"{B}/passes/{ps}/end").json()["status_name"] == "완료"
    q = c.post(f"{B}/passes", json=pass_body(sc, layer="캡")).json()
    assert c.post(f"{B}/passes/{q['pass_seq']}/cancel").json()["status_name"] == "취소"
    q = c.post(f"{B}/passes", json=pass_body(sc, layer="캡")).json()
    c.post(f"{B}/passes/{q['pass_seq']}/end")
    r = c.post(f"{B}/welds/{q['weld_seq']}/complete", json={"wo_seq": sc.wo, "vt_judge": "합격", "stamp_marked": True,
                                                            "vt_checks": ["비드 외관", "언더컷"]})
    assert r.status_code == 200, r.text
    assert r.json()["joint_status_name"] == "검사대기" and r.json()["nde"][0]["insp_item_cd"] == "RT"
    d = c.get(f"{B}/panel", params={"wo": sc.wo, "filter": "용접완료"}).json()
    assert [j["joint_no"] for j in d["joints"]] == [sc.joint_nos[0]] and d["joints"][0]["next_action"] == "검사 대기"


def test_block_keeps_notice(db, sc, pop_login, pop_worker, make_user):  # 7.9: 막힘은 저장하지 않고 WD-WELD-BLOCKED는 남는다(POP keep_writes)
    make_user("tpw_weldeng", groups=["WELDENG"], plant="P1")
    c = pop_login(sc.emp)
    c.post(f"{B}/fitups", json=fitup_body(sc))
    r = c.post(f"{B}/passes", json=pass_body(sc, position="4G"))
    assert r.status_code == 409 and r.json()["code"] == "WD_QUAL_RANGE" and r.json()["detail"]["lines"]
    with db() as s:
        rule = s.scalars(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-WELD-BLOCKED")).one()
        it = s.scalars(select(NtItem).where(NtItem.rule_seq == rule)).first()
        assert it is not None and sc.joint_nos[0] in it.message
        assert s.scalars(select(WdWeldPass)).all() == [] or all(code_name(p.status) != "진행" for p in s.scalars(select(WdWeldPass)))
    r = c.post(f"{B}/passes", json=pass_body(sc, 1))
    assert r.status_code == 409 and r.json()["code"] == "WD_FITUP_MISSING"


def test_no_open_result(db, pop_worker, weld_env, pop_login):  # 7.9 1: 열린 실적 없음 → 409 no_open_result(03의 코드)
    sc = weld_scene(db, pop_worker, "Q2", n_joints=1)
    c = pop_login(sc.emp)
    r = c.post(f"{B}/fitups", json=fitup_body(sc))
    assert r.status_code == 409 and r.json()["code"] == "no_open_result"
    assert c.get(f"{B}/panel", params={"wo": sc.wo}).json()["open_result"] is None


def test_repair_prep_api(db, sc, pop_login, pop_worker, monkeypatch):  # 5.5 P04-05: 기능 WD.REPAIR.PREP, 반장 확인 토큰, 확인한 사람 ≠ 제거한 사람
    c = pop_login(sc.emp)
    c.post(f"{B}/fitups", json=fitup_body(sc))
    q = c.post(f"{B}/passes", json=pass_body(sc, layer="캡", interpass_c=100)).json()
    c.post(f"{B}/passes/{q['pass_seq']}/end")
    c.post(f"{B}/welds/{q['weld_seq']}/complete", json={"wo_seq": sc.wo, "vt_judge": "합격"})
    with db() as s:
        wd.joint_set_inspected(sc.joints[0], {"insp_seq": 5, "insp_no": "QI-T-Q1", "insp_item_seq": insp_item_seq(s, "RT")}, "불합격", session=s)
    freeze(at(10))
    save(db, "종료", pctx(sc.worker), {"result_seq": sc.result})
    rw = setup_wo(db, "TWPQ10002", plan_seq=sc.plan, work_kind="재작업", orig_wo_seq=sc.wo, step_no=None, rework_step=1)[0]
    with db() as s:
        rep = wd.joint_start_repair(sc.joints[0], 31, "NCR-T-Q1", rw, session=s)["repair_seq"]
    f1 = pop_worker("TPQ-F1", groups=("FOREMAN",), name="반장1")
    pop_worker("TPQ-F2", groups=("FOREMAN",), name="반장2")
    start_weld_result(db, sc, wo_seq=rw, h=10, m=30, workers=[{"worker_seq": sc.worker, "role": "용접사"}, {"worker_seq": f1, "role": "작업자"}])
    monkeypatch.setattr(nc_s, "ncr_repair_allowed", lambda ncr_seq, *, session=None: {"ok": True, "message": "", "ncr_no": "NCR-T-Q1"})
    d = c.get(f"{B}/panel", params={"wo": rw, "filter": "모두"}).json()
    assert d["head"]["is_rework"] and d["joints"][0]["status_text"] == "보수 대기 R1" and d["joints"][0]["next_action"] == "보수 준비"
    g = c.get(f"{B}/repairs/{rep}").json()
    assert g["repair_rev"] == 1 and g["ncr"]["ok"] is True and g["foreman_ref"] == f"repair:{rep}" and g["wps"]["combo_no"] == 1
    from mes.modules.wo.models import WoWorkorder

    with db() as s:  # 다른 작업반에 배분된 작업지시·보수는 조회도 403(03 POP 실적 API와 같은 범위)
        crew0 = s.get(WoWorkorder, rw).crew_seq
        s.get(WoWorkorder, rw).crew_seq = None
    assert c.get(f"{B}/repairs/{rep}", params={"wo": rw}).status_code == 403
    assert c.get(f"{B}/panel", params={"wo": rw}).status_code == 403
    assert c.get(f"{B}/joints/{sc.joints[0]}", params={"wo": rw}).status_code == 403
    assert c.get(f"{B}/repairs/{rep}", params={"wo": sc.wo}).status_code == 404  # 다른 작업지시의 보수
    with db() as s:
        s.get(WoWorkorder, rw).crew_seq = crew0
    body = {"wo_seq": rw, "exc_method": "그라인딩", "exc_check": "PT", "exc_judge": "합격"}
    r = c.post(f"{B}/repairs/{rep}/excavation", json=body)
    assert r.status_code == 403 and r.json()["code"] == "forbidden"  # 작업자(WORKER)는 기능 없음
    f = pop_login("TPQ-F1", client=None)
    r = f.post(f"{B}/repairs/{rep}/excavation", json=body)
    assert r.status_code == 403 and r.json()["code"] == "need_foreman"
    tok = f.post("/api/v1/pop/auth/foreman-confirm", json={"emp_no": "TPQ-F2", "pin": POP_PIN, "func_cd": "WD.REPAIR.PREP",
                                                           "ref": f"repair:{rep}"}).json()
    assert tok["ok"], tok
    r = f.post(f"{B}/repairs/{rep}/excavation", json={**body, "confirm_token": tok["confirm_token"]})
    assert r.status_code == 200, r.text
    assert r.json()["prepared"] is True
    with db() as s:
        assert code_name(s.get(WdJoint, sc.joints[0]).status) == "보수"
    d = c.get(f"{B}/panel", params={"wo": rw, "joint": sc.joints[0], "filter": "모두"}).json()
    assert d["selected"]["buttons"]["pass_start"]["enabled"] is True and d["head"]["progress"]["label"] == "보수 이음"
