"""창고등록 (ERP 01 5.55절) — 머리 없이 시트만 있는 견본."""

import json

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.models import DaBizUnit, DaCust, DaCustKind, DaWh
from erp.modules.da.services import IN_USE, register_in_use_check
from erp.modules.ifm.models import IfOutbox

P = "/api/v1/da/FrmWDAWh"


@pytest.fixture()
def base(db):
    # 사업단위는 시연 seed의 P1(생산)·S1(사무소)을 쓰고, 거래처는 시험용으로 따로 만든다(시연 거래처에 기대지 않는다)
    with db() as s:
        p1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "S1")).one()
        assert p1.is_factory and not s1.is_factory
        out = DaCust(cust_cd="T90001", cust_name="시험 가공 협력사", trade_status=code("1104", "거래중"))
        sale = DaCust(cust_cd="T90002", cust_name="시험 발주처", trade_status=code("1104", "거래중"))
        s.add_all([out, sale])
        s.flush()
        s.add(DaCustKind(cust_seq=out.cust_seq, cust_kind=code("1101", "외주처")))
        s.add(DaCustKind(cust_seq=sale.cust_seq, cust_kind=code("1101", "매출처")))
        return {"p1": p1.biz_unit_seq, "s1": s1.biz_unit_seq, "out": out.cust_seq, "sale": sale.cust_seq}


def _row(bu, cd, name, wh_type="자재창고", **kw):
    return {"_state": "A", "biz_unit_seq": bu, "wh_cd": cd, "wh_name": name, "wh_kind": code("1110", "관리창고"),
            "wh_type": code("1111", wh_type), "is_avail": True, "use_yn": True, **kw}


def test_def_is_sheet_only(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"] is None and d["tabs"] == [] and [s["id"] for s in d["sheets"]] == ["sheet1"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert d["cond"][0]["default"] == "my_biz_unit"


def test_save_query_update_delete(admin, base, db):
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [
        _row(base["p1"], "TW10", "자재창고"), _row(base["s1"], "TW20", "사무소창고"),
        _row(base["p1"], "TW30", "외주창고", "외주처창고", cust_seq=base["out"])]}})
    assert r.status_code == 200, r.text
    q = admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": base["p1"]}}).json()
    rows = [x for x in q["sheets"]["sheet1"]["rows"] if x["wh_cd"].startswith("TW")]  # 시연 seed 창고는 빼고 본다
    assert [x["wh_cd"] for x in rows] == ["TW10", "TW30"] and q["head"] is None
    assert rows[0]["biz_unit_cd"] == "P1" and rows[0]["wh_type_nm"] == "자재창고" and rows[1]["cust_cd"] == "T90001"
    # 생산 사업단위의 창고만 IF-MES-01 (9.4절)
    with db() as s:
        keys = sorted(o.if_key for o in s.scalars(select(IfOutbox)) if o.if_key.startswith("warehouses:TW"))
    assert keys == ["warehouses:TW10", "warehouses:TW30"]
    # 수정(코드는 key_edit라 바뀌지 않는다)과 삭제
    w10 = rows[0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [
        {**w10, "_state": "U", "wh_name": "원자재창고", "wh_cd": "XX"}, {**rows[1], "_state": "D"}]}})
    assert r.status_code == 200, r.text
    rows2 = admin.post(f"{P}/query", json={"cond": {"biz_unit_seq": base["p1"]}}).json()["sheets"]["sheet1"]["rows"]
    assert [(x["wh_cd"], x["wh_name"]) for x in rows2 if x["wh_cd"].startswith("TW")] == [("TW10", "원자재창고")]


def test_rules(admin, base):
    # 7.6 코드 유일
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row(base["p1"], "TW10", "가")]}})
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row(base["p1"], "TW10", "나")]}})
    assert r.status_code == 422 and r.json()["errors"][0] == {"block": "sheet1", "row": 0, "field": "wh_cd",
                                                            "message": "창고코드 TW10가 이미 있습니다."}
    # 외주처창고: 외주거래처 필수, 외주처 종류여야
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [
        _row(base["p1"], "TW40", "외주", "외주처창고"),
        _row(base["p1"], "TW41", "외주2", "외주처창고", cust_seq=base["sale"])]}})
    assert r.status_code == 422
    assert [(e["row"], e["field"]) for e in r.json()["errors"]] == [(0, "cust_seq"), (1, "cust_seq")]
    # 필수
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{"_state": "A", "wh_cd": "TW50"}]}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} >= {"biz_unit_seq", "wh_name", "wh_kind", "wh_type"}


def test_in_use_check_blocks_delete(admin, base):
    # 04가 수불 검사를 다는 자리(register_in_use_check)
    admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [_row(base["p1"], "TW10", "가")]}})
    rows = [x for x in admin.post(f"{P}/query", json={"cond": {}}).json()["sheets"]["sheet1"]["rows"] if x["wh_cd"] == "TW10"]
    register_in_use_check("da_wh", lambda s, seq: "수불이 있는 창고")
    try:
        r = admin.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": [{**rows[0], "_state": "D"}]}})
        assert r.status_code == 409 and "수불" in r.json()["message"]
    finally:
        IN_USE.pop("da_wh", None)
    _ = json
