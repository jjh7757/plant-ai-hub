"""환경설정 (ERP 01 5.29절) — 왼쪽 트리 + 값 시트. 값의 형식, 개발자 항목 분리, 변경 기록."""

import json

from sqlalchemy import select

from plant_common.settings import env_bool, env_int, env_value

from erp.modules.sy.models import SyDataChangeLog, SyEnv

P = "/api/v1/sy/FrmWSYEnv"


def _nodes(c):
    return c.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["node"]["rows"]


def _open(c, path):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"node_path": path}, "from": "node"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["env"]["rows"]


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"env": rows}})


def _row(rows, name):
    return next(r for r in rows if r["env_name"] == name)


def test_def_layout_and_jumps(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "설정" and d["layout"]["left"] == ["node"]
    assert d["sheets"][0]["select_query"] is True
    assert [j["target"] for j in d["jumps"]] == ["FrmWSYCodeInitial", "FrmWSYConfirmUse"]


def test_tree_hides_developer_nodes_5_29(admin):
    # 5.29 규칙: 그룹웨어·연동 노드와 개발자 항목은 환경설정(개발자)에서만 보인다
    names = [n["node_path"] for n in _nodes(admin)]
    assert "운영공통" in names and "운영공통/법인초기설정" in names and "운영공통/코드별이니셜등록" in names
    assert "그룹웨어" not in names and "연동" not in names
    r = admin.post(f"{P}/query", json={"cond": {}, "key": {"node_path": "연동"}, "from": "node"})
    assert r.status_code == 403
    rows = _open(admin, "운영공통")
    assert {r["env_name"] for r in rows} >= {"사용자ID생성기준", "거래처 사업자번호 중복 허용"}
    assert all(not r["is_developer"] for r in rows)


def test_value_by_type_and_effect(admin, db):
    # 5.29 규칙: 값 칸은 항목 형식(체크·숫자·텍스트·코드)에 맞아야 한다. 저장한 값은 코드가 바로 읽는다
    rows = _open(admin, "운영공통")
    dup = _row(rows, "거래처 사업자번호 중복 허용")
    assert _save(admin, [{**dup, "_state": "U", "env_value": True}]).status_code == 200
    with db() as s:
        assert env_bool("DA_CUST_BIZNO_DUP_ALLOW", False, session=s) is True
    ck = _row(_open(admin, "운영공통"), "품번·품명·규격 중복 체크 기준")
    r = _save(admin, [{**ck, "_state": "U", "env_value": "아무거나"}])
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "env"
    assert _save(admin, [{**ck, "_state": "U", "env_value": "품번+품명+규격"}]).status_code == 200
    with db() as s:
        assert env_value("DA_ITEM_DUP_CHECK", session=s) == "품번+품명+규격"
    # 숫자: 회기시작월은 1~12
    fm = _row(_open(admin, "운영공통/법인초기설정"), "회기시작월")
    assert _save(admin, [{**fm, "_state": "U", "env_value": "13"}]).status_code == 422
    assert _save(admin, [{**fm, "_state": "U", "env_value": "abc"}]).status_code == 422
    assert _save(admin, [{**fm, "_state": "U", "env_value": "4"}]).status_code == 200
    with db() as s:
        assert env_int("SY_FISCAL_START_MONTH", 1, session=s) == 4
    # 코드: 같은 대분류(1005)의 코드만
    basis = _row(_open(admin, "운영공통"), "사용자ID생성기준")
    assert _save(admin, [{**basis, "_state": "U", "env_value": "1004001"}]).status_code == 422
    assert _save(admin, [{**basis, "_state": "U", "env_value": "1005002"}]).status_code == 200


def test_rows_fixed_and_developer_items_protected(admin, db):
    rows = _open(admin, "운영공통")
    # 항목은 더하거나 지우지 않는다(코드가 읽는 키)
    assert _save(admin, [{"_state": "A", "env_name": "새", "env_value": "1"}]).status_code == 409
    assert _save(admin, [{**rows[0], "_state": "D"}]).status_code == 409
    # 개발자 항목은 이 화면으로 고칠 수 없다(요청을 꾸며 보내도 서버가 막는다)
    with db() as s:
        dev = s.scalars(select(SyEnv).where(SyEnv.env_key == "IF_RETRY_MAX")).one()
        sent = {"env_seq": dev.env_seq, "env_value": "9", "_state": "U"}
    assert _save(admin, [sent]).status_code == 403
    with db() as s:
        assert env_int("IF_RETRY_MAX", 0, session=s) == 6


def test_change_recorded_7_8(admin, db):
    # 7.8절: 환경설정 값의 변경은 sy_data_change_log에 남는다
    fm = _row(_open(admin, "운영공통/법인초기설정"), "회기시작월")
    assert _save(admin, [{**fm, "_state": "U", "env_value": "7"}]).status_code == 200
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env",
                                                              SyDataChangeLog.work_kind == "수정")))
        assert any(json.loads(x.changes).get("env_value") == ["1", "7"] for x in logs)
    hist = admin.get("/api/v1/sy/change-log", params={"program_id": "FrmWSYEnv", "table": "sy_env",
                                                      "key": str(fm["env_seq"])}).json()["rows"]
    assert any(h["field"] == "env_value" and h["after"] == "7" for h in hist)


def test_jump_to_child_screen(admin):
    rows = _nodes(admin)
    node = next(r for r in rows if r["node_path"] == "운영공통/코드별이니셜등록")
    r = admin.post(f"{P}/jump/to_code_initial", json={"rows": [node]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWSYCodeInitial", "cond": {}}  # 응답 ③
    # 다른 노드에서는 열 수 없다
    other = next(r for r in rows if r["node_path"] == "운영공통")
    assert admin.post(f"{P}/jump/to_code_initial", json={"rows": [other]}).status_code == 422


def test_read_only_group_cannot_save(make_user, login_as):
    # 8.1절: 회계 그룹은 [운영] 사용자정의코드/운영정보 R. 읽기는 되고 저장은 403
    make_user("acc", ["회계"])
    c = login_as("acc")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is False
    rows = _open(c, "운영공통/법인초기설정")
    assert _save(c, [{**rows[0], "_state": "U", "env_value": "KRW"}]).status_code == 403


def test_no_permission_group_forbidden(make_user, login_as):
    make_user("prod", ["생산"])
    c = login_as("prod")
    assert c.get(f"{P}/def").status_code == 403
