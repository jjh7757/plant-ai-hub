"""프로젝트구매납품입력 (ERP 03 5.11절, 7.1·7.2·7.4·7.6절)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.lg.models import LgClose, LgLot
from erp.modules.pj.models import PjClose
from erp.modules.pu.models import PuDelv, PuDelvRow, PuIn, PuInRow, PuPoRow
from erp.modules.qc.models import QcInspReq

from .pu_helpers import (
    biz_unit, ctx, cust, delv_head, delv_row, dept, emp, item, ledger_rows, make_po, pj_unit, project, set_env, unit_ea, wh,
)

P = "/api/v1/pu/FrmWPUPjtDelv"
PO = "/api/v1/pu/FrmWPUPjtPo"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        unit = unit_ea(s).unit_seq
        plain = item(s, "일반 튜브")
        lot_it = item(s, "Lot 강판", is_lot=True)
        insp_it = item(s, "검사 대상 튜브", in_insp_yn=True)
        e = {"pjt": p.pjt_seq, "u1": u1.unit_seq, "unit": unit, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq, "wh": wh(s).wh_seq,
             "plain": plain.item_seq, "lot_it": lot_it.item_seq, "insp_it": insp_it.item_seq}
        for name in ("plain", "lot_it", "insp_it"):
            e["po_" + name] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=e[name], unit_code=unit, cust_seq=e["c1"], qty="100")
        e["po_other"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=plain.item_seq, unit_code=unit, cust_seq=e["c2"], qty="100")
        e["po_stop"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=plain.item_seq, unit_code=unit, cust_seq=e["c1"], qty="10",
                               stopped=True)
        return e


def save(c, env, rows, **hkw):
    return c.post(f"{P}/save", json={"head": delv_head(env, **hkw), "sheets": {"items": rows}})


def open_doc(c, delv_seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"delv_seq": delv_seq}}).json()


def po_row(db, key):
    with ctx(), db() as s:
        r = s.get(PuPoRow, key)
        return {"delv_qty": r.delv_qty, "in_qty": r.in_qty, "delv": r.delv_progress, "in": r.in_progress}


def test_definition_matches_design(admin):  # 5.11 머리·금액정보·시트 항목, 버튼, Jump, Lot분할
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트구매납품입력"
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "납품일", "납품번호", "납품부서", "납품담당자", "구매거래처", "내외자구분", "통화", "환율", "특이사항",
        "금액계", "부가세계", "금액총계", "원화금액계", "원화부가세계", "원화금액총계", "최종작업일시"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "호기품명", "품명", "품번", "규격", "단위", "제조사", "납품수량", "단가", "금액", "부가세포함여부", "부가세율", "부가세",
        "금액계", "창고", "증빙", "LotNo", "용해번호", "자재성적서번호", "검사구분", "입고진행상태", "발주번호", "비고"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtIn"]
    assert [a["label"] for a in d["actions"]] == ["Lot분할"]
    req = {f["name"] for f in d["head"]["fields"] if f.get("required")}
    assert {"biz_unit_seq", "delv_date", "dept_seq", "emp_seq", "cust_seq", "in_out_kind", "cur_code", "ex_rate"} <= req
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("required")} == {"item_seq", "item_no", "unit_code", "delv_qty", "wh_seq"}


def test_menu_not_pending(admin):  # 메뉴에서 준비 중이 아니다
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(ns):
        for n in ns:
            yield n
            yield from walk(n.get("children", []))

    nodes = {n.get("program_id"): n for n in walk(menu["menu"])}
    assert nodes["FrmWPUPjtDelv"]["implemented"] is not False


def test_no_insp_auto_in_makes_in_ledger_and_progress(admin, env, db):  # 5.11 무검사 + PU_AUTO_IN_NOINSP → 입고(납품자동), 7.1 진행, 7.6 수불
    r = save(admin, env, [delv_row(env, env["po_plain"], "60")])
    assert r.status_code == 200, r.text
    delv_seq = r.json()["key"]["delv_seq"]
    doc = open_doc(admin, delv_seq)
    assert doc["head"]["delv_no"].startswith("PUDelv") and len(doc["head"]["delv_no"]) == len("PUDelv20261210") + 4
    row = doc["sheets"]["items"]["rows"][0]
    assert row["insp_kind_nm"] == "무검사" and row["in_progress_nm"] == "입고완료" and Decimal(row["in_qty"]) == 60
    assert row["po_no"].startswith("PUPOT") and row["pjt_seq"] == env["pjt"] and row["unit_seq"] == env["u1"]  # 7.2 승계
    assert doc["head"]["krw_amt_sum"] == 60_000 and doc["head"]["krw_vat_sum"] == 6_000 and doc["head"]["krw_tot_sum"] == 66_000  # 7.3
    with ctx(), db() as s:
        ir = s.scalars(select(PuInRow).where(PuInRow.delv_seq == delv_seq)).one()
        pin = s.get(PuIn, ir.in_seq)
        assert pin.in_no.startswith("PUIn") and pin.in_date.isoformat() == "2026-12-10" and pin.in_kind == code("5012", "납품자동")
        assert (pin.cust_seq, pin.dept_seq, pin.emp_seq) == (env["c1"], env["dept"], env["emp"])
        assert ir.in_qty == 60 and ir.in_price == 1000 and ir.krw_amt == 60_000 and ir.krw_vat == 6_000 and ir.settle_status == code("5008", "미정산")
        assert (ir.from_kind, ir.from_seq, ir.from_serl, ir.delv_seq, ir.delv_serl) == ("PUDELV", delv_seq, 1, delv_seq, 1)
        led = ledger_rows(s, ir.in_seq, ir.serl)  # 7.6 수불 구매입고
        assert len(led) == 1 and led[0].qty == 60 and led[0].amount == 60_000 and led[0].pjt_seq == env["pjt"] and led[0].unit_seq == env["u1"]
    assert po_row(db, env["po_plain"]) == {"delv_qty": 60, "in_qty": 60, "delv": code("5006", "미완료"), "in": code("5006", "미완료")}
    r2 = save(admin, env, [delv_row(env, env["po_plain"], "40")])
    assert r2.status_code == 200, r2.text
    assert po_row(db, env["po_plain"]) == {"delv_qty": 100, "in_qty": 100, "delv": code("5006", "완료"), "in": code("5006", "완료")}


def test_auto_in_off_leaves_row_for_manual_in(admin, env, db):  # 5.11 PU_AUTO_IN_NOINSP 꺼짐 → 입고 없이 미입고
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    r = save(admin, env, [delv_row(env, env["po_plain"], "30")])
    assert r.status_code == 200, r.text
    row = open_doc(admin, r.json()["key"]["delv_seq"])["sheets"]["items"]["rows"][0]
    assert row["in_progress_nm"] == "미입고" and Decimal(row["in_qty"]) == 0 and row["locked"] is False
    with ctx(), db() as s:
        assert s.scalars(select(PuInRow).where(PuInRow.delv_seq == r.json()["key"]["delv_seq"])).first() is None
    assert po_row(db, env["po_plain"])["delv_qty"] == 30 and po_row(db, env["po_plain"])["in_qty"] == 0


def test_insp_default_from_item_and_inspection_request(admin, env, db):  # 5.11 검사구분 기본값 = 수입검사여부, 미검사 → 검사의뢰
    r = save(admin, env, [delv_row(env, env["po_insp_it"], "50")])
    assert r.status_code == 200, r.text
    delv_seq = r.json()["key"]["delv_seq"]
    row = open_doc(admin, delv_seq)["sheets"]["items"]["rows"][0]
    assert row["insp_kind_nm"] == "미검사" and row["in_progress_nm"] == "미입고" and row["locked"] is True
    with ctx(), db() as s:
        req = s.get(QcInspReq, row["insp_req_seq"])
        assert (req.src_kind, req.src_seq, req.src_serl, req.item_seq, req.req_qty, req.insp_kind) == (
            "PUDELV", delv_seq, 1, env["insp_it"], 50, code("6031", "수입검사"))
        assert req.cust_seq == env["c1"] and req.pjt_seq == env["pjt"] and req.unit_seq == env["u1"]
        assert s.scalars(select(PuInRow).where(PuInRow.delv_seq == delv_seq)).first() is None  # 검사 전이라 입고 없음
    # 검사의뢰가 만들어진 행은 수정할 수 없다(5.11 문구). 삭제는 아래 테스트처럼 의뢰를 취소하고 풀린다
    row.update(_state="U", delv_qty="40")
    up = admin.post(f"{P}/save", json={"head": open_doc(admin, delv_seq)["head"], "sheets": {"items": [row]}})
    assert up.status_code == 409 and "수입검사 의뢰" in up.json()["message"]


def _start_insp(db, delv_seq, serl=1):
    with ctx(), db() as s:
        for q in s.scalars(select(QcInspReq).where(QcInspReq.src_kind == "PUDELV", QcInspReq.src_seq == delv_seq, QcInspReq.src_serl == serl)):
            q.insp_qty = Decimal(1)


def _reqs(db, delv_seq):
    with ctx(), db() as s:
        return list(s.scalars(select(QcInspReq.insp_req_seq).where(QcInspReq.src_kind == "PUDELV", QcInspReq.src_seq == delv_seq)))


def test_delete_document_cancels_insp_request(admin, env, db):  # 5.11 삭제 + 04 6.5 검사의뢰 취소
    r = save(admin, env, [delv_row(env, env["po_insp_it"], "50")])
    delv_seq = r.json()["key"]["delv_seq"]
    assert len(_reqs(db, delv_seq)) == 1
    assert admin.post(f"{P}/delete", json={"key": {"delv_seq": delv_seq}}).status_code == 200
    assert _reqs(db, delv_seq) == []
    with ctx(), db() as s:
        assert s.get(PuDelv, delv_seq) is None
    assert po_row(db, env["po_insp_it"])["delv_qty"] == 0


def test_delete_row_cancels_insp_request_and_clears_link(admin, env, db):  # 5.11 행 삭제 + 04 6.5
    r = save(admin, env, [delv_row(env, env["po_insp_it"], "50"), delv_row(env, env["po_plain"], "10", insp_kind=code("6030", "미검사"))])
    assert r.status_code == 200, r.text
    delv_seq = r.json()["key"]["delv_seq"]
    doc = open_doc(admin, delv_seq)
    first = doc["sheets"]["items"]["rows"][0]
    assert len(_reqs(db, delv_seq)) == 2
    up = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [{**first, "_state": "D"}]}})
    assert up.status_code == 200, up.text
    assert len(_reqs(db, delv_seq)) == 1
    rows = open_doc(admin, delv_seq)["sheets"]["items"]["rows"]
    assert [x["serl"] for x in rows] == [2] and rows[0]["insp_req_seq"]


def test_delete_blocked_when_insp_started(admin, env, db):  # 5.11 + 04 6.5 검사가 시작된 의뢰는 취소할 수 없다
    r = save(admin, env, [delv_row(env, env["po_insp_it"], "50")])
    delv_seq = r.json()["key"]["delv_seq"]
    _start_insp(db, delv_seq)
    d = admin.post(f"{P}/delete", json={"key": {"delv_seq": delv_seq}})
    assert d.status_code == 409 and "검사가 시작된" in d.json()["message"]
    doc = open_doc(admin, delv_seq)
    up = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [{**doc["sheets"]["items"]["rows"][0], "_state": "D"}]}})
    assert up.status_code == 409 and "검사가 시작된" in up.json()["message"]
    assert len(_reqs(db, delv_seq)) == 1 and open_doc(admin, delv_seq)["sheets"]["items"]["rows"][0]["insp_req_seq"]


def test_no_insp_item_can_be_forced_to_insp(admin, env, db):  # 5.11 검사구분은 행에서 바꿀 수 있다(품목 기본은 무검사)
    r = save(admin, env, [delv_row(env, env["po_plain"], "20", insp_kind=code("6030", "미검사"))])
    assert r.status_code == 200, r.text
    row = open_doc(admin, r.json()["key"]["delv_seq"])["sheets"]["items"]["rows"][0]
    assert row["insp_kind_nm"] == "미검사" and row["insp_req_seq"]
    bad = save(admin, env, [delv_row(env, env["po_plain"], "20", insp_kind=code("6030", "합격"))])
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "insp_kind"


def test_lot_item_needs_lot_no_and_registers_lot(admin, env, db):  # 5.11 Lot 관리 품목: LotNo 필수, 04 Lot 등록(용해번호·성적서번호·제조사·공급처)
    r = save(admin, env, [delv_row(env, env["po_lot_it"], "10")])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("items", 0, "lot_no")
    ok = save(admin, env, [delv_row(env, env["po_lot_it"], "10", lot_no="LOT-A1", heat_no="H-77", mill_cert_no="MC-9", maker="포스코")])
    assert ok.status_code == 200, ok.text
    delv_seq = ok.json()["key"]["delv_seq"]
    row = open_doc(admin, delv_seq)["sheets"]["items"]["rows"][0]
    assert (row["lot_no"], row["heat_no"], row["mill_cert_no"]) == ("LOT-A1", "H-77", "MC-9")
    with ctx(), db() as s:
        lot = s.get(LgLot, row["lot_seq"])
        assert (lot.item_seq, lot.lot_no, lot.heat_no, lot.mill_cert_no, lot.maker_name, lot.cust_seq) == (
            env["lot_it"], "LOT-A1", "H-77", "MC-9", "포스코", env["c1"])
        assert (lot.src_kind, lot.src_seq, lot.src_serl) == ("PUDELV", delv_seq, 1)
        ir = s.scalars(select(PuInRow).where(PuInRow.delv_seq == delv_seq)).one()
        assert ir.lot_seq == lot.lot_seq  # 입고 행이 납품 행의 Lot을 승계
        assert ledger_rows(s, ir.in_seq)[0].lot_seq == lot.lot_seq
    other = save(admin, env, [delv_row(env, env["po_lot_it"], "5", lot_no="LOT-A1", heat_no="H-OTHER")])  # 이미 있는 Lot의 용해번호는 바꿀 수 없다
    assert other.status_code == 422 and other.json()["errors"][0]["field"] == "heat_no"


def test_over_delivery_limit_and_rate(admin, env, db):  # 5.11 납품수량 합은 미납수량 × (1 + PU_OVER_DELV_RATE)를 넘을 수 없다
    r = save(admin, env, [delv_row(env, env["po_plain"], "101")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "delv_qty"
    set_env(db, "PU_OVER_DELV_RATE", "10")
    assert save(admin, env, [delv_row(env, env["po_plain"], "110")]).status_code == 200
    assert po_row(db, env["po_plain"])["delv"] == code("5006", "완료")
    again = save(admin, env, [delv_row(env, env["po_plain"], "1")])  # 미납수량이 이제 0이다
    assert again.status_code == 422


def test_origin_rules_7_2(admin, env, db):  # 7.2 거래처 일치·중단 행 불가·원천 필수
    other = save(admin, env, [delv_row(env, env["po_other"], "10")])
    assert other.status_code == 422 and "구매거래처" in other.json()["errors"][0]["message"]
    stop = save(admin, env, [delv_row(env, env["po_stop"], "5")])
    assert stop.status_code == 422 and "중단" in stop.json()["errors"][0]["message"]
    free = save(admin, env, [{"_state": "A", "delv_qty": "5", "wh_seq": env["wh"], "price": "1"}])
    assert free.status_code == 422 and free.json()["errors"][0]["field"] == "from_kind"


def test_locked_rows_cannot_change_or_delete(admin, env, db):  # 5.11·7.4 입고가 만들어진 행은 수정·삭제 불가, 입고 쪽 삭제 뒤에야
    r = save(admin, env, [delv_row(env, env["po_plain"], "10")])
    delv_seq = r.json()["key"]["delv_seq"]
    doc = open_doc(admin, delv_seq)
    row = doc["sheets"]["items"]["rows"][0]
    assert row["locked"] is True
    row.update(_state="U", delv_qty="9")
    up = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [row]}})
    assert up.status_code == 409 and "입고가 만들어진" in up.json()["message"]
    assert admin.post(f"{P}/save", json={"head": {**doc["head"], "cust_seq": env["c2"]}, "sheets": {"items": []}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": {"delv_seq": delv_seq}}).status_code == 409
    with ctx(), db() as s:
        in_seq = s.scalars(select(PuInRow.in_seq).where(PuInRow.delv_seq == delv_seq)).one()
    assert admin.post("/api/v1/pu/FrmWPUPjtIn/delete", json={"key": {"in_seq": in_seq}}).status_code == 200  # 입고를 먼저 지운다
    assert admin.post(f"{P}/delete", json={"key": {"delv_seq": delv_seq}}).status_code == 200
    assert po_row(db, env["po_plain"])["delv_qty"] == 0


def test_edit_and_delete_unlocked_syncs_po(admin, env, db):  # 7.1 저장·삭제 때 발주 행 납품수량·진행상태를 다시 합산
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    r = save(admin, env, [delv_row(env, env["po_plain"], "100")])
    delv_seq = r.json()["key"]["delv_seq"]
    assert po_row(db, env["po_plain"])["delv"] == code("5006", "완료")
    doc = open_doc(admin, delv_seq)
    row = doc["sheets"]["items"]["rows"][0]
    row.update(_state="U", delv_qty="70", price="2000")
    assert admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [row]}}).status_code == 200
    after = open_doc(admin, delv_seq)
    assert after["head"]["krw_amt_sum"] == 140_000 and Decimal(after["sheets"]["items"]["rows"][0]["delv_qty"]) == 70
    assert po_row(db, env["po_plain"])["delv"] == code("5006", "미완료") and po_row(db, env["po_plain"])["delv_qty"] == 70
    assert admin.post(f"{P}/delete", json={"key": {"delv_seq": delv_seq}}).status_code == 200
    assert po_row(db, env["po_plain"])["delv_qty"] == 0
    with ctx(), db() as s:
        assert s.get(PuDelv, delv_seq) is None


def test_lot_split_action_and_saved_split_from(admin, env, db):  # 5.11 [Lot분할]: 같은 발주 원천의 행으로 나눈다
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    res = admin.post(f"{P}/actions/lot_split", json={
        "key": None, "rows": [{"delv_qty": "10", "price": "1000", "vat_rate": "10", "from_kind": "PUPO", "from_seq": env["po_lot_it"][0],
                               "from_serl": 1, "_rid": "r1"}], "params": {"parts": "3"}, "head": delv_head(env)})
    assert res.status_code == 200, res.text
    body = res.json()
    new_rows = body["rows"]["items"]
    assert [Decimal(x["delv_qty"]) for x in new_rows] == [Decimal("3.33333"), Decimal("3.33334")]
    assert Decimal(body["patch"]["sheets"]["items"][0]["delv_qty"]) == Decimal("3.33333") and body["patch"]["sheets"]["items"][0]["_rid"] == "r1"
    assert all(x["from_seq"] == env["po_lot_it"][0] and x["_state"] == "A" for x in new_rows)
    # 나눈 행을 저장하면 Lot마다 한 행이 된다
    rows = [delv_row(env, env["po_lot_it"], "4", lot_no="L-1", heat_no="H-1"), delv_row(env, env["po_lot_it"], "6", lot_no="L-2", heat_no="H-2",
                                                                                  split_from_serl=1)]
    r = save(admin, env, rows)
    assert r.status_code == 200, r.text
    got = open_doc(admin, r.json()["key"]["delv_seq"])["sheets"]["items"]["rows"]
    assert [(x["lot_no"], Decimal(x["delv_qty"]), x["split_from_serl"]) for x in got] == [("L-1", 4, None), ("L-2", 6, 1)]
    assert po_row(db, env["po_lot_it"])["delv_qty"] == 10
    one = admin.post(f"{P}/actions/lot_split", json={"rows": [], "params": {"parts": "2"}})
    assert one.status_code == 409


def test_jump_to_in_and_rules(admin, env, db):  # 5.11 Jump [프로젝트구매입고입력]: 입고 가능 행만
    set_env(db, "PU_AUTO_IN_NOINSP", "0")
    r = save(admin, env, [delv_row(env, env["po_plain"], "30"), delv_row(env, env["po_insp_it"], "20")])
    assert r.status_code == 200, r.text
    rows = open_doc(admin, r.json()["key"]["delv_seq"])["sheets"]["items"]["rows"]
    ok = admin.post(f"{P}/jump/to_in", json={"rows": [rows[0]]})
    assert ok.status_code == 200, ok.text
    init = ok.json()["init"]
    assert ok.json()["program_id"] == "FrmWPUPjtIn" and init["head"]["cust_seq"] == env["c1"]
    assert Decimal(init["sheets"]["items"][0]["in_qty"]) == 30 and init["sheets"]["items"][0]["from_kind"] == "PUDELV"
    no = admin.post(f"{P}/jump/to_in", json={"rows": [rows[1]]})  # 미검사인데 검사 전 → 입고로 넘길 수 없다
    assert no.status_code == 409 and "수입검사" in no.json()["message"]
    assert admin.post(f"{P}/jump/to_in", json={"rows": []}).status_code == 409


def test_po_jump_init_feeds_delivery(admin, env, db):  # 발주 Jump의 init이 이 화면 칸과 맞는다(발주 → 납품, 검사구분 기본값)
    j = admin.post(f"{PO}/jump/to_delv", json={"rows": [{"po_seq": env["po_insp_it"][0], "serl": 1}]})
    assert j.status_code == 200, j.text
    init = j.json()["init"]
    row = init["sheets"]["items"][0]
    names = {c["name"] for c in admin.get(f"{P}/def").json()["def"]["sheets"][0]["columns"]}
    assert set(row) - {"_state", "item_nm", "pjt_nm", "unit_nm", "unit_code_cd", "unit_code_nm", "wh_cd", "wh_nm", "budget_acct_cd", "budget_acct_nm",
                       "wbs_name", "unit_cd", "pjt_cd", "cust_cd", "cust_nm"} <= names | {"insp_kind_nm"}
    assert row["insp_kind"] == code("6030", "미검사") and row["from_kind"] == "PUPO"
    saved = save(admin, env, [{k: v for k, v in row.items() if k in names | {"_state"} and v is not None} | {"wh_seq": env["wh"]}])
    assert saved.status_code == 200, saved.text


def test_ledger_closed_month_blocks_auto_in(admin, env, db):  # 7.4 수불마감된 달 입고일(= 자동입고의 납품일)은 저장할 수 없다
    with ctx(), db() as s:
        s.add(LgClose(biz_unit_seq=env["bu"], close_ym="202612", close_kind=code("6040", "제상품"), is_closed=True))
    r = save(admin, env, [delv_row(env, env["po_plain"], "10")])
    assert r.status_code == 409 and "수불마감" in r.json()["message"]
    with ctx(), db() as s:
        assert s.scalars(select(PuDelv).where(PuDelv.biz_unit_seq == env["bu"], PuDelv.delv_date == "2026-12-10")).first() is None  # 롤백
    assert po_row(db, env["po_plain"])["delv_qty"] == 0


def test_project_closed_month_blocks_auto_in(admin, env, db):  # 7.4 프로젝트마감된 달의 프로젝트 행 입고
    with ctx(), db() as s:
        s.add(PjClose(biz_unit_seq=env["bu"], close_ym="202612", is_closed=True, is_mh_closed=False))
    r = save(admin, env, [delv_row(env, env["po_plain"], "10")])
    assert r.status_code == 409 and "프로젝트마감" in r.json()["message"]


def test_required_and_rw_permission(admin, env, make_user, login_as):  # 필수 항목, 권한
    bad = admin.post(f"{P}/save", json={"head": {"delv_date": "2026-12-10"}, "sheets": {"items": []}})
    assert bad.status_code == 422
    make_user("reader_delv", ["프로젝트"])  # 프로젝트 그룹은 PUR-005 읽기만
    c = login_as("reader_delv")
    assert c.get(f"{P}/def").status_code == 200
    assert c.post(f"{P}/save", json={"head": delv_head(env), "sheets": {"items": [delv_row(env, env["po_plain"])]}}).status_code == 403


def test_foreign_currency_needs_rate(admin, env):  # 머리 검사: 외화는 환율
    r = save(admin, env, [delv_row(env, env["po_plain"])], cur_code="USD", ex_rate="0")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "ex_rate"
