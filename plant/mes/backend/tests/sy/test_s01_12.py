"""01-12 코드관리 (01 5.12절, 3.1·3.2·7.6절)."""

from __future__ import annotations

import json

from sqlalchemy import select

from plant_common import codes

from mes.modules.sy.models import SyCode, SyCodeMajor, SyDataChangeLog, SyUser

P = "/api/v1/mes/sy/01-12"


def _sysadmin(make_user, login_as, uid="tcdadm"):
    make_user(uid, ["SYSADMIN"])
    return login_as(uid)


def _majors(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    assert r.json()["head"] is None and set(r.json()["sheets"]) == {"major"}  # 왼쪽 목록만
    return {m["major_cd"]: m for m in r.json()["sheets"]["major"]["rows"]}


def _open(c, cd):
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"major_cd": cd}, "from": "major"})
    assert r.status_code == 200, r.text
    return r.json()


def _save(c, head=None, major=(), minor=()):
    return c.post(f"{P}/save", json={"head": head, "sheets": {"major": list(major), "minor": list(minor)}})


def _new_major(cd="1590", name="시험코드", doc="01", **kw):
    return {"_state": "A", "major_cd": cd, "major_name": name, "owner_doc": doc, "code_owner": "MES", **kw}


def _minor(c, cd):
    return {m["code_name"]: m for m in _open(c, cd)["sheets"]["minor"]["rows"]}


def _changes(db, table):
    with db() as s:
        return [r for r in s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == table).order_by(SyDataChangeLog.log_seq))]


def test_def(make_user, login_as):  # 01 5.12: 버튼·조회조건·열
    c = _sysadmin(make_user, login_as)
    d = c.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save", "delete_row"] and d["layout"]["left"] == ["major"]
    assert [f["label"] for f in d["cond"]] == ["대분류명", "담당 문서", "코드 주인"]
    cols = {s["id"]: [f["label"] for f in s["columns"] if not f.get("hidden")] for s in d["sheets"]}
    assert cols["major"][:5] == ["대분류코드", "대분류명", "담당 문서", "코드 주인", "고정"]
    assert "추가열1 이름" in cols["major"] and "추가열5 형식" in cols["major"]
    assert cols["minor"] == ["소분류코드", "소분류명", "순서", "사용여부", "비고", "최종 수신일시"]


def test_query_filters_and_wildcard(make_user, login_as):  # 5.12 조회조건: %조업%
    c = _sysadmin(make_user, login_as)
    names = {m["major_name"] for m in _majors(c, major_name="%조업%").values()}
    assert {"조업구분", "조업패턴"} <= names and "사용자상태" not in names
    assert "사용자상태" in {m["major_name"] for m in _majors(c, major_name="사용자").values()}  # %가 없으면 포함
    erp = _majors(c, code_owner="ERP")
    assert "2001" in erp and all(m["code_owner"] == "ERP" for m in erp.values())
    mes01 = _majors(c, code_owner="MES", owner_doc="01")
    assert "1501" in mes01 and all(m["owner_doc"] == "01" and m["code_owner"] == "MES" for m in mes01.values())
    assert mes01["1501"]["is_fixed"] is True and mes01["1501"]["updated_at"]


def test_open_major_with_extra_columns(make_user, login_as):  # 5.12 추가 열(1511 수준)
    c = _sysadmin(make_user, login_as)
    b = _open(c, "1511")
    assert b["head"] == {"major_cd": "1511"}
    cols = b["sheets"]["minor"]["columns"]
    assert [x["label"] for x in cols if not x.get("hidden")] == ["소분류코드", "소분류명", "순서", "사용여부", "수준", "비고", "최종 수신일시"]
    rows = {r["code_name"]: r for r in b["sheets"]["minor"]["rows"]}
    assert rows["공개"]["code_cd"] == "1511001" and rows["통제기술"]["attr1"] == "4"
    ro = {x["name"]: x.get("readonly") for x in cols}
    assert ro["code_name"] is None or ro["code_name"] is False
    assert ro["use_yn"] is True and ro["attr1"] is True and ro["remark"] is True  # 고정: 이름·순서만
    assert _open(c, "2001")["sheets"]["minor"]["columns"][1].get("readonly") is True  # ERP 주인은 모두 회색


