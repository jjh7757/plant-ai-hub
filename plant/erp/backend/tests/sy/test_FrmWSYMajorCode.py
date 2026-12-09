"""사용자정의코드분류등록 (ERP 01 5.28절, 3.2절)."""

from plant_common.codes import code, code_name

from erp.modules.sy.models import SyMajorCode, SyMinorCode

P = "/api/v1/sy/FrmWSYMajorCode"


def _q(c, cond=None, key=None):
    r = c.post(f"{P}/query", json={"cond": cond or {}, "key": key})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["major"]["rows"]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"major": rows}})


def _new(cd, name="시험분류", **kw):
    return {"_state": "A", "major_cd": cd, "major_name": name, **kw}


def test_system_majors_hidden_in_code_mgr_5_28(admin):
    # 5.28 규칙: 코드관리에서는 시스템이 아닌 대분류만 보이고, 코드관리(개발자)에서는 모두 보인다
    rows = _q(admin)
    assert rows and all(not r["is_system"] for r in rows)
    assert "1101" in [r["major_cd"] for r in rows] and "1001" not in [r["major_cd"] for r in rows]
    allrows = _q(admin, {"include_system": True})
    assert "1001" in [r["major_cd"] for r in allrows]
    # 코드관리(개발자)의 Jump는 응답 ③으로 이 조회조건을 넘긴다(키로는 시스템 대분류를 열지 않는다)
    assert "1001" not in [r["major_cd"] for r in _q(admin, key={"include_system": True})]


def test_conditions(admin):
    got = [r["major_cd"] for r in _q(admin, {"major_name": "%조달%"})]
    assert "1107" in got and all("조달" in r["major_name"] for r in _q(admin, {"major_name": "%조달%"}))
    assert {r["major_cd"][0] for r in _q(admin, {"module": "2"})} == {"2"}
    assert all(r["major_cd"].startswith("11") for r in _q(admin, {"module": "11"}))


def test_add_major_number_bands_3_2(admin, db):
    # 3.2절: 대역 안의 4자리, 천 단위 끝 세 자리 500~599는 쓰지 않는다, 중복 불가
    for bad in ("12", "70a4", "1250", "7500", "7599", "0100", "1500"):
        r = _save(admin, [_new(bad)])
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == "major_cd", bad
    assert _save(admin, [_new("1101")]).status_code == 422  # 이미 있음
    r = _save(admin, [_new("7014", "시험분류", is_fixed=True, reg_program_variant="PMS")])
    assert r.status_code == 200, r.text
    with db() as s:
        m = s.get(SyMajorCode, "7014")
        assert m.is_system is False and m.is_fixed is True and m.reg_program_variant == "PMS"


def test_update_and_code_cache(admin):
    row = next(r for r in _q(admin) if r["major_cd"] == "1103")
    assert _save(admin, [{**row, "_state": "U", "major_name": "국내·해외구분", "remark": "고침"}]).status_code == 200
    assert next(r for r in _q(admin) if r["major_cd"] == "1103")["major_name"] == "국내·해외구분"
    assert code_name(code("1103", "국내")) == "국내"


def test_system_major_only_for_dev_5_28(admin, make_user, login_as, db):
    # 시스템 대분류는 개발자 화면을 열 수 있는 사람(Administrator)만 고친다
    row = next(r for r in _q(admin, {"include_system": True}) if r["major_cd"] == "1001")
    assert row["is_system"] is True
    assert _save(admin, [{**row, "_state": "U", "remark": "개발자가 고침"}]).status_code == 200
    # is_system은 이 화면이 바꾸지 않는다
    row = next(r for r in _q(admin, {"include_system": True}) if r["major_cd"] == "1001")
    assert _save(admin, [{**row, "_state": "U", "is_system": False}]).status_code == 200
    with db() as s:
        assert s.get(SyMajorCode, "1001").is_system is True
    make_user("mgr", ["관리자"])
    c = login_as("mgr")
    assert _save(c, [{**row, "_state": "U", "remark": "몰래"}]).status_code == 403
    assert _save(c, [{**row, "_state": "D"}]).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {"include_system": True}}).status_code == 403
    assert "1001" not in [r["major_cd"] for r in _q(c)]


