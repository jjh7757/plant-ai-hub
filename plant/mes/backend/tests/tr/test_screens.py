"""06-01~06-06 화면(MES 06 5.1~5.6절): 정의, 조회, 버튼, Jump, 권한(공장·기능), 엑셀 한도. 화면 틀 주소 `/api/v1/mes/tr/06-0N/…`(구현 안내 3절)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.sy.models import SyEnv
from mes.modules.tr import index_services as ix
from mes.modules.tr.models import TrCase, TrDiff, TrEdge, TrNode

from ..md.helpers import grant_plants
from ..qi.helpers import actor
from .helpers import NOW, add_ncr, build_index, make_input, scene, worker_seq

P = "/api/v1/mes/tr"


def post(c, pid, path, body=None):
    return c.post(f"{P}/{pid}/{path}", json=body or {})


def query(c, pid, cond, key=None, frm=None):
    body = {"cond": cond}
    if key:
        body["key"] = key
    if frm:
        body["from"] = frm
    r = post(c, pid, "query", body)
    assert r.status_code == 200, r.text
    return r.json()


def rows(res, sheet):
    return res["sheets"][sheet]["rows"]


@pytest.fixture()
def world(db):
    """색인이 만들어진 장면 A(시연 공장 P1)."""
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc, "T-NCR-TR-1", status="처리중")
        build_index(s)
        return sc


def fwd_cond(sc, **kw):
    c = {"plant_seq": sc.plant, "start_kind": "용해번호", "start_value": sc.heat}
    c.update(kw)
    return c


# ---------------------------------------------------------------- 정의


@pytest.mark.parametrize("pid,name,kind", [("06-01", "정추적", "조회"), ("06-02", "역추적", "조회"), ("06-03", "계보도", "custom"), ("06-04", "추적조사", "입력"),
                                           ("06-05", "추적결과출력", "조회"), ("06-06", "계보색인관리", "처리")])
def test_definitions(admin, pid, name, kind):  # 06 2·5절: 화면 이름·종류, 조회조건 첫 칸은 공장(개요 3.1)
    d = admin.get(f"{P}/{pid}/def").json()["def"]
    assert d["name"] == name and d["kind"] == kind and d["cond"][0]["name"] == "plant_seq" and d["cond"][0]["label"] == "공장"


def test_def_06_01_shape(admin):  # 06 5.1: 조회조건·탭·버튼·Jump 이름 그대로
    d = admin.get(f"{P}/06-01/def").json()["def"]
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["공장", "시작 구분", "시작 값", "WPS Rev", "프로세스", "기록 기간(부터)", "기록 기간(까지)", "프로젝트", "호기",
                                                                  "남은 자재 포함", "취소된 투입·무효 이음 포함"]
    assert [o["value"] for o in next(f for f in d["cond"] if f["name"] == "start_kind")["options"]] == [
        "용해번호", "자재Lot", "식별표", "피스", "생산Lot", "용접사", "WPS", "용접재료", "PWHT차지", "계측기"]
    assert [t["label"] for t in d["tabs"]] == ["영향 목록", "호기별 요약", "남은 자재"]
    assert [a["label"] for a in d["actions"]] == ["원본으로 다시 보기"]
    assert [j["label"] for j in d["jumps"]] == ["계보도", "추적조사 만들기", "출력", "역추적", "이음현황조회", "자재식별표", "절단피스조회", "계측기교정현황"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "마디종류", "단계", "번호", "품명", "상태", "용해번호", "프로젝트번호", "호기번호", "작업지시번호", "생산 LotNo", "투입일·용접일", "차수", "미결 부적합", "데이터북", "경로"]


def test_def_06_02_04_06(admin):  # 06 5.2·5.4·5.6
    d = admin.get(f"{P}/06-02/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["자재", "용접", "검사·부적합", "PWHT", "하위 품목"]
    assert [f["label"] for f in d["cond"]] == ["공장", "대상 구분", "대상 값", "하위 생산 Lot까지", "보수 차수 모두", "취소·무효 포함"]
    d = admin.get(f"{P}/06-04/def").json()["def"]
    assert [a["label"] for a in d["actions"]] == ["영향 범위 저장", "다시 계산", "조치 일괄", "종결", "재개"] and d["attach"] is True
    assert [f["label"] for f in d["cond"]] == ["공장", "접수일(부터)", "접수일(까지)", "계기", "상태", "시작 값", "프로젝트", "호기", "조사번호"]
    d = admin.get(f"{P}/06-06/def").json()["def"]
    assert [t["label"] for t in d["tabs"]] == ["원천 상태", "실행 기록", "차이", "통계"] and [a["label"] for a in d["actions"]] == ["재색인", "차이 다시 확인", "무시"]
    d = admin.get(f"{P}/06-03/def").json()["def"]
    assert d["component"] == "TrGraph" and [f["label"] for f in d["cond"]] == ["공장", "중심 마디 구분", "중심 마디 값", "방향", "깊이", "기록 간선 보이기"]


# ---------------------------------------------------------------- 06-01


def test_06_01_query(admin, world):  # 06 5.1: 영향 목록·호기별 요약·남은 자재와 머리
    sc = world
    r = query(admin, "06-01", fwd_cond(sc))
    h = r["head"]
    assert h["as_of"].startswith("2027-01-19T10:00") and "자재 Lot 1" in h["start_summary"] and f"MTC-{sc.lot}" in h["start_summary"]
    assert "이음 2(검사대기 2)" in h["result_summary"] and "남은 자재 2" in h["result_summary"] and "호기 1" in h["result_summary"]
    imp = {x["key"]: x for x in rows(r, "impacts")}
    j = imp[sc.joints[0].joint_no]
    assert (j["kind_cd_nm"], j["depth"], j["state"], j["heat_no"], j["unit_no"], j["wo_no"], j["repair_rev"], j["open_ncr_no"]) == (
        "이음", 4, "검사대기", sc.heat, sc.unit_no, sc.wo.erp_wo_no, 0, "T-NCR-TR-1")
    assert j["lot_no"] == f"{sc.plan.erp_plan_no}-01" and j["path_text"].startswith(sc.heat) and imp[sc.pieces[1].piece_no]["at"] is not None
    u = rows(r, "units")[0]
    assert (u["unit_no"], u["item_cnt"], u["joint_cnt"], u["joint_text"], u["open_ncr"], u["book_text"], u["issued_affected"]) == (sc.unit_no, 1, 2, "0/0/2", 1, None, False)
    rem = {x["key"]: x for x in rows(r, "remains")}
    assert rem[sc.tag.tag_no]["location"] == "잔재 랙 R-2" and rem[sc.pieces[2].piece_no]["state"] == "사용가능" and rem[sc.tag.tag_no]["issue_text"] == "TTROA1-1"


def test_06_01_welder_jump_args_from_04_04(admin, world):  # 06 7.6: 04-04 [영향 이음 보기]의 인자(start_value·worker_seq·process 코드값·date_from·date_to)로 바로 조회
    sc = world
    with_ = {"plant_seq": sc.plant, "start_kind": "용접사", "start_value": sc.welder.stamp_no, "worker_seq": sc.welder.worker_seq, "process": "4501001",
             "date_from": "2027-01-05", "date_to": "2027-01-05"}
    r = query(admin, "06-01", with_)
    assert {x["key"] for x in rows(r, "impacts") if x["kind_cd_nm"] == "이음"} == {j.joint_no for j in sc.joints}
    assert "용접사" in r["head"]["start_summary"]
    r = query(admin, "06-01", {**with_, "date_from": "2027-01-06", "date_to": "2027-01-07"})
    assert not [x for x in rows(r, "impacts") if x["kind_cd_nm"] == "이음"]


def test_06_01_rejects(admin, world):  # 06 5.1 규칙 ②: 계측기는 계산하지 않는다. 공장 권한(403), 시작 값 없음(422)
    sc = world
    r = post(admin, "06-01", "query", {"cond": fwd_cond(sc, start_kind="계측기", start_value="PG-018")})
    assert r.status_code == 422 and "05-15" in r.json()["message"]
    assert post(admin, "06-01", "query", {"cond": {"plant_seq": sc.plant, "start_kind": "용해번호"}}).status_code == 422


def test_06_01_plant_scope_and_menu(db, make_user, login_as, make_plant, world):  # 06 8.3: 조회조건의 공장이 읽기 공장이 아니면 403
    sc = world
    tp1 = make_plant("TP1")
    u = make_user("tr_q1", ["QAMGR"])
    grant_plants(db, u.worker_seq, rw=[tp1])
    c = login_as("tr_q1")
    assert post(c, "06-01", "query", {"cond": fwd_cond(sc)}).status_code == 403  # P1은 읽기 공장이 아니다
    assert post(c, "06-01", "query", {"cond": fwd_cond(sc, plant_seq=tp1)}).status_code == 200  # 자기 공장은 빈 결과


def test_06_01_verify_action_and_diff(admin, db, world):  # 06 5.1 규칙 ③: 고른 마디를 원본으로 다시 읽어 다르면 알리고 tr_diff 한 줄
    sc = world
    r = query(admin, "06-01", fwd_cond(sc))
    node = next(x for x in rows(r, "impacts") if x["key"] == sc.joints[0].joint_no)
    ok = post(admin, "06-01", "actions/verify", {"rows": [{"node_seq": node["node_seq"]}]}).json()
    assert "원본과 같습니다" in ok["message"] and ok["result"]["ok"]
    with db() as s:
        j = sc.joints[0]
        s.get(type(j), j.joint_seq).status = code("4504", "합격", session=s)
    bad = post(admin, "06-01", "actions/verify", {"rows": [{"node_seq": node["node_seq"]}]}).json()
    assert "다른 곳이 1군데" in bad["message"] and bad["result"]["diffs"][0]["field"] == "상태"
    with db() as s:
        assert len(list(s.scalars(select(TrDiff)))) == 1
    assert post(admin, "06-01", "actions/verify", {"rows": []}).status_code == 422


def test_06_01_jumps(admin, world):  # 06 5.1 버튼: 계보도·추적조사 만들기·출력·역추적·이음현황조회·자재식별표·절단피스조회
    sc = world
    r = query(admin, "06-01", fwd_cond(sc))
    imp = {x["key"]: x for x in rows(r, "impacts")}
    head = r["head"]
    j = post(admin, "06-01", "jump/to_graph", {"rows": [imp[sc.tag.tag_no]]}).json()
    assert j["program_id"] == "06-03" and j["cond"] == {"plant_seq": sc.plant, "center_kind": "식별표", "center_key": sc.tag.tag_no, "direction": "둘 다"}
    j = post(admin, "06-01", "jump/to_case", {"rows": [head]}).json()
    assert j["program_id"] == "06-04" and j["init"]["head"]["start_kind"] == "용해번호" and j["init"]["head"]["start_key"] == sc.heat
    j = post(admin, "06-01", "jump/to_print", {"rows": [head]}).json()
    assert j["program_id"] == "06-05" and j["cond"]["src"] == "정추적" and j["cond"]["start_value"] == sc.heat
    j = post(admin, "06-01", "jump/to_backward", {"rows": [imp[sc.joints[0].joint_no]]}).json()
    assert j["program_id"] == "06-02" and j["cond"]["target_kind"] == "이음" and j["cond"]["target_key"] == sc.joints[0].joint_no
    assert post(admin, "06-01", "jump/to_backward", {"rows": [imp[sc.tag.tag_no]]}).status_code == 422
    assert post(admin, "06-01", "jump/to_joints", {"rows": [imp[sc.joints[0].joint_no]]}).json()["cond"]["joint_no"] == sc.joints[0].joint_no
    assert post(admin, "06-01", "jump/to_tags", {"rows": [imp[sc.pieces[0].piece_no]]}).json()["cond"]["tag_no"] == sc.tag.tag_no
    assert post(admin, "06-01", "jump/to_pieces", {"rows": [imp[sc.pieces[0].piece_no]]}).json()["cond"]["piece_no"] == sc.pieces[0].piece_no
    assert post(admin, "06-01", "jump/to_gauge", {"rows": [head]}).json()["program_id"] == "05-15"


def test_06_01_excel_limit(admin, db, world):  # 06 5.1 규칙 ④: 엑셀은 tr.export_max_rows
    sc = world
    qs = f"?plant_seq={sc.plant}&start_kind=용해번호&start_value={sc.heat}"
    r = admin.get(f"{P}/06-01/excel{qs}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "tr.export_max_rows")).one().env_value = "3"
    r = admin.get(f"{P}/06-01/excel{qs}")
    assert r.status_code == 422 and "3행" in r.json()["message"]


# ---------------------------------------------------------------- 06-02


def test_06_02_query_and_jumps(admin, world):  # 06 5.2: 자재·용접·검사·부적합·PWHT 탭
    sc = world
    r = query(admin, "06-02", {"plant_seq": sc.plant, "target_kind": "이음", "target_key": sc.joints[0].joint_no})
    h = r["head"]
    assert sc.joints[0].joint_no in h["target_summary"] and "WPS" in h["target_summary"] and "상태 검사대기" in h["target_summary"]
    assert "용해번호 1" in h["result_summary"] and "용접사 1" in h["result_summary"] and "부적합 1(미결 1)" in h["result_summary"]
    mats = rows(r, "materials")
    assert [(m["role"], m["piece_no"], m["heat_no"], m["cert_no"], m["issue_text"], m["plan_no"]) for m in mats] == [
        ("A", sc.pieces[1].piece_no, sc.heat, f"MTC-{sc.lot}", "TTROA1-1", "T-TRP-A"), ("B", sc.pieces[0].piece_no, sc.heat, f"MTC-{sc.lot}", "TTROA1-1", "T-TRP-A")]
    w = rows(r, "welds")
    assert [(x["pass_no"], x["welder_text"], x["process"], x["mfr_lot"]) for x in w] == [(1, sc.welder.stamp_no, "GTAW", sc.mfr), (2, sc.welder.stamp_no, "GTAW", sc.mfr)]
    ins = rows(r, "insps")
    assert [(x["row_kind"], x["no"]) for x in ins] == [("검사", sc.insp.insp_no), ("부적합", "T-NCR-TR-1")] and ins[1]["state"].startswith("처리중")
    j = post(admin, "06-02", "jump/to_forward", {"rows": [mats[0]]}).json()
    assert j["program_id"] == "06-01" and j["cond"]["start_kind"] == "피스" and j["cond"]["start_value"] == sc.pieces[1].piece_no
    assert post(admin, "06-02", "jump/to_ncr", {"rows": [ins[1]]}).json()["cond"] == {"ncr_no": "T-NCR-TR-1"}
    assert post(admin, "06-02", "jump/to_ncr", {"rows": [ins[0]]}).status_code == 422
    assert post(admin, "06-02", "jump/to_joints", {"rows": [h]}).json()["cond"]["joint_no"] == sc.joints[0].joint_no
    assert post(admin, "06-02", "actions/verify", {"rows": [mats[0]]}).json()["result"]["ok"]
    assert post(admin, "06-02", "jump/to_graph", {"rows": [h]}).json()["cond"]["direction"] == "아래로"


def test_06_02_unit_target_and_flags(admin, world):  # 06 5.2: 호기 대상, 취소·무효 포함은 끔이 기본
    sc = world
    r = query(admin, "06-02", {"plant_seq": sc.plant, "target_kind": "호기", "target_key": sc.unit_no})
    assert r["head"]["target_summary"].startswith(f"호기 {sc.unit_no}") and "생산계획 1" in r["head"]["target_summary"] and "데이터북 없음" in r["head"]["target_summary"]
    assert len(rows(r, "materials")) == 6  # 이음 둘 × (A, B) + 작업지시 투입 피스 둘
    assert post(admin, "06-02", "jump/to_book", {"rows": [r["head"]]}).json()["cond"]["unit_no"] == sc.unit_no
    assert post(admin, "06-02", "query", {"cond": {"plant_seq": sc.plant, "target_kind": "이음"}}).status_code == 422


# ---------------------------------------------------------------- 06-03


def test_06_03_query_and_rest(admin, world):  # 06 5.3·9.2: 화면 틀 query와 설계서 REST 주소가 같은 그림을 준다. 공장 권한(403)
    sc = world
    r = query(admin, "06-03", {"plant_seq": sc.plant, "center_kind": "식별표", "center_key": sc.tag.tag_no, "direction": "둘 다", "depth": 2})
    keys = {x["key"] for x in rows(r, "nodes")}
    assert sc.tag.tag_no in keys and sc.heat in keys and sc.pieces[0].piece_no in keys and "마디" in r["head"]["summary"]
    g = admin.get(f"{P}/graph", params={"plant_seq": sc.plant, "kind": "식별표", "key": sc.tag.tag_no, "dir": "둘 다", "depth": 2})
    assert g.status_code == 200 and {n["key"] for n in g.json()["nodes"]} == keys | {n["key"] for n in g.json()["nodes"] if n["side"] == "기록"}
    assert g.json()["center"] and not g.json()["truncated"]
    assert admin.get(f"{P}/graph", params={"plant_seq": sc.plant, "kind": "계측기", "key": "X"}).status_code == 422


def test_06_03_rest_requires_plant_scope_and_auth(db, make_user, login_as, make_plant, world, client):  # 06 9.2: REST도 화면 권한·공장 데이터 권한을 거친다
    sc = world
    tp1 = make_plant("TP1")
    u = make_user("tr_g1", ["QAMGR"])
    grant_plants(db, u.worker_seq, rw=[tp1])
    c = login_as("tr_g1")
    prm = {"plant_seq": sc.plant, "kind": "식별표", "key": sc.tag.tag_no}
    assert c.get(f"{P}/graph", params=prm).status_code == 403
    assert c.get(f"{P}/graph", params={**prm, "plant_seq": tp1}).json()["center"] is None
    assert client.get(f"{P}/graph", params=prm).status_code == 401


def test_06_03_jumps(admin, world):  # 06 5.3 버튼: 이 마디에서 정추적·역추적, 원본 화면
    sc = world
    r = query(admin, "06-03", {"plant_seq": sc.plant, "center_kind": "이음", "center_key": sc.joints[0].joint_no, "direction": "둘 다", "depth": 3})
    nodes = {x["key"]: x for x in rows(r, "nodes")}
    j = post(admin, "06-03", "jump/to_forward", {"rows": [nodes[sc.pieces[0].piece_no]]}).json()
    assert j["program_id"] == "06-01" and j["cond"]["start_kind"] == "피스"
    j = post(admin, "06-03", "jump/to_backward", {"rows": [nodes[sc.joints[0].joint_no]]}).json()
    assert j["program_id"] == "06-02" and j["cond"]["target_key"] == sc.joints[0].joint_no
    assert post(admin, "06-03", "jump/to_backward", {"rows": [nodes[sc.pieces[0].piece_no]]}).status_code == 422
    j = post(admin, "06-03", "jump/to_source", {"rows": [nodes[sc.pieces[0].piece_no]]}).json()
    assert j["program_id"] == "03-08" and j["cond"]["piece_no"] == sc.pieces[0].piece_no
    j = post(admin, "06-03", "jump/to_source", {"rows": [nodes[sc.joints[0].joint_no]]}).json()
    assert j["program_id"] == "04-11" and j["cond"]["joint_no"] == sc.joints[0].joint_no
    assert post(admin, "06-03", "jump/to_source", {"rows": [nodes[sc.welder.stamp_no]]}).status_code == 422


# ---------------------------------------------------------------- 06-04


def head_body(sc, **kw):
    h = {"_state": "A", "plant_seq": sc.plant, "trigger": code("6507", "자재결함통보"), "recv_date": "2027-01-12", "notice_text": "용해번호 시험 통보",
         "start_kind": "용해번호", "start_key": sc.heat, "owner_worker_seq": 1}
    h.update(kw)
    return h


def test_06_04_flow(admin, db, world):  # 06 7.7: 만들기 → 영향 범위 저장 → 조치 → 종결 → 재개
    sc = world
    with db() as s:
        owner = worker_seq(s)
    r = post(admin, "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner), "sheets": {}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert r.json()["message"].startswith("추적조사 TC-2027-0001")
    q = query(admin, "06-04", {"plant_seq": sc.plant}, key=key)
    assert q["head"]["case_no"] == "TC-2027-0001" and q["head"]["status"] == code("6508", "조사중") and q["head"]["start_kind"] == "용해번호"
    assert rows(q, "cases")[0]["case_no"] == "TC-2027-0001" and rows(q, "items") == []
    a = post(admin, "06-04", "actions/save_scope", {"key": key}).json()
    assert "행 7개" in a["message"] and a["open"]["key"] == key
    q = query(admin, "06-04", {"plant_seq": sc.plant}, key=key)
    items = rows(q, "items")
    assert len(items) == 7 and {i["node_kind_nm"] for i in items} == {"이음", "피스", "식별표", "호기"} and all(i["action_nm"] == "미정" for i in items)
    # 조치 — 판단 근거 없이는 저장되지 않는다
    bad = post(admin, "06-04", "save", {"head": {**q["head"], "_state": "U"}, "sheets": {"items": [{**items[0], "_state": "U", "action": code("6509", "영향없음"), "reason": ""}]}})
    assert bad.status_code == 422 and "판단 근거" in bad.json()["message"]
    ok = post(admin, "06-04", "actions/bulk", {"key": key, "rows": items, "params": {"action": code("6509", "영향없음"), "reason": "결함은 용접"}}).json()
    assert "7개" in ok["message"]
    q = query(admin, "06-04", {"plant_seq": sc.plant}, key=key)
    assert q["head"]["status"] == code("6508", "조치중") and all(i["reason"] == "결함은 용접" for i in rows(q, "items"))
    assert rows(q, "cases")[0]["undecided"] == 0
    c = post(admin, "06-04", "actions/close", {"key": key, "params": {"conclusion": "자재 영향 없음"}}).json()
    assert "종결했습니다" in c["message"]
    q = query(admin, "06-04", {"plant_seq": sc.plant}, key=key)
    assert q["head"]["status"] == code("6508", "종결") and q["head"]["conclusion"] == "자재 영향 없음"
    assert post(admin, "06-04", "actions/reopen", {"key": key, "params": {"reason": "발주처 추가 통보"}}).status_code == 200
    assert query(admin, "06-04", {"plant_seq": sc.plant}, key=key)["head"]["status"] == code("6508", "조치중")
    assert post(admin, "06-04", "actions/recalc", {"key": key}).json()["result"]["added"] == 0


def test_06_04_list_filters_and_jumps(admin, db, world):  # 06 5.4 조회조건: 접수일·계기·상태·시작 값·호기·조사번호
    sc = world
    with db() as s:
        owner = worker_seq(s)
    k1 = post(admin, "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner), "sheets": {}}).json()["key"]
    post(admin, "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner, recv_date="2027-01-13", start_kind="식별표", start_key=sc.tag.tag_no,
                                                   trigger=code("6507", "성적서오류")), "sheets": {}})
    post(admin, "06-04", "actions/save_scope", {"key": k1})
    lst = rows(query(admin, "06-04", {"plant_seq": sc.plant}), "cases")
    assert [x["case_no"] for x in lst] == ["TC-2027-0002", "TC-2027-0001"] and {x["undecided"] for x in lst} == {0, 7}
    assert [x["case_no"] for x in rows(query(admin, "06-04", {"plant_seq": sc.plant, "trigger": code("6507", "성적서오류")}), "cases")] == ["TC-2027-0002"]
    assert [x["case_no"] for x in rows(query(admin, "06-04", {"plant_seq": sc.plant, "recv_to": "2027-01-12"}), "cases")] == ["TC-2027-0001"]
    assert [x["case_no"] for x in rows(query(admin, "06-04", {"plant_seq": sc.plant, "unit_no": sc.unit_no}), "cases")] == ["TC-2027-0001"]  # 행의 호기
    one = rows(query(admin, "06-04", {"plant_seq": sc.plant, "case_no": "TC-2027-0001"}), "cases")  # 알림 링크(#/s/06-04?case_no=)는 목록을 한 줄로
    assert [x["case_no"] for x in one] == ["TC-2027-0001"]
    opened = query(admin, "06-04", {"plant_seq": sc.plant}, key={"case_seq": one[0]["case_seq"]}, frm="cases")
    assert opened["head"]["case_no"] == "TC-2027-0001" and len(rows(opened, "items")) == 7
    head = opened["head"]
    j = post(admin, "06-04", "jump/to_forward", {"rows": [head]}).json()
    assert j["program_id"] == "06-01" and j["cond"]["start_kind"] == "용해번호" and j["cond"]["start_value"] == sc.heat
    j = post(admin, "06-04", "jump/to_print", {"rows": [head]}).json()
    assert j["program_id"] == "06-05" and j["cond"] == {"src": "추적조사", "case_seq": head["case_seq"], "plant_seq": sc.plant}
    assert post(admin, "06-04", "jump/to_ncr", {"rows": [{"follow_no": "NCR-X"}]}).json()["cond"] == {"ncr_no": "NCR-X"}


def test_06_04_permissions(db, make_user, login_as, make_plant, world):  # 06 8.2: TR.CASE 없으면 못 쓴다, 종결·재개는 TR.CASE.CLOSE(품질책임자)만, 쓰기 공장
    sc = world
    with db() as s:
        owner = worker_seq(s)
    p1 = sc.plant
    insp = make_user("tr_i1", ["INSPECTOR"], plant="P1")
    grant_plants(db, insp.worker_seq, rw=[p1])
    qa = make_user("tr_qa1", ["QAMGR"], plant="P1")
    grant_plants(db, qa.worker_seq, rw=[p1])
    viewer = make_user("tr_v1", ["VIEWER"], plant="P1")
    grant_plants(db, viewer.worker_seq, r=[p1])
    ci, cq, cv = login_as("tr_i1"), login_as("tr_qa1"), login_as("tr_v1")
    key = post(ci, "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner), "sheets": {}}).json()["key"]  # 검사원은 조사를 꾸린다
    assert post(ci, "06-04", "actions/save_scope", {"key": key}).status_code == 200
    items = rows(query(ci, "06-04", {"plant_seq": p1}, key=key), "items")
    post(ci, "06-04", "actions/bulk", {"key": key, "rows": items, "params": {"action": code("6509", "영향없음"), "reason": "근거"}})
    r = post(ci, "06-04", "actions/close", {"key": key, "params": {"conclusion": "닫음"}})  # 검사원은 종결하지 못한다
    assert r.status_code == 403
    assert post(cq, "06-04", "actions/close", {"key": key, "params": {"conclusion": "닫음"}}).status_code == 200
    assert post(ci, "06-04", "actions/reopen", {"key": key, "params": {"reason": "다시"}}).status_code == 403
    assert post(cq, "06-04", "actions/reopen", {"key": key, "params": {"reason": "다시"}}).status_code == 200
    # 읽기만 있는 사람(VIEWER)은 조회만, 쓰기 불가
    assert post(cv, "06-04", "query", {"cond": {"plant_seq": p1}}).status_code in (200, 403)
    assert post(cv, "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner), "sheets": {}}).status_code == 403
    # 쓰기 공장이 아니면 저장 불가(읽기 공장만 가진 검사원)
    ro = make_user("tr_i2", ["INSPECTOR"], plant="P1")
    grant_plants(db, ro.worker_seq, r=[p1])
    assert post(login_as("tr_i2"), "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner), "sheets": {}}).status_code == 403
    # 다른 공장의 조사는 열지도 못한다
    tp1 = make_plant("TP1")
    other = make_user("tr_i3", ["INSPECTOR"], plant="TP1")
    grant_plants(db, other.worker_seq, rw=[tp1])
    assert post(login_as("tr_i3"), "06-04", "query", {"cond": {"plant_seq": tp1}, "key": key}).status_code == 403
    assert post(login_as("tr_i3"), "06-04", "actions/recalc", {"key": key}).status_code == 403


# ---------------------------------------------------------------- 06-06


def test_06_06_states_runs_diffs_stats(admin, db, world):  # 06 5.6: 원천 상태·실행 기록·차이·통계
    sc = world
    with db() as s:
        j = s.scalars(select(TrNode).where(TrNode.node_key == sc.joints[0].joint_no)).one()
        j.state_text = "엉뚱"
        ix.daily_check(s, NOW.date(), extra_units=[(sc.plant, sc.unit_no)])  # 찾아서 고치고 해소
    r = query(admin, "06-06", {"plant_seq": sc.plant})
    src = {x["src_table"]: x for x in rows(r, "sources")}
    assert set(src) == {sp.table for sp in ix.SPECS} and src["wd_joint"]["owner_doc"] == "04" and src["wd_joint"]["lag_level"] == "정상" and src["wd_joint"]["last_run_at"]
    kinds = {x["run_kind_nm"] for x in rows(r, "runs")}
    assert {"증분", "매일점검", "재색인"} <= kinds
    diffs = rows(r, "diffs")
    assert len(diffs) == 1 and diffs[0]["diff_kind_nm"] == "값다름" and diffs[0]["status_nm"] == "해소" and diffs[0]["unit_no"] == sc.unit_no
    st = rows(r, "stats")
    assert {(x["group"], x["name"]) for x in st} >= {("마디", "이음"), ("간선", "모재"), ("호기", sc.unit_no)}
    assert next(x for x in st if (x["group"], x["name"]) == ("마디", "이음"))["valid_cnt"] == 2
    assert r["head"]["open_diffs"] == 0 and "원천 17개" in r["head"]["summary"]
    f = rows(query(admin, "06-06", {"plant_seq": sc.plant, "diff_status": code("6506", "열림")}), "diffs")
    assert f == []
    assert rows(query(admin, "06-06", {"plant_seq": sc.plant, "run_kind": code("6504", "재색인")}), "runs")


def test_06_06_empty_index_hint(admin, db):  # 06 5.6: 아직 증분이 돌지 않았으면 안내
    with db() as s:
        sc = scene(s, "A")
    r = query(admin, "06-06", {"plant_seq": sc.plant})
    assert "재색인" in r["head"]["summary"] and all(x["lag_level"] == "미실행" for x in rows(r, "sources"))


def test_06_06_reindex_recheck_ignore(admin, db, world):  # 06 5.6 버튼: 재색인(호기·프로젝트·전체)·차이 다시 확인·무시(사유★)
    sc = world
    with db() as s:
        n = s.scalars(select(TrNode).where(TrNode.node_key == sc.pieces[0].piece_no)).one()
        n.state_text = "엉뚱"
        e = s.scalars(select(TrEdge).where(TrEdge.to_node == n.node_seq)).first()
        d = ix.compare_unit(s, sc.plant, sc.unit_no)
        assert len(d) == 1 and d[0]["diff_kind"] == "값다름"
        run = ix._new_run(s, "매일점검", "전체", None)
        s.add(TrDiff(run_seq=run.run_seq, diff_kind=code("6505", "값다름"), src_table="mt_piece", src_seq=sc.pieces[0].piece_seq, unit_no=sc.unit_no, detail="x",
                     status=code("6506", "열림"), found_at=NOW))
        s.add(TrDiff(run_seq=run.run_seq, diff_kind=code("6505", "값다름"), src_table="wd_joint", src_seq=1, unit_no=sc.unit_no, detail="y", status=code("6506", "열림"),
                     found_at=NOW))
        assert e is not None
    r = query(admin, "06-06", {"plant_seq": sc.plant})
    ds = rows(r, "diffs")
    assert len(ds) == 2 and r["head"]["open_diffs"] == 2
    # 무시는 사유가 필요하다
    assert post(admin, "06-06", "actions/ignore", {"rows": [ds[1]], "params": {"reason": ""}}).status_code == 422
    assert post(admin, "06-06", "actions/ignore", {"rows": [], "params": {"reason": "x"}}).status_code == 422
    ig = post(admin, "06-06", "actions/ignore", {"rows": [ds[0]], "params": {"reason": "색인 규칙상 표현하지 않는 차이"}}).json()  # 최근 것 = 가짜 wd_joint 차이
    assert "1건을 무시" in ig["message"]
    # 다시 확인: 피스 마디의 상태가 어긋난 채라 남는다(무시한 차이는 건드리지 않는다)
    rc = post(admin, "06-06", "actions/recheck", {"rows": rows(query(admin, "06-06", {"plant_seq": sc.plant}), "diffs")}).json()
    assert rc["result"]["checked"] == 1 and rc["result"]["still"] == 1
    # 재색인(호기) 뒤 같은 차이는 해소된다
    rx = post(admin, "06-06", "actions/reindex", {"params": {"scope_kind": "호기", "scope_key": sc.unit_no, "plant_seq": sc.plant}}).json()
    assert "재색인을 마쳤습니다" in rx["message"] and rx["result"]["run_seq"]
    rc = post(admin, "06-06", "actions/recheck", {"rows": rows(query(admin, "06-06", {"plant_seq": sc.plant}), "diffs")}).json()
    assert rc["result"]["resolved"] == 1
    assert post(admin, "06-06", "actions/reindex", {"params": {"scope_kind": "호기", "scope_key": "", "plant_seq": sc.plant}}).status_code == 422
    assert post(admin, "06-06", "actions/reindex", {"params": {"scope_kind": "프로젝트", "scope_key": sc.pjt_no, "plant_seq": sc.plant}}).status_code == 200
    assert post(admin, "06-06", "actions/reindex", {"params": {"scope_kind": "전체"}}).status_code == 200  # 설치 관리자는 전체도 된다


def test_06_06_permissions(db, make_user, login_as, make_plant, world):  # 06 8.1·8.2: 재색인은 TR.REINDEX(SYSADMIN·QAMGR), 전체는 SYSADMIN만, VIEWER는 화면도 못 연다
    sc = world
    qa = make_user("tr_qa2", ["QAMGR"], plant="P1")
    grant_plants(db, qa.worker_seq, rw=[sc.plant])
    sy = make_user("tr_sy2", ["SYSADMIN"], plant="P1")
    grant_plants(db, sy.worker_seq, rw=[sc.plant])
    vw = make_user("tr_v2", ["VIEWER"], plant="P1")
    grant_plants(db, vw.worker_seq, r=[sc.plant])
    cq, cs, cv = login_as("tr_qa2"), login_as("tr_sy2"), login_as("tr_v2")
    assert post(cv, "06-06", "query", {"cond": {"plant_seq": sc.plant}}).status_code == 403
    assert post(cq, "06-06", "actions/reindex", {"params": {"scope_kind": "호기", "scope_key": sc.unit_no, "plant_seq": sc.plant}}).status_code == 200
    r = post(cq, "06-06", "actions/reindex", {"params": {"scope_kind": "전체"}})
    assert r.status_code == 403 and "시스템관리자" in r.json()["message"]
    assert post(cs, "06-06", "actions/reindex", {"params": {"scope_kind": "전체"}}).status_code == 200
    tp1 = make_plant("TP1")
    assert post(cq, "06-06", "actions/reindex", {"params": {"scope_kind": "호기", "scope_key": sc.unit_no, "plant_seq": tp1}}).status_code == 403  # 쓰기 공장이 아니다


# ---------------------------------------------------------------- 06-05 미리보기


def test_06_05_preview(admin, world):  # 06 5.5: 출력 내용 미리보기와 PDF 주소, 출력 가능 여부(등급)
    sc = world
    r = query(admin, "06-05", {"plant_seq": sc.plant, "src": "정추적", "start_kind": "용해번호", "start_value": sc.heat})
    h = r["head"]
    assert h["title"] == "정추적 결과" and h["print_state"] == "출력할 수 있습니다" and h["print_url"].startswith("/api/v1/mes/tr/print?") and "start_value" in h["print_url"]
    assert {x["part"]: x["row_cnt"] for x in rows(r, "parts")} == {"영향 목록": 12, "호기별 요약": 1, "남은 자재": 2}
    r = query(admin, "06-05", {"plant_seq": sc.plant, "src": "역추적", "target_kind": "이음", "target_key": sc.joints[0].joint_no})
    assert r["head"]["title"] == "역추적 결과" and {x["part"] for x in rows(r, "parts")} == {"자재", "용접", "검사·부적합", "PWHT", "하위 품목"}
    r = query(admin, "06-05", {"plant_seq": sc.plant, "src": "계보도", "center_kind": "식별표", "center_key": sc.tag.tag_no, "depth": 2})
    assert {x["part"] for x in rows(r, "parts")} == {"마디", "간선"}
    assert post(admin, "06-05", "query", {"cond": {"plant_seq": sc.plant, "src": "추적조사"}}).status_code == 422


def test_verify_checks_node_plant(db, make_user, login_as, make_plant, world):  # 06 8.3: [원본으로 다시 보기]가 받은 마디 키의 공장도 읽기 공장이어야 한다
    sc = world
    with db() as s:
        node = s.scalars(select(TrNode).where(TrNode.node_key == sc.joints[0].joint_no)).one().node_seq
    tp1 = make_plant("TP1")
    u = make_user("tr_vf1", ["QAMGR"], plant="TP1")
    grant_plants(db, u.worker_seq, rw=[tp1])
    c = login_as("tr_vf1")
    for pid in ("06-01", "06-02"):
        assert post(c, pid, "actions/verify", {"rows": [{"node_seq": node}]}).status_code == 403
    grant_plants(db, u.worker_seq, r=[sc.plant])
    assert post(c, "06-01", "actions/verify", {"rows": [{"node_seq": node}]}).status_code == 200


def test_06_04_notice_attachment_roundtrip(admin, db, world):  # 06 5.4 머리 "통보 문서(01 첨부)": 화면 첨부로 올리고 저장하면 `notice_attach_group_seq`에 남고, 영향 범위를 저장하면 조사 등급으로 올라간다
    from ..md.docs_util import pdf

    sc = world
    with db() as s:
        owner = worker_seq(s)
        sc.plan = s.merge(sc.plan)
        sc.plan.sec_grade = code("1511", "대외비", session=s)
    up = admin.post("/api/v1/mes/sy/attach?program_id=06-04", files={"file": ("notice.pdf", pdf(), "application/pdf")}, data={"sec_grade": "2"})
    assert up.status_code == 200, up.text
    grp = up.json()["group_seq"]
    r = post(admin, "06-04", "save", {"head": head_body(sc, owner_worker_seq=owner, attach_group_seq=grp), "sheets": {}})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    with db() as s:
        c = s.get(TrCase, key["case_seq"])
        assert c.notice_attach_group_seq == grp
    assert query(admin, "06-04", {"plant_seq": sc.plant}, key=key)["head"]["attach_group_seq"] == grp
    assert post(admin, "06-04", "actions/save_scope", {"key": key}).status_code == 200
    with db() as s:
        from mes.modules.sy.models import SyAttachGroup

        g = s.get(SyAttachGroup, grp)
        assert code_name(s.get(TrCase, key["case_seq"]).sec_grade, session=s) == "대외비" and code_name(g.sec_grade, session=s) == "대외비"  # 통보 문서는 조사 등급 이상
    assert admin.get(f"/api/v1/mes/sy/attach/{grp}?program_id=06-04").status_code == 200