def test_new_major_and_minors(make_user, login_as, db):  # 5.12 소분류코드는 대분류 4 + 순번 3, 데이터 변경 기록
    c = _sysadmin(make_user, login_as)
    r = _save(c, major=[_new_major(
        attr1_name="사용", attr1_type="check", attr2_name="약어", attr2_type="text", attr3_name="값", attr3_type="number",
        attr4_name="등급", attr4_type="code", attr4_ref="1511")])
    assert r.status_code == 200, r.text
    m = _majors(c)["1590"]
    assert (m["major_name"], m["code_owner"], m["is_fixed"], m["owner_doc"]) == ("시험코드", "MES", False, "01")
    assert m["updated_by_nm"]
    head = {"major_cd": "1590"}
    r = _save(c, head, minor=[
        {"_state": "A", "code_name": "하나", "sort_order": 1, "attr1": True, "attr2": "AB", "attr3": "12.50", "attr4": codes.code("1511", "사내")},
        {"_state": "A", "code_name": "둘", "sort_order": 2, "use_yn": False, "remark": "메모"},
    ])
    assert r.status_code == 200, r.text
    rows = _minor(c, "1590")
    assert rows["하나"]["code_cd"] == "1590001" and rows["둘"]["code_cd"] == "1590002"
    assert rows["하나"]["attr1"] is True and rows["하나"]["attr2"] == "AB" and rows["하나"]["attr3"] == "12.5"
    assert rows["하나"]["attr4"] == codes.code("1511", "사내") and rows["하나"]["attr4_nm"] == "사내"
    assert rows["둘"]["use_yn"] is False and rows["둘"]["remark"] == "메모" and rows["둘"]["attr1"] is False or rows["둘"]["attr1"] is None
    assert codes.code("1590", "하나") == "1590001"  # 공용 코드 사전이 다시 읽혔다
    # 세 번째는 이어서 003
    assert _save(c, head, minor=[{"_state": "A", "code_name": "셋"}]).status_code == 200
    assert _minor(c, "1590")["셋"]["code_cd"] == "1590003"
    # 데이터 변경 기록
    kinds = {(x.table_name, x.work_kind) for x in _changes(db, "sy_code_major") + _changes(db, "sy_code")}
    assert ("sy_code_major", "추가") in kinds and ("sy_code", "추가") in kinds


def test_minor_update_with_log(make_user, login_as, db):  # 5.12, 7.15 코드의 변경은 데이터 변경 기록
    c = _sysadmin(make_user, login_as)
    assert _save(c, major=[_new_major()]).status_code == 200
    head = {"major_cd": "1590"}
    assert _save(c, head, minor=[{"_state": "A", "code_name": "가"}]).status_code == 200
    row = _minor(c, "1590")["가"]
    r = _save(c, head, minor=[{**row, "_state": "U", "code_name": "가나", "sort_order": 7, "use_yn": False}])
    assert r.status_code == 200, r.text
    row = _minor(c, "1590")["가나"]
    assert row["code_cd"] == "1590001" and row["sort_order"] == 7 and row["use_yn"] is False
    log = [x for x in _changes(db, "sy_code") if x.work_kind == "수정" and x.row_key == "1590001"]
    assert len(log) == 1 and json.loads(log[0].changes)["code_name"] == ["가", "가나"]


def test_minor_name_unique_in_major(make_user, login_as):  # 코드는 이름으로 찾는다(7.6)
    c = _sysadmin(make_user, login_as)
    assert _save(c, major=[_new_major()]).status_code == 200
    head = {"major_cd": "1590"}
    assert _save(c, head, minor=[{"_state": "A", "code_name": "가"}]).status_code == 200
    r = _save(c, head, minor=[{"_state": "A", "code_name": "가"}])
    e = r.json()["errors"][0]
    assert r.status_code == 422 and (e["block"], e["row"], e["field"]) == ("minor", 0, "code_name")
    r = _save(c, head, minor=[{"_state": "A", "code_name": "나"}, {"_state": "A", "code_name": "나"}])
    assert r.status_code == 422 and r.json()["errors"][0]["row"] == 1
    r = _save(c, head, minor=[{"_state": "A"}])  # 소분류명은 필수
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "code_name"
    assert _save(c, None, minor=[{"_state": "A", "code_name": "x"}]).status_code == 404  # 대분류를 고르지 않음