def test_delete_rules(admin, db):
    # 시스템 대분류는 지울 수 없다(개발자 화면에서도)
    sysrow = next(r for r in _q(admin, {"include_system": True}) if r["major_cd"] == "1001")
    r = _save(admin, [{**sysrow, "_state": "D"}])
    assert r.status_code == 409 and "시스템" in r.json()["message"]
    # 소분류가 있으면 지울 수 없다(콤보고정은 소분류를 못 지우므로 대분류도 못 지운다)
    fixed = next(r for r in _q(admin) if r["major_cd"] == "1103")
    r = _save(admin, [{**fixed, "_state": "D"}])
    assert r.status_code == 409 and "콤보고정" in r.json()["message"]
    # 다른 대분류의 추가열이 참조하면 지울 수 없다
    assert _save(admin, [_new("7014", "참조되는분류"), _new("7015", "참조하는분류", attr1_name="분류", attr1_type="code",
                                                          attr1_ref="7014")]).status_code == 200
    r = _save(admin, [{"_state": "D", "major_cd": "7014"}])
    assert r.status_code == 409 and "참조" in r.json()["message"]
    # 소분류도 참조도 없으면 지워진다
    assert _save(admin, [{"_state": "D", "major_cd": "7015"}]).status_code == 200
    assert _save(admin, [{"_state": "D", "major_cd": "7014"}]).status_code == 200
    with db() as s:
        assert s.get(SyMajorCode, "7014") is None and s.get(SyMinorCode, "1103001") is not None


def test_extra_columns_rules_6_5(admin):
    r = _save(admin, [_new("7014", attr1_name="구매여부")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attr1_type"
    r = _save(admin, [_new("7014", attr1_name="분류", attr1_type="code")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attr1_ref"
    r = _save(admin, [_new("7014", attr1_name="분류", attr1_type="code", attr1_ref="7099")])
    assert r.status_code == 422
    r = _save(admin, [_new("7014", attr1_name="구매여부", attr1_type="check", attr1_ref="1101")])
    assert r.status_code == 422
    r = _save(admin, [_new("7014", attr1_name="구매여부", attr1_type="check", attr2_name="분류", attr2_type="code",
                           attr2_ref="1101")])
    assert r.status_code == 200, r.text
    row = next(r for r in _q(admin) if r["major_cd"] == "7014")
    assert row["attr1_type"] == "check" and row["attr2_ref"] == "1101"
    # 이름을 지우면 형식·참조도 비운다
    assert _save(admin, [{**row, "_state": "U", "attr2_name": None}]).status_code == 200
    row = next(r for r in _q(admin) if r["major_cd"] == "7014")
    assert row["attr2_type"] is None and row["attr2_ref"] is None


def test_default_combo_and_variant(admin):
    def row():
        return next(r for r in _q(admin) if r["major_cd"] == "1101")

    other = code("1102", "EPC")
    assert _save(admin, [{**row(), "_state": "U", "default_minor_cd": other}]).status_code == 422
    assert _save(admin, [{**row(), "_state": "U", "default_minor_cd": code("1101", "매출처")}]).status_code == 200
    assert _save(admin, [{**row(), "_state": "U", "reg_program_variant": "급여"}]).status_code == 422
    assert _save(admin, [{**row(), "_state": "U", "reg_program_variant": "구매"}]).status_code == 200
    assert row()["reg_program_variant"] == "구매" and row()["default_minor_cd_nm"] == "매출처"


def test_new_major_then_minor_screen_works(admin):
    # 대분류를 만들고 사용자정의코드등록(5.26절)에서 소분류를 붙인다. 번호는 대분류 + 3자리
    assert _save(admin, [_new("7014", "시험분류")]).status_code == 200
    r = admin.post("/api/v1/sy/FrmWSYMinorCode/save", json={"head": {"major_cd": "7014"},
                                                           "sheets": {"minor": [{"_state": "A", "minor_name": "가"}]}})
    assert r.status_code == 200, r.text
    assert code("7014", "가") == "7014001"


def test_read_only_group_and_no_permission(make_user, login_as):
    make_user("acc", ["회계"])
    c = login_as("acc")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert _save(c, [_new("7014")]).status_code == 403
    make_user("prod", ["생산"])
    assert login_as("prod").get(f"{P}/def").status_code == 403
