"""생산사업장별생산품목등록 (ERP 04 5.1.7절)."""

import pytest
from sqlalchemy import select

from erp.modules.da.models import DaBizUnit, DaDept, DaWh
from erp.modules.pd.models import PdRoutingType

from .pdhelp import make_item

P = "/api/v1/pd/FrmWPDSiteItem"


@pytest.fixture()
def base(db):
    with db() as s:
        p1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "P1")).one()
        s1 = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_cd == "S1")).one()
        wh = s.scalars(select(DaWh).where(DaWh.biz_unit_seq == p1.biz_unit_seq, DaWh.use_yn == True)).first()  # noqa: E712
        dept = s.scalars(select(DaDept).where(DaDept.dept_name == "조립팀")).one()
        harp = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "HARP")).one()
        drum = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "DRUM")).one()
        return {"p1": p1.biz_unit_seq, "s1": s1.biz_unit_seq, "wh": wh.wh_seq, "dept": dept.dept_seq,
                "harp": harp.routing_seq, "drum": drum.routing_seq, "item": make_item(s, "TSI-001", "생산품목 시험")}


def _add(base, **kw):
    return {"_state": "A", "biz_unit_seq": base["p1"], "item_seq": base["item"], "routing_seq": base["harp"],
            "in_wh_seq": base["wh"], **kw}


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _list(c, base, **cond):
    return c.post(f"{P}/query", json={"cond": {"biz_unit_seq": base["p1"], **cond}}).json()["sheets"]["sheet1"]["rows"]


def test_def(admin):  # 5.1.7 조회조건(생산사업장 필수)과 시트
    d = admin.get(f"{P}/def").json()["def"]
    assert [(c["label"], c["required"]) for c in d["cond"]] == [("생산사업장", True), ("품목소분류", False), ("품명", False), ("품번", False)]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "품번", "품명", "공정흐름차수명", "차수명", "생산부서", "생산입고기본창고", "최종검사여부", "자동입고여부"]
    assert admin.post(f"{P}/query", json={"cond": {}}).status_code == 422  # 생산사업장 필수


def test_save_query_defaults_on(admin, base):  # 5.1.7 최종검사여부·자동입고여부 기본값은 켜짐
    r = _save(admin, [_add(base, prod_dept_seq=base["dept"])])
    assert r.status_code == 200, r.text
    rows = _list(admin, base, item_no="TSI-001")
    assert len(rows) == 1
    x = rows[0]
    assert x["item_nm"] == "생산품목 시험" and x["routing_cd"] == "HARP" and x["rev_name"] == "하프(코일) 01차"
    assert x["prod_dept_nm"] == "조립팀" and x["in_wh_cd"] and x["is_final_insp"] is True and x["is_auto_in"] is True
    # 수정
    x["_state"] = "U"; x["routing_seq"] = base["drum"]; x["is_auto_in"] = False; x["is_final_insp"] = False
    assert _save(admin, [x]).status_code == 200
    y = _list(admin, base, item_no="TSI-001")[0]
    assert y["routing_cd"] == "DRUM" and y["is_auto_in"] is False and y["is_final_insp"] is False


def test_only_production_biz_unit_and_unique(admin, base):  # 5.1.7 생산사업장 = 생산여부가 켜진 사업단위, 사업장·품목 유일
    r = _save(admin, [_add(base, biz_unit_seq=base["s1"])])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "biz_unit_seq"
    assert _save(admin, [_add(base)]).status_code == 200
    r = _save(admin, [_add(base)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "item_seq"
    assert _save(admin, [_add(base), _add(base)]).status_code == 422


def test_required_routing_and_warehouse(admin, base):  # 5.1.7 공정흐름차수명*·생산입고기본창고*
    row = _add(base); row.pop("in_wh_seq")
    r = _save(admin, [row])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "in_wh_seq"
    row = _add(base); row.pop("routing_seq")
    r = _save(admin, [row])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "routing_seq"


def test_unused_routing_or_warehouse_rejected(admin, db, base):  # 새로 고를 수 없다(사용 중지)
    with db() as s:
        s.get(PdRoutingType, base["harp"]).use_yn = False
        s.get(DaWh, base["wh"]).use_yn = False
    fields = {e["field"] for e in _save(admin, [_add(base)]).json()["errors"]}
    assert fields == {"routing_seq", "in_wh_seq"}


def test_delete_and_rw(admin, base, make_user, login_as):
    assert _save(admin, [_add(base)]).status_code == 200
    x = _list(admin, base, item_no="TSI-001")[0]; x["_state"] = "D"
    assert _save(admin, [x]).status_code == 200 and _list(admin, base, item_no="TSI-001") == []
    make_user("qcviewer6", ["품질"])
    assert _save(login_as("qcviewer6"), [_add(base)]).status_code == 403  # 8.1 품질은 읽기
