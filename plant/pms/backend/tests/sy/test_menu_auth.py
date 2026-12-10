"""메뉴 권한 판정(01 7.1절)과 메뉴 트리 API, 화면 기반(`PmsScreen`·건수 배지)."""

from sqlalchemy import select

from pms.modules.sy.models import SyMenu, SyRoleGroup

from ..testscreens import add_test_menus

MENU = "/api/v1/pms/sy/menu"
D = "/api/v1/pms/sy/T9-01"


def _setup(db, **kw):
    with db() as s:
        add_test_menus(s, **kw)


def _find(nodes, node_id):
    for n in nodes:
        if n["id"] == node_id:
            return n
        got = _find(n.get("children", []), node_id)
        if got:
            return got
    return None


def _names(nodes):
    return [n["name"] for n in nodes]


# ---------------------------------------------------------------- 7.1절 2·3 화면 API 판정


def test_7_1_2_menu_permission_opens_screen_api(make_user, login_as, db):
    _setup(db)
    make_user("ma1", ["GENERAL"])
    c = login_as("ma1")
    r = c.get(f"{D}/def")
    assert r.status_code == 200 and r.json()["auth"]["can_read"] and r.json()["auth"]["can_rw"]
    assert c.post(f"{D}/query", json={"cond": {}}).status_code == 200


def test_7_1_2_no_group_with_menu_is_403(make_user, login_as, db):
    _setup(db)
    make_user("ma2", ["PARTNER"], kind="협력업체")  # TST01은 GENERAL에만 줬다
    c = login_as("ma2")
    r = c.get(f"{D}/def")
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert c.post(f"{D}/query", json={"cond": {}}).status_code == 403
    assert c.post(f"{D}/save", json={"head": None, "sheets": {}}).status_code == 403


def test_7_1_3_union_of_groups(make_user, login_as, db):
    _setup(db, tst01=("GENERAL",), tst04=("PM",))
    make_user("ma3", ["GENERAL"])
    make_user("ma4", ["GENERAL", "PM"])
    only_general, both = login_as("ma3"), login_as("ma4")
    assert only_general.get("/api/v1/pms/sy/T9-01/def").status_code == 200
    assert only_general.get("/api/v1/pms/sy/T9-04/def").status_code == 403  # TST04는 PM에만
    assert both.get("/api/v1/pms/sy/T9-01/def").status_code == 200
    assert both.get("/api/v1/pms/sy/T9-04/def").status_code == 200  # 합집합


def test_7_1_2_menu_use_yn_off_blocks_api_and_tree(make_user, login_as, db):
    _setup(db)
    make_user("ma5", ["GENERAL"])
    c = login_as("ma5")
    assert c.get(f"{D}/def").status_code == 200
    assert _find(c.get(MENU).json()["menu"], "TST01:T9-01") is not None
    with db() as s:
        s.scalars(select(SyMenu).where(SyMenu.menu_cd == "TST01")).one().use_yn = False
    assert c.get(f"{D}/def").status_code == 403
    assert _find(c.get(MENU).json()["menu"], "TST01:T9-01") is None


def test_7_1_group_use_yn_off_removes_its_menus(make_user, login_as, db):
    _setup(db)
    make_user("ma6", ["PM"])
    c = login_as("ma6")
    assert c.get("/api/v1/pms/sy/T9-02/def").status_code == 200  # TST03(PM)
    with db() as s:
        s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == "PM")).one().use_yn = False
    assert c.get("/api/v1/pms/sy/T9-02/def").status_code == 403


def test_7_1_permission_is_read_per_request_not_cached_in_session(make_user, login_as, db):
    _setup(db)
    make_user("ma7", ["GENERAL"])
    c = login_as("ma7")
    assert c.get(f"{D}/def").status_code == 200
    with db() as s:  # 로그인한 채로 그룹에서 빠진다
        from pms.modules.sy.models import SyRoleGroupMember, SyUser

        u = s.scalars(select(SyUser).where(SyUser.login_id == "ma7")).one()
        for m in s.scalars(select(SyRoleGroupMember).where(SyRoleGroupMember.user_seq == u.user_seq)):
            s.delete(m)
    assert c.get(f"{D}/def").status_code == 403


def test_unregistered_or_menu_less_screen_is_denied_even_for_admin(admin, db):
    _setup(db)  # TST01은 GENERAL에만 줬고 pmsadmin은 SYSADMIN
    assert admin.get(f"{D}/def").status_code == 403


