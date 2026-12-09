"""코드관리 (5.27절) · 코드관리(개발자) (5.37절) — 하위 화면을 여는 설정 화면."""

P = "/api/v1/sy/FrmWSYCodeMgr"
D = "/api/v1/sy/FrmWSYCodeMgrDev"


def _nodes(c, p):
    return c.post(f"{p}/query", json={"cond": {}}).json()["sheets"]["node"]["rows"]


def test_code_mgr_tree_and_jump(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "설정" and d["buttons"] == ["query"] and d["sheets"][0]["dblclick_jump"] == "to_major"
    nodes = _nodes(admin, P)
    assert [n["program_id"] for n in nodes] == [None, "FrmWSYMajorCode"]
    r = admin.post(f"{P}/jump/to_major", json={"rows": [nodes[1]]})
    assert r.status_code == 200 and r.json() == {"cond": {"include_system": False}, "program_id": "FrmWSYMajorCode"}
    # 폴더 노드에서는 열 수 없다
    assert admin.post(f"{P}/jump/to_major", json={"rows": [nodes[0]]}).status_code == 422


def test_code_mgr_dev_tree_5_37(admin):
    # 5.37: 분류등록(시스템 대분류 포함)과 프로세스메뉴등록. 2차 하위 화면은 노드가 없다
    nodes = _nodes(admin, D)
    assert [n["program_id"] for n in nodes if n["program_id"]] == ["FrmWSYMajorCode", "FrmWSYProcMenu"]
    major = next(n for n in nodes if n["program_id"] == "FrmWSYMajorCode")
    r = admin.post(f"{D}/jump/to_major", json={"rows": [major]})
    assert r.json()["cond"] == {"include_system": True}
    pm = next(n for n in nodes if n["program_id"] == "FrmWSYProcMenu")
    assert admin.post(f"{D}/jump/to_proc_menu", json={"rows": [pm]}).json()["program_id"] == "FrmWSYProcMenu"


def test_dev_only_for_administrator_8_1(make_user, login_as):
    make_user("mgr", ["관리자"])
    c = login_as("mgr")
    assert c.get(f"{D}/def").status_code == 403
    assert c.post(f"{D}/query", json={"cond": {}}).status_code == 403
    # 코드관리는 관리자 그룹(운영정보 RW)이 연다
    assert c.get(f"{P}/def").status_code == 200
    # 분류등록을 코드관리(개발자) 쪽 열쇠(include_system)로 열면 거절된다
    r = c.post("/api/v1/sy/FrmWSYMajorCode/query", json={"cond": {"include_system": True}})
    assert r.status_code == 403


def test_no_permission(make_user, login_as):
    make_user("hr", ["인사"])
    assert login_as("hr").get(f"{P}/def").status_code == 403
