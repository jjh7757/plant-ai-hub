"""04-18 이음일람표출력 (MES 04 5.26절): 화면(조회조건·미리 보기·[출력]), PDF 주소(200·application/pdf, 출력 권한 403, 공장 데이터 권한 403), 꼬리표, 사용 기록."""

from __future__ import annotations

import pymupdf
import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.sy import attach_services as att
from mes.modules.sy.models import SyProgUseLog, SyProgram
from mes.modules.wd import print_api as pa
from mes.modules.wd import weldmap_services as wm
from mes.modules.wd.models import WdJointType

from ..md.docs_util import png_bytes
from ..wo.helpers import p1
from .helpers import make_pass, make_weld_scene

BASE = "/api/v1/mes/wd/04-18"
URL = "/api/v1/mes/wd/print/weldmap"
TAGS = "/api/v1/mes/wd/print/joint-tags"


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s18_edit", groups=["WELDENG"], plant="P1"), "view": make_user("s18_view", groups=["VIEWER"], plant="P1"),
            "none": make_user("s18_none", plant="P1")}


@pytest.fixture()
def scene(db):
    with db() as s:
        a = make_weld_scene(s, "A")
        assert a.plant_seq == p1(s).plant_seq
        jt = s.scalars(select(WdJointType).where(WdJointType.jt_abbr == "CW")).one().jt_seq
        mp = wm.weldmap_create(a.wo.wo_seq, None, remark="출력 시험")
        js = [wm.joint_add(mp.map_seq, {"jt_seq": jt, "wps_seq": a.wps.wps.wps_seq, "location": f"L-{n:02d}", "sheet_no": "S1", "weld_position": "5G", "od_mm": "38.1",
                                        "thk_mm": "4"}, None) for n in range(1, 4)]
        wm.weldmap_confirm(mp.map_seq, None)
        make_pass(s, js[0], preheat_c=80, interpass_c=150)
        pic = att.attach_put(mp.map_attach_group_seq, [("map.png", png_bytes())], "사내", "자사", "04", "wd_weldmap", mp.map_seq, session=s)
        return {"plant": a.plant_seq, "wo": a.wo.erp_wo_no, "map": mp.map_seq, "nos": [j.joint_no for j in js]}


