"""품목생성기본값등록 (ERP 02 5.1절 S03, 3.2절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.da.models import DaItemClass
from erp.modules.pd.models import PdRoutingType
from erp.modules.pj.models import PjItemDefault, PjType

from .masterkit import asset, biz_unit, ctx_system, make_type, project_class, unit_ea

P = "/api/v1/pj/FrmWPJItemDefault"


@pytest.fixture()
def ids(db):
    with db() as s:
        return {"s1": biz_unit(s, "S1").biz_unit_seq, "p1": biz_unit(s, "P1").biz_unit_seq,
                "proj": asset(s, "프로젝트제품").asset_seq, "raw": asset(s, "원자재").asset_seq,
                "boiler": project_class(s).class_seq, "aux": project_class(s, "보조기기").class_seq, "ea": unit_ea(s).unit_seq}


def _row(ids, **kw):
    r = {"_state": "A", "biz_unit_seq": ids["s1"], "asset_seq": ids["proj"], "class_s_seq": ids["boiler"], "stock_unit_seq": ids["ea"],
         "item_status_cd": code("1105", "사용"), "in_out_cd": code("1106", "내자"), "lot_yn": False,
         "vat_kind_cd": code("1108", "일반과세율"), "vat_type_cd": code("1109", "과세"), "sale_vat_incl_yn": False,
         "pur_vat_incl_yn": False, "is_unused": False}
    r.update(kw)
    return r


def _save(c, *rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": list(rows)}})


def _q(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["head"] is None and [s["id"] for s in d["sheets"]] == ["sheet1"]
    req = {c["name"] for c in d["sheets"][0]["columns"] if c["required"]}
    assert {"asset_seq", "class_s_seq", "stock_unit_seq", "item_status_cd", "in_out_cd", "vat_kind_cd", "vat_type_cd"} <= req
    assert [c["label"] for c in d["cond"]] == ["사업단위", "품목자산분류", "품목소분류"]


def test_query_seed_defaults(admin, ids):  # 3.2절 견본 6행이 공장 사업단위마다 있다
    rows = _q(admin, biz_unit_seq=ids["p1"])
    assert {(r["asset_nm"], r["class_s_nm"]) for r in rows} >= {("프로젝트제품", "배열회수보일러"), ("원자재", "구매품(전용)"), ("반제품", "사내제작 모듈")}
    boiler = next(r for r in rows if r["class_s_nm"] == "배열회수보일러")
    assert boiler["stock_unit_nm"] and boiler["item_status_cd_nm"] == "사용" and boiler["lot_yn"] is False
    assert [r["class_s_nm"] for r in _q(admin, biz_unit_seq=ids["p1"], class_s_seq=ids["aux"])] == ["보조기기"]
    assert all(r["asset_nm"] == "원자재" for r in _q(admin, biz_unit_seq=ids["p1"], asset_seq=ids["raw"]))


# ---- S03 규칙: 사업단위 + 품목자산분류 + 품목소분류는 한 줄만
def test_save_and_unique(admin, ids):
    r = _save(admin, _row(ids, lot_yn=True, routing_seq=None))
    assert r.status_code == 200, r.text
    rows = _q(admin, biz_unit_seq=ids["s1"])
    assert len(rows) == 1 and rows[0]["lot_yn"] is True and rows[0]["biz_unit_cd"] == "S1"
    r = _save(admin, _row(ids))
    assert r.status_code == 422
    assert any(e["field"] == "class_s_seq" and e["block"] == "sheet1" and e["row"] == 0 for e in r.json()["errors"])
    # 같은 저장 안의 두 행도 한 줄만
    r = _save(admin, _row(ids, class_s_seq=ids["aux"]), _row(ids, class_s_seq=ids["aux"]))
    assert r.status_code == 422 and any(e["row"] == 1 for e in r.json()["errors"])


def test_required_and_class_level(admin, ids, db):
    r = _save(admin, _row(ids, stock_unit_seq=None, vat_kind_cd=None))
    assert r.status_code == 422 and {"stock_unit_seq", "vat_kind_cd"} <= {e["field"] for e in r.json()["errors"]}
    with db() as s:  # 대분류는 품목소분류가 아니다
        large = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 1)).first().class_seq
    r = _save(admin, _row(ids, class_s_seq=large))
    assert r.status_code == 422 and any(e["field"] == "class_s_seq" for e in r.json()["errors"])
    r = _save(admin, _row(ids, class_s_seq=999999))
    assert r.status_code == 422


def test_update_keeps_key_and_routing(admin, ids, db):
    _save(admin, _row(ids))
    row = _q(admin, biz_unit_seq=ids["s1"])[0]
    with ctx_system(), db() as s:
        rt = PdRoutingType(routing_cd="TRT1", routing_name="시험 공정흐름", routing_rev="01", use_yn=True)
        s.add(rt)
        s.flush()
        rid = rt.routing_seq
        s.commit()
    row.update({"_state": "U", "routing_seq": rid, "lot_yn": True, "class_s_seq": ids["aux"], "biz_unit_seq": ids["p1"]})
    assert _save(admin, row).status_code == 200
    got = _q(admin, biz_unit_seq=ids["s1"])
    assert len(got) == 1 and got[0]["routing_seq"] == rid and got[0]["routing_nm"] == "시험 공정흐름" and got[0]["lot_yn"] is True
    assert got[0]["class_s_seq"] == ids["boiler"]  # 키 항목은 새 행에서만 바꾼다
    row = {**got[0], "_state": "U", "routing_seq": 987654}
    r = _save(admin, row)
    assert r.status_code == 422 and any(e["field"] == "routing_seq" for e in r.json()["errors"])


def test_delete_and_guard(admin, ids, db):
    _save(admin, _row(ids))
    row = _q(admin, biz_unit_seq=ids["s1"])[0]
    assert _save(admin, {**row, "_state": "D"}).status_code == 200 and _q(admin, biz_unit_seq=ids["s1"]) == []
    # 프로젝트유형이 품목을 자동 생성하는 마지막 프로젝트제품 기본값은 지울 수 없다
    with ctx_system(), db() as s:
        cls = DaItemClass(class_level=3, class_cd="TC9", class_name="시험소분류", up_class_seq=ids["boiler"], use_yn=True)
        s.add(cls)
        s.flush()
        s.add(PjItemDefault(biz_unit_seq=ids["s1"], asset_seq=ids["proj"], class_s_seq=cls.class_seq, stock_unit_seq=ids["ea"],
                           item_status_cd=code("1105", "사용"), in_out_cd=code("1106", "내자"), vat_kind_cd=code("1108", "일반과세율"),
                           vat_type_cd=code("1109", "과세")))
        t = make_type(s, "T-기본값사용")
        t.item_gen_cd, t.class_s_seq = code("7008", "프로젝트별생성"), cls.class_seq
        s.commit()
        cseq = cls.class_seq
    row = next(r for r in _q(admin, class_s_seq=cseq))
    r = _save(admin, {**row, "_state": "D"})
    assert r.status_code == 409 and "T-기본값사용" in r.json()["message"]
    assert _save(admin, {**row, "_state": "U", "is_unused": True}).status_code == 200  # 미사용으로는 바꿀 수 있다
    with db() as s:
        assert s.scalars(select(PjType).where(PjType.type_name == "T-기본값사용")).one().class_s_seq == cseq


def test_rw_needed(make_user, login_as):
    make_user("pjmaster3", ["프로젝트"])
    make_user("pjreader3", ["회계"])
    assert login_as("pjmaster3").get(f"{P}/def").json()["auth"]["can_rw"]
    c = login_as("pjreader3")
    assert not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": []}}).status_code == 403