def test_multiple_menu_cds_any_one_is_enough(make_user, login_as, db):
    _setup(db, tst02=("EXEC",), tst03=("PM",))
    make_user("ma8", ["PM"])
    assert login_as("ma8").get("/api/v1/pms/sy/T9-02/def").status_code == 200  # ("TST02","TST03") 중 TST03
    make_user("ma9", ["GENERAL"])
    assert login_as("ma9").get("/api/v1/pms/sy/T9-02/def").status_code == 403


# ---------------------------------------------------------------- 7.1절 4 메뉴 트리


def test_menu_tree_has_only_visible_menus(make_user, login_as):
    make_user("mt1", ["GENERAL"])
    tree = login_as("mt1").get(MENU).json()
    assert tree["proc_menus"] == []
    names = _names(tree["menu"])
    assert "설정" not in names  # 설정은 SYSADMIN 등만
    assert names[:2] == ["대시보드", "프로젝트"] and "프로젝트 안" in names
    dsh = _find(tree["menu"], "DSH")
    assert _names(dsh["children"]) == ["종합 대시보드", "프로젝트 대시보드", "개인 대시보드"]  # 2차 메뉴(use_yn 0)는 없다


def test_menu_tree_unimplemented_leaf_shape(db, make_user, login_as):
    """화면이 아직 없는 메뉴는 `implemented: False`인 잎이고 `program_id`는 `sy_menu.screen_id`다.
    1차 메뉴의 화면은 이제 모두 있으므로 화면 없는 시험용 메뉴를 만들어 본다."""
    from pms.modules.sy.seed.s120_menus import add_menu, grant_menu

    make_user("mt2", ["GENERAL"])
    with db() as s:
        add_menu(s, "TSTU", "시험(미구현)", "좌측 메뉴", sort_no=998)
        add_menu(s, "TSTU1", "아직 없는 화면", "좌측 메뉴", parent="TSTU", screen_id="T9-99", owner_doc="01", sort_no=1)
        grant_menu(s, "GENERAL", "TSTU1")
    leaf = _find(login_as("mt2").get(MENU).json()["menu"], "TSTU1")
    assert leaf == {"id": "TSTU1", "name": "아직 없는 화면", "program_id": "T9-99", "can_read": True, "implemented": False}


def test_menu_tree_hides_top_level_without_visible_children(make_user, login_as):
    make_user("mt3", ["PARTNER"], kind="협력업체")
    names = _names(login_as("mt3").get(MENU).json()["menu"])
    assert names == ["대시보드", "프로젝트", "프로젝트 안", "내작업"]  # 협력업체는 개인 대시보드·프로젝트 센터·내 작업과 PIN 셋


def test_menu_tree_project_in_menus_follow_project_folder(make_user, login_as):
    make_user("mt4", ["GENERAL"])
    tree = login_as("mt4").get(MENU).json()["menu"]
    names = _names(tree)
    assert names.index("프로젝트 안") == names.index("프로젝트") + 1
    pin = _find(tree, "PIN")
    # 화면이 만들어진 메뉴의 잎 id는 `{메뉴코드}:{화면 ID}`다(02 화면이 등록되면 PIN01:02-03)
    assert [c["id"].split(":")[0] for c in pin["children"]][:3] == ["PIN01", "PIN02", "PIN03"] and len(pin["children"]) == 15


def test_menu_tree_partner_project_menus(make_user, login_as):
    make_user("mt5", ["PARTNER"], kind="협력업체")
    pin = _find(login_as("mt5").get(MENU).json()["menu"], "PIN")
    assert [c["name"] for c in pin["children"]] == ["요약정보", "작업", "산출물"]  # 8.1절 PIN 문단


def test_menu_tree_admin_sees_settings_in_order(admin):
    tree = admin.get(MENU).json()["menu"]
    sets = _find(tree, "SET")
    # 만들어진 화면이 있는 메뉴의 노드 id는 `메뉴코드:화면 ID`다(예 SET01:01-04)
    assert [c["id"].split(":")[0] for c in sets["children"]] == [f"SET{i:02d}" for i in range(1, 14)]
    assert _find(tree, "PRJ05") is None  # 시스템 관리자는 원가를 보지 않는다


