"""04-02 PQR등록 화면 (MES 04 5.10절): 화면 정의, 저장·조회, [인증]·[폐지], 권한(화면·기능·등급), 422·409."""

from __future__ import annotations

import pytest

from mes import core
from mes.modules.sy.seed.s120_groups import add_data_auth

from ..md.docs_util import pdf
from .helpers import make_pqr, make_wps

BASE = "/api/v1/mes/wd/04-02"


@pytest.fixture()
def users(make_user):
    return {"edit": make_user("s02_edit", groups=["WELDENG"], plant="P1"), "both": make_user("s02_both", groups=["WELDENG", "QAMGR"], plant="P1"), "qa": make_user("s02_qa", groups=["QAMGR"], plant="P1"),
            "qa2": make_user("s02_qa2", groups=["QAMGR"], plant="P1"), "view": make_user("s02_view", groups=["VIEWER"], plant="P1"),
            "none": make_user("s02_none", plant="P1")}


@pytest.fixture()
def ids(db):
    return {"g_inner": core.code("1511", "사내"), "g_secret": core.code("1511", "대외비"), "st": {n: core.code("1510", n) for n in ("작성", "승인", "폐지")},
            "gtaw": core.code("4501", "GTAW"), "smaw": core.code("4501", "SMAW")}


def head(ids, **over):
    h = {"_state": "A", "pqr_no": "PQR-S02-1", "test_date": "2026-05-01", "processes": "gtaw", "base_spec_a": "SA-516 Gr.70", "base_spec_b": "SA-516 Gr.70",
         "p_no_a": "1", "p_no_b": "1", "thk_mm": "12.5", "filler_class": "ER70S-2", "test_summary": "인장·굽힘 합격", "sec_grade": ids["g_secret"]}
    h.update(over)
    return h


