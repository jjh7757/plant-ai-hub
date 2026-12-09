"""수불원장조회 (ERP 04 5.6.2절, 6.6절): 기간·품명 필수, 잔량, 원천문서 Jump."""

from datetime import date
from decimal import Decimal

from plant_common.codes import code

from erp.modules.lg import services
from erp.modules.lg.models import LgEtcInout
from tests.lg.ledgerhelp import ctx, make_stock, new_item, whs
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/lg/FrmWLGLedgerList"
Q = dict(io_date_from="2026-12-01", io_date_to="2026-12-31")


def rows_of(c, **cond):
    r = c.post(f"{P}/query", json={"cond": {**Q, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def test_def_columns_and_jump(admin):  # 5.6.2 시트 열, 원천문서번호 두 번 누르면 Jump
    d = admin.get(f"{P}/def").json()["def"]
    sh = d["sheets"][0]
    assert [c["label"] for c in sh["columns"] if not c.get("hidden")] == [
        "입출고일", "입출고종류", "원천문서번호", "창고", "LotNo", "용해번호", "프로젝트번호", "호기품명", "입고수량", "출고수량", "잔량", "단가", "금액",
        "평가대상", "작업지시번호", "거래처", "부서"]
    assert sh["dblclick_jump"] == "to_source" and d["jumps"][0]["id"] == "to_source"
    assert {c["name"] for c in sh["columns"] if c.get("amount")} == {"unit_price", "amount"}  # 금액 권한이 없으면 가려진다
    assert [f["name"] for f in d["cond"] if f["required"]] == ["io_date_from", "io_date_to", "item_name"]


def test_period_and_item_name_are_required(admin):  # 5.6.2 기간*·품명*
    r = admin.post(f"{P}/query", json={"cond": {}})
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"io_date_from", "io_date_to", "item_name"}
    r = admin.post(f"{P}/query", json={"cond": {**Q, "item_name": "T-LL-X", "io_date_from": "2026-12-31", "io_date_to": "2026-12-01"}})
    assert r.status_code == 422


def test_balance_accumulates_with_opening_and_kind_filter_keeps_it(admin, db):  # 5.6.2 잔량 = 같은 재고 축의 누적(기간 앞 수불이 기초)
    make_stock(db, "T-LL-1", [
        ("구매입고", 10, date(2026, 11, 20), {"unit_price": Decimal("100")}), ("구매입고", 5, date(2026, 12, 2), {"unit_price": Decimal("120")}),
        ("프로젝트출고", 3, date(2026, 12, 5), {}), ("구매입고", 2, date(2026, 12, 5), {"wh": 2})])
    sh = rows_of(admin, item_name="T-LL-1")
    mine = sh["rows"]
    assert [(r["io_kind_nm"], r.get("in_qty"), r.get("out_qty"), Decimal(r["balance"])) for r in mine] == [
        ("구매입고", "5", None, Decimal(15)), ("프로젝트출고", None, "3", Decimal(12)), ("구매입고", "2", None, Decimal(2))]  # 창고가 다르면 잔량도 따로
    assert mine[0]["unit_price"] == "120" and mine[0]["amount"] == 600 and mine[0]["is_valued"] is True
    assert sh["total"]["in_qty"] == "7" and sh["total"]["out_qty"] == "3"
    only_out = rows_of(admin, item_name="T-LL-1", io_kind=code("6020", "프로젝트출고"))["rows"]
    assert [(r["io_kind_nm"], Decimal(r["balance"])) for r in only_out] == [("프로젝트출고", Decimal(12))]  # 종류로 좁혀도 잔량은 그대로
    assert len(rows_of(admin, item_name="T-LL-1", io_date_from="2026-12-05")["rows"]) == 2  # 기간
    assert len(rows_of(admin, item_name="T-LL-1", item_no="NOPE")["rows"]) == 0  # 품번


def test_wh_lot_project_unit_filters(admin, db):  # 5.6.2 창고·LotNo·프로젝트·호기 조건
    pjt = make_confirmed_project(admin, db, units=2)
    d = date(2026, 12, 3)
    item, w1, w2, lots = make_stock(db, "T-LL-2", [
        ("구매입고", 10, d, {"lot": 0}), ("구매입고", 4, d, {"lot": 1, "wh": 2}),
        ("구매입고", 6, d, {"lot": 0, "pjt_seq": pjt.pjt_seq, "unit_seq": pjt.unit_seqs[0]}),
        ("구매입고", 8, d, {"lot": 1, "pjt_seq": pjt.pjt_seq, "unit_seq": pjt.unit_seqs[1]})], lot=True, lot_nos=("A", "B"))
    base = dict(item_name="T-LL-2")
    assert len(rows_of(admin, **base)["rows"]) == 4
    assert [r["wh_seq"] for r in rows_of(admin, wh_seq=w2, **base)["rows"]] == [w2]
    r = rows_of(admin, lot_no="T-LL-2-B", **base)["rows"]
    assert len(r) == 2 and {x["lot_no"] for x in r} == {"T-LL-2-B"} and r[0]["heat_no"] == "H-T-LL-2-B"
    assert len(rows_of(admin, heat_no="H-T-LL-2-A", **base)["rows"]) == 2  # 추가조회조건 용해번호
    r = rows_of(admin, pjt_seq=pjt.pjt_seq, **base)["rows"]
    assert len(r) == 2 and {x["pjt_no"] for x in r} == {pjt.pjt_no} and {x["unit_seq"] for x in r} == set(pjt.unit_seqs)
    r = rows_of(admin, pjt_seq=pjt.pjt_seq, unit_seq=pjt.unit_seqs[1], **base)["rows"]
    assert len(r) == 1 and r[0]["unit_name"] and Decimal(r[0]["in_qty"]) == 8


def test_project_data_permission_hides_rows(admin, db, make_user, login_as):  # 02 8.3 권한 없는 프로젝트의 수불은 뺀다
    pjt = make_confirmed_project(admin, db, units=1)
    make_stock(db, "T-LL-3", [("구매입고", 10, date(2026, 12, 3), {}), ("구매입고", 7, date(2026, 12, 3), {"pjt_seq": pjt.pjt_seq})])
    assert len(rows_of(admin, item_name="T-LL-3")["rows"]) == 2
    make_user("lg_ledger_user", ["구매/수입"])
    assert len(rows_of(login_as("lg_ledger_user"), item_name="T-LL-3")["rows"]) == 1


def test_source_doc_number_and_jump_by_src_kind(admin, db):  # 5.6.2 원천문서번호와 Jump: 원천 종류별 화면, 방향이 다른 기타입출고
    d = date(2026, 12, 4)
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-LL-4"), whs(s)
        e = LgEtcInout(etc_no="T-ETC-LL4", io_date=d, io_dir=-1, etc_kind=code("6023", "연구개발", session=s), biz_unit_seq=w1.biz_unit_seq)
        s.add(e)
        s.flush()
        services.record_ledger(s, src_kind="PUIN", src_seq=8_800_001, src_serl=1, io_kind="구매입고", io_date=d, wh_seq=w1.wh_seq,
                               item_seq=item.item_seq, qty=Decimal(5))
        services.record_ledger(s, src_kind="LGETC", src_seq=e.etc_seq, src_serl=1, io_kind="기타출고", io_date=d, wh_seq=w1.wh_seq,
                               item_seq=item.item_seq, qty=Decimal(2))
        services.record_ledger(s, src_kind="INIT", src_seq=1, src_serl=1, io_kind="기초재고", io_date=d, wh_seq=w1.wh_seq,
                               item_seq=item.item_seq, qty=Decimal(1))
        s.commit()
        etc_seq = e.etc_seq
    by_kind = {r["src_kind"]: r for r in rows_of(admin, item_name="T-LL-4")["rows"]}
    assert by_kind["LGETC"]["src_no"] == "T-ETC-LL4" and by_kind["PUIN"]["src_no"] == "PUIN-8800001-1"  # 원천 문서가 없으면 키로 보인다

    def jump(kind):
        return admin.post(f"{P}/jump/to_source", json={"rows": [by_kind[kind]]})

    r = jump("LGETC").json()
    assert r["program_id"] == "FrmWLGEtcOut" and r["key"] == {"etc_seq": etc_seq}
    r = jump("PUIN").json()
    assert r["program_id"] == "FrmWPUPjtIn" and r["key"] == {"in_seq": 8_800_001}
    assert jump("INIT").status_code == 422  # 원천 화면이 없다
    assert admin.post(f"{P}/jump/to_source", json={"rows": []}).status_code == 422
    from erp.modules.lg.stock_services import SRC_SCREENS
    assert SRC_SCREENS["PJOUT"] == "FrmWPJMatOut" and SRC_SCREENS["PDIN"] == "FrmWPDProdIn" and SRC_SCREENS["LGMOV"] == "FrmWLGMove"
