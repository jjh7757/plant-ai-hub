"""프로젝트재료자원조회(멀티) (ERP 02 S34, 7.7절)와 Jump 세 갈래."""

from decimal import Decimal

import pytest

from .bomkit import BOM_LIST, bom_row, new_std_item, save_bom, serl_of
from .projectkit import make_confirmed_project, ok


@pytest.fixture()
def pjt(admin, db):
    return make_confirmed_project(admin, db, units=2)


def query(c, **cond) -> dict:
    return ok(c.post(f"{BOM_LIST}/query", json={"cond": cond}))["sheets"]


def jump(c, jid: str, rows: list[dict], status: int = 200):
    r = c.post(f"{BOM_LIST}/jump/{jid}", json={"rows": rows})
    return ok(r, status) if status == 200 else r


def setup_rows(admin, db, pjt):
    buy, make, outs = new_std_item(db, name="구매품"), new_std_item(db, name="사내품"), new_std_item(db, name="외주품")
    ph = new_std_item(db, name="구조행")
    save_bom(admin, db, pjt.pjt_seq, [
        bom_row(db, "1", item_seq=ph, proc="BOM 조회", base="1", make="1"),
        bom_row(db, "1.1", item_seq=buy, proc="전용자재", base="3", make="2"),
        bom_row(db, "1.2", item_seq=make, proc="사내제작", base="1", make="2"),
        bom_row(db, "1.3", item_seq=outs, proc="외주제작", base="1", make="2")])
    return buy, make, outs


def test_def(admin):
    d = admin.get(f"{BOM_LIST}/def").json()["def"]
    assert d["name"] == "프로젝트재료자원조회(멀티)" and d["kind"] == "조회"
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtReq", "FrmWPDReq"]  # 외주계약요청은 2차라 버튼이 없다
    assert d["layout"]["left"] == ["projects"]


# S34: 플래그(구매품여부·외주여부·생산의뢰여부), 잔량 = 총소요량 − 진행수량
def test_flags_and_remaining(admin, db, pjt):
    setup_rows(admin, db, pjt)
    sh = query(admin, pjt_seq=pjt.pjt_seq)
    assert [p["pjt_no"] for p in sh["projects"]["rows"]] == [pjt.pjt_no]
    rows = {r["bom_level"]: r for r in sh["bom"]["rows"]}
    assert [(rows[k]["pur_yn"], rows[k]["outsrc_yn"], rows[k]["make_yn"]) for k in ("1", "1.1", "1.2", "1.3")] == [
        (False, False, False), (True, False, False), (False, False, True), (False, True, False)]
    assert Decimal(rows["1.1"]["total_qty"]) == 6 and Decimal(rows["1.1"]["remain_qty"]) == 6
    # 오른쪽 조건
    assert [r["bom_level"] for r in query(admin, pjt_seq=pjt.pjt_seq, bom_level="1.2")["bom"]["rows"]] == ["1.2"]
    assert [r["bom_level"] for r in query(admin, pjt_seq=pjt.pjt_seq, item_name="외주품")["bom"]["rows"]] == ["1.3"]


# S34 규칙: 구매품 → 03 프로젝트구매요청입력. 잔량이 기본 요청수량, 원천 PJBOM, 호기·예산과목을 남긴다
def test_jump_to_purchase_request(admin, db, pjt):
    buy, make, outs = setup_rows(admin, db, pjt)
    rows = query(admin, pjt_seq=pjt.pjt_seq)["bom"]["rows"]
    res = jump(admin, "to_pu", rows)  # 플래그가 켜진 행(1.1)만 넘어간다
    assert res["program_id"] == "FrmWPUPjtReq"
    items = res["init"]["sheets"]["items"]
    assert len(items) == 1
    it = items[0]
    s11 = serl_of(db, pjt.pjt_seq, "1.1")
    assert (it["from_kind"], it["from_seq"], it["from_serl"]) == ("PJBOM", pjt.pjt_seq, s11)
    assert it["item_seq"] == buy and Decimal(str(it["req_qty"])) == 6 and it["pjt_seq"] == pjt.pjt_seq


