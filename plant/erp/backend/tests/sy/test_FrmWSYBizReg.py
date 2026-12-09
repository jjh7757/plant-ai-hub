"""사업자정보 (ERP 01 5.2절) — 시트 입력 화면."""

from sqlalchemy import select

from erp.modules.da.models import DaBizReg

from tests.hr.orghelp import seq_of_reg

P = "/api/v1/sy/FrmWSYBizReg"
MAIN, SECOND = "9999900010", "9999900024"  # seed의 두 사업자(검증번호만 맞춘 가짜 번호)


def _row(no, name="새 사업자", **kw):
    return {"_state": "A", "biz_reg_name": name, "biz_reg_no": no, "ceo_name": "대표", "is_main": False, "use_yn": True, **kw}


def _q(admin, **cond):
    return admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]


def test_def_and_query_conditions(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["name"] for c in d["cond"]] == ["biz_reg_name", "biz_reg_no"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "사업자명", "사업자번호", "종사업장번호", "대표자", "업태", "종목", "주소", "전화", "주사업장여부", "사용여부"]
    assert [r["biz_reg_no"] for r in _q(admin)] == [MAIN, SECOND]
    assert [r["biz_reg_no"] for r in _q(admin, biz_reg_no="99999-00024")] == [SECOND]
    assert [r["biz_reg_no"] for r in _q(admin, biz_reg_name="본사")] == [MAIN]


def test_check_digit_and_length(admin):
    # 5.2 규칙: 사업자번호는 10자리이고 검증번호를 확인한다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("9999900011"), _row("12345")]}})
    assert r.status_code == 422
    assert [(e["row"], e["field"]) for e in r.json()["errors"]] == [(0, "biz_reg_no"), (1, "biz_reg_no")]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("999-99-00039", "하이픈 입력")]}})
    assert r.status_code == 200, r.text
    assert "9999900039" in [x["biz_reg_no"] for x in _q(admin)]  # 하이픈은 빼고 저장


def test_duplicate_number_and_sub_number(admin):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row(MAIN)]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "biz_reg_no"
    # 같은 사업자번호도 종사업장번호가 다르면 다른 사업장(테이블의 유일 키는 번호+종사업장번호)
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row(MAIN, "본사 종사업장", sub_biz_no="0001")]}})
    assert r.status_code == 200, r.text
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("9999900039", "a"), _row("9999900039", "b")]}})
    assert r.status_code == 422  # 같은 요청 안의 중복


def test_exactly_one_main(admin):
    rows = _q(admin)
    second = next(r for r in rows if r["biz_reg_no"] == SECOND)
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**second, "_state": "U", "is_main": True}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "is_main"
    main = next(r for r in rows if r["biz_reg_no"] == MAIN)
    # 한 번에 주사업장을 옮기면 된다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [
        {**main, "_state": "U", "is_main": False}, {**second, "_state": "U", "is_main": True}]}})
    assert r.status_code == 200, r.text
    assert [x["biz_reg_no"] for x in _q(admin) if x["is_main"]] == [SECOND]
    # 주사업장을 끄기만 하면(하나도 없게) 거절
    cur = next(x for x in _q(admin) if x["is_main"])
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**cur, "_state": "U", "is_main": False}]}})
    assert r.status_code == 422


def test_used_biz_reg_cannot_be_deleted(admin, db):
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("9999900039", "미사용")]}})
    rows = _q(admin)
    third = next(r for r in rows if r["biz_reg_no"] == "9999900039")
    second = next(r for r in rows if r["biz_reg_no"] == SECOND)
    # 5.2 규칙: 사업단위(3공장 P3)가 쓰는 사업자는 지울 수 없다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**second, "_state": "D"}]}})
    assert r.status_code == 409 and "사업단위" in r.json()["message"]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**third, "_state": "D"}]}})
    assert r.status_code == 200
    with db() as s:
        assert s.scalars(select(DaBizReg).where(DaBizReg.biz_reg_no == "9999900039")).first() is None
    assert seq_of_reg(db, MAIN)


def test_required_and_permission(admin, make_user, login_as):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{"_state": "A", "biz_reg_no": "9999900039"}]}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} >= {"biz_reg_name", "ceo_name"}
    make_user("nobody", ["구매/수입"])
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    make_user("acct", ["회계"])
    c = login_as("acct")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row("9999900039")]}}).status_code == 403