def create(c, ids, **over):
    r = c.post(f"{BASE}/save", json={"head": head(ids, **over), "sheets": {}})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def open_(c, key):
    r = c.post(f"{BASE}/query", json={"cond": {}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()


def act(c, name, key):
    return c.post(f"{BASE}/actions/{name}", json={"key": key})


def upload(c, group):
    r = c.post("/api/v1/mes/sy/attach?program_id=04-02", data={"sec_grade": "3", "data_origin": "1", "group_seq": str(group)},
               files={"file": ("pqr.pdf", pdf())})
    assert r.status_code == 200, r.text


def test_definition_and_permissions(login_as, users):  # 04 5.10 화면 정의 + 화면 권한
    d = login_as("s02_edit").get(f"{BASE}/def").json()["def"]
    assert d["name"] == "PQR등록" and d["attach"] is True and [t["label"] for t in d["tabs"]] == ["쓰는 WPS"] and d["actions"] == []
    assert [f["label"] for f in d["cond"]] == ["PQR 번호", "프로세스", "P번호", "시험일(부터)", "시험일(까지)", "상태"]
    labels = {f["name"]: f["label"] for f in d["head"]["fields"]}
    assert labels["thk_mm"] == "시험편 두께(mm)" and labels["test_summary"] == "시험 결과 요약" and labels["certified_by_nm"] == "인증한 사람"
    assert labels["base_spec_a"] == "모재 규격 A" and labels["p_no_b"] == "P번호 B" and labels["witness"] == "시험 입회·감독"
    assert {a["id"] for a in login_as("s02_qa").get(f"{BASE}/def").json()["def"]["actions"]} == {"certify", "abolish"}
    v = login_as("s02_view").get(f"{BASE}/def").json()["def"]
    assert "save" not in v["buttons"] and login_as("s02_none").get(f"{BASE}/def").status_code == 403
    assert login_as("s02_view").post(f"{BASE}/save", json={"head": head({"g_secret": core.code("1511", "대외비")}), "sheets": {}}).status_code == 403
    r = login_as("s02_qa").post(f"{BASE}/save", json={"head": head({"g_secret": core.code("1511", "대외비")}), "sheets": {}})
    assert r.status_code == 403 and "WD.WPS.EDIT" in r.json()["message"]  # 인증은 하지만 넣는 일은 용접관리
    assert act(login_as("s02_edit"), "certify", {"pqr_seq": 1}).status_code == 403


def test_create_query_and_defaults(login_as, users, ids):  # 04 5.10 저장·조회: 프로세스 정리, 등급 대외비, 출처 자사, 상태 작성
    c = login_as("s02_edit")
    key = create(c, ids)
    h = open_(c, key)["head"]
    assert h["pqr_no"] == "PQR-S02-1" and h["processes"] == "GTAW" and h["status_nm"] == "작성" and h["thk_mm"] in ("12.5", "12.50")
    assert h["sec_grade_nm"] == "대외비" and h["data_origin_nm"] == "자사" and h["attach_group_seq"] and h["certified_by_nm"] is None
    lst = c.post(f"{BASE}/query", json={"cond": {}}).json()
    assert lst["head"] is None and any(x["pqr_no"] == "PQR-S02-1" and x["p_no"] == "1-1" for x in lst["sheets"]["list"]["rows"])


def test_422_and_409(login_as, users, ids):  # 422 block·field, 중복 409, 같은 값 저장 통과, 낙관적 잠금
    c = login_as("s02_edit")
    r = c.post(f"{BASE}/save", json={"head": {"_state": "A", "pqr_no": "PQR-S02-X"}, "sheets": {}})
    assert r.status_code == 422
    assert {("head", "test_date"), ("head", "processes"), ("head", "thk_mm"), ("head", "test_summary")} <= {(e["block"], e["field"]) for e in r.json()["errors"]}
    r = c.post(f"{BASE}/save", json={"head": head(ids, pqr_no="PQR-S02-Y", processes="GTAW+XX", thk_mm="0"), "sheets": {}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"processes", "thk_mm"}
    key = create(c, ids)
    r = c.post(f"{BASE}/save", json={"head": head(ids), "sheets": {}})
    assert r.status_code == 409 and "PQR-S02-1" in r.json()["message"]
    h = open_(c, key)["head"]
    assert c.post(f"{BASE}/save", json={"head": {**h, "_state": "U", "test_org": "시험소", "updated_at": "2020-01-01T00:00:00"}, "sheets": {}}).status_code == 409
    assert c.post(f"{BASE}/save", json={"head": {**h, "_state": "U", "test_org": "시험소"}, "sheets": {}}).status_code == 200
    assert open_(c, key)["head"]["test_org"] == "시험소"


def test_certify_flow(login_as, users, ids):  # 04 5.10 규칙 ①: 인증은 품질책임자, 넣은 사람과 달라야 하고 파일이 있어야 한다
    e, qa, qa2 = login_as("s02_edit"), login_as("s02_qa"), login_as("s02_qa2")
    key = create(e, ids)
    r = act(qa, "certify", key)  # 파일 없음
    assert r.status_code == 422 and "파일" in r.json()["message"]
    upload(e, open_(e, key)["head"]["attach_group_seq"])
    both = login_as("s02_both")  # 넣은 사람 본인은 인증하지 못한다(네 눈)
    own = create(both, ids, pqr_no="PQR-S02-OWN")
    upload(both, open_(both, own)["head"]["attach_group_seq"])
    r = act(both, "certify", own)
    assert r.status_code == 403 and "달라야" in r.json()["message"]
    assert act(qa2, "certify", own).status_code == 200
    r = act(qa, "certify", key)
    assert r.status_code == 200, r.text
    h = open_(qa, key)["head"]
    assert h["status_nm"] == "승인" and h["certified_by_nm"] and h["certified_at"]
    assert act(qa, "certify", key).status_code == 409


def test_certified_is_read_only_and_not_deletable(login_as, db, users, ids):  # 04 5.10 규칙 ②: 인증된 PQR은 고칠 수 없다(시험 기록)
    with db() as s:
        p = make_pqr(s, "PQR-S02-C")
        key = {"pqr_seq": p.pqr_seq}
    e = login_as("s02_edit")
    h = open_(e, key)["head"]
    r = e.post(f"{BASE}/save", json={"head": {**h, "_state": "U", "thk_mm": "13"}, "sheets": {}})
    assert r.status_code == 409 and "폐지" in r.json()["message"]
    assert e.post(f"{BASE}/save", json={"head": {**h, "_state": "U"}, "sheets": {}}).status_code == 200  # 바꾸지 않은 저장은 통과
    assert e.post(f"{BASE}/delete", json={"key": key}).status_code == 409
    up = e.post("/api/v1/mes/sy/attach?program_id=04-02", data={"sec_grade": "3", "data_origin": "1", "group_seq": str(h["attach_group_seq"])},
                files={"file": ("x.pdf", pdf())})
    assert up.status_code == 409  # 인증된 PQR의 첨부는 바꿀 수 없다


def test_abolish_blocked_by_valid_wps(login_as, db, users, ids):  # 04 5.10 규칙 ②: 쓰는 유효 WPS가 있으면 폐지를 막는다. 탭 [쓰는 WPS], Jump
    with db() as s:
        h = make_wps(s, "WPS-S02-U", status="유효")
        free = make_pqr(s, "PQR-S02-F")
        used, free_key, rev_seq = {"pqr_seq": h.pqr.pqr_seq}, {"pqr_seq": free.pqr_seq}, h.rev.wps_rev_seq
    qa, e = login_as("s02_qa"), login_as("s02_edit")
    r = act(qa, "abolish", used)
    assert r.status_code == 409 and "WPS-S02-U" in r.json()["message"]
    rows = open_(qa, used)["sheets"]["wps"]["rows"]
    assert [(x["wps_no"], x["rev_no"], x["status_nm"], x["combo_no"]) for x in rows] == [("WPS-S02-U", "1", "유효", 1)]
    assert act(e, "abolish", free_key).status_code == 403
    assert act(qa, "abolish", free_key).status_code == 200 and open_(qa, free_key)["head"]["status_nm"] == "폐지"
    j = qa.post(f"{BASE}/jump/to_wps", json={"rows": rows})
    assert j.status_code == 200 and j.json()["program_id"] == "04-01" and j.json()["key"] == {"wps_rev_seq": rev_seq}
    assert qa.post(f"{BASE}/jump/to_wps", json={"rows": []}).status_code == 422


def test_delete_draft_only(login_as, db, users, ids):  # 04 5.10 삭제(작성만)
    e = login_as("s02_edit")
    key = create(e, ids)
    r = e.post(f"{BASE}/delete", json={"key": key})
    assert r.status_code == 200 and e.post(f"{BASE}/query", json={"cond": {}, "key": key}).status_code == 404


def test_list_filters(login_as, db, users, ids):  # 04 5.10 조회조건: PQR 번호·프로세스·P번호·시험일(기간)·상태
    from datetime import date

    with db() as s:
        make_pqr(s, "PQR-S02-L1", processes="GTAW", p_no_a="1", p_no_b="1", test_date=date(2026, 3, 1))
        make_pqr(s, "PQR-S02-L2", processes="SMAW", p_no_a="5A", p_no_b="1", test_date=date(2026, 6, 1), status="작성")
    c = login_as("s02_edit")

    def nos(**cond):
        rows = c.post(f"{BASE}/query", json={"cond": cond}).json()["sheets"]["list"]["rows"]
        return sorted(x["pqr_no"] for x in rows if x["pqr_no"].startswith("PQR-S02-L"))

    assert nos() == ["PQR-S02-L1", "PQR-S02-L2"] and nos(pqr_no="L2") == ["PQR-S02-L2"]
    assert nos(process=ids["smaw"]) == ["PQR-S02-L2"] and nos(p_no="5A") == ["PQR-S02-L2"] and nos(p_no="1") == ["PQR-S02-L1", "PQR-S02-L2"]
    assert nos(test_date_from="2026-04-01") == ["PQR-S02-L2"] and nos(test_date_to="2026-04-01") == ["PQR-S02-L1"]
    assert nos(status=ids["st"]["작성"]) == ["PQR-S02-L2"] and nos(status=ids["st"]["승인"]) == ["PQR-S02-L1"]


def test_grade_ceiling(login_as, db, users, ids):  # 04 8.3: PQR 기본 등급은 대외비. 열람 상한이 사내인 사람은 목록에서 못 보고 열 수 없다
    with db() as s:
        p = make_pqr(s, "PQR-S02-G", grade="대외비")
        lo = make_pqr(s, "PQR-S02-GL", grade="사내")
        add_data_auth(s, "등급", worker_seq=users["edit"].worker_seq, max_grade="사내")
        key, lo_key = {"pqr_seq": p.pqr_seq}, {"pqr_seq": lo.pqr_seq}
    c = login_as("s02_edit")
    nos = {x["pqr_no"] for x in c.post(f"{BASE}/query", json={"cond": {}}).json()["sheets"]["list"]["rows"]}
    assert "PQR-S02-GL" in nos and "PQR-S02-G" not in nos
    assert c.post(f"{BASE}/query", json={"cond": {}, "key": key}).status_code == 403
    assert c.post(f"{BASE}/query", json={"cond": {}, "key": lo_key}).status_code == 200
    assert c.post(f"{BASE}/delete", json={"key": key}).status_code == 403
    assert login_as("s02_qa").post(f"{BASE}/query", json={"cond": {}, "key": key}).status_code == 200


def test_codehelp_pqr_lists_only_certified(login_as, db, users, ids):  # 04 5.10 규칙 ①: 코드도움 `pqr`는 인증된 PQR만(조합에 고를 수 있는 것)
    with db() as s:
        make_pqr(s, "PQR-S02-H1")
        make_pqr(s, "PQR-S02-H2", status="작성")
        make_pqr(s, "PQR-S02-H3", status="폐지")
        make_pqr(s, "PQR-S02-H4", grade="통제기술")
        add_data_auth(s, "등급", worker_seq=users["edit"].worker_seq, max_grade="대외비")
    c = login_as("s02_edit")
    r = c.get("/api/v1/mes/sy/codehelp/pqr", params={"q": "PQR-S02-H"}).json()
    assert r["value"] == "pqr_seq" and [x["pqr_no"] for x in r["rows"]] == ["PQR-S02-H1"]  # 통제기술은 상한(대외비)을 넘는다
