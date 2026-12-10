"""04-15 PWHT차지조회 화면(04 5.23절, 9.3절 weld_book_items의 pwht)."""

from __future__ import annotations

from datetime import datetime

from mes.modules.ht import charge_services as cs
from mes.modules.ht.models import HtCharge

from .helpers import fake_open, plan_charge, ready_for_judge, scene, screen_post, user_as

P = "04-15"


def _judged(db, monkeypatch, tag, rs, verdict="합격"):
    with db() as s:
        sc = scene(s, tag)
        ch = plan_charge(s, sc, tcs=2)
        fake_open(monkeypatch, {sc.ht.wo_seq: rs})
        ready_for_judge(s, sc, ch, by_user=7)
        cs.charge_judge(ch.charge_seq, verdict, by_user=8, session=s)
        return dict(plant_seq=sc.plant_seq, charge=ch.charge_seq, no=ch.charge_no, joints=[j.joint_no for j in sc.joints], furnace=sc.furnace,
                    item=sc.ht.item_seq, unit="T-HU-" + tag, pjt="T-PJT-" + tag)


def test_def(make_user, login_as):  # 5.23 버튼·조회조건·시트 열·아래 탭 [이음]
    c = user_as(make_user, login_as, "t_c15_a", ["WELDENG"])
    d = c.get(f"/api/v1/mes/ht/{P}/def").json()["def"]
    assert d["name"] == "PWHT차지조회" and [a["label"] for a in d["actions"]] == ["차트 보기"] and [j["label"] for j in d["jumps"]] == ["PWHT차지"]
    assert [f["label"] for f in d["cond"]] == ["공장", "장입일(부터)", "장입일(까지)", "상태", "프로젝트", "호기", "품목", "이음번호", "열처리로"]
    cols = [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["차지번호", "구분", "상태", "열처리로", "장입", "출로", "유지 최저(°C)", "유지 최고(°C)", "유지 시간(분)", "최대 승온(°C/h)",
                    "최대 냉각(°C/h)", "장입 품목 수", "작업지시번호", "판정", "검토한 사람", "판정일"]
    assert [t["label"] for t in d["tabs"]] == ["이음"]


def test_query_filters_and_joints(db, make_user, login_as, monkeypatch):  # 조회조건 거름, 시트 줄, 행을 고르면 [이음]
    a = _judged(db, monkeypatch, "Q1", 9601)
    b = _judged(db, monkeypatch, "Q2", 9602, "불합격")
    c = user_as(make_user, login_as, "t_c15_b", ["WELDENG"])
    cond = {"plant_seq": a["plant_seq"]}
    rows = screen_post(c, P, "query", {"cond": cond}).json()["sheets"]["charges"]["rows"]
    got = {r["charge_no"]: r for r in rows}
    assert {a["no"], b["no"]} <= set(got)
    r = got[a["no"]]
    assert r["status_nm"] == "합격" and r["judge_nm"] == "합격" and r["act_temp_min_c"] == 608 and r["act_hold_min"] == 180 and r["item_count"] == 1
    assert r["wo_nos"].startswith("THTHQ1") and r["judged_by_nm"] is not None
    def names(**kw):
        return [x["charge_no"] for x in screen_post(c, P, "query", {"cond": {**cond, **kw}}).json()["sheets"]["charges"]["rows"]]
    assert a["no"] in names(status=r["status"]) and b["no"] not in names(status=r["status"])
    assert names(joint_no=a["joints"][0]) == [a["no"]] and names(furnace_gauge_no=b["furnace"]) == [b["no"]]
    assert names(unit_no=b["unit"]) == [b["no"]] and names(pjt_no=a["pjt"]) == [a["no"]] and names(item_seq=a["item"]) and names(load_date_from="2030-01-01") == []
    j = screen_post(c, P, "query", {"cond": cond, "key": {"charge_seq": a["charge"]}, "from": "charges"}).json()["sheets"]["joints"]["rows"]
    assert [x["joint_no"] for x in j] == sorted(a["joints"]) and screen_post(c, P, "query", {"cond": cond, "key": {"charge_seq": b["charge"]}}).json()["sheets"]["joints"]["rows"] == []


def test_chart_action_jump_excel(db, make_user, login_as, monkeypatch):  # [차트 보기], Jump [PWHT차지], 엑셀
    a = _judged(db, monkeypatch, "Q3", 9603)
    c = user_as(make_user, login_as, "t_c15_c", ["WELDENG"])
    r = screen_post(c, P, "actions/chart", {"rows": [{"charge_seq": a["charge"]}]})
    assert r.status_code == 200 and r.json()["result"]["files"][0]["file_name"] == "chart.pdf" and "program_id=04-14" in r.json()["result"]["files"][0]["url"]
    assert screen_post(c, P, "actions/chart", {"rows": []}).status_code == 422
    j = screen_post(c, P, "jump/to_charge", {"rows": [{"charge_seq": a["charge"]}]}).json()
    assert j["program_id"] == "04-14" and j["cond"]["charge_no"] == a["no"]
    assert screen_post(c, P, "jump/to_charge", {"rows": []}).status_code == 422
    x = c.get(f"/api/v1/mes/ht/{P}/excel", params={"plant_seq": a["plant_seq"]})
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_no_chart_conflict_and_book_items(db, make_user, login_as, monkeypatch):  # 차트 없는 차지 409. 06 데이터북용 pwht 목록
    with db() as s:
        sc = scene(s, "Q4")
        ch = plan_charge(s, sc)
        seq, plant = ch.charge_seq, sc.plant_seq
    c = user_as(make_user, login_as, "t_c15_d", ["WELDENG"])
    assert screen_post(c, P, "actions/chart", {"rows": [{"charge_seq": seq}]}).status_code == 409
    a = _judged(db, monkeypatch, "Q5", 9604)
    with db() as s:
        items = cs.pwht_book_items(item_seq=a["item"], session=s)
        assert [i["charge_no"] for i in items] == [a["no"]] and items[0]["judge_name"] == "합격" and items[0]["chart_bundle"]
        assert cs.pwht_book_items(unit_no=a["unit"], session=s)[0]["charge_no"] == a["no"] and cs.pwht_book_items(session=s) == []