def test_jump_blocks_check_needed_and_other_flags(admin, db, pjt):
    buy, make, outs = setup_rows(admin, db, pjt)
    rows = query(admin, pjt_seq=pjt.pjt_seq)["bom"]["rows"]
    only_make = [r for r in rows if r["bom_level"] == "1.2"]
    r = jump(admin, "to_pu", only_make, status=409)  # 구매품이 아닌 행만 고르면 넘길 것이 없다
    assert "구매요청" in r.json()["message"]
    # 확인필요가 켜진 행은 넘기지 않는다
    from sqlalchemy import select
    from erp.modules.pj.models import PjBom

    with db() as s:
        s.get(PjBom, (pjt.pjt_seq, serl_of(db, pjt.pjt_seq, "1.1"))).check_yn = True
        s.commit()
    r = jump(admin, "to_pu", [r for r in rows if r["bom_level"] == "1.1"], status=409)
    assert "확인필요" in r.json()["message"]
    r = jump(admin, "to_pu", [], status=422)
    assert "고르십시오" in r.json()["message"]


# S34 규칙: 사내제작 → 04 생산의뢰입력(04 `pd.req_services.init_from_bom`)
def test_jump_to_production_request(admin, db, pjt):
    buy, make, outs = setup_rows(admin, db, pjt)
    rows = query(admin, pjt_seq=pjt.pjt_seq)["bom"]["rows"]
    res = jump(admin, "to_pd", rows)
    assert res["program_id"] == "FrmWPDReq"
    items = res["init"]["sheets"]["items"]
    assert len(items) == 1 and items[0]["item_seq"] == make and Decimal(str(items[0]["req_qty"])) == 2
    assert (items[0]["from_kind"], items[0]["from_seq"], items[0]["from_serl"]) == ("PJBOM", pjt.pjt_seq, serl_of(db, pjt.pjt_seq, "1.2"))


# 04에 `init_from_bom`이 없을 때의 대체 init(재료자원 행 키와 잔량)
def test_jump_to_production_request_fallback(admin, db, pjt, monkeypatch):
    import sys

    buy, make, outs = setup_rows(admin, db, pjt)
    rows = query(admin, pjt_seq=pjt.pjt_seq)["bom"]["rows"]
    monkeypatch.setitem(sys.modules, "erp.modules.pd.req_services", None)  # import하면 ImportError
    res = jump(admin, "to_pd", rows)
    it = res["init"]["sheets"]["items"][0]
    assert it["item_seq"] == make and Decimal(str(it["req_qty"])) == 2 and it["from_kind"] == "PJBOM"


# S34 규칙: 호기번호가 빈 행을 "호기별로 나누기"로 넘기면 호기마다 한 줄(잔량 ÷ 호기수, 끝수는 마지막 호기)
def test_split_by_unit(admin, db, pjt):
    buy = new_std_item(db)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=buy, proc="전용자재", base="5", make="1")])  # 총소요량 5, 호기 2
    rows = query(admin, pjt_seq=pjt.pjt_seq)["bom"]["rows"]
    res = jump(admin, "to_pu", [r | {"split_unit": True} for r in rows])
    items = res["init"]["sheets"]["items"]
    assert [i["unit_seq"] for i in items] == pjt.unit_seqs
    assert [Decimal(str(i["req_qty"])) for i in items] == [Decimal("2.5"), Decimal("2.5")]
    # 나누지 않으면 한 줄
    assert len(jump(admin, "to_pu", rows)["init"]["sheets"]["items"]) == 1


def test_one_project_per_jump(admin, db, pjt):
    other = make_confirmed_project(admin, db, units=1)
    a, b = new_std_item(db), new_std_item(db)
    save_bom(admin, db, pjt.pjt_seq, [bom_row(db, "1", item_seq=a, proc="전용자재")])
    save_bom(admin, db, other.pjt_seq, [bom_row(db, "1", item_seq=b, proc="전용자재")])
    rows = [r for p in (pjt, other) for r in query(admin, pjt_seq=p.pjt_seq)["bom"]["rows"]]
    r = jump(admin, "to_pu", rows, status=409)
    assert "한 프로젝트" in r.json()["message"]


# 8.3 권한이 없는 프로젝트의 재료자원은 조회에 나오지 않는다
def test_visible_projects_only(admin, db, pjt, make_user, login_as):
    make_user("bomlist", ["구매/수입"])
    c = login_as("bomlist")
    sh = query(c, pjt_seq=pjt.pjt_seq)
    assert sh["projects"]["rows"] == [] and sh["bom"]["rows"] == []