def q(c, sc, key=None, **cond):
    body = {"cond": {"plant_seq": sc["plant"], "erp_wo_no": sc["wo"], **cond}}
    if key:
        body["key"] = key
    r = c.post(f"{BASE}/query", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def text(pdf: bytes) -> list[str]:
    d = pymupdf.open(stream=pdf, filetype="pdf")
    return [p.get_text() for p in d]


def test_definition_and_permissions(login_as, users):  # 5.26: 조회조건 + 미리 보기 + [출력]. 읽기만 있는 사용자는 [출력] 버튼(읽기)은 보이나 서버가 출력 권한을 막는다
    d = login_as("s18_edit").get(f"{BASE}/def").json()
    assert d["def"]["name"] == "이음일람표출력" and d["def"]["kind"] == "조회" and d["auth"]["can_print"]
    assert [f["label"] for f in d["def"]["cond"]] == ["공장", "작업지시번호", "출력 종류", "이음번호(꼬리표, 쉼표)"] and d["def"]["cond"][0]["name"] == "plant_seq"
    assert [a["id"] for a in d["def"]["actions"]] == ["print"]
    assert login_as("s18_none").get(f"{BASE}/def").status_code == 403


def test_query_preview(login_as, users, scene):  # 5.26 머리(프로젝트·호기·품명·품번·도면번호·Rev·확정한 사람·일·등급)와 본문(이음 행)
    j = q(login_as("s18_edit"), scene)
    h = j["head"]
    assert (h["title"], h["pjt_no"], h["unit_no"], h["drawing_text"], h["print_kind"], h["erp_wo_no"]) == \
        ("용접 이음 일람표(Weld Map)", "T-PJT-A", "T-U-A", "T-WMD-A Rev.A", "일람표", scene["wo"])
    assert h["confirmed_text"] != "미확정" and h["grade"] and h["printer"] and h["printed_at"]
    rows = j["sheets"]["rows"]["rows"]
    assert [r["joint_no"] for r in rows] == scene["nos"] and rows[0]["welders_text"] == "" and rows[0]["preheat_text"] == "80~80"
    assert rows[0]["wps_text"] == "WPS-TWM-A Rev.1" and rows[0]["nde_text"] == "RT 100% 대기"
    assert q(login_as("s18_edit"), scene, erp_wo_no="NOPE")["head"] is None  # 없는 작업지시·일람표 없음
    tags = q(login_as("s18_edit"), scene, print_kind="꼬리표", joint_nos=scene["nos"][1])
    assert tags["head"]["title"] == "이음 꼬리표" and [r["joint_no"] for r in tags["sheets"]["rows"]["rows"]] == [scene["nos"][1]]


def test_query_data_scope(login_as, users, scene, make_plant):  # 8.3 공장은 읽기 공장
    other = make_plant("TP1")
    r = login_as("s18_edit").post(f"{BASE}/query", json={"cond": {"plant_seq": other, "erp_wo_no": scene["wo"]}})
    assert r.status_code == 403


def test_print_action_returns_urls(login_as, users, scene):  # [출력] → open_url(PDF 주소). 꼬리표는 꼬리표 주소
    c = login_as("s18_edit")
    key = q(c, scene)["head"]
    r = c.post(f"{BASE}/actions/print", json={"key": {"plant_seq": key["plant_seq"], "erp_wo_no": scene["wo"], "print_kind": "일람표"}})
    assert r.status_code == 200 and r.json()["open_url"] == f"{URL}?erp_wo_no={scene['wo']}"
    r = c.post(f"{BASE}/actions/print", json={"key": {"plant_seq": key["plant_seq"], "erp_wo_no": scene["wo"], "print_kind": "꼬리표", "joint_nos": scene["nos"][0]}})
    assert r.json()["open_url"] == f"{TAGS}?erp_wo_no={scene['wo']}&joint_nos={scene['nos'][0]}"
    assert c.post(f"{BASE}/actions/print", json={"key": {}}).status_code == 422
    assert c.post(f"{BASE}/actions/print", json={"key": {"plant_seq": key["plant_seq"], "erp_wo_no": "NOPE"}}).status_code == 422
    assert login_as("s18_view").post(f"{BASE}/actions/print", json={"key": {"plant_seq": key["plant_seq"], "erp_wo_no": scene["wo"]}}).status_code == 403  # 출력 권한 없음


def test_weldmap_pdf(login_as, users, scene, db):  # 5.26 일람표 PDF: A4 가로, 머리 + 이음 행 + 끝 쪽 weld map 그림, 사용 기록(출력)
    c = login_as("s18_edit")
    r = c.get(URL, params={"erp_wo_no": scene["wo"]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert r.headers["x-print-count"] == "3" and "inline" in r.headers["content-disposition"]
    d = pymupdf.open(stream=r.content, filetype="pdf")
    assert d.page_count == 2 and d[0].rect.width > d[0].rect.height  # 이음 쪽 하나 + weld map 쪽, 가로
    t = d[0].get_text()
    assert "Weld Map" in t and scene["nos"][0] in t and "T-WMD-A" in t and scene["wo"] in t and "T-PJT-A" in t
    assert d[1].get_images()  # weld map 그림
    with db() as s:
        prog = s.scalars(select(SyProgram).where(SyProgram.program_id == "04-18")).one()
        logs = list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.program_seq == prog.program_seq, SyProgUseLog.action == code("1529", "출력", session=s))))
        assert len(logs) == 1 and logs[0].row_count == 3 and scene["wo"] in logs[0].params_summary
    assert c.get(URL, params={"map_seq": scene["map"]}).status_code == 200  # 일람표 키로도 연다


