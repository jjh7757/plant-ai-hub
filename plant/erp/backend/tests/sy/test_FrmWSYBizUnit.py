"""사업단위등록 (ERP 01 5.4절, 9.2~9.4절) — 시트 입력 화면과 IF-GW-01·IF-PMS-01·IF-MES-01 대기열."""

from sqlalchemy import select

from erp.modules.da.models import DaAccUnit, DaBizUnit, DaWh
from erp.modules.da.services import IN_USE, register_in_use_check
from erp.modules.sy.models import SyEnv

from plant_common.codes import code

from tests.hr.orghelp import outbox_rows, seq_of_bu, seq_of_reg

P = "/api/v1/sy/FrmWSYBizUnit"


def _rows(admin, **cond):
    return admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]


def _new(db, cd, name="새 사업단위", factory=False, **kw):
    with db() as s:
        a01 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        acc, reg = a01.acc_unit_seq, a01.biz_reg_seq
    return {"_state": "A", "biz_unit_cd": cd, "biz_unit_name": name, "acc_unit_seq": acc, "biz_reg_seq": reg,
            "biz_unit_kind": code("1023", "공장" if factory else "사무소"), "is_factory": factory, "use_yn": True, **kw}


def test_def_and_query_conditions(admin, db):
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["name"] for c in d["cond"]] == ["acc_unit_seq", "biz_unit_name"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels == ["사업단위코드", "사업단위명", "회계단위", "사업자", "사업단위구분", "생산여부", "주소", "순서", "사용여부"]
    rows = _rows(admin)
    assert [(r["biz_unit_cd"], r["is_factory"]) for r in rows] == [("P1", True), ("P2", True), ("P3", True), ("S1", False)]
    assert rows[0]["acc_unit_cd"] == "A01" and rows[0]["biz_unit_kind_nm"] == "본사" and rows[2]["biz_reg_no"] == "9999900024"
    assert [r["biz_unit_cd"] for r in _rows(admin, biz_unit_name="공장")] == ["P1", "P2", "P3"]
    with db() as s:
        a = s.scalars(select(DaBizUnit)).first().acc_unit_seq
    assert len(_rows(admin, acc_unit_seq=a)) == 4


def test_save_queues_gw_pms_and_mes_only_for_factory(admin, db):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [
        _new(db, "P4", "4공장", True), _new(db, "S2", "부산사무소", False)]}})
    assert r.status_code == 200, r.text
    gw = {o["key"]: o for o in outbox_rows(db, "IF-GW-01")}
    pms = {o["key"]: o for o in outbox_rows(db, "IF-PMS-01")}
    mes = {o["key"]: o for o in outbox_rows(db, "IF-MES-01")}
    assert set(gw) == {"biz-units:P4", "biz-units:S2"} and set(pms) == set(gw)  # 5.4 규칙: 저장하면 GW·PMS 대기열
    assert set(mes) == {"biz-units:P4"}  # 생산여부가 켜진 사업단위만 MES(9.4절)
    row = gw["biz-units:P4"]["payload"]
    assert row["bundle"] == "biz-units" and row["batch_kind"] == "즉시"
    assert row["rows"][0]["biz_unit_cd"] == "P4" and row["rows"][0]["use_yn"] is True and row["rows"][0]["changed_at"]
    assert pms["biz-units:P4"]["payload"]["kind"] == "diff" and pms["biz-units:P4"]["payload"]["biz_units"][0]["biz_unit_name"] == "4공장"


def test_gw_org_sync_environment(admin, db):
    # 9.2절: 대상 사업단위는 환경설정 `조직도연결관리`를 따른다
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "SY_GW_ORG_SYNC_BIZ_UNITS")).one().env_value = "P1,S1"
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_new(db, "P4", "4공장", True)]}})
    assert outbox_rows(db, "IF-GW-01") == []  # 대상 밖
    assert len(outbox_rows(db, "IF-PMS-01")) == 1  # PMS는 전부
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "SY_GW_ORG_SYNC")).one().env_value = "0"
        s.scalars(select(SyEnv).where(SyEnv.env_key == "SY_GW_ORG_SYNC_BIZ_UNITS")).one().env_value = ""
    row = _rows(admin)[0]
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**row, "_state": "U", "biz_unit_name": "본사 1공장"}]}})
    assert outbox_rows(db, "IF-GW-01") == []  # 그룹웨어 조직도 동기화를 끄면 아무것도 쌓지 않는다