def test_extra_value_validation(make_user, login_as):  # 추가 열 값의 형식
    c = _sysadmin(make_user, login_as)
    r = _save(c, major=[_new_major(attr1_name="값", attr1_type="number", attr2_name="등급", attr2_type="code", attr2_ref="1511")])
    assert r.status_code == 200, r.text
    head = {"major_cd": "1590"}
    r = _save(c, head, minor=[{"_state": "A", "code_name": "가", "attr1": "abc"}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attr1"
    r = _save(c, head, minor=[{"_state": "A", "code_name": "가", "attr2": codes.code("1501", "잠김")}])  # 다른 대분류의 코드
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attr2"
    assert _save(c, head, minor=[{"_state": "A", "code_name": "가", "attr1": "3", "attr2": ""}]).status_code == 200


def test_new_major_number_rule(make_user, login_as):  # 3.1: 첫 자리 = 담당 문서, 둘째 자리 5, 끝 두 자리 순번
    c = _sysadmin(make_user, login_as)
    for cd, doc, field in [("1490", "01", "major_cd"), ("1500", "01", "major_cd"), ("159", "01", "major_cd"),
                           ("7590", "01", "major_cd"), ("1590", "02", "owner_doc"), ("2590", "01", "owner_doc")]:
        r = _save(c, major=[_new_major(cd, doc=doc)])
        assert r.status_code == 422, (cd, doc)
        e = r.json()["errors"][0]
        assert (e["block"], e["row"], e["field"]) == ("major", 0, field), (cd, doc, e)
    r = _save(c, major=[_new_major("1501")])  # 이미 있는 번호
    assert r.status_code == 422 and "이미" in r.json()["errors"][0]["message"]
    r = _save(c, major=[_new_major("1590", code_owner="ERP")])  # ERP 대분류는 여기서 더하지 않는다
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "code_owner"
    assert _save(c, major=[_new_major("6597", doc="06")]).status_code == 200
    r = _save(c, major=[_new_major("1591", attr1_name="값")])  # 형식이 없는 추가 열
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attr1_type"
    r = _save(c, major=[_new_major("1591", attr1_name="값", attr1_type="code", attr1_ref="9999")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attr1_ref"


def test_erp_major_is_read_only(make_user, login_as):  # 5.12 코드 주인이 ERP인 대분류는 읽기만
    c = _sysadmin(make_user, login_as)
    b = _open(c, "2001")
    row = b["sheets"]["minor"]["rows"][0]
    assert "erp_changed_at" in row  # 최종 수신일시 열
    r = _save(c, {"major_cd": "2001"}, minor=[{**row, "_state": "U", "code_name": "바꿈"}])
    assert r.status_code == 409 and "읽기만" in r.json()["message"]
    assert _save(c, {"major_cd": "2001"}, minor=[{"_state": "A", "code_name": "더함"}]).status_code == 409
    m = _majors(c, code_owner="ERP")["2001"]
    assert _save(c, major=[{**m, "_state": "U", "major_name": "바꿈"}]).status_code == 409
    assert _save(c, major=[{**m, "_state": "D"}]).status_code == 409


def test_fixed_major_only_name_and_order(make_user, login_as):  # 5.12 고정은 이름·순서만
    c = _sysadmin(make_user, login_as)
    rows = _minor(c, "1506")
    night = rows["야간"]
    head = {"major_cd": "1506"}
    r = _save(c, head, minor=[{**night, "_state": "U", "code_name": "야간근무", "sort_order": 9}])
    assert r.status_code == 200, r.text
    assert _minor(c, "1506")["야간근무"]["sort_order"] == 9
    night = _minor(c, "1506")["야간근무"]
    for bad, field in [({"use_yn": False}, "use_yn"), ({"remark": "메모"}, "remark")]:
        r = _save(c, head, minor=[{**night, "_state": "U", **bad}])
        assert r.status_code == 422 and r.json()["errors"][0]["field"] == field
    assert _save(c, head, minor=[{"_state": "A", "code_name": "새"}]).status_code == 422
    assert _save(c, head, minor=[{**night, "_state": "D"}]).status_code == 422
    m = _majors(c, code_owner="MES")["1506"]
    assert _save(c, major=[{**m, "_state": "U", "major_name": "조업구분(바꿈)"}]).status_code == 200  # 이름은 고친다
    assert _majors(c)["1506"]["major_name"] == "조업구분(바꿈)"
    m = _majors(c)["1506"]
    r = _save(c, major=[{**m, "_state": "U", "attr1_name": "더함", "attr1_type": "text"}])  # 추가 열 정의는 못 바꾼다
    assert r.status_code == 409
    assert _save(c, major=[{**m, "_state": "D"}]).status_code == 409


def test_used_minor_cannot_be_deleted_but_can_be_disabled(make_user, login_as, db):  # 5.12 쓰는 소분류는 끈다
    c = _sysadmin(make_user, login_as)
    assert _save(c, major=[_new_major()]).status_code == 200
    head = {"major_cd": "1590"}
    assert _save(c, head, minor=[{"_state": "A", "code_name": "쓰는중"}, {"_state": "A", "code_name": "안쓴다"}]).status_code == 200
    rows = _minor(c, "1590")
    u = make_user("tcdu", ["VIEWER"])
    with db() as s:
        s.get(SyUser, u.user_seq).prev_status = rows["쓰는중"]["code_cd"]  # 다른 표(sy_user)가 이 코드를 가리킨다
    r = _save(c, head, minor=[{**rows["쓰는중"], "_state": "D"}])
    assert r.status_code == 409 and "sy_user" in r.json()["message"] and "사용여부" in r.json()["message"]
    assert _save(c, head, minor=[{**rows["쓰는중"], "_state": "U", "use_yn": False}]).status_code == 200
    assert _minor(c, "1590")["쓰는중"]["use_yn"] is False
    assert _save(c, head, minor=[{**rows["안쓴다"], "_state": "D"}]).status_code == 200  # 안 쓰면 지운다
    assert "안쓴다" not in _minor(c, "1590")
    # 대분류를 지울 때도 쓰는 소분류가 있으면 막는다
    m = _majors(c)["1590"]
    r = _save(c, major=[{**m, "_state": "D"}])
    assert r.status_code == 409 and "대분류를 지울 수 없습니다" in r.json()["message"]


def test_unused_major_can_be_deleted(make_user, login_as, db):  # 소분류와 함께 지운다
    c = _sysadmin(make_user, login_as)
    assert _save(c, major=[_new_major()]).status_code == 200
    assert _save(c, {"major_cd": "1590"}, minor=[{"_state": "A", "code_name": "가"}]).status_code == 200
    m = _majors(c)["1590"]
    assert _save(c, major=[{**m, "_state": "D"}]).status_code == 200
    assert "1590" not in _majors(c)
    with db() as s:
        assert s.scalars(select(SyCode).where(SyCode.major_cd == "1590")).first() is None
    assert any(x.work_kind == "삭제" and x.row_key == "1590" for x in _changes(db, "sy_code_major"))
    # 다른 대분류의 추가 열이 가리키면 못 지운다
    assert _save(c, major=[_new_major("1592")]).status_code == 200
    assert _save(c, major=[_new_major("1593", attr1_name="참조", attr1_type="code", attr1_ref="1592")]).status_code == 200
    r = _save(c, major=[{**_majors(c)["1592"], "_state": "D"}])
    assert r.status_code == 409 and "1593" in r.json()["message"]


def test_major_update_rules(make_user, login_as):  # 이름·담당 문서·추가 열 정의를 고친다
    c = _sysadmin(make_user, login_as)
    assert _save(c, major=[_new_major()]).status_code == 200
    m = _majors(c)["1590"]
    r = _save(c, major=[{**m, "_state": "U", "major_name": "새 이름", "attr1_name": "열", "attr1_type": "text"}])
    assert r.status_code == 200, r.text
    m = _majors(c)["1590"]
    assert m["major_name"] == "새 이름" and m["attr1_name"] == "열" and m["attr1_type"] == "text"
    assert _open(c, "1590")["sheets"]["minor"]["columns"][4]["label"] == "열"
    r = _save(c, major=[{**m, "_state": "U", "owner_doc": "03"}])  # 첫 자리 1은 담당 문서 01
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "owner_doc"
    r = _save(c, major=[{**m, "_state": "U", "updated_at": "2001-01-01T00:00:00"}])
    assert r.status_code == 409


def test_minor_optimistic_lock(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    assert _save(c, major=[_new_major()]).status_code == 200
    head = {"major_cd": "1590"}
    assert _save(c, head, minor=[{"_state": "A", "code_name": "가"}]).status_code == 200
    row = _minor(c, "1590")["가"]
    r = _save(c, head, minor=[{**row, "_state": "U", "code_name": "나", "updated_at": "2001-01-01T00:00:00"}])
    assert r.status_code == 409


def test_open_unknown_major_404(make_user, login_as):
    c = _sysadmin(make_user, login_as)
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"major_cd": "0000"}, "from": "major"})
    assert r.status_code == 404


def test_permissions_403(make_user, login_as):  # 01-12는 SYSADMIN만 RW(8.1)
    make_user("tcdv", ["VIEWER"])
    c = login_as("tcdv")
    assert c.get(f"{P}/def").status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert _save(c, major=[_new_major()]).status_code == 403
    make_user("tcdp", ["PRODCTL"])
    assert login_as("tcdp").get(f"{P}/def").status_code == 403
    make_user("tcdq", ["QAMGR"])
    assert login_as("tcdq").post(f"{P}/query", json={"cond": {}}).status_code == 403
