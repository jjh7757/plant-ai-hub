"""품목조회 (ERP 01 5.50절)."""

import json

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.da import services

from .itemhelp import item_kw

P = "/api/v1/da/FrmWDAItemList"


def _q(c, **cond):
    return c.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["list"]["rows"]


def _mk(db, *a, **kw):
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="t"), db() as s:
        return services.create_item(s, **item_kw(s, *a, **kw))


def test_def(admin):  # 5.50 조건·열·버튼·Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회" and d["buttons"] == ["query"]
    assert [c["label"] for c in d["cond"]] == ["품목자산분류", "품목대분류", "품목중분류", "품목소분류", "품명", "품번", "규격",
                                              "품목상태", "프로젝트", "프로젝트품목포함"]
    cols = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols == ["품명", "품번", "규격", "품목자산분류", "기준단위", "품목상태", "내외자구분", "품목대분류", "품목중분류",
                    "품목소분류", "조달구분", "수입검사여부", "평가대상", "프로젝트번호", "프로젝트품목구분", "등급", "출처"]
    assert [j["label"] for j in d["jumps"]][:2] == ["품목등록", "자재등록"]
    assert d["sheets"][0]["dblclick_jump"] == "open_item"


def test_query_filters(admin, db):  # 5.50 조건
    rows = _q(admin)
    assert {r["item_no"] for r in rows} >= {"TB-SA210A1-508", "PL-SA516G70-25", "WR-ER70S2-24", "CS-GRIND-125"}  # seed 표준 자재
    tube = next(r for r in rows if r["item_no"] == "TB-SA210A1-508")
    assert tube["asset_nm"] == "원자재" and tube["class_s_nm"] == "강관" and tube["class_m_nm"] == "강재"
    assert tube["class_l_nm"] == "원자재" and tube["base_unit_nm"] == "M" and tube["item_status_nm"] == "사용"
    assert tube["is_valued"] is True and tube["proc_type_nm"] == "구매" and tube["in_insp_yn"] is True
    assert tube["sec_grade"] == 2 and tube["data_origin"] == 1
    assert [r["item_no"] for r in _q(admin, item_no="ER70")] == ["WR-ER70S2-24"]
    assert [r["item_no"] for r in _q(admin, item_name="연마")] == ["CS-GRIND-125"]
    assert [r["item_no"] for r in _q(admin, spec="25t")] == ["PL-SA516G70-25"]
    with db() as s:
        from .itemhelp import asset, cls
        a, c = asset(s, "부자재").asset_seq, cls(s, "용접재료")
        lseq, mseq, sseq = c.up_class_seq and s.get(type(c), c.up_class_seq).up_class_seq, c.up_class_seq, c.class_seq
    assert {r["item_no"] for r in _q(admin, asset_seq=a)} == {"WR-ER70S2-24", "CS-GRIND-125"}
    assert [r["item_no"] for r in _q(admin, class_s_seq=sseq)] == ["WR-ER70S2-24"]
    assert {r["item_no"] for r in _q(admin, class_m_seq=mseq)} == {"WR-ER70S2-24", "CS-GRIND-125"}
    assert {r["item_no"] for r in _q(admin, class_l_seq=lseq)} == {"WR-ER70S2-24", "CS-GRIND-125"}
    _mk(db, "ST-1", asset_name="상품", class_name="밸브", item_status="중지")
    assert [r["item_no"] for r in _q(admin, item_status=code("1105", "중지"))] == ["ST-1"]


def test_project_items_hidden_unless_included(admin, db):  # 5.50 ☐프로젝트품목포함
    _mk(db, "HG-01", "2호기", asset_name="프로젝트제품", class_name="배열회수보일러", proc_type="사내제작",
        pjt_item_kind="호기품목", pjt_seq=5, unit_order=2)
    assert "HG-01" not in {r["item_no"] for r in _q(admin)}
    rows = _q(admin, include_pjt=True)
    hg = next(r for r in rows if r["item_no"] == "HG-01")
    assert hg["pjt_item_kind_nm"] == "호기품목" and hg["is_valued"] is False and hg["pjt_no"] is None
    assert [r["item_no"] for r in _q(admin, pjt_seq=5)] == ["HG-01"]  # 프로젝트를 고르면 포함된다
    services.register_pjt_no_resolver(lambda s, p: "HRS-260302-001")
    try:
        assert next(r for r in _q(admin, pjt_seq=5))["pjt_no"] == "HRS-260302-001"
    finally:
        services.PJT_NO_RESOLVERS.clear()


def test_jump_open(admin, db):  # 5.50 Jump [품목등록]/[자재등록], 행 두 번 누름
    rows = _q(admin)
    _mk(db, "FG-9", asset_name="제품", class_name="발전용보일러", unit_cd="EA")
    fg = next(r for r in _q(admin) if r["item_no"] == "FG-9")
    mat = next(r for r in rows if r["item_no"] == "PL-SA516G70-25")
    r = admin.post(f"{P}/jump/to_item", json={"rows": [fg]}).json()
    assert r == {"program_id": "FrmWDAItem", "key": {"item_seq": fg["item_seq"]}}
    r = admin.post(f"{P}/jump/to_material", json={"rows": [mat]}).json()
    assert r == {"program_id": "FrmWDAMaterial", "key": {"item_seq": mat["item_seq"]}}
    # 두 번 누름은 자산분류에 맞는 화면으로
    assert admin.post(f"{P}/jump/open_item", json={"rows": [mat]}).json()["program_id"] == "FrmWDAMaterial"
    assert admin.post(f"{P}/jump/open_item", json={"rows": [fg]}).json()["program_id"] == "FrmWDAItem"
    # 버튼은 맞지 않는 쪽이면 거절한다
    assert admin.post(f"{P}/jump/to_item", json={"rows": [mat]}).status_code == 409
    assert admin.post(f"{P}/jump/to_material", json={"rows": [fg]}).status_code == 409
    assert admin.post(f"{P}/jump/to_item", json={"rows": []}).status_code == 404
    # 열린 화면이 그 키로 조회된다
    q = admin.post("/api/v1/da/FrmWDAMaterial/query", json={"cond": {}, "key": {"item_seq": mat["item_seq"]}}).json()
    assert q["head"]["item_no"] == "PL-SA516G70-25"


def test_excel(admin):  # 5.0 엑셀
    r = admin.get(f"{P}/excel", params={"cond": json.dumps({"item_no": "TB-"})})
    assert r.status_code == 200 and r.content[:2] == b"PK"


def test_permissions(make_user, login_as):  # 8.1 [기본] 품목정보
    make_user("ext", ["협력사"], ext=True)
    make_user("prod", ["생산"])
    ext, prod = login_as("ext"), login_as("prod")
    assert ext.get(f"{P}/def").status_code == 403 and ext.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert prod.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert ext.post(f"{P}/jump/to_item", json={"rows": [{"item_seq": 1}]}).status_code == 403