def test_code_unique_and_required(admin, db):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_new(db, "P1", "중복")]}})
    assert r.status_code == 422 and r.json()["errors"][0] == {
        "block": "sheet1", "row": 0, "field": "biz_unit_cd", "message": "사업단위코드 P1가 이미 있습니다."}  # 7.6
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{"_state": "A", "biz_unit_cd": "Z9"}]}})
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} == {"biz_unit_name", "acc_unit_seq", "biz_reg_seq", "biz_unit_kind"}
    bad = _new(db, "Z8", acc_unit_seq=99999, biz_reg_seq=99999)
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [bad]}})
    assert {e["field"] for e in r.json()["errors"]} == {"acc_unit_seq", "biz_reg_seq"}


def test_acc_unit_locked_after_documents(admin, db):
    # 5.4 규칙: 회계단위는 사업단위에 문서가 생긴 뒤 바꿀 수 없다
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_new(db, "P4", "4공장", True)]}})
    admin.post("/api/v1/sy/FrmWSYAccUnit/save", json={"head": None, "sheets": {"acc": [
        {"_state": "A", "acc_unit_cd": "A02", "acc_unit_name": "둘째", "biz_reg_seq": seq_of_reg(db, "9999900010")}]}})
    with db() as s:
        a2 = s.scalars(select(DaAccUnit).where(DaAccUnit.acc_unit_cd == "A02")).one().acc_unit_seq
    p4 = next(r for r in _rows(admin) if r["biz_unit_cd"] == "P4")
    # 문서가 없을 때는 바꿀 수 있다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**p4, "_state": "U", "acc_unit_seq": a2}]}})
    assert r.status_code == 200, r.text
    p4 = next(r for r in _rows(admin) if r["biz_unit_cd"] == "P4")
    with db() as s:  # 사업단위의 문서(창고)가 생겼다
        s.add(DaWh(wh_cd="W9", wh_name="창고", biz_unit_seq=p4["biz_unit_seq"]))
    a1 = next(r for r in _rows(admin) if r["biz_unit_cd"] == "P1")["acc_unit_seq"]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**p4, "_state": "U", "acc_unit_seq": a1}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acc_unit_seq" and "da_wh" in r.json()["errors"][0]["message"]
    # 다른 칸(이름)은 문서가 있어도 바꿀 수 있다
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**p4, "_state": "U", "biz_unit_name": "넷째 공장"}]}})
    assert r.status_code == 200, r.text
    # 다른 모듈이 등록하는 문서 검사도 같다
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_new(db, "P5", "다섯째")]}})
    register_in_use_check("da_biz_unit", lambda s, seq: "구매요청")
    try:
        p5 = next(r for r in _rows(admin) if r["biz_unit_cd"] == "P5")
        r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**p5, "_state": "U", "acc_unit_seq": a2}]}})
        assert r.status_code == 422 and "구매요청" in r.json()["errors"][0]["message"]
    finally:
        IN_USE.pop("da_biz_unit", None)


def test_used_biz_unit_cannot_be_deleted(admin, db):
    p1 = next(r for r in _rows(admin) if r["biz_unit_cd"] == "P1")
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**p1, "_state": "D"}]}})
    assert r.status_code == 409 and "부서" in r.json()["message"]
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_new(db, "P4")]}})
    p4 = next(r for r in _rows(admin) if r["biz_unit_cd"] == "P4")
    assert admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**p4, "_state": "D"}]}}).status_code == 200
    assert seq_of_bu(db, "P1")


def test_permission(make_user, login_as, db):
    make_user("nobody", ["품질"])
    assert login_as("nobody").get(f"{P}/def").status_code == 403
    make_user("acct", ["회계"])
    c = login_as("acct")
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_new(db, "P4")]}}).status_code == 403
