"""04-11 이음현황조회 화면 (MES 04 5.19절): 작업지시별 요약, 이음 행, 조회조건, 무효 제외, 공장 데이터 권한, Jump."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.wd import weldmap_services as wm
from mes.modules.wd.models import WdJoint, WdJointType, WdRepair

from ..wo.helpers import p1
from .helpers import make_pass, make_tag, make_weld_scene, make_welder

BASE = "/api/v1/mes/wd/04-11"


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s11_edit", groups=["WELDENG"], plant="P1"), "view": make_user("s11_view", groups=["VIEWER"], plant="P1"),
            "none": make_user("s11_none", plant="P1")}


@pytest.fixture()
def scene(db):
    """작업지시 A(이음 5: 미착수·취부·검사대기·합격·불합격(보수 대기 R1), 무효 1)와 B(이음 2, 취부 1)."""
    with db() as s:
        a, b = make_weld_scene(s, "A"), make_weld_scene(s, "B")
        assert a.plant_seq == p1(s).plant_seq
        jt = s.scalars(select(WdJointType).where(WdJointType.jt_abbr == "CW")).one().jt_seq
        mk = lambda sc, n: wm.joint_add(wm.weldmap_get(wo_seq=sc.wo.wo_seq, session=s).map_seq, {"jt_seq": jt, "wps_seq": sc.wps.wps.wps_seq, "location": f"L{n}",  # noqa: E731
                                                                                                  "weld_position": "5G", "thk_mm": "4"}, None)
        ma, mb = wm.weldmap_create(a.wo.wo_seq, None), wm.weldmap_create(b.wo.wo_seq, None)
        ja = [mk(a, n) for n in range(6)]
        jb = [mk(b, n) for n in range(2)]
        st = lambda j, name: setattr(j, "status", code("4504", name, session=s))  # noqa: E731
        st(ja[1], "취부"), st(ja[2], "검사대기"), st(ja[3], "합격"), st(ja[4], "불합격"), st(jb[1], "취부")
        ja[4].repair_rev = 1
        rep = WdRepair(joint_seq=ja[4].joint_seq, repair_rev=1, ncr_no="NCR-S11", rework_wo_seq=0, repair_wps_rev_seq=ja[4].wps_rev_seq, repair_combo_seq=0,
                       status=code("4510", "대기", session=s), opened_at=datetime(2027, 1, 18, 9))
        s.add(rep)
        s.flush()
        ja[4].repair_seq = rep.repair_seq
        wm.joint_void(ja[5].joint_seq, "잘못 등록", None)
        w = make_welder(s, 90001, "W-91")
        tag = make_tag(s, a.item.item_seq, "TMI-S11-LOT", heat_no="H11")
        tag.lot_no = "LOT-S11"
        make_pass(s, ja[1], welder_seq=w.welder_seq, tag_seq=tag.tag_seq, preheat_c=50, interpass_c=180, start_at=datetime(2027, 1, 18, 9))
        ja[3].pwht_req = True
        return {"plant": a.plant_seq, "wo_a": a.wo.erp_wo_no, "wo_b": b.wo.erp_wo_no, "wo_a_seq": a.wo.wo_seq, "welder": w.welder_seq,
                "no_a": [j.joint_no for j in ja], "no_b": [j.joint_no for j in jb]}


def q(c, sc, key=None, frm=None, **cond):
    body = {"cond": {"plant_seq": sc["plant"], **cond}}
    if key:
        body["key"], body["from"] = key, frm
    r = c.post(f"{BASE}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def test_definition(login_as, users):  # 5.19 조회조건·시트 열·Jump
    d = login_as("s11_edit").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "이음현황조회" and d["kind"] == "조회" and d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["required"]
    assert [f["label"] for f in d["cond"]] == ["공장", "프로젝트", "호기", "품목", "작업지시번호", "이음번호", "이음 상태", "용접사", "WPS", "용접일(부터)", "용접일(까지)",
                                              "보수 있는 이음만", "PWHT 요구 미완료만"]
    sh = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert sh["wos"] == ["작업지시번호", "품명", "이음 수", "미착수", "취부", "용접", "검사대기", "합격", "불합격", "보수", "보수 차수 열린 수", "용접 진척(%)"]
    assert sh["joints"][:3] == ["이음번호", "상태", "차수"] and {"검사 요구와 결과", "PWHT 차지", "부적합번호", "재료 Lot", "용접사"} <= set(sh["joints"])
    assert [j["target"] for j in d["jumps"] if j["id"] in ("to_print", "to_weldmap")] == ["04-18", "04-10"]
    assert login_as("s11_none").get(f"{BASE}/def").status_code == 403


def test_summary_rows_exclude_void(login_as, users, scene):  # 5.19 위 시트: 이음 수·상태별 수(무효 제외)·열린 보수 수·용접 진척
    c = login_as("s11_view")
    rows = {r["erp_wo_no"]: r for r in q(c, scene)["wos"]["rows"] if r["erp_wo_no"] in (scene["wo_a"], scene["wo_b"])}
    a, b = rows[scene["wo_a"]], rows[scene["wo_b"]]
    assert (a["joint_cnt"], a["cnt_not_started"], a["cnt_fitup"], a["cnt_wait_insp"], a["cnt_pass"], a["cnt_fail"], a["repair_open"]) == (5, 1, 1, 1, 1, 1, 1)
    assert a["progress_pct"] == "60" and a["item_name"]  # 5개 중 검사대기·합격·불합격 셋이 용접을 마쳤다
    assert (b["joint_cnt"], b["cnt_not_started"], b["cnt_fitup"], b["progress_pct"]) == (2, 1, 1, "0")


def test_joint_rows(login_as, users, scene):  # 5.19 아래 시트: 이음번호·상태("보수 대기 R1")·용접사 스탬프·재료 Lot·검사 요구와 결과·부적합번호
    c = login_as("s11_view")
    rows = {r["joint_no"]: r for r in q(c, scene, erp_wo_no=scene["wo_a"])["joints"]["rows"]}
    assert set(rows) == set(scene["no_a"][:5])  # 무효 이음은 뺀다
    assert rows[scene["no_a"][4]]["status_text"] == "보수 대기 R1" and rows[scene["no_a"][4]]["ncr_no"] == "NCR-S11" and rows[scene["no_a"][4]]["repair_rev"] == 1
    r1 = rows[scene["no_a"][1]]
    assert (r1["welders_text"], r1["lots_text"], r1["preheat_text"], r1["interpass_text"], r1["jt_abbr"], r1["wps_text"]) == ("W-91", "LOT-S11", "50~50", "180~180", "CW", "WPS-TWM-A Rev.1")
    assert rows[scene["no_a"][0]]["nde_text"] == "RT 100% 대기" and rows[scene["no_a"][0]]["status_text"] == "미착수"


def test_select_query_returns_only_that_work_order(login_as, users, scene):  # 위 시트의 행을 고르면 그 작업지시의 이음만(아래 시트만 응답)
    c = login_as("s11_view")
    sh = q(c, scene, key={"wo_seq": scene["wo_a_seq"]}, frm="wos")
    assert set(sh) == {"joints"} and {r["joint_no"] for r in sh["joints"]["rows"]} == set(scene["no_a"][:5])


def test_conditions(login_as, users, scene):  # 5.19 조회조건: 프로젝트·호기·품목·작업지시번호·이음번호·이음 상태(여럿)·용접사·WPS·용접일·보수·PWHT
    c = login_as("s11_view")
    nos = lambda **cond: sorted(r["joint_no"] for r in q(c, scene, **cond)["joints"]["rows"] if r["joint_no"].startswith(("TWA-", "TWB-")))  # noqa: E731
    assert len(nos()) == 7 and len(nos(pjt_no="T-PJT-B")) == 2 and nos(unit_no="T-U-A") == sorted(scene["no_a"][:5]) and nos(pjt_no="NO") == []
    assert nos(joint_no="TWB-CW-001") == [scene["no_b"][0]] and nos(erp_wo_no="TWMB") == sorted(scene["no_b"])
    assert nos(statuses=f'{code("4504", "합격")},{code("4504", "불합격")}') == sorted(scene["no_a"][3:5])
    assert nos(statuses=code("4504", "취부")) == sorted([scene["no_a"][1], scene["no_b"][1]])
    assert nos(welder_seq=scene["welder"]) == [scene["no_a"][1]] and nos(wps_no="WPS-TWM-B") == sorted(scene["no_b"])
    assert nos(weld_from="2027-01-18", weld_to="2027-01-18") == [scene["no_a"][1]] and nos(weld_from="2027-01-19") == [] and nos(weld_to="2027-01-17") == []
    assert nos(has_repair=True) == [scene["no_a"][4]]
    assert nos(pwht_pending=True) == [scene["no_a"][3]]
    wos = [r["erp_wo_no"] for r in q(c, scene, statuses=code("4504", "합격"))["wos"]["rows"] if r["erp_wo_no"] in (scene["wo_a"], scene["wo_b"])]
    assert wos == [scene["wo_a"]]  # 요약도 같은 조건으로


def test_plant_required_and_data_scope(login_as, make_plant, users, scene):  # 8.3 공장 데이터 권한(읽기 공장만), 공장★
    c = login_as("s11_edit")
    assert c.post(f"{BASE}/query", json={"cond": {}}).status_code == 422
    other = make_plant("TP1")
    assert c.post(f"{BASE}/query", json={"cond": {"plant_seq": other}}).status_code == 403
    assert login_as("s11_view").post(f"{BASE}/query", json={"cond": {"plant_seq": other}}).status_code == 200  # VIEWER는 읽기 공장이 전체


def test_jumps(login_as, users, scene):  # 5.19 Jump [이음일람표](04-10)·[일람표 출력](04-18)
    c = login_as("s11_view")
    r = c.post(f"{BASE}/jump/to_weldmap", json={"rows": [{"wo_seq": scene["wo_a_seq"]}]})
    assert r.status_code == 200 and r.json()["program_id"] == "04-10"
    assert r.json()["cond"]["plant_seq"] == scene["plant"] and r.json()["cond"]["erp_wo_no"] == scene["wo_a"]
    r = c.post(f"{BASE}/jump/to_print", json={"rows": [{"erp_wo_no": scene["wo_b"]}]})
    assert r.json()["program_id"] == "04-18" and r.json()["cond"]["erp_wo_no"] == scene["wo_b"] and r.json()["cond"]["print_kind"] == "일람표"
    assert c.post(f"{BASE}/jump/to_print", json={"rows": []}).status_code == 422


def test_excel(login_as, users, scene):  # 엑셀 권한(용접관리 RW는 있음)
    r = login_as("s11_edit").get(f"{BASE}/excel", params={"plant_seq": scene["plant"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")


def test_jump_does_not_give_wo_outside_read_scope(login_as, db, make_plant, users, scene):  # Jump 조건에 읽기 범위 밖 공장의 작업지시번호를 돌려주지 않는다
    from ..md.helpers import grant_plants

    grant_plants(db, users["edit"].worker_seq, rw=[make_plant("TP1")])  # 작업자 행: TP1만(P1 읽기 없음)
    c = login_as("s11_edit")
    assert c.post(f"{BASE}/jump/to_weldmap", json={"rows": [{"wo_seq": scene["wo_a_seq"]}]}).status_code == 403  # 이전에는 200으로 번호를 줬다
    assert c.post(f"{BASE}/jump/to_print", json={"rows": [{"erp_wo_no": scene["wo_a"]}]}).status_code == 403
    assert login_as("s11_view").post(f"{BASE}/jump/to_weldmap", json={"rows": [{"wo_seq": scene["wo_a_seq"]}]}).status_code == 200
