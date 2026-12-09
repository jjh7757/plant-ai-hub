"""04-10 이음일람표 화면 (MES 04 5.18절, 7.8절): 화면 정의, 조회(왼쪽 목록·머리·이음·검사 요구·이력), 저장, 처리 버튼, 권한 403·422·409, 04-03 Jump."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.md.models import MdInspItem
from mes.modules.wd import weldmap_services as wm
from mes.modules.wd.models import WdJoint, WdJointHist, WdJointNde, WdJointType, WdWeldmap

from ..wo.helpers import make_plan, make_wo, p1
from .helpers import make_pass, make_weld_scene

BASE = "/api/v1/mes/wd/04-10"
PLANT: dict = {}


def CP() -> dict:
    """키로 연 조회도 조회조건 `공장`★이 같이 온다(화면 틀이 조건 칸을 그대로 싣는다)."""
    return {"plant_seq": PLANT["plant"]}


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s10_edit", groups=["WELDENG"], plant="P1"), "qa": make_user("s10_qa", groups=["QAMGR"], plant="P1"),
            "view": make_user("s10_view", groups=["VIEWER"], plant="P1"), "none": make_user("s10_none", plant="P1")}


@pytest.fixture()
def scene(db):
    with db() as s:
        sc = make_weld_scene(s, "A")
        assert sc.plant_seq == p1(s).plant_seq
        PLANT["plant"] = sc.plant_seq
        jt = {t.jt_abbr: t.jt_seq for t in s.scalars(select(WdJointType))}
        return {"plant": sc.plant_seq, "wo": sc.wo.erp_wo_no, "wo_seq": sc.wo.wo_seq, "wps": sc.wps.wps.wps_seq, "jt": jt, "item": sc.item.item_seq}


def jrow(sc, state="A", **kw) -> dict:
    return {"_state": state, "jt_seq": sc["jt"]["CW"], "location": "A-01", "weld_position": "5G", "od_mm": "38.1", "thk_mm": "4", "wps_seq": sc["wps"], **kw}


def head(sc, **kw) -> dict:
    return {"_state": "A", "erp_wo_no": sc["wo"], "drawing_no": "T-WMD-A", **kw}


def save(c, body):
    return c.post(f"{BASE}/save", json=body)


def create(c, sc, n=3, **hkw):
    r = save(c, {"head": head(sc, **hkw), "sheets": {"joints": [jrow(sc, location=f"A-0{i}") for i in range(1, n + 1)]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def one(c, key):
    r = c.post(f"{BASE}/query", json={"cond": CP(), "key": key})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- 정의·권한


def test_definition(login_as, users):  # 5.18 버튼·조회조건·머리·시트 열·탭
    d = login_as("s10_edit").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "이음일람표" and d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["required"]
    assert [c["label"] for c in d["cond"]] == ["공장", "작업지시번호", "품목", "프로젝트", "호기", "일람표 상태", "일람표 없는 용접 작업지시"]
    assert [a["label"] for a in d["actions"]] == ["범위 추가", "검사 요구 추가", "확정", "확정 취소", "무효"]
    assert [j["label"] for j in d["jumps"]] == ["이음현황조회", "WPS적용현황", "출력", "꼬리표 출력"] and d["jumps"][0]["target"] == "04-11"
    assert d["buttons"] == ["new", "query", "save", "delete_row"] and d["attach"] is True
    assert [t["label"] for t in d["tabs"]] == ["이음", "검사 요구", "이력"]
    hl = [f["label"] for f in d["head"]["fields"] if not f.get("hidden")]
    assert hl[:5] == ["작업지시번호", "품목", "품목 약호", "프로젝트", "호기"] and "도면번호" in hl and "확정한 사람" in hl
    cols = {s["id"]: [c["label"] for c in s["columns"] if not c.get("hidden")] for s in d["sheets"]}
    assert cols["joints"][:6] == ["이음번호", "이음유형", "도면 시트", "위치", "자세", "외경(mm)"] and "PWHT 요구" in cols["joints"] and "무효" in cols["joints"]
    assert cols["nde"][:5] == ["이음번호", "차수", "방법", "범위(%)", "시점"]
    req = {c["name"] for s in d["sheets"] for c in s["columns"] if c.get("required")}
    assert {"jt_seq", "location", "weld_position", "thk_mm", "wps_seq"} <= req


def test_menu_permissions(login_as, users):  # 8.2 기능 권한: 용접관리만 저장·확정, 품질책임자·조회는 버튼이 빠진다
    assert [a["id"] for a in login_as("s10_edit").get(f"{BASE}/def").json()["def"]["actions"]] == ["add_range", "add_nde", "confirm", "cancel_confirm", "void"]
    assert login_as("s10_qa").get(f"{BASE}/def").json()["def"]["actions"] == []
    assert login_as("s10_view").get(f"{BASE}/def").json()["def"]["actions"] == []
    assert login_as("s10_none").get(f"{BASE}/def").status_code == 403


# ---------------------------------------------------------------- 저장·조회


def test_save_new_and_query(login_as, users, scene, db):  # 5.18 신규 → 저장(이음번호 채번) → 조회
    c = login_as("s10_edit")
    key = create(c, scene, 3, remark="비고 첫")
    assert key["map_seq"] and key["wo_seq"] == scene["wo_seq"]
    q = one(c, key)
    h = q["head"]
    assert (h["erp_wo_no"], h["item_abbr"], h["drawing_no"], h["dwg_rev_no"], h["status_nm"], h["joint_cnt"], h["remark"]) == \
        (scene["wo"], "TWA", "T-WMD-A", "A", "작성", 3, "비고 첫")
    assert h["pjt_no"] == "T-PJT-A" and h["item_nm"] and h["attach_group_seq"] and h["updated_at"]
    rows = q["sheets"]["joints"]["rows"]
    assert [r["joint_no"] for r in rows] == ["TWA-CW-001", "TWA-CW-002", "TWA-CW-003"]
    r0 = rows[0]
    assert (r0["jt_cd"], r0["jt_nm"], r0["wps_no"], r0["rev_no"], r0["combo_no"], r0["status_nm"], r0["weld_position"]) == \
        ("CW", "원주 용접부", "WPS-TWM-A", "1", 1, "미착수", "5G") and r0["thk_mm"] == "4"
    assert r0["issue_text"] is None and q["sheets"]["hist"]["rows"][0]["event_nm"] == "등록"
    # 같은 작업지시로 두 번째 저장(새 머리) → 409
    assert save(c, {"head": head(scene), "sheets": {}}).status_code == 409


def test_save_update_and_add_rows(login_as, users, scene):  # 5.18 시트 수정·추가·삭제, 머리 도면·비고, 낙관적 잠금
    c = login_as("s10_edit")
    key = create(c, scene, 2)
    q = one(c, key)
    h, rows = q["head"], q["sheets"]["joints"]["rows"]
    edit = {**rows[0], "_state": "U", "location": "A-01R", "thk_mm": "6", "remark": "수정"}
    r = save(c, {"head": {**h, "_state": "U", "remark": "새 비고"}, "sheets": {"joints": [edit, jrow(scene, location="B-01"), {**rows[1], "_state": "D"}]}})
    assert r.status_code == 200, r.text
    assert "추가 1·수정 1·삭제 1" in r.json()["message"]
    q = one(c, key)
    assert q["head"]["remark"] == "새 비고" and q["head"]["joint_cnt"] == 2
    got = {x["joint_no"]: x for x in q["sheets"]["joints"]["rows"]}
    assert set(got) == {"TWA-CW-001", "TWA-CW-003"} and got["TWA-CW-001"]["location"] == "A-01R" and got["TWA-CW-001"]["thk_mm"] == "6"
    # 낙관적 잠금: 낡은 updated_at
    stale = {**h, "_state": "U", "remark": "또", "updated_at": "2020-01-01T00:00:00"}
    assert save(c, {"head": stale, "sheets": {}}).status_code == 409


def test_save_422_block_row_field(login_as, users, scene):  # 422: block·row·field
    c = login_as("s10_edit")
    r = save(c, {"head": head(scene), "sheets": {"joints": [{"_state": "A", "jt_seq": scene["jt"]["CW"]}]}})  # 필수 칸 누락(화면 틀)
    assert r.status_code == 422
    assert {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]} >= {("joints", 0, "location"), ("joints", 0, "weld_position"), ("joints", 0, "thk_mm"), ("joints", 0, "wps_seq")}
    r = save(c, {"head": head(scene), "sheets": {"joints": [jrow(scene), jrow(scene, location="X", weld_position="3F"), jrow(scene, location="Y", thk_mm="99")]}})  # WPS 대조
    assert r.status_code == 422
    assert {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]} == {("joints", 1, "weld_position"), ("joints", 2, "thk_mm")}
    assert save(c, {"head": head(scene, drawing_no="NO-SUCH"), "sheets": {}}).json()["errors"][0] == \
        {"block": "head", "row": None, "field": "drawing_no", "message": "도면 NO-SUCH이(가) 01 도면 기준에 없습니다."}
    assert save(c, {"head": head(scene, erp_wo_no="NOPE"), "sheets": {}}).status_code == 404
    with_no_abbr = c.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"]}}).json()["sheets"]["list"]["rows"]
    assert with_no_abbr == []  # 실패한 저장은 아무것도 만들지 않았다


def test_save_permissions(login_as, users, scene, make_plant):  # 403: 기능 권한(WD.JOINT.EDIT), 읽기만, 공장 데이터 권한
    body = {"head": head(scene), "sheets": {"joints": [jrow(scene)]}}
    assert save(login_as("s10_view"), body).status_code == 403  # 읽기 전용 화면 권한
    assert save(login_as("s10_qa"), body).status_code == 403  # 화면 읽고쓰기는 있으나 기능 권한이 없다
    assert save(login_as("s10_none"), body).status_code == 403
    other = make_plant("TP1")
    assert login_as("s10_edit").post(f"{BASE}/query", json={"cond": {"plant_seq": other}}).status_code == 403
    assert login_as("s10_edit").post(f"{BASE}/query", json={"cond": {}}).status_code == 422  # 공장★


def test_joint_detail_nde_and_hist(login_as, users, scene):  # 5.18 탭 [검사 요구]·[이력]: 이음을 고르면 그 이음의 것
    c = login_as("s10_edit")
    key = create(c, scene, 2)
    jts = one(c, key)["sheets"]["joints"]["rows"]
    r = c.post(f"{BASE}/query", json={"cond": CP(), "key": {"joint_seq": jts[1]["joint_seq"]}, "from": "joints"}).json()
    assert set(r["sheets"]) == {"nde", "hist"} and r["head"] is None
    n = r["sheets"]["nde"]["rows"]
    assert len(n) == 1 and (n[0]["joint_no"], n[0]["repair_rev"], n[0]["insp_item_cd"], n[0]["extent_pct"], n[0]["stage_nm"], n[0]["req_status_nm"]) == \
        ("TWA-CW-002", 0, "RT", "100", "용접뒤", "대기") and n[0]["insp_item_nm"]
    assert [h["event_nm"] for h in r["sheets"]["hist"]["rows"]] == ["등록"]


def test_nde_sheet_update_delete(login_as, users, scene, db):  # 5.18 검사 요구 시트: 범위·시점 수정, 삭제 / [검사 요구 추가]
    c = login_as("s10_edit")
    key = create(c, scene, 2)
    jts = one(c, key)["sheets"]["joints"]["rows"]
    with db() as s:
        ut = s.scalars(select(MdInspItem).where(MdInspItem.insp_item_cd == "UT")).one().insp_item_seq
    r = c.post(f"{BASE}/actions/add_nde", json={"key": key, "rows": [{"joint_seq": x["joint_seq"]} for x in jts],
                                                "params": {"insp_item_seq": ut, "extent_pct": "10", "stage": code("4508", "PWHT뒤")}})
    assert r.status_code == 200, r.text
    n = c.post(f"{BASE}/query", json={"cond": CP(), "key": {"joint_seq": jts[0]["joint_seq"]}, "from": "joints"}).json()["sheets"]["nde"]["rows"]
    assert len(n) == 2
    r = save(c, {"head": {**one(c, key)["head"], "_state": "U"}, "sheets": {"nde": [{**n[1], "_state": "U", "extent_pct": "20"}, {**n[0], "_state": "D"}]}})
    assert r.status_code == 200, r.text
    n = c.post(f"{BASE}/query", json={"cond": CP(), "key": {"joint_seq": jts[0]["joint_seq"]}, "from": "joints"}).json()["sheets"]["nde"]["rows"]
    assert [x["extent_pct"] for x in n] == ["20"]
    r = save(c, {"head": {**one(c, key)["head"], "_state": "U"}, "sheets": {"nde": [{**n[0], "_state": "U", "extent_pct": "150"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "nde" and r.json()["errors"][0]["field"] == "extent_pct"


# ---------------------------------------------------------------- 처리 버튼


def test_confirm_flow(login_as, users, scene, db):  # 5.18 ② [확정](WD.WELDMAP.CONFIRM) → 머리 상태·확정한 사람, POP에 보임, 확정 뒤 규칙 ③·④·⑤
    c = login_as("s10_edit")
    key = create(c, scene, 2)
    r = c.post(f"{BASE}/actions/confirm", json={"key": key})
    assert r.status_code == 200, r.text
    assert r.json()["open"] == {"program_id": "04-10", "key": key}
    h = one(c, key)["head"]
    assert h["status_nm"] == "확정" and h["confirmed_by_nm"] and h["confirmed_at"]
    assert c.post(f"{BASE}/actions/confirm", json={"key": key}).status_code == 409  # 이미 확정
    # ③ 확정 뒤 추가는 된다(바로 확정). 삭제는 409(무효로)
    rows = one(c, key)["sheets"]["joints"]["rows"]
    assert save(c, {"head": {**h, "_state": "U"}, "sheets": {"joints": [jrow(scene, location="C-01")]}}).status_code == 200
    r = save(c, {"head": {**one(c, key)["head"], "_state": "U"}, "sheets": {"joints": [{**rows[0], "_state": "D"}]}})
    assert r.status_code == 409 and "무효" in r.json()["message"]
    r = save(c, {"head": {**one(c, key)["head"], "_state": "U"}, "sheets": {"joints": [jrow(scene, location="C-02", weld_position="3F")]}})  # 추가 이음도 확정 검사
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 0 and r.json()["errors"][0]["field"] == "weld_position"
    # ⑤ 무효: 사유★ + 기록이 있어도 된다
    j = one(c, key)["sheets"]["joints"]["rows"][1]
    with db() as s:
        make_pass(s, s.get(WdJoint, j["joint_seq"]))
    r = c.post(f"{BASE}/actions/void", json={"key": key, "rows": [{"joint_seq": j["joint_seq"]}], "params": {}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params" and r.json()["errors"][0]["field"] == "reason"
    assert c.post(f"{BASE}/actions/void", json={"key": key, "rows": [{"joint_seq": j["joint_seq"]}], "params": {"reason": "잘못 등록"}}).status_code == 200
    after = {x["joint_no"]: x for x in one(c, key)["sheets"]["joints"]["rows"]}
    assert after[j["joint_no"]]["is_void"] is True and after[j["joint_no"]]["void_reason"] == "잘못 등록"
    assert one(c, key)["head"]["joint_cnt"] == 2  # 3개 중 무효 하나 빠짐 (첫·추가)
    # ④ 기록이 있는 이음이 있으면 확정 취소 불가
    r = c.post(f"{BASE}/actions/cancel_confirm", json={"key": key, "params": {"reason": "도면 개정"}})
    assert r.status_code == 409 and j["joint_no"] in r.json()["message"]


def test_confirm_cancel_and_confirm_errors(login_as, users, scene):  # ④ 기록이 없으면 확정 취소. 확정 실패는 행·칸까지 422
    c = login_as("s10_edit")
    key = create(c, scene, 2)
    r = save(c, {"head": {**one(c, key)["head"], "_state": "U"}, "sheets": {"joints": [{**one(c, key)["sheets"]["joints"]["rows"][0], "_state": "U", "thk_mm": "6"}]}})
    assert r.status_code == 200
    assert c.post(f"{BASE}/actions/cancel_confirm", json={"key": key, "params": {}}).status_code == 409  # 확정 전
    assert c.post(f"{BASE}/actions/confirm", json={"key": key}).status_code == 200
    assert c.post(f"{BASE}/actions/cancel_confirm", json={"key": key, "params": {"reason": "도면 개정"}}).status_code == 200
    assert one(c, key)["head"]["status_nm"] == "작성"
    assert c.post(f"{BASE}/actions/confirm", json={"key": {}}).status_code == 422  # 일람표를 먼저
    assert login_as("s10_qa").post(f"{BASE}/actions/confirm", json={"key": key}).status_code == 403  # 확정 기능은 용접관리만
    assert login_as("s10_view").post(f"{BASE}/actions/confirm", json={"key": key}).status_code == 403


def test_confirm_blocked_422(login_as, users, scene, db):  # 확정 실패 목록: block "joints"·row·field
    c = login_as("s10_edit")
    key = create(c, scene, 2)
    with db() as s:  # 저장 뒤 WPS 개정이 폐지된 상황
        j = s.scalars(select(WdJoint).where(WdJoint.joint_no == "TWA-CW-002")).one()
        j.thk_mm = Decimal("40")  # 조합 밖으로(직접 DB를 고쳐 저장 뒤 어긋난 상태를 만든다)
    r = c.post(f"{BASE}/actions/confirm", json={"key": key})
    assert r.status_code == 422
    errs = {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]}
    assert ("joints", 1, "thk_mm") in errs and not any(e[1] == 0 for e in errs)
    r = c.post(f"{BASE}/query", json={"cond": CP(), "key": key}).json()
    assert "적용 범위 밖" in r["sheets"]["joints"]["rows"][1]["issue_text"] and r["sheets"]["joints"]["rows"][0]["issue_text"] is None  # 확정 전 확인 열


def test_add_range_action(login_as, users, scene):  # 5.18 [범위 추가] 창: 이음유형·개수·시작 위치·자세·두께·WPS
    c = login_as("s10_edit")
    key = create(c, scene, 1)
    p = {"jt_seq": scene["jt"]["CW"], "count": 4, "start_loc": "B-01", "weld_position": "5G", "thk_mm": "4", "od_mm": "38.1", "wps_seq": scene["wps"], "sheet_no": "S2"}
    r = c.post(f"{BASE}/actions/add_range", json={"key": key, "params": p})
    assert r.status_code == 200, r.text
    assert "4개" in r.json()["message"] and "TWA-CW-002~TWA-CW-005" in r.json()["message"]
    rows = one(c, key)["sheets"]["joints"]["rows"]
    assert [x["joint_no"] for x in rows][1:] == ["TWA-CW-002", "TWA-CW-003", "TWA-CW-004", "TWA-CW-005"]
    assert [x["location"] for x in rows][1:] == ["B-01", "B-02", "B-03", "B-04"] and rows[1]["sheet_no"] == "S2"
    r = c.post(f"{BASE}/actions/add_range", json={"key": key, "params": {**p, "count": 0}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "count"
    r = c.post(f"{BASE}/actions/add_range", json={"key": key, "params": {**p, "weld_position": "3F"}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "params"
    assert login_as("s10_qa").post(f"{BASE}/actions/add_range", json={"key": key, "params": p}).status_code == 403


# ---------------------------------------------------------------- 왼쪽 목록 조회조건·Jump


def test_list_conditions_and_no_map_filter(login_as, users, scene, db):  # 5.18 조회조건: 작업지시번호·품목·프로젝트·호기·일람표 상태·☐일람표 없는 용접 작업지시
    c = login_as("s10_edit")
    key = create(c, scene, 1)
    with db() as s:
        sc2 = make_weld_scene(s, "B")  # 배분 상태의 일람표 없는 용접 작업지시
        sc2.wo.status = code("2501", "배분", session=s)
        sc3 = make_weld_scene(s, "C")  # 접수 상태: 목록(일람표 없음)에는 나오지 않는다
        sc4 = make_weld_scene(s, "D")
        make_wo(s, sc4.plan, "TWMD0000009", "P40", "배분")  # 용접 공정이 아님
    rows = lambda **cond: c.post(f"{BASE}/query", json={"cond": {"plant_seq": scene["plant"], **cond}}).json()["sheets"]["list"]["rows"]  # noqa: E731
    mine = [r for r in rows() if r["erp_wo_no"] == scene["wo"]]
    assert len(mine) == 1 and mine[0]["map_seq"] == key["map_seq"] and mine[0]["joint_cnt"] == 1 and mine[0]["status_nm"] == "작성" and mine[0]["item_nm"] if "item_nm" in mine[0] else True
    assert [r["erp_wo_no"] for r in rows(erp_wo_no="TWMA")] == [scene["wo"]] and rows(erp_wo_no="NOPE") == []
    assert rows(pjt_no="T-PJT-A")[0]["erp_wo_no"] == scene["wo"] and rows(unit_no="T-U-A")[0]["erp_wo_no"] == scene["wo"] and rows(unit_no="NO") == []
    assert rows(item_seq=scene["item"])[0]["erp_wo_no"] == scene["wo"]
    assert rows(map_status=code("4520", "확정")) == [] and len(rows(map_status=code("4520", "작성"))) == 1
    nm = rows(no_map=True)
    assert [r["erp_wo_no"] for r in nm] == ["TWMB0000001"] and nm[0]["map_seq"] is None  # 배분·진행의 P50 작업지시 중 일람표가 없는 것
    # 일람표가 없는 작업지시를 고르면 머리가 채워진 새 일람표
    q = c.post(f"{BASE}/query", json={"cond": CP(), "key": {"wo_seq": nm[0]["wo_seq"]}, "from": "list"}).json()
    assert q["head"]["map_seq"] is None and q["head"]["erp_wo_no"] == "TWMB0000001" and q["head"]["drawing_no"] == "T-WMD-B" and q["head"]["dwg_rev_no"] == "A"
    assert q["head"]["item_abbr"] == "TWB" and q["sheets"]["joints"]["rows"] == []
    # 목록에서 일람표가 있는 행을 고른다
    q = c.post(f"{BASE}/query", json={"cond": CP(), "key": {"wo_seq": scene["wo_seq"]}, "from": "list"}).json()
    assert q["head"]["map_seq"] == key["map_seq"] and len(q["sheets"]["joints"]["rows"]) == 1


def test_open_from_04_03_jump_condition(login_as, db, users, scene):  # 04-03 Jump [이음일람표] {plant_seq, erp_wo_no}로 04-10이 조회된다
    c = login_as("s10_edit")
    create(c, scene, 2)
    from .test_s04_03 import BASE as B03

    with db() as s:
        j = s.scalars(select(WdJoint).where(WdJoint.joint_no == "TWA-CW-001")).one()
        seq = j.joint_seq
    r = c.post(f"{B03}/jump/to_weldmap", json={"rows": [{"joint_seq": seq, "erp_wo_no": scene["wo"]}]})
    assert r.status_code == 200, r.text
    cond = r.json()["cond"]
    assert r.json()["program_id"] == "04-10" and cond["plant_seq"] == scene["plant"] and cond["erp_wo_no"] == scene["wo"]
    q = c.post(f"{BASE}/query", json={"cond": cond})
    assert q.status_code == 200, q.text
    assert [x["erp_wo_no"] for x in q.json()["sheets"]["list"]["rows"]] == [scene["wo"]] and q.json()["head"] is None


def test_jumps_from_head(login_as, users, scene):  # 5.18 Jump [이음현황조회](04-11)·[WPS적용현황](04-03)·[출력]·[꼬리표 출력](04-18)
    c = login_as("s10_edit")
    key = create(c, scene, 1)
    h = one(c, key)["head"]
    for jid, target, extra in (("to_status", "04-11", {}), ("to_wps", "04-03", {}), ("to_print", "04-18", {"print_kind": "일람표"}), ("to_label", "04-18", {"print_kind": "꼬리표"})):
        r = c.post(f"{BASE}/jump/{jid}", json={"rows": [h]})
        assert r.status_code == 200, (jid, r.text)
        assert r.json()["program_id"] == target and r.json()["cond"] == {"plant_seq": scene["plant"], "plant_cd": "P1", "plant_nm": r.json()["cond"]["plant_nm"],
                                                                        "erp_wo_no": scene["wo"], **extra}
    assert c.post(f"{BASE}/jump/to_status", json={"rows": []}).status_code == 422


def test_pwht_and_base_columns_in_sheet(login_as, users, scene):  # 5.18 시트: PWHT 요구(조합에서, 고칠 수 있음)
    c = login_as("s10_edit")
    key = create(c, scene, 1)
    rows = one(c, key)["sheets"]["joints"]["rows"]
    assert rows[0]["pwht_req"] is False
    r = save(c, {"head": {**one(c, key)["head"], "_state": "U"}, "sheets": {"joints": [{**rows[0], "_state": "U", "pwht_req": True}]}})
    assert r.status_code == 200
    assert one(c, key)["sheets"]["joints"]["rows"][0]["pwht_req"] is True


def test_confirm_needs_joints(login_as, users, scene):  # 7.8 확정 조건: 이음이 하나 이상(머리 오류)
    c = login_as("s10_edit")
    r = save(c, {"head": head(scene), "sheets": {}})
    assert r.status_code == 200, r.text
    r = c.post(f"{BASE}/actions/confirm", json={"key": r.json()["key"]})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "head" and r.json()["errors"][0]["field"] == "erp_wo_no"