def test_menu_tree_single_screen_is_leaf_with_api_prefix(make_user, login_as, db):
    _setup(db)
    make_user("mt6", ["GENERAL"])
    tree = login_as("mt6").get(MENU).json()["menu"]
    leaf = _find(tree, "TST01:T9-01")
    assert leaf == {"id": "TST01:T9-01", "name": "시험 화면 하나", "program_id": "T9-01",
                    "api_prefix": "/api/v1/pms/sy/T9-01", "module": "sy", "can_read": True, "implemented": True}
    assert _find(tree, "T9-04") is None and _find(tree, "TST04:T9-04") is None  # in_menu가 아닌 화면은 잎이 아니다
    # 메뉴 TST04에는 등록된 in_menu 화면이 없으니 준비 중인 잎이다(program_id는 screen_id 없으면 메뉴코드)
    assert _find(tree, "TST04") == {"id": "TST04", "name": "시험 메뉴 팝업", "program_id": "TST04", "can_read": True,
                                    "implemented": False}


def test_menu_tree_several_screens_make_a_folder(make_user, login_as, db):
    _setup(db)
    make_user("mt7", ["GENERAL"])
    folder = _find(login_as("mt7").get(MENU).json()["menu"], "TST02")
    assert folder["name"] == "시험 메뉴 폴더" and "program_id" not in folder
    # 화면 ID 순서(T9-02, T9-03), 이름은 menu_label(없으면 화면 이름)
    assert [(c["program_id"], c["name"]) for c in folder["children"]] == [("T9-02", "시험 둘 A"), ("T9-03", "시험 둘 B")]


def test_menu_tree_screen_in_two_menus_gets_two_leaves(make_user, login_as, db):
    _setup(db, tst02=("PM",), tst03=("PM",))
    make_user("mt8", ["PM"])
    tree = login_as("mt8").get(MENU).json()["menu"]
    assert _find(tree, "TST03:T9-02")["program_id"] == "T9-02"  # TST03은 화면이 하나라 잎
    assert _find(tree, "TST02:T9-02")["program_id"] == "T9-02"  # TST02는 둘이라 폴더 안의 잎


def test_menu_tree_requires_login(client):
    assert client.get(MENU).status_code == 401


# ---------------------------------------------------------------- PmsScreen: 정의 응답의 badges·menu_cd, 조회 응답의 badges


def test_def_has_resolved_badges_and_menu_cd(make_user, login_as, db):
    _setup(db)
    make_user("bd1", ["GENERAL"])
    d = login_as("bd1").get(f"{D}/def").json()["def"]
    assert d["menu_cd"] == "TST01" and d["program_id"] == "T9-01" and d["name"] == "시험 화면"
    by_id = {b["id"]: b for b in d["badges"]}
    # "@code:1006:사용"은 그 코드값(1006001)으로 풀려 내려간다
    assert by_id["active"]["cond"] == {"acct_status_cd": "1006001", "q": "x"} and by_id["active"]["label"] == "사용"
    assert by_id["all"]["cond"] == {}


def test_def_menu_cd_is_list_for_several(make_user, login_as, db):
    _setup(db)
    make_user("bd2", ["GENERAL"])
    r = login_as("bd2").get("/api/v1/pms/sy/T9-03/def")
    assert r.status_code == 200 and r.json()["def"]["menu_cd"] == "TST02"
    make_user("bd3", ["PM"])
    r = login_as("bd3").get("/api/v1/pms/sy/T9-02/def")
    assert r.status_code == 200 and r.json()["def"]["menu_cd"] == ["TST02", "TST03"] and r.json()["def"]["badges"] == []


def test_query_response_carries_badges(make_user, login_as, db):
    _setup(db)
    make_user("bd4", ["GENERAL"])
    c = login_as("bd4")
    r = c.post(f"{D}/query", json={"cond": {}})
    assert r.status_code == 200
    body = r.json()
    assert set(body["badges"]) == {"active", "all"} and body["badges"]["all"] >= 2  # pmsadmin·SYSTEM·SYSTEM-ERP·bd4
    assert [row["login_id"] for row in body["sheets"]["s1"]["rows"]].count("bd4") == 1
    r = c.post(f"{D}/query", json={"cond": {"q": "bd4"}})
    assert r.json()["badges"]["active"] == 1 and len(r.json()["sheets"]["s1"]["rows"]) == 1


def test_query_without_badges_has_no_badges_key(make_user, login_as, db):
    _setup(db)
    make_user("bd5", ["PM"])
    r = login_as("bd5").post("/api/v1/pms/sy/T9-02/query", json={"cond": {}})
    assert r.status_code == 200 and "badges" not in r.json()


def test_common_router_codes_under_pms_sy(make_user, login_as):
    make_user("cr1", ["GENERAL"])
    c = login_as("cr1")
    r = c.get("/api/v1/pms/sy/codes/1006")
    assert r.status_code == 200
    assert [x["name"] for x in r.json()] == ["사용", "잠김", "중지"]