def test_weldmap_pdf_rows_overflow_pages(db, scene):  # 많은 이음은 쪽을 넘겨 이어 붙인다(서비스 함수 weldmap_pdf, 06 데이터북이 부른다)
    with db() as s:
        mp = wm.weldmap_get(map_seq=scene["map"], session=s)
        jt = s.scalars(select(WdJointType).where(WdJointType.jt_abbr == "CW")).one().jt_seq
        from mes.modules.wd.models import WdWps

        wps = s.scalars(select(WdWps).where(WdWps.wps_no == "WPS-TWM-A")).one().wps_seq
        wm.joints_add_range(mp.map_seq, jt, 60, {"weld_position": "5G", "thk_mm": "4", "wps_seq": wps}, None, start_loc="Z-01", session=s)
        pdf = pa.weldmap_pdf(s, mp.map_seq, printer="시험")
        d = pymupdf.open(stream=pdf, filetype="pdf")
        assert d.page_count == 1 + (63 + pa.ROWS_PER_PAGE - 1) // pa.ROWS_PER_PAGE
        assert any("TWA-CW-063" in p.get_text() for p in d)


def test_print_permissions(login_as, users, scene, db, make_plant):  # 출력 권한 없으면 403(읽기만, 화면 권한 없음), 공장 데이터 권한 403, 없는 일람표 404
    assert login_as("s18_view").get(URL, params={"erp_wo_no": scene["wo"]}).status_code == 403
    assert login_as("s18_none").get(URL, params={"erp_wo_no": scene["wo"]}).status_code == 403
    assert login_as("s18_view").get(TAGS, params={"erp_wo_no": scene["wo"]}).status_code == 403
    assert login_as("s18_edit").get(URL, params={"erp_wo_no": "NOPE"}).status_code == 404
    assert login_as("s18_edit").get(URL).status_code == 422
    with db() as s:
        wm.weldmap_get(map_seq=scene["map"], session=s).plant_seq = make_plant("TP1")
    assert login_as("s18_edit").get(URL, params={"erp_wo_no": scene["wo"]}).status_code == 403
    assert login_as("s18_edit").get(TAGS, params={"erp_wo_no": scene["wo"]}).status_code == 403


def test_joint_tags_pdf(login_as, users, scene):  # 5.26 꼬리표: 이음마다 한 장, 크기는 03 mt.label_size(100×50mm), 번호 지정, 틀린 번호는 422
    c = login_as("s18_edit")
    r = c.get(TAGS, params={"erp_wo_no": scene["wo"]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.headers["x-print-count"] == "3"
    d = pymupdf.open(stream=r.content, filetype="pdf")
    assert d.page_count == 3 and round(d[0].rect.width / 72 * 25.4) == 100 and round(d[0].rect.height / 72 * 25.4) == 50
    assert scene["nos"][0] in d[0].get_text() and "WPS-TWM-A" in d[0].get_text() and "L-01" in d[0].get_text()
    r = c.get(TAGS, params={"erp_wo_no": scene["wo"], "joint_nos": f"{scene['nos'][2]},{scene['nos'][0]}"})
    d = pymupdf.open(stream=r.content, filetype="pdf")
    assert d.page_count == 2 and scene["nos"][2] in d[0].get_text() and scene["nos"][0] in d[1].get_text()  # 준 순서대로
    assert c.get(TAGS, params={"erp_wo_no": scene["wo"], "joint_nos": "ZZZ-CW-999"}).status_code == 422


def test_void_joints_not_printed_and_no_picture(db, scene):  # 무효 이음은 출력하지 않는다. 그림이 없으면 그렇게 적는다
    with db() as s:
        mp = wm.weldmap_get(map_seq=scene["map"], session=s)
        mp.map_attach_group_seq = None
        from mes.modules.wd.models import WdJoint

        j = s.scalars(select(WdJoint).where(WdJoint.joint_no == scene["nos"][1])).one()
        wm.joint_void(j.joint_seq, "잘못", None, session=s)
        d = pymupdf.open(stream=pa.weldmap_pdf(s, mp.map_seq), filetype="pdf")
        assert scene["nos"][1] not in d[0].get_text() and scene["nos"][0] in d[0].get_text()
        assert "weld map 그림이 없습니다" in d[1].get_text()
        assert [i["joint_no"] for i in pa.tag_items(s, mp)] == [scene["nos"][0], scene["nos"][2]]
