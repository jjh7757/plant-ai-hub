"""04-14 PWHT차지 화면(04 5.22절, 7.14절, 8.1·8.2절)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.ht.models import HtCharge, HtChargeItem

from . import helpers as h
from .helpers import fake_open, plan_charge, ready_for_judge, scene, screen_post, user_as

P = "04-14"


def _head(sc, s_or_none=None, **kw):
    return {"_state": "A", "plant_seq": sc["plant_seq"], "ht_kind": sc["kind"], "plan_load_at": "2027-01-18T09:00:00",
            "furnace_gauge_no": sc["furnace"], "recorder_gauge_no": sc["recorder"], **kw}


def _mk(db, tag, **kw):
    with db() as s:
        sc = scene(s, tag, **kw)
        return dict(plant_seq=sc.plant_seq, kind=code("4515", "노내전체", session=s), furnace=sc.furnace, recorder=sc.recorder,
                    wo=sc.ht.erp_wo_no, wo_seq=sc.ht.wo_seq, cond={"plant_seq": sc.plant_seq})


def _new(c, sc, **kw):
    return screen_post(c, P, "save", {"head": _head(sc, **kw), "sheets": {"items": [{"_state": "A", "erp_wo_no": sc["wo"], "position": "대차 1"}],
                                                                        "tcs": [{"_state": "A", "tc_no": "TC1", "location": "쉘"}, {"_state": "A", "tc_no": "TC2", "location": "노즐"}]}})


def test_def_buttons_tabs_attach(make_user, login_as):  # 5.22 버튼·조회조건·머리·탭
    c = user_as(make_user, login_as, "t_c14_a", ["WELDENG"])
    d = c.get(f"/api/v1/mes/ht/{P}/def").json()["def"]
    assert d["name"] == "PWHT차지" and d["attach"] is True
    assert [a["label"] for a in d["actions"]] == ["목표 다시 계산", "차트 판독 저장", "판정", "부적합번호 연결", "취소"]
    assert [j["label"] for j in d["jumps"]] == ["PWHT차지조회"] and {"new", "query", "save", "delete"} <= set(d["buttons"])
    assert [f["name"] for f in d["cond"]][:3] == ["plant_seq", "charge_no", "status"]
    assert [t["label"] for t in d["tabs"]] == ["장입 목록", "목표 조건", "열전대", "차트 판독", "판정", "기록"]
    names = [f["name"] for f in d["head"]["fields"]]
    assert {"charge_no", "ht_kind", "plan_load_at", "furnace_gauge_no", "recorder_gauge_no", "procedure_ref", "status", "sec_grade"} <= set(names)


def test_create_query_update(db, make_user, login_as):  # 5.22 저장(계획): 차지번호 채번, 조회, 수정
    sc = _mk(db, "S1")
    c = user_as(make_user, login_as, "t_c14_b", ["WELDENG"])
    r = _new(c, sc)
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert "차지번호 HT-2027-" in r.json()["message"]
    q = screen_post(c, P, "query", {"cond": sc["cond"], "key": key}).json()
    head = q["head"]
    assert head["status_nm"] == "계획" and head["tgt_temp_min_c"] == 600 and head["tgt_hold_min"] == 150 and head["furnace_state"].startswith("유효")
    assert [i["erp_wo_no"] for i in q["sheets"]["items"]["rows"]] == [sc["wo"]] and len(q["sheets"]["tcs"]["rows"]) == 2
    assert q["sheets"]["combos"]["rows"][0]["joint_count"] == 2 and [x["event_nm"] for x in q["sheets"]["logs"]["rows"]] == ["계획"]
    q2 = screen_post(c, P, "query", {"cond": sc["cond"]}).json()  # key 없이: 조건에 맞는 첫 건
    assert q2["head"]["charge_seq"] == key["charge_seq"]
    head.update(procedure_ref="HT-PROC-2", _state="U")
    r = screen_post(c, P, "save", {"head": {k: v for k, v in head.items() if not k.endswith("_nm")}, "sheets": {}})
    assert r.status_code == 200, r.text
    assert screen_post(c, P, "query", {"cond": sc["cond"], "key": key}).json()["head"]["procedure_ref"] == "HT-PROC-2"
    stale = {**head, "updated_at": "2020-01-01T00:00:00"}
    assert screen_post(c, P, "save", {"head": {k: v for k, v in stale.items() if not k.endswith("_nm")}, "sheets": {}}).status_code == 409


def test_save_validation_and_conflicts(db, make_user, login_as):  # 422(필수·없는 작업지시) / 409(다른 열린 차지에 실림)
    sc = _mk(db, "S2")
    c = user_as(make_user, login_as, "t_c14_c", ["WELDENG"])
    r = screen_post(c, P, "save", {"head": _head(sc, furnace_gauge_no=""), "sheets": {}})
    assert r.status_code == 422 and any(e["field"] == "furnace_gauge_no" for e in r.json()["errors"])
    r = screen_post(c, P, "save", {"head": _head(sc), "sheets": {"items": [{"_state": "A", "erp_wo_no": "NOPE"}]}})
    assert r.status_code == 422 and r.json()["code"] == "no_such_wo"
    assert _new(c, sc).status_code == 200
    r = _new(c, sc)
    assert r.status_code == 409 and r.json()["code"] == "wo_in_other_charge"


def test_permissions(db, make_user, login_as):  # 8.1·8.2: QAMGR는 저장 못 함(HT.CHARGE.EDIT 없음), 화면 읽기 전용 그룹은 403, PRODCTL은 예외 RW
    sc = _mk(db, "S3")
    qa = user_as(make_user, login_as, "t_c14_d", ["QAMGR"])
    assert _new(qa, sc).status_code == 403
    viewer = user_as(make_user, login_as, "t_c14_e", ["VIEWER"])
    assert _new(viewer, sc).status_code == 403
    assert screen_post(viewer, P, "query", {"cond": sc["cond"]}).status_code in (200, 403)
    prod = user_as(make_user, login_as, "t_c14_f", ["PRODCTL"])  # 화면 예외 RW
    assert _new(prod, sc).status_code == 200


def test_actions_flow_and_judge(db, make_user, login_as, monkeypatch):  # 판독 저장·판정(권한·다른 사람)·취소·삭제
    sc = _mk(db, "S4")
    eng = user_as(make_user, login_as, "t_c14_h", ["WELDENG"])
    qa = user_as(make_user, login_as, "t_c14_i", ["QAMGR"])
    key = _new(eng, sc).json()["key"]
    assert screen_post(eng, P, "actions/recalc", {"key": key}).status_code == 200
    assert screen_post(eng, P, "actions/chart_commit", {"key": key}).status_code == 409  # 출로 전
    assert screen_post(eng, P, "actions/judge", {"key": key, "params": {"judge": "합격"}}).status_code == 409
    fake_open(monkeypatch, {sc["wo_seq"]: 9501})
    with db() as s:
        ch = s.get(HtCharge, key["charge_seq"])
        h.run_through(s, ch)
        h.chart_file(s, ch)
    r = screen_post(eng, P, "query", {"cond": sc["cond"], "key": key}).json()
    hd = {k: v for k, v in r["head"].items() if not k.endswith("_nm") and k != "attach_group_seq"}
    hd.update(hold_start_at="2027-01-18T15:20:00", hold_end_at="2027-01-18T18:20:00", act_heat_rate_max=85, act_cool_rate_max=95, _state="U")
    tcs = [{**{k: v for k, v in t.items() if not k.endswith("_nm")}, "hold_min_c": 608, "hold_max_c": 631, "_state": "U"} for t in r["sheets"]["tcs"]["rows"]]
    assert screen_post(eng, P, "save", {"head": hd, "sheets": {"tcs": tcs}}).status_code == 200
    r = screen_post(eng, P, "actions/chart_commit", {"key": key})
    assert r.status_code == 200 and r.json()["result"]["auto_ok"] is True, r.text
    assert screen_post(eng, P, "actions/judge", {"key": key, "params": {"judge": "합격"}}).status_code == 403  # 판독을 넣은 사람
    d = eng.get(f"/api/v1/mes/ht/{P}/def").json()["def"]
    assert "판정" in [a["label"] for a in d["actions"]]
    assert screen_post(qa, P, "actions/chart_commit", {"key": key}).status_code == 403  # QAMGR엔 HT.CHARGE.EDIT 없음
    r = screen_post(qa, P, "actions/judge", {"key": key, "params": {"judge": "합격", "judge_note": "ok"}})
    assert r.status_code == 200, r.text
    q = screen_post(eng, P, "query", {"cond": sc["cond"], "key": key}).json()["head"]
    assert q["status_nm"] == "합격" and q["judge_nm"] == "합격" and q["judged_by_nm"] and q["chart_by_nm"]
    assert screen_post(eng, P, "save", {"head": hd, "sheets": {}}).status_code == 409  # 판정 뒤 수정 금지
    assert screen_post(eng, P, "delete", {"key": key}).status_code == 409


def test_cancel_delete_and_validation(db, make_user, login_as):  # [취소] 사유 필수, 삭제(계획만)
    sc = _mk(db, "S5")
    c = user_as(make_user, login_as, "t_c14_j", ["WELDENG"])
    key = _new(c, sc).json()["key"]
    assert screen_post(c, P, "actions/cancel", {"key": key, "params": {}}).status_code == 422
    r = screen_post(c, P, "actions/cancel", {"key": key, "params": {"reason": "일정 변경"}})
    assert r.status_code == 200 and "취소" in r.json()["message"]
    assert screen_post(c, P, "delete", {"key": key}).status_code == 409
    key2 = _new(c, sc).json()["key"]
    assert screen_post(c, P, "delete", {"key": key2}).status_code == 200
    assert screen_post(c, P, "actions/recalc", {"key": key2}).status_code == 404


def test_jump_to_list_and_link_ncr(db, make_user, login_as, monkeypatch):  # Jump [PWHT차지조회], 불합격 뒤 부적합번호 연결
    sc = _mk(db, "S6")
    c = user_as(make_user, login_as, "t_c14_k", ["WELDENG"])
    key = _new(c, sc).json()["key"]
    r = screen_post(c, P, "jump/to_list", {"rows": [{"plant_seq": sc["plant_seq"], "furnace_gauge_no": sc["furnace"]}]})
    assert r.status_code == 200 and r.json()["program_id"] == "04-15" and r.json()["cond"]["plant_seq"] == sc["plant_seq"]
    assert screen_post(c, P, "actions/link_ncr", {"key": key, "params": {"ncr_no": "NCR-2027-0001"}}).status_code == 409  # 불합격 아님
