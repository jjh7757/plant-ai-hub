"""회계단위및전표관리단위 (ERP 01 5.3절, 3.1절의 1:1) — 왼쪽 회계단위 + 오른쪽 전표관리단위."""

from sqlalchemy import select

from erp.modules.da.models import DaAccUnit, DaSlipUnit
from erp.modules.da.services import IN_USE, register_in_use_check

from tests.hr.orghelp import seq_of_reg

P = "/api/v1/sy/FrmWSYAccUnit"
MAIN = "9999900010"


def _acc_rows(admin):
    q = admin.post(f"{P}/query", json={"cond": {}}).json()
    assert q["head"] is None  # 왼쪽 목록 배치: 키 없는 조회는 head가 null
    return q["sheets"]["acc"]["rows"]


def _new_acc(admin, db, cd="A02", name="별도 회계", reg=MAIN):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [
        {"_state": "A", "acc_unit_cd": cd, "acc_unit_name": name, "biz_reg_seq": seq_of_reg(db, reg), "use_yn": True}]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def test_def_layout_and_query(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["layout"]["left"] == ["acc"] and [s["id"] for s in d["sheets"]] == ["acc", "slip"]
    assert d["sheets"][0]["select_query"] is True
    rows = _acc_rows(admin)
    assert [(r["acc_unit_cd"], r["biz_reg_no"]) for r in rows] == [("A01", MAIN)]
    q = admin.post(f"{P}/query", json={"cond": {}, "key": {"acc_unit_seq": rows[0]["acc_unit_seq"]}, "from": "acc"}).json()
    assert q["head"]["acc_unit_cd"] == "A01" and list(q["sheets"]) == ["slip"]  # 오른쪽 시트만
    assert [r["slip_unit_name"] for r in q["sheets"]["slip"]["rows"]] == ["본사"]


def test_add_acc_then_one_slip_unit_only(admin, db):
    key = _new_acc(admin, db)
    head = {"acc_unit_seq": key["acc_unit_seq"]}
    # 새 회계단위의 전표관리단위는 회계단위를 먼저 저장한 뒤 만든다
    r = admin.post(f"{P}/save", json={"head": head, "sheets": {"slip": [{"_state": "A", "slip_unit_name": "별도 전표단위", "use_yn": True}]}})
    assert r.status_code == 200, r.text
    # 3.1 규칙: 전표관리단위는 회계단위 하나에 하나(1:1)
    r = admin.post(f"{P}/save", json={"head": head, "sheets": {"slip": [{"_state": "A", "slip_unit_name": "둘째"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["block"] == "slip"
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"slip": [{"_state": "A", "slip_unit_name": "고른 회계단위 없음"}]}})
    assert r.status_code == 422
    # 헤더의 코드로도 찾는다
    r = admin.post(f"{P}/save", json={"head": {"acc_unit_cd": "A01"}, "sheets": {"slip": [{"_state": "A", "slip_unit_name": "셋째"}]}})
    assert r.status_code == 422  # A01에는 이미 하나가 있다


def test_code_unique_and_required(admin, db):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [
        {"_state": "A", "acc_unit_cd": "A01", "acc_unit_name": "중복", "biz_reg_seq": seq_of_reg(db, MAIN)}]}})
    assert r.status_code == 422 and r.json()["errors"][0] == {
        "block": "acc", "row": 0, "field": "acc_unit_cd", "message": "회계단위코드 A01가 이미 있습니다."}
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [{"_state": "A", "acc_unit_cd": "A09"}]}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"acc_unit_name", "biz_reg_seq"}


def test_used_acc_and_slip_cannot_be_deleted(admin, db):
    # 5.3 규칙: 사업단위가 쓰는 회계단위는 지울 수 없고 사용여부만 끈다
    a01 = _acc_rows(admin)[0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [{**a01, "_state": "D"}]}})
    assert r.status_code == 409 and "사업단위" in r.json()["message"]
    # 전표가 쓰는 전표관리단위(05가 register_in_use_check로 등록)는 지울 수 없다
    key = _new_acc(admin, db)
    head = {"acc_unit_seq": key["acc_unit_seq"]}
    admin.post(f"{P}/save", json={"head": head, "sheets": {"slip": [{"_state": "A", "slip_unit_name": "전표단위"}]}})
    slip = admin.post(f"{P}/query", json={"cond": {}, "key": key}).json()["sheets"]["slip"]["rows"][0]
    register_in_use_check("da_slip_unit", lambda s, seq: "전표가 있는 전표관리단위")
    try:
        r = admin.post(f"{P}/save", json={"head": head, "sheets": {"slip": [{**slip, "_state": "D"}]}})
        assert r.status_code == 409 and "전표" in r.json()["message"]
        acc = next(x for x in _acc_rows(admin) if x["acc_unit_cd"] == "A02")
        r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [{**acc, "_state": "D"}]}})
        assert r.status_code == 409
    finally:
        IN_USE.pop("da_slip_unit", None)
    # 사용하지 않으면 회계단위와 그 전표관리단위가 함께 지워진다
    acc = next(x for x in _acc_rows(admin) if x["acc_unit_cd"] == "A02")
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [{**acc, "_state": "D"}]}})
    assert r.status_code == 200, r.text
    with db() as s:
        assert s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A02")).first() is None
        assert len(s.scalars(select(DaSlipUnit)).all()) == 1


def test_use_yn_can_be_turned_off(admin):
    a01 = _acc_rows(admin)[0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"acc": [{**a01, "_state": "U", "use_yn": False}]}})
    assert r.status_code == 200, r.text
    assert _acc_rows(admin)[0]["use_yn"] is False


def test_permission(make_user, login_as):
    make_user("nobody", ["생산"])
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    make_user("acct", ["회계"])
    c = login_as("acct")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"acc": []}}).status_code == 403
