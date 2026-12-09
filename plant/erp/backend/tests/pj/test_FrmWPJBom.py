"""프로젝트재료자원등록 (ERP 02 S33, 3.2·4.4·7.7절)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.da.models import DaItem
from erp.modules.pj import services as pj
from erp.modules.pj.models import PjBom

from .bomkit import (
    BOM, bom_row, bom_rows_of, nonstd_row, new_std_item, open_bom, save_bom, serl_of,
)
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def test_def_and_menu(admin):
    d = admin.get(f"{BOM}/def").json()["def"]
    assert d["name"] == "프로젝트재료자원등록" and {a["id"] for a in d["actions"]} == {"recalc", "copy_bom"}
    assert [j["target"] for j in d["jumps"]] == ["FrmWPJBomList"]
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJBom"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# S33 규칙 1: 확정된 프로젝트만
def test_only_confirmed_project(admin, db):
    from .projectkit import create_project

    info = create_project(admin, db, units=1)  # 작성 상태
    item = new_std_item(db)
    r = save_bom(admin, db, info.pjt_seq, [bom_row(db, "1", item_seq=item)], status=409)
    assert "확정" in r.json()["message"]


# 7.7 총소요량 = 기본소요량 × 제작대수 + 여유수량, 1레벨 제작대수 기본값은 호기수, 금액 = 총소요량 × 단가
def test_total_qty_default_make_cnt_and_amount(admin, db, pjt):
    item = new_std_item(db)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, base="3", spare="1", price="1500")])
    b = bom_rows_of(db, pjt.pjt_seq)[0]
    assert b.make_cnt == Decimal(2) and b.total_qty == Decimal(7) and b.amt == 10500
    assert code_name(b.reg_kind_cd) == "최초" and code_name(b.progress_cd) == "미진행" and b.progress_qty == 0
    q = open_bom(admin, pjt.pjt_seq)
    assert q["head"]["pjt_no"] == pjt.pjt_no and q["head"]["unit_count"] == 2
    assert q["sheets"]["bom"]["total"]["total_qty"] == "7.00000" or Decimal(q["sheets"]["bom"]["total"]["total_qty"]) == 7
    assert q["sheets"]["bom"]["rows"][0]["item_nm"].startswith("시험자재")


# S33 규칙 4: 단가를 비우면 03 구매단가등록의 단가
def test_price_defaults_from_purchase_price(admin, db, pjt, monkeypatch):
    from erp.modules.pu import services as pu
    from erp.modules.pj import bom_services as bs

    item = new_std_item(db)
    seen = []

    def fake(s, item_seq, base_date, cust_seq=None):
        seen.append(item_seq)
        return pu.PurchasePrice(1, "KRW", Decimal("250"), None, False, 1)

    monkeypatch.setattr("erp.modules.pu.services.lookup_purchase_price", fake)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, base="1", make="4")])
    b = bom_rows_of(db, pjt.pjt_seq)[0]
    assert seen == [item] and b.unit_price == Decimal(250) and b.amt == 1000
    assert bs.calc_amt(Decimal(4), None) is None


# S33 안내문: BOM레벨은 '.'으로 레벨링, 위 레벨이 있어야 하고 중복 없음
def test_level_rules(admin, db, pjt):
    item = new_std_item(db)
    r = save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1.1", item_seq=item)], status=422)
    assert any(e["field"] == "bom_level" and "위 레벨 1" in e["message"] for e in r.json()["errors"])
    r = save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1-1", item_seq=item)], status=422)
    assert r.json()["errors"][0]["field"] == "bom_level"
    r = save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item), bom_row(db, "1", item_seq=item)], status=422)
    assert "중복" in r.json()["errors"][0]["message"]
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item), bom_row(db, "1.1", item_seq=item), bom_row(db, "1.1.1", item_seq=item)])
    rows = bom_rows_of(db, pjt.pjt_seq)
    by = {b.bom_level: b for b in rows}
    assert by["1.1"].parent_serl == by["1"].serl and by["1.1.1"].parent_serl == by["1.1"].serl and by["1"].parent_serl is None
    # 하위 행이 있는 행은 지울 수 없다
    d = dict(open_bom(admin, pjt.pjt_seq)["sheets"]["bom"]["rows"][0]) | {"_state": "D"}
    r = save_bom(admin, db, pjt.pjt_seq, [d], status=422)
    assert "하위 행" in r.json()["errors"][0]["message"]


# S33 규칙 2·3.2: 비표준품은 저장할 때 01 create_item으로 재료자원품목을 만든다(조달구분 7010 → 1107)
def test_nonstandard_item_created(admin, db, pjt):
    save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "1", "T-NS-0001", "비표준 플랜지", proc="전용자재"),
                                      nonstd_row(db, pjt.pjt_seq, "2", "T-NS-0002", "외주 가공품", proc="외주제작", class_name="가공품"),
                                      nonstd_row(db, pjt.pjt_seq, "3", "T-NS-0003", "사내 모듈", proc="사내제작",
                                                 class_name="사내제작 모듈", asset_name="반제품")])
    with db() as s:
        by = {b.bom_level: b for b in s.scalars(select(PjBom).where(PjBom.pjt_seq == pjt.pjt_seq))}
        its = {k: s.get(DaItem, v.item_seq) for k, v in by.items()}
        assert [its[k].item_no for k in "123"] == ["T-NS-0001", "T-NS-0002", "T-NS-0003"]
        assert all(i.pjt_seq == pjt.pjt_seq and code_name(i.pjt_item_kind) == "재료자원품목" for i in its.values())
        assert [code_name(its[k].proc_type) for k in "123"] == ["구매", "외주제작", "사내제작"]
        assert its["3"].is_valued is False or its["3"].is_valued == 0  # 사내제작은 평가대상 0(01 7.12절)
        assert by["1"].asset_seq == its["1"].asset_seq and by["1"].pur_unit_seq == its["1"].base_unit_seq
    # 중복 품번은 01의 검사가 막는다
    r = save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "4", "T-NS-0001", "중복")], status=422)
    assert "품목을 만들지 못했습니다" in r.json()["errors"][0]["message"]


def test_nonstandard_needs_item_default_and_names(admin, db, pjt):
    r = save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "1", "T-NS-0009", "x") | {"class_s_seq": 999999}], status=422)
    assert r.json()["errors"][0]["field"] == "item_default_seq"
    r = save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "1", "", "")], status=422)
    assert {e["field"] for e in r.json()["errors"]} == {"item_nm", "item_no"}


# S33 규칙 2: 사내제작이고 기본값에 공정흐름유형이 있을 때만 04의 붙이기 처리를 부른다
def test_inhouse_attaches_routing_only_when_default_has_it(admin, db, pjt, monkeypatch):
    from erp.modules.pj.models import PjItemDefault

    calls = []
    monkeypatch.setattr("erp.modules.pd.services.attach_item_routing", lambda s, *, item_seq, routing_seq: calls.append((item_seq, routing_seq)))
    save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "1", "T-NS-0101", "모듈A", proc="사내제작", class_name="사내제작 모듈",
                                                 asset_name="반제품")])
    assert calls == []  # 기본값의 routing_seq가 비어 있다
    with db() as s:
        from erp.modules.pd.models import PdRoutingType

        rt = s.scalars(select(PdRoutingType)).first()
        for d in s.scalars(select(PjItemDefault)):
            d.routing_seq = rt.routing_seq
        s.commit()
        rseq = rt.routing_seq
    save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "2", "T-NS-0102", "모듈B", proc="사내제작", class_name="사내제작 모듈",
                                                 asset_name="반제품")])
    assert len(calls) == 1 and calls[0][1] == rseq
    # 구매품이면 부르지 않는다
    save_bom(admin, db, pjt.pjt_seq, [nonstd_row(db, pjt.pjt_seq, "3", "T-NS-0103", "구매품", proc="전용자재")])
    assert len(calls) == 1


# S33 규칙 5: 진행수량이 있는 행을 고치면 수정여부·확인필요·변경 표시, 지우면 삭제여부만
def test_changing_progress_row_marks_change_and_delete_keeps_row(admin, db, pjt):
    item = new_std_item(db)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, base="1", make="2"), bom_row(db, "2", item_seq=item, base="1", make="2")])
    s1, s2 = serl_of(db, pjt.pjt_seq, "1"), serl_of(db, pjt.pjt_seq, "2")
    with db() as s:
        pj.register_bom_progress_source  # 등록 자리가 있는지만 본다
        b = s.get(PjBom, (pjt.pjt_seq, s1))
        b.progress_qty = Decimal(2)
        s.commit()
    pj.BOM_PROGRESS_SOURCES.append(lambda s, p, serl: Decimal(2) if serl == s1 else Decimal(0))
    try:
        rows = open_bom(admin, pjt.pjt_seq)["sheets"]["bom"]["rows"]
        r1 = next(r for r in rows if r["serl"] == s1) | {"_state": "U", "base_qty": "2.5"}
        r2 = next(r for r in rows if r["serl"] == s2) | {"_state": "U", "base_qty": "9"}
        save_bom(admin, db, pjt.pjt_seq, [r1, r2])
        b1, b2 = (next(b for b in bom_rows_of(db, pjt.pjt_seq) if b.serl == x) for x in (s1, s2))
        assert b1.mod_yn and b1.check_yn and code_name(b1.reg_kind_cd) == "변경" and b1.total_qty == Decimal(5)
        assert "수량 2 → 5" in b1.change_note and "[구매요청 진행 건]" in b1.change_note
        assert code_name(b1.progress_cd) == "완료" and b1.progress_qty == Decimal(2) or code_name(b1.progress_cd) in ("진행중", "완료")
        assert not b2.mod_yn and not b2.check_yn and b2.total_qty == Decimal(18) and code_name(b2.reg_kind_cd) == "최초"
        # 삭제: 진행 행은 행을 남기고 삭제여부만, 다른 행은 실제로 지운다
        rows = open_bom(admin, pjt.pjt_seq)["sheets"]["bom"]["rows"]
        save_bom(admin, db, pjt.pjt_seq, [next(r for r in rows if r["serl"] == s1) | {"_state": "D"},
                                          next(r for r in rows if r["serl"] == s2) | {"_state": "D"}])
        left = {b.serl: b for b in bom_rows_of(db, pjt.pjt_seq)}
        assert set(left) == {s1} and left[s1].del_yn
        # 전체 삭제는 원천으로 쓰인 행이 있으면 막힌다
        r = admin.post(f"{BOM}/delete", json={"key": {"pjt_seq": pjt.pjt_seq}})
        assert r.status_code == 409
    finally:
        pj.BOM_PROGRESS_SOURCES.pop()


# S33 규칙 5: 진행수량은 `refresh_bom_progress`가 세고, 저장된 값을 보인다
def test_progress_shown_is_stored_value(admin, db, pjt):
    item = new_std_item(db)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, base="1", make="4")])
    s1 = serl_of(db, pjt.pjt_seq, "1")
    pj.BOM_PROGRESS_SOURCES.append(lambda s, p, serl: Decimal(1))
    try:
        with db() as s:
            pj.refresh_bom_progress(s, pjt.pjt_seq, s1)
            s.commit()
    finally:
        pj.BOM_PROGRESS_SOURCES.pop()
    r = open_bom(admin, pjt.pjt_seq)["sheets"]["bom"]["rows"][0]
    assert r["progress_qty"] in ("1", "1.00000") or Decimal(r["progress_qty"]) == 1
    assert r["progress_cd_nm"] == "진행중"


# S33 규칙 3: [소요량재계산]은 고른 행 아래의 제작대수를 상위 행의 기본소요량 × 제작대수로 다시 넣는다
def test_recalc_action(admin, db, pjt):
    item = new_std_item(db)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, base="2"), bom_row(db, "1.1", item_seq=item, base="3", make="1"),
                                      bom_row(db, "1.1.1", item_seq=item, base="1", make="1")])
    rows = open_bom(admin, pjt.pjt_seq)["sheets"]["bom"]["rows"]
    top = next(r for r in rows if r["bom_level"] == "1")
    # 화면에서 1레벨 기본소요량을 4로 고친 상태(저장 전)로 계산한다
    r = ok(admin.post(f"{BOM}/actions/recalc", json={"rows": [top], "key": {"pjt_seq": pjt.pjt_seq},
                                                    "sheets": {"bom": [top | {"_state": "U", "base_qty": "4"}]}}))
    patch = {p["serl"]: p for p in r["patch"]["sheets"]["bom"]}
    s11, s111 = serl_of(db, pjt.pjt_seq, "1.1"), serl_of(db, pjt.pjt_seq, "1.1.1")
    assert Decimal(patch[s11]["make_cnt"]) == 8 and Decimal(patch[s11]["total_qty"]) == 24      # 4 × 호기수 2 = 8, 3 × 8
    assert Decimal(patch[s111]["make_cnt"]) == 24 and Decimal(patch[s111]["total_qty"]) == 24    # 3 × 8 = 24
    assert top["bom_level"] == "1" and serl_of(db, pjt.pjt_seq, "1") not in patch
    # 저장하기 전이라 DB는 그대로다
    assert next(b for b in bom_rows_of(db, pjt.pjt_seq) if b.bom_level == "1.1").make_cnt == Decimal(1)


# S33 규칙 8: 관련프로젝트에서 가져오면 BOM 구조를 복사하고 진행수량·변경 표시는 비운다
def test_copy_from_related_project(admin, db, pjt):
    src = make_confirmed_project(admin, db, units=1)
    item = new_std_item(db)
    save_bom(admin, db, src.pjt_seq, [bom_row(db, "1", item_seq=item), bom_row(db, "1.1", item_seq=item, base="5")])
    with db() as s:
        b = s.get(PjBom, (src.pjt_seq, serl_of(db, src.pjt_seq, "1")))
        b.progress_qty, b.mod_yn, b.change_note = Decimal(1), True, "수량 1 → 2"
        s.commit()
    r = ok(admin.post(f"{BOM}/actions/copy_bom", json={"key": {"pjt_seq": pjt.pjt_seq}, "params": {"related_pjt_seq": src.pjt_seq}}))
    rows = r["rows"]["bom"]
    assert [x["bom_level"] for x in rows] == ["1", "1.1"] and all(x["from_kind"] == "PJBOM" and x["from_seq"] == src.pjt_seq for x in rows)
    assert not any(x.get("progress_qty") or x.get("mod_yn") or x.get("change_note") for x in rows)
    # 저장은 사용자가 한다: 받은 행을 그대로 저장하면 BOM이 생긴다. 제작대수는 이 프로젝트의 호기수(2)를 쓴다
    save_bom(admin, db, pjt.pjt_seq, rows)
    got = {b.bom_level: b for b in bom_rows_of(db, pjt.pjt_seq)}
    assert got["1"].make_cnt == Decimal(2) and got["1.1"].base_qty == Decimal(5) and got["1"].progress_qty == 0
    # 이미 재료자원이 있는 프로젝트에는 가져올 수 없다
    r = admin.post(f"{BOM}/actions/copy_bom", json={"key": {"pjt_seq": pjt.pjt_seq}, "params": {"related_pjt_seq": src.pjt_seq}})
    assert r.status_code == 409


# 8.3 프로젝트 권한이 없으면 저장하지 못한다
def test_project_access_required(admin, db, pjt, make_user, login_as):
    make_user("bomuser", ["구매/수입"])
    c = login_as("bomuser")
    item = new_std_item(db)
    r = save_bom(c, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item)], status=403)
    assert "권한" in r.json()["message"]


# 7.10 호기가 그 프로젝트의 것이어야 한다
def test_unit_must_belong_to_project(admin, db, pjt):
    other = make_confirmed_project(admin, db, units=1)
    item = new_std_item(db)
    r = save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, unit_seq=other.unit_seqs[0])], status=422)
    assert r.json()["errors"][0]["field"] == "unit_seq"
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=item, unit_seq=pjt.unit_seqs[1], base="2", make="1")])


# 상위품명 조건은 [하위품목조회]
def test_sub_item_query(admin, db, pjt):
    a, b = new_std_item(db, name="상위품"), new_std_item(db, name="하위품")
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=a), bom_row(db, "1.1", item_seq=b)])
    q = open_bom(admin, pjt.pjt_seq, upper_name="상위품")["sheets"]["bom"]["rows"]
    assert [r["bom_level"] for r in q] == ["1.1"]
    q = open_bom(admin, pjt.pjt_seq, item_name="하위품")["sheets"]["bom"]["rows"]
    assert [r["bom_level"] for r in q] == ["1.1"]
