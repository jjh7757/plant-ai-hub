"""기타출고입력 (ERP 04 5.6.7절, 6.7절, 7.10·7.11절): 저장·수정·삭제와 수불, 마감, 코스트센터, 06 되쓰기."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code

from erp.modules.co import services as co
from erp.modules.co.models import CoCostCenter
from erp.modules.da.models import DaWh
from erp.modules.lg import services
from erp.modules.lg.models import LgEtcInout, LgEtcInoutRow, LgLot, LgStock, LgStockLedger
from erp.modules.qc.models import QcNcr
from tests.lg.ledgerhelp import ctx, make_stock
from tests.pj.matkit import emp_dept
from tests.pj.projectkit import make_confirmed_project, ok

P = "/api/v1/lg/FrmWLGEtcOut"
D = date(2026, 12, 7)
OUT = "2026-12-08"
D30 = date(2030, 1, 10)


def kind(db, name="연구개발"):
    with db() as s:
        return code("6023", name, session=s)


def biz_of(db, wh_seq):
    with db() as s:
        return s.get(DaWh, wh_seq).biz_unit_seq


def head(db, wh_seq, **over):
    emp, dept = emp_dept(db)
    return {"biz_unit_seq": biz_of(db, wh_seq), "io_date": OUT, "etc_kind": kind(db), "use_dept_seq": dept, "emp_seq": emp} | over


def row(item, wh, qty, **over):
    return {"_state": "A", "item_seq": item, "wh_seq": wh, "qty": str(qty)} | over


def save(c, h, rows, status=200):
    r = c.post(f"{P}/save", json={"head": h, "sheets": {"items": rows}})
    return ok(r, status) if status == 200 else r


def open_doc(c, etc_seq):
    return ok(c.post(f"{P}/query", json={"cond": {}, "key": {"etc_seq": etc_seq}}))


def stock_qty(db, item, wh, lot=0, pjt=0, unit=0):
    with db() as s:
        st = s.get(LgStock, (s.get(DaWh, wh).biz_unit_seq, wh, item, lot, pjt, unit))
        return Decimal(str(st.qty)) if st else None


def ledger_of(db, etc_seq):
    with db() as s:
        rows = list(s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "LGETC", LgStockLedger.src_seq == etc_seq)
                              .order_by(LgStockLedger.src_serl)))
        s.expunge_all()
        return rows


def test_def_and_menu(admin):  # 5.6.7 버튼·머리·시트 항목, 1차 화면은 메뉴에서 준비 중이 아니다
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "기타출고입력" and d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "입출고일", "기타입출고번호", "입출고구분", "입출고유형", "사용부서", "코스트센터", "담당자", "전표번호", "특이사항", "최종작업일시"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "품명", "품번", "규격", "단위", "수량", "창고", "LotNo", "프로젝트", "호기품명", "금액", "부적합번호", "원천번호", "비고"]
    amt = [c["name"] for c in d["sheets"][0]["columns"] if c.get("amount")]
    assert amt == ["amount"]  # 단가 열은 기타입고만
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWLGEtcOut"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


def test_save_records_ledger_and_decreases_stock(admin, db):  # 5.6.7 저장 = 수불 기록(기타출고, 원천 LGETC), 번호는 입출고일 + 4자리
    item, w1, w2, _ = make_stock(db, "T-EO-1", [("구매입고", 20, D, {}), ("구매입고", 5, D, {"wh": 2})])
    k = save(admin, head(db, w1, remark="시험 출고"), [row(item, w1, 4, remark="a"), row(item, w2, 2)])["key"]
    doc = open_doc(admin, k["etc_seq"])
    h = doc["head"]
    assert h["etc_no"].startswith("20261208") and len(h["etc_no"]) == 12 and h["io_dir"] == -1 and h["io_dir_nm"] == "기타출고"
    assert h["etc_kind_nm"] == "연구개발" and h["use_dept_nm"] and h["emp_nm"] and h["biz_unit_nm"] and h["slip_no"] is None
    rows = doc["sheets"]["items"]["rows"]
    assert [(r["serl"], Decimal(r["qty"]), r["item_no"], r["item_nm"], r["base_unit_nm"], r["wh_seq"]) for r in rows] == [
        (1, 4, "T-EO-1", "T-EO-1 시험", rows[0]["base_unit_nm"], w1), (2, 2, "T-EO-1", "T-EO-1 시험", rows[0]["base_unit_nm"], w2)]
    assert stock_qty(db, item, w1) == 16 and stock_qty(db, item, w2) == 3
    led = ledger_of(db, k["etc_seq"])
    assert [(x.src_serl, x.io_dir, x.qty, x.io_date.isoformat(), x.biz_unit_seq) for x in led] == [
        (1, -1, 4, OUT, biz_of(db, w1)), (2, -1, 2, OUT, biz_of(db, w2))]
    with db() as s:
        assert code_name_of(s, led[0].io_kind) == "기타출고" and led[0].dept_seq == h["use_dept_seq"] and led[0].remark == "a"
        # 출고 단가·금액은 저장 때 비어 있다(06이 결산 때 되쓴다, 6.6절)
        assert led[0].unit_price is None and led[0].amount is None
        assert [(r.unit_price, r.amount) for r in s.scalars(select(LgEtcInoutRow).where(LgEtcInoutRow.etc_seq == k["etc_seq"]))] == [(None, None)] * 2
    second = save(admin, head(db, w1), [row(item, w1, 1)])["key"]  # 번호는 올라간다
    assert open_doc(admin, second["etc_seq"])["head"]["etc_no"] > h["etc_no"]


def code_name_of(s, cd):
    from plant_common.codes import code_name

    return code_name(cd, session=s)


def test_update_row_qty_add_and_delete_row_adjust_stock(admin, db):  # 같은 원천 키로 고쳐 쓰고 행을 지우면 수불을 취소한다
    item, w1, *_ = make_stock(db, "T-EO-2", [("구매입고", 20, D, {})])
    k = save(admin, head(db, w1), [row(item, w1, 4), row(item, w1, 3)])["key"]
    assert stock_qty(db, item, w1) == 13
    doc = open_doc(admin, k["etc_seq"])
    r1, r2 = doc["sheets"]["items"]["rows"]
    save(admin, doc["head"], [{**r1, "_state": "U", "qty": "6"}, {**r2, "_state": "D"}, row(item, w1, 1)])
    assert stock_qty(db, item, w1) == 13  # 20 - 6 - 1
    assert [(x.src_serl, x.qty) for x in ledger_of(db, k["etc_seq"])] == [(1, 6), (2, 1)]
    doc = open_doc(admin, k["etc_seq"])
    assert [(r["serl"], Decimal(r["qty"])) for r in doc["sheets"]["items"]["rows"]] == [(1, 6), (2, 1)]


def test_header_date_change_rewrites_untouched_rows(admin, db):  # 머리의 입출고일이 바뀌면 안 건드린 행의 원장도 고쳐 쓴다
    item, w1, *_ = make_stock(db, "T-EO-3", [("구매입고", 20, D, {})])
    k = save(admin, head(db, w1), [row(item, w1, 4)])["key"]
    h = open_doc(admin, k["etc_seq"])["head"]
    save(admin, {**h, "io_date": "2026-12-09"}, [])
    assert [x.io_date.isoformat() for x in ledger_of(db, k["etc_seq"])] == ["2026-12-09"] and stock_qty(db, item, w1) == 16


def test_delete_cancels_ledger_and_restores_stock(admin, db):  # 삭제 = 수불 취소
    item, w1, *_ = make_stock(db, "T-EO-4", [("구매입고", 20, D, {})])
    k = save(admin, head(db, w1), [row(item, w1, 4), row(item, w1, 5)])["key"]
    assert stock_qty(db, item, w1) == 11
    ok(admin.post(f"{P}/delete", json={"key": k}))
    assert stock_qty(db, item, w1) == 20 and ledger_of(db, k["etc_seq"]) == []
    assert admin.post(f"{P}/query", json={"cond": {}, "key": k}).json()["head"] is None
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 404


def test_closed_month_blocks_save_edit_and_delete(admin, db):  # 7.10 마감된 달의 날짜로는 입력·수정·삭제 불가
    item, w1, *_ = make_stock(db, "T-EO-5", [("구매입고", 20, D30, {})])
    h = head(db, w1, io_date="2030-01-12")
    k = save(admin, h, [row(item, w1, 4)])["key"]
    with ctx(), db() as s:
        services.close_ledger(s, biz_unit_seq=biz_of(db, w1), ym="203001", close_kind="자재")
        s.commit()
    try:
        r = save(admin, head(db, w1, io_date="2030-01-13"), [row(item, w1, 1)], status=409)
        assert "마감" in r.json()["message"]
        doc = open_doc(admin, k["etc_seq"])
        assert save(admin, doc["head"], [{**doc["sheets"]["items"]["rows"][0], "_state": "U", "qty": "2"}], status=409).status_code == 409
        assert save(admin, {**doc["head"], "io_date": "2030-02-02"}, [], status=409).status_code == 409  # 옛 날짜가 마감이라도 막는다
        assert admin.post(f"{P}/delete", json={"key": k}).status_code == 409
    finally:
        with ctx(), db() as s:
            services.reopen_ledger(s, biz_unit_seq=biz_of(db, w1), ym="203001", close_kind="자재")
            s.commit()
    assert stock_qty(db, item, w1) == 16 and len(ledger_of(db, k["etc_seq"])) == 1  # 아무것도 바뀌지 않았다
    ok(admin.post(f"{P}/delete", json={"key": k}))  # 열리면 지울 수 있다


def test_stock_rules_negative_lot_and_hold(admin, db):  # 7.11 마이너스 재고·Lot 필수·보류 Lot
    item, w1, *_ = make_stock(db, "T-EO-6", [("구매입고", 3, D, {})])
    r = save(admin, head(db, w1), [row(item, w1, 5)], status=409)
    assert r.json()["code"] == "negative_stock" and stock_qty(db, item, w1) == 3  # 롤백
    lot_item, lw, _, lots = make_stock(db, "T-EO-7", [("구매입고", 10, D, {"lot": 0}), ("구매입고", 10, D, {"lot": 1})], lot=True, lot_nos=("A", "B"))
    r = save(admin, head(db, lw), [row(lot_item, lw, 1)], status=422)  # Lot 관리 품목은 LotNo가 필수
    assert r.json()["errors"][0]["field"] == "lot_seq" and r.json()["errors"][0]["block"] == "items"
    save(admin, head(db, lw), [row(lot_item, lw, 1, lot_seq=lots[0])])
    assert stock_qty(db, lot_item, lw, lot=lots[0]) == 9
    with db() as s:
        s.get(LgLot, lots[1]).is_hold = True
        s.commit()
    r = save(admin, head(db, lw), [row(lot_item, lw, 1, lot_seq=lots[1])], status=409)
    assert r.json()["code"] == "lot_hold"
    r = save(admin, head(db, lw), [row(lot_item, lw, 1, lot_seq=lots[0] + 99999)], status=422)  # 이 품목의 Lot이 아니다
    assert r.json()["errors"][0]["field"] == "lot_seq"


def test_project_stock_axis_and_project_checks(admin, db):  # 7.11 프로젝트 재고는 같은 (프로젝트, 호기) 축에서만, 호기는 그 프로젝트의 것
    p1 = make_confirmed_project(admin, db, units=2)
    p2 = make_confirmed_project(admin, db, units=1)
    u1, u2 = p1.unit_seqs
    item, w1, *_ = make_stock(db, "T-EO-8", [("구매입고", 5, D, {"pjt_seq": p1.pjt_seq, "unit_seq": u1}), ("구매입고", 9, D, {})])
    h = head(db, w1)
    save(admin, h, [row(item, w1, 2, pjt_seq=p1.pjt_seq, unit_seq=u1)])
    assert stock_qty(db, item, w1, pjt=p1.pjt_seq, unit=u1) == 3 and stock_qty(db, item, w1) == 9
    r = save(admin, h, [row(item, w1, 1, pjt_seq=p1.pjt_seq, unit_seq=u2)], status=409)  # 다른 호기의 재고는 못 쓴다
    assert r.json()["code"] == "project_stock"
    r = save(admin, h, [row(item, w1, 1, pjt_seq=p1.pjt_seq, unit_seq=p2.unit_seqs[0])], status=422)  # 다른 프로젝트의 호기
    assert r.json()["message"].startswith("호기가 프로젝트")
    r = save(admin, h, [row(item, w1, 1, unit_seq=u1)], status=422)  # 프로젝트 없이 호기만
    assert r.json()["errors"][0]["field"] == "unit_seq"


def test_project_permission_on_save(admin, db, make_user, login_as):  # 02 8.3 권한 없는 프로젝트 행은 저장도 거절, 조회에서도 뺀다
    pjt = make_confirmed_project(admin, db, units=1)
    item, w1, *_ = make_stock(db, "T-EO-9", [("구매입고", 5, D, {"pjt_seq": pjt.pjt_seq}), ("구매입고", 5, D, {})])
    k = save(admin, head(db, w1), [row(item, w1, 1, pjt_seq=pjt.pjt_seq), row(item, w1, 1)])["key"]
    make_user("lg_etc_user", ["구매/수입"])
    c = login_as("lg_etc_user")
    r = save(c, head(db, w1), [row(item, w1, 1, pjt_seq=pjt.pjt_seq)], status=403)
    assert r.status_code == 403
    r = c.post(f"{P}/query", json={"cond": {}, "key": {"etc_seq": k["etc_seq"]}})  # 권한 없는 프로젝트의 행이 있는 문서는 머리째 403(04 7.1·02 8.3)
    assert r.status_code == 403
    assert [x["pjt_seq"] for x in open_doc(admin, k["etc_seq"])["sheets"]["items"]["rows"]] == [pjt.pjt_seq, None]


def test_cost_center_found_by_dept_and_checked(admin, db):  # 5.6.7 코스트센터: 비우면 사용부서의 코스트센터, 고른 것은 사용 중이어야 한다
    item, w1, *_ = make_stock(db, "T-EO-10", [("구매입고", 50, D, {})])
    emp, dept = emp_dept(db)
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="test"), db() as s:
        cc = co.create_cost_center(s, "부서", dept, name="시험 부서 코스트센터", code_value="T-EO-CC")  # 이미 있으면 그 코스트센터가 온다
        s.commit()
        cc_code, cc_name = s.get(CoCostCenter, cc).cc_code, s.get(CoCostCenter, cc).cc_name
        assert co.find_cost_center(s, "부서", dept) == {"cc_seq": cc, "use_yn": True}
    h = head(db, w1)
    k = save(admin, h, [row(item, w1, 1)])["key"]
    got = open_doc(admin, k["etc_seq"])["head"]
    assert got["cc_seq"] == cc and got["cc_cd"] == cc_code and got["cc_nm"] == cc_name  # 자동으로 채워진다
    assert ledger_of(db, k["etc_seq"])[0].cc_seq == cc
    with db() as s:
        other = CoCostCenter(cc_code="T-EO-CC2", cc_name="다른", cc_class=s.get(CoCostCenter, cc).cc_class, cc_kind=s.get(CoCostCenter, cc).cc_kind,
                             use_yn=False)
        s.add(other)
        s.commit()
        other_seq = other.cc_seq
    r = save(admin, {**h, "cc_seq": other_seq}, [row(item, w1, 1)], status=422)
    assert r.json()["errors"][0]["field"] == "cc_seq"  # 사용을 중지한 코스트센터
    r = save(admin, {**h, "cc_seq": 99999999}, [row(item, w1, 1)], status=422)
    assert r.json()["errors"][0]["field"] == "cc_seq"
    with db() as s:
        s.get(CoCostCenter, other_seq).use_yn = True
        s.commit()
    k2 = save(admin, {**h, "cc_seq": other_seq}, [row(item, w1, 1)])["key"]  # 고른 것이 우선한다
    assert open_doc(admin, k2["etc_seq"])["head"]["cc_seq"] == other_seq and ledger_of(db, k2["etc_seq"])[0].cc_seq == other_seq


def test_kind_must_be_out_kind_and_has_process_account(admin, db):  # 입출고유형은 6023 기타출고구분, 처리계정(추가 열)은 06 전표처리가 읽는다
    item, w1, *_ = make_stock(db, "T-EO-11", [("구매입고", 5, D, {})])
    with db() as s:
        in_kind = code("6021", "초과입고", session=s)
    r = save(admin, head(db, w1, etc_kind=in_kind), [row(item, w1, 1)], status=422)
    assert r.json()["errors"][0]["field"] == "etc_kind"
    assert stock_qty(db, item, w1) == 5
    from erp.modules.lg.etc_services import kind_account

    with db() as s:
        scrap, rd = kind_account(s, code("6023", "불량폐기", session=s)), kind_account(s, code("6023", "연구개발", session=s))
        assert scrap is not None and rd is None  # 불량폐기만 설계서가 정한 처리계정이 있다


def test_write_back_price_and_slip_are_filled_by_06(admin, db):  # 6.6 06이 단가·금액·전표번호를 되쓰면 화면에 보인다(이 화면은 전표처리를 하지 않는다)
    item, w1, *_ = make_stock(db, "T-EO-12", [("구매입고", 10, D, {})])
    k = save(admin, head(db, w1), [row(item, w1, 4)])["key"]
    assert "slip" not in " ".join(a["id"] for a in admin.get(f"{P}/def").json()["def"]["actions"])
    with ctx(), db() as s:
        services.write_back_prices(s, rows=[services.PriceWriteBack(unit_price=Decimal("250.5"), amount=1002, src_kind="LGETC", src_seq=k["etc_seq"],
                                                                    src_serl=1, io_dir=-1)])
        s.commit()
    r = open_doc(admin, k["etc_seq"])["sheets"]["items"]["rows"][0]
    assert r["amount"] == 1002


def test_ncr_link_follows_rows(admin, db):  # 5.5.5 부적합번호가 있는 행은 부적합의 폐기 기타출고번호를 맞춘다. 없는 부적합은 거절
    item, w1, *_ = make_stock(db, "T-EO-13", [("구매입고", 10, D, {})])
    with db() as s:
        n = QcNcr(ncr_no="T-NCR-EO13", issue_date=D, biz_unit_seq=biz_of(db, w1), qty=2, disp_kind=code("6035", "폐기", session=s), disp_confirmed=True)
        s.add(n)
        s.commit()
        ncr = n.ncr_seq
    h = head(db, w1, etc_kind=kind(db, "불량폐기"))
    assert save(admin, h, [row(item, w1, 1, ncr_seq=ncr + 9999)], status=422).json()["errors"][0]["field"] == "ncr_seq"
    k = save(admin, h, [row(item, w1, 2, ncr_seq=ncr)])["key"]
    with db() as s:
        assert s.get(QcNcr, ncr).scrap_etc_seq == k["etc_seq"]
    r = open_doc(admin, k["etc_seq"])["sheets"]["items"]["rows"][0]
    assert r["ncr_cd"] == "T-NCR-EO13" and r["ncr_seq"] == ncr
    ok(admin.post(f"{P}/delete", json={"key": k}))
    with db() as s:
        assert s.get(QcNcr, ncr).scrap_etc_seq is None


def test_origin_from_service_is_kept_on_new_rows(admin, db):  # 5.6.7 05 서비스처리에서 넘어온 행의 원천(SLSVC)은 새 행에서만 정해진다
    item, w1, *_ = make_stock(db, "T-EO-14", [("구매입고", 10, D, {})])
    from erp.modules.sl.models import SlService, SlServiceHist

    with ctx(), db() as s:  # 원천 서비스 처리내역 행이 실제로 있어야 한다(5.6.7절)
        svc = SlService(service_no="T-SVC-EO14", rcpt_date=D, biz_unit_seq=biz_of(db, w1))
        s.add(svc)
        s.flush()
        s.add(SlServiceHist(service_seq=svc.service_seq, serl=2, hist_kind=code("4009", "부품", session=s)))
        s.commit()
        svc_seq = svc.service_seq
    h0 = head(db, w1, etc_kind=kind(db, "A/S무상출고"))
    assert save(admin, h0, [row(item, w1, 1, from_kind="SLSVC", from_seq=svc_seq + 999, from_serl=2)], status=422).json()["errors"][0]["field"] == "from_seq"
    assert save(admin, h0, [row(item, w1, 1, from_kind="OTHER", from_seq=1, from_serl=1)], status=422).json()["errors"][0]["field"] == "from_kind"
    k = save(admin, h0, [row(item, w1, 1, from_kind="SLSVC", from_seq=svc_seq, from_serl=2)])["key"]
    r = open_doc(admin, k["etc_seq"])["sheets"]["items"]["rows"][0]
    assert (r["from_kind"], r["from_seq"], r["from_serl"], r["from_no"]) == ("SLSVC", svc_seq, 2, f"T-SVC-EO14-2")
    save(admin, open_doc(admin, k["etc_seq"])["head"], [{**r, "_state": "U", "from_seq": 5, "qty": "2"}])
    r = open_doc(admin, k["etc_seq"])["sheets"]["items"]["rows"][0]
    assert r["from_seq"] == svc_seq and Decimal(r["qty"]) == 2  # 원천 키는 고치지 못한다


def test_in_direction_documents_are_not_opened_here(admin, db):  # 기타입고(2차)는 이 화면의 문서가 아니다
    item, w1, *_ = make_stock(db, "T-EO-15", [("구매입고", 5, D, {})])
    with db() as s:
        e = LgEtcInout(etc_no="T-ETC-IN15", io_date=D, io_dir=1, etc_kind=code("6021", "기타", session=s), biz_unit_seq=biz_of(db, w1))
        s.add(e)
        s.commit()
        seq = e.etc_seq
    assert admin.post(f"{P}/query", json={"cond": {}, "key": {"etc_seq": seq}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": {"etc_seq": seq}}).status_code == 404
    h = {**head(db, w1), "etc_seq": seq}
    assert save(admin, h, [row(item, w1, 1)], status=404).status_code == 404
    assert admin.post(f"{P}/query", json={"cond": {"etc_no": "T-ETC-IN15"}}).json()["head"] is None


def test_required_and_quantity_and_optimistic_lock(admin, db):  # 필수 항목·수량 0 이하·낙관적 잠금
    item, w1, *_ = make_stock(db, "T-EO-16", [("구매입고", 10, D, {})])
    h = head(db, w1)
    r = save(admin, {k: v for k, v in h.items() if k != "use_dept_seq"}, [row(item, w1, 1)], status=422)
    assert r.json()["errors"][0]["field"] == "use_dept_seq"
    r = save(admin, h, [{"_state": "A", "item_seq": item}], status=422)
    assert {e["field"] for e in r.json()["errors"]} == {"qty", "wh_seq"}
    r = save(admin, h, [row(item, w1, 0)], status=422)
    assert r.json()["errors"][0]["field"] == "qty"
    k = save(admin, h, [row(item, w1, 1)])["key"]
    cur = open_doc(admin, k["etc_seq"])["head"]
    stale = {**cur, "updated_at": "2020-01-01T00:00:00"}
    assert save(admin, stale, [], status=409).status_code == 409
    save(admin, cur, [])  # 다시 읽은 값으로는 저장된다


def test_read_only_group_cannot_save(admin, db, make_user, login_as):  # 8.1 읽기만 있는 그룹은 조회만
    item, w1, *_ = make_stock(db, "T-EO-17", [("구매입고", 10, D, {})])
    make_user("lg_etc_ro", ["생산"])
    c = login_as("lg_etc_ro")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] and not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert save(c, head(db, w1), [row(item, w1, 1)], status=403).status_code == 403
    assert c.post(f"{P}/query", json={"cond": {}}).status_code == 200
