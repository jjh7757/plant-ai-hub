"""수입검사입력 (ERP 04 5.5.2절, 6.5절): 저장 = 검사 확정, 03 구매입고 생성 처리 호출, Lot 성적서 대조."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.lg.models import LgLot, LgStockLedger
from erp.modules.pu import services as pu_services
from erp.modules.pu.models import PuDelvRow, PuIn, PuInRow
from erp.modules.qc.models import QcIncomingInsp, QcInspReq
from tests.pu.pu_helpers import ctx, set_env

from .qckit import delv_env, make_delv, req_of

P = "/api/v1/qc/FrmWQCIncomingInsp"


@pytest.fixture()
def env(db):
    return delv_env(db)


def head(env, db, **kw):
    with db() as s:
        return {"biz_unit_seq": env["bu"], "insp_date": "2026-12-11", "insp_dept_seq": env["dept"], "inspector_seq": env["emp"], **kw}


def row(req, qty="100", ok=None, fail="0", judge="합격", **kw):
    r = {"_state": "A", "insp_req_seq": req["insp_req_seq"], "insp_qty": qty, "pass_qty": ok if ok is not None else qty, "fail_qty": fail,
         "judge": judge_code(judge), "mtr_checked": False}
    r.update(kw)
    return r


_J = {}


def judge_code(name):
    if name not in _J:
        _J[name] = code("6034", name)
    return _J[name]


def save(c, env, db, rows, results=(), **hkw):
    return c.post(f"{P}/save", json={"head": head(env, db, **hkw), "sheets": {"items": rows, "results": list(results)}})


def open_doc(c, insp_seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"insp_seq": insp_seq}}).json()


def delv_state(db, dk):
    with ctx(), db() as s:
        d = s.get(PuDelvRow, dk)
        return {"in_qty": d.in_qty, "pass": d.pass_qty, "fail": d.fail_qty, "progress": d.in_progress}


def test_definition_matches_design(admin):  # 5.5.2 머리·시트·아래 탭
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "수입검사입력" and d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["사업단위", "검사일", "수입검사번호", "검사부서", "검사자", "특이사항"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "검사의뢰번호", "납품번호", "거래처", "품명", "품번", "규격", "의뢰수량", "검사수량", "합격수량", "불합격수량", "판정", "LotNo", "용해번호",
        "자재성적서번호", "성적서대조확인", "성적서파일", "불량유형", "불량원인", "비고"]
    assert [c["label"] for c in d["sheets"][1]["columns"] if not c.get("hidden")] == ["검사의뢰번호", "검사항목", "기준값", "측정값", "항목판정"]
    assert d["tabs"][0]["label"] == "검사항목"
    req = {c["name"] for c in d["sheets"][0]["columns"] if c.get("required")}
    assert {"insp_req_seq", "insp_qty", "pass_qty", "judge"} <= req and {"biz_unit_seq", "insp_date", "insp_dept_seq", "inspector_seq"} <= {
        f["name"] for f in d["head"]["fields"] if f.get("required")}


def test_save_confirms_inspection_and_creates_purchase_in(admin, env, db):  # 5.5.2 저장 = 확정, 03 구매입고 생성 처리, pu_in_ref
    dk = make_delv(admin, env, "po_plain_it", "100")
    rq = req_of(db, dk)
    assert rq["insp_status"] == code("6030", "미검사") and rq["insp_qty"] == 0
    r = save(admin, env, db, [row(rq, "100", ok="90", fail="10", judge="불합격")])
    assert r.status_code == 200, r.text
    insp_seq = r.json()["key"]["insp_seq"]
    with ctx(), db() as s:
        i = s.get(QcIncomingInsp, (insp_seq, 1))
        assert i.insp_no and i.insp_date == date(2026, 12, 11) and (i.insp_dept_seq, i.inspector_seq) == (env["dept"], env["emp"])
        assert (i.insp_req_seq, i.item_seq, i.insp_qty, i.pass_qty, i.fail_qty) == (rq["insp_req_seq"], env["plain_it"], 100, 90, 10)
        assert i.judge == code("6034", "불합격", session=s) and i.biz_unit_seq == env["bu"]
        pin = s.scalars(select(PuInRow).where(PuInRow.from_kind == "QCINSP", PuInRow.from_seq == insp_seq)).one()
        assert i.pu_in_ref == f"{pin.in_seq}:{pin.serl}" and pin.in_qty == 90 and s.get(PuIn, pin.in_seq).in_date == date(2026, 12, 11)  # 입고일 = 검사일
        led = list(s.scalars(select(LgStockLedger).where(LgStockLedger.src_kind == "PUIN", LgStockLedger.src_seq == pin.in_seq)))
        assert len(led) == 1 and led[0].qty == 90
        r2 = s.get(QcInspReq, rq["insp_req_seq"])  # 검사의뢰의 검사수량(누계)·검사구분
        assert (r2.insp_qty, r2.insp_status) == (100, code("6030", "불합격", session=s))
    assert delv_state(db, dk) == {"in_qty": 90, "pass": 90, "fail": 10, "progress": code("5007", "입고완료")}  # 납품 행은 03이 쓴다


def test_all_pass_marks_request_pass(admin, env, db):  # 6.5 검사구분 합격
    dk = make_delv(admin, env, "po_plain_it", "50")
    rq = req_of(db, dk)
    assert save(admin, env, db, [row(rq, "50")]).status_code == 200
    assert req_of(db, dk)["insp_status"] == code("6030", "합격")


def test_calls_03_with_documented_arguments(admin, env, db, monkeypatch):  # 5.5.2 입력: 납품 행 키, 검사 키, 합격·불합격수량, Lot, 검사일. 04는 pu_delv_row에 직접 쓰지 않는다
    dk = make_delv(admin, env, "po_plain_it", "100")
    rq = req_of(db, dk)
    got = {}

    def fake(s, **kw):
        got.update(kw)
        return pu_services.InRowKey(77, 3)

    monkeypatch.setattr("erp.modules.qc.screens.FrmWQCIncomingInsp.create_purchase_in", fake)
    r = save(admin, env, db, [row(rq, "100", ok="60", fail="40", judge="불합격")])
    assert r.status_code == 200, r.text
    assert got == {"delv_seq": dk[0], "delv_serl": dk[1], "insp_seq": r.json()["key"]["insp_seq"], "insp_serl": 1, "pass_qty": Decimal("60"),
                   "fail_qty": Decimal("40"), "lot_seq": None, "in_date": date(2026, 12, 11)}
    with ctx(), db() as s:
        assert s.get(QcIncomingInsp, (r.json()["key"]["insp_seq"], 1)).pu_in_ref == "77:3"
    assert delv_state(db, dk)["pass"] == 0  # 가짜라 납품 행은 그대로(04가 직접 쓰지 않는다)


def test_auto_in_off_leaves_pu_in_ref_empty(admin, env, db):  # 5.5.2 입고를 만들지 않았으면 빈 값, 합격·불합격수량은 납품 행에 남는다
    set_env(db, "PU_AUTO_IN_PASS", "0")
    dk = make_delv(admin, env, "po_plain_it", "100")
    r = save(admin, env, db, [row(req_of(db, dk), "100", ok="80", fail="20", judge="불합격")])
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        assert s.get(QcIncomingInsp, (r.json()["key"]["insp_seq"], 1)).pu_in_ref is None
    assert delv_state(db, dk) == {"in_qty": 0, "pass": 80, "fail": 20, "progress": code("5007", "미입고")}


def test_ledger_closed_month_rolls_back_everything(admin, env, db):  # 5.5.2 03 처리가 막히면(수불마감) 같은 트랜잭션이라 검사 저장도 되돌려진다
    from erp.modules.lg.models import LgClose

    dk = make_delv(admin, env, "po_plain_it", "100")
    rq = req_of(db, dk)
    with ctx(), db() as s:
        s.add(LgClose(biz_unit_seq=env["bu"], close_ym="202612", close_kind=code("6040", "제상품"), is_closed=True))
        s.add(LgClose(biz_unit_seq=env["bu"], close_ym="202612", close_kind=code("6040", "자재"), is_closed=True))
    r = save(admin, env, db, [row(rq, "100")])
    assert r.status_code == 409, r.text
    with ctx(), db() as s:
        assert s.scalars(select(QcIncomingInsp).where(QcIncomingInsp.insp_req_seq == rq["insp_req_seq"])).first() is None
    r2 = req_of(db, dk)
    assert (r2["insp_qty"], r2["insp_status"]) == (0, code("6030", "미검사"))
    assert delv_state(db, dk)["pass"] == 0


def test_confirmed_inspection_is_locked(admin, env, db):  # 5.5.2 검사 확정 뒤에는 수정·삭제하지 않는다. 확정 취소는 2차
    dk = make_delv(admin, env, "po_plain_it", "100")
    rq = req_of(db, dk)
    r = save(admin, env, db, [row(rq, "40")])
    assert r.status_code == 200
    key = r.json()["key"]
    doc = open_doc(admin, key["insp_seq"])
    saved = doc["sheets"]["items"]["rows"][0]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409
    assert admin.post(f"{P}/save", json={"head": {**doc["head"]}, "sheets": {"items": [{**saved, "_state": "U", "remark": "고침"}]}}).status_code == 409
    assert admin.post(f"{P}/save", json={"head": {**doc["head"]}, "sheets": {"items": [{**saved, "_state": "D"}]}}).status_code == 409
    # 같은 문서에 행을 더하는 것도 확정 뒤의 수정이다
    assert admin.post(f"{P}/save", json={"head": {**doc["head"]}, "sheets": {"items": [row(rq, "10")]}}).status_code == 409
    with ctx(), db() as s:
        assert len(list(s.scalars(select(QcIncomingInsp).where(QcIncomingInsp.insp_seq == key["insp_seq"])))) == 1


def test_query_returns_saved_document_with_display_columns(admin, env, db):  # 5.5.2 조회: 납품번호·거래처·품명·LotNo 표시 칸, 검사항목 탭
    dk = make_delv(admin, env, "po_plain_it", "100")
    rq = req_of(db, dk)
    with db() as s:
        from erp.modules.qc.models import QcInspItem

        mtr = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "MTR")).one()
        dim = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "DIM")).one()
    results = [{"_state": "A", "insp_req_seq": rq["insp_req_seq"], "insp_item_seq": mtr.insp_item_seq, "result_value": "일치", "item_judge": judge_code("합격")},
               {"_state": "A", "insp_req_seq": rq["insp_req_seq"], "insp_item_seq": dim.insp_item_seq, "result_value": "10.2", "item_judge": judge_code("합격")}]
    r = save(admin, env, db, [row(rq, "100")], results, remark="특이사항 메모")
    assert r.status_code == 200, r.text
    doc = open_doc(admin, r.json()["key"]["insp_seq"])
    h, got = doc["head"], doc["sheets"]["items"]["rows"][0]
    assert h["insp_no"] and h["biz_unit_seq"] == env["bu"] and h["insp_dept_seq"] == env["dept"] and h["inspector_seq"] == env["emp"]
    assert h["remark"] == "특이사항 메모"
    assert got["insp_req_no"] == rq["insp_req_no"] and got["src_no"].startswith("PUDelv") and got["item_nm"] == "검사 튜브" and got["judge_nm"] == "합격"
    assert Decimal(got["req_qty"]) == 100 and got["cust_nm"]
    res = doc["sheets"]["results"]["rows"]
    assert [(x["insp_item_cd"], x["result_value"], x["item_judge_nm"]) for x in res] == [("MTR", "일치", "합격"), ("DIM", "10.2", "합격")]
    assert res[0]["std_value"] is None
    # 번호로 조회
    q = admin.post(f"{P}/query", json={"cond": {"insp_no": h["insp_no"]}}).json()
    assert q["head"]["insp_seq"] == h["insp_seq"]


def test_head_remark_goes_to_blank_row_remark(admin, env, db):  # 설계서에 칸이 없는 머리 특이사항은 비고가 빈 행에 남긴다(정한 것). 행 비고가 있으면 그 값이 우선
    a, b = make_delv(admin, env, "po_plain_it", "10"), make_delv(admin, env, "po_plain_it", "10")
    r = save(admin, env, db, [row(req_of(db, a), "10"), row(req_of(db, b), "10", remark="행 비고")], remark="머리 메모")
    with ctx(), db() as s:
        k = r.json()["key"]["insp_seq"]
        assert (s.get(QcIncomingInsp, (k, 1)).remark, s.get(QcIncomingInsp, (k, 2)).remark) == ("머리 메모", "행 비고")
    assert open_doc(admin, k)["head"]["remark"] is None  # 행의 비고가 서로 달라 머리로 보일 공통값이 없다
    c = make_delv(admin, env, "po_plain_it", "10")
    r2 = save(admin, env, db, [row(req_of(db, c), "10")], remark="머리 메모")
    assert open_doc(admin, r2.json()["key"]["insp_seq"])["head"]["remark"] == "머리 메모"


def test_numbers_increase_per_document(admin, env, db):  # 4.5 수입검사번호 채번
    a = make_delv(admin, env, "po_plain_it", "10")
    b = make_delv(admin, env, "po_plain_it", "10")
    r1 = save(admin, env, db, [row(req_of(db, a), "10")])
    r2 = save(admin, env, db, [row(req_of(db, b), "10")])
    d1, d2 = open_doc(admin, r1.json()["key"]["insp_seq"])["head"], open_doc(admin, r2.json()["key"]["insp_seq"])["head"]
    assert d1["insp_no"] < d2["insp_no"] and r1.json()["key"]["insp_seq"] < r2.json()["key"]["insp_seq"]


def test_two_rows_one_document(admin, env, db):  # 한 문서에 검사의뢰 여러 건, 문서 키는 같고 행 번호는 순서대로
    a = make_delv(admin, env, "po_plain_it", "10")
    b = make_delv(admin, env, "po_plain_it", "20")
    r = save(admin, env, db, [row(req_of(db, a), "10"), row(req_of(db, b), "20", ok="15", fail="5", judge="불합격")])
    assert r.status_code == 200, r.text
    doc = open_doc(admin, r.json()["key"]["insp_seq"])
    assert [x["serl"] for x in doc["sheets"]["items"]["rows"]] == [1, 2]
    with ctx(), db() as s:
        assert {i.insp_no for i in s.scalars(select(QcIncomingInsp).where(QcIncomingInsp.insp_seq == r.json()["key"]["insp_seq"]))} == {doc["head"]["insp_no"]}
    assert delv_state(db, a)["pass"] == 10 and delv_state(db, b)["pass"] == 15 and req_of(db, b)["insp_status"] == code("6030", "불합격")


# ---------------------------------------------------------------- 저장 규칙 (정한 것)

def test_quantity_and_judge_rules(admin, env, db):  # 합격 + 불합격 = 검사, 검사수량 ≤ 남은 수량, 판정과 불합격수량의 일치
    rq = req_of(db, make_delv(admin, env, "po_plain_it", "100"))
    r = save(admin, env, db, [row(rq, "100", ok="90", fail="5")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "pass_qty" and r.json()["errors"][0]["row"] == 0
    assert save(admin, env, db, [row(rq, "101", ok="101")]).status_code == 422  # 의뢰수량 초과
    assert save(admin, env, db, [row(rq, "100", ok="90", fail="10", judge="합격")]).status_code == 422  # 합격인데 불합격수량
    assert save(admin, env, db, [row(rq, "100", ok="100", fail="0", judge="불합격")]).status_code == 422  # 불합격인데 불합격수량 0
    assert save(admin, env, db, [row(rq, "0", ok="0")]).status_code == 422
    assert save(admin, env, db, [row(rq, "100", judge="보류")]).status_code == 422  # 보류는 MES 항목판정에만 쓴다
    assert save(admin, env, db, [row(rq, "40"), row(rq, "20")]).status_code == 422  # 같은 검사의뢰가 두 번
    ok = save(admin, env, db, [row(rq, "60")])  # 나눠 검사: 60 + 40
    assert ok.status_code == 200
    assert save(admin, env, db, [row(rq, "50")]).status_code == 422  # 남은 수량 40을 넘는다
    assert save(admin, env, db, [row(rq, "40")]).status_code == 200
    assert req_of(db, (rq["src_seq"], rq["src_serl"]))["insp_qty"] == 100


def test_request_rules(admin, env, db):  # 검사의뢰가 없거나 수입검사 의뢰가 아니거나 사업단위가 다르면 거절
    rq = req_of(db, make_delv(admin, env, "po_plain_it", "100"))
    assert save(admin, env, db, [row({"insp_req_seq": 999999}, "1")]).status_code == 422
    from erp.modules.da.models import DaBizUnit

    with db() as s:
        other = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_seq != env["bu"])).first().biz_unit_seq
    r = admin.post(f"{P}/save", json={"head": head(env, db, biz_unit_seq=other), "sheets": {"items": [row(rq, "10")], "results": []}})
    assert r.status_code == 422 and "사업단위" in r.json()["errors"][0]["message"]


def test_inspection_date_before_request_date_rejected(admin, env, db):
    rq = req_of(db, make_delv(admin, env, "po_plain_it", "100"))
    r = admin.post(f"{P}/save", json={"head": head(env, db, insp_date="2000-01-01"), "sheets": {"items": [row(rq, "10")], "results": []}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "insp_date"


def test_required_head_and_row_fields(admin, env, db):  # 머리·행 필수 항목은 화면 틀이 422로
    rq = req_of(db, make_delv(admin, env, "po_plain_it", "100"))
    r = admin.post(f"{P}/save", json={"head": {"biz_unit_seq": env["bu"]}, "sheets": {"items": [row(rq, "10")], "results": []}})
    assert r.status_code == 422
    bad = row(rq, "10")
    bad.pop("judge")
    assert admin.post(f"{P}/save", json={"head": head(env, db), "sheets": {"items": [bad], "results": []}}).status_code == 422


def test_no_rows_rejected(admin, env, db):
    assert admin.post(f"{P}/save", json={"head": head(env, db), "sheets": {"items": [], "results": []}}).status_code == 422


# ---------------------------------------------------------------- Lot 관리 품목: 용해번호·성적서 대조

def lot_delv(admin, env, db, qty="100", **kw):
    dk = make_delv(admin, env, "po_lot_it", qty, lot_no="L-IN-1", **kw)
    return dk, req_of(db, dk)


def test_lot_item_needs_heat_cert_and_checked(admin, env, db):  # 5.5.2 Lot 관리 품목은 용해번호·자재성적서번호·성적서대조확인이 있어야 합격으로 저장된다
    dk, rq = lot_delv(admin, env, db)
    assert rq["lot_seq"] is not None
    r = save(admin, env, db, [row(rq, "100")])
    assert r.status_code == 422
    assert {e["field"] for e in r.json()["errors"]} == {"heat_no", "mill_cert_no", "mtr_checked"}
    r = save(admin, env, db, [row(rq, "100", heat_no="HT-IN-1", mill_cert_no="MC-IN-1")])
    assert r.status_code == 422 and {e["field"] for e in r.json()["errors"]} == {"mtr_checked"}
    r = save(admin, env, db, [row(rq, "100", heat_no="HT-IN-1", mill_cert_no="MC-IN-1", mtr_checked=True)])
    assert r.status_code == 200, r.text
    with ctx(), db() as s:  # 입력한 값은 Lot에 채워진다
        lot = s.get(LgLot, rq["lot_seq"])
        assert (lot.heat_no, lot.mill_cert_no) == ("HT-IN-1", "MC-IN-1")
        assert s.get(QcIncomingInsp, (r.json()["key"]["insp_seq"], 1)).mtr_checked is True
    row0 = open_doc(admin, r.json()["key"]["insp_seq"])["sheets"]["items"]["rows"][0]
    assert (row0["heat_no"], row0["mill_cert_no"], row0["lot_no"]) == ("HT-IN-1", "MC-IN-1", "L-IN-1")


def test_lot_values_default_from_lot_and_conflict_rejected(admin, env, db):  # 기본값은 Lot의 값(03 납품 저장 때 넣은 값), 다른 값은 막는다
    dk, rq = lot_delv(admin, env, db, heat_no="HT-DEL-1", mill_cert_no="MC-DEL-1")
    r = save(admin, env, db, [row(rq, "100", heat_no="HT-OTHER", mtr_checked=True)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "heat_no"
    r = save(admin, env, db, [row(rq, "100", mtr_checked=True)])  # 용해번호·성적서번호는 Lot의 값
    assert r.status_code == 200, r.text


def test_lot_item_all_fail_needs_no_certificate(admin, env, db):  # 합격수량이 없으면 대조 조건을 요구하지 않는다
    dk, rq = lot_delv(admin, env, db)
    r = save(admin, env, db, [row(rq, "100", ok="0", fail="100", judge="불합격")])
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- 권한

def test_read_only_group_cannot_save_and_hidden_project_rows_rejected(admin, env, db, make_user, login_as):  # 8.1 구매/수입은 읽기. 7.1 프로젝트 권한이 없으면 저장도 막힌다
    rq = req_of(db, make_delv(admin, env, "po_plain_it", "100"))
    make_user("viewer_qc", ["구매/수입"])
    c = login_as("viewer_qc")
    assert c.get(f"{P}/def").status_code == 200
    assert c.post(f"{P}/save", json={"head": head(env, db), "sheets": {"items": [row(rq, "10")], "results": []}}).status_code == 403
    make_user("qc_user1", ["품질"])
    q = login_as("qc_user1")
    r = q.post(f"{P}/save", json={"head": head(env, db), "sheets": {"items": [row(rq, "10")], "results": []}})
    assert r.status_code == 422 and "프로젝트 권한" in r.json()["errors"][0]["message"]  # 프로젝트 권한이 없는 사용자
    assert q.post(f"{P}/save", json={"head": head(env, db), "sheets": {"items": [row(rq, "10")], "results": []}}).status_code == 422
    assert req_of(db, (rq["src_seq"], rq["src_serl"]))["insp_qty"] == 0


def test_delete_not_available(admin):  # 삭제도 확정 취소라 2차
    assert admin.post(f"{P}/delete", json={"key": {"insp_seq": 1}}).status_code == 409


def test_request_help_lists_open_incoming_requests_only(admin, env, db):  # 코드도움: 남은 수량이 있는 수입검사 의뢰
    a = req_of(db, make_delv(admin, env, "po_plain_it", "90"))
    b = req_of(db, make_delv(admin, env, "po_plain_it", "10"))
    assert save(admin, env, db, [row(b, "10")]).status_code == 200  # b는 검사 끝
    r = admin.get("/api/v1/sy/codehelp/qc_insp_req", params={"q": "", "program_id": "FrmWQCIncomingInsp", "ctx": '{"insp_kind": "수입검사"}'})
    assert r.status_code == 200
    nos = {x["insp_req_no"] for x in r.json()["rows"]}
    assert a["insp_req_no"] in nos and b["insp_req_no"] not in nos
    x = next(x for x in r.json()["rows"] if x["insp_req_no"] == a["insp_req_no"])
    assert x["insp_req_seq"] == a["insp_req_seq"] and x["item_nm"] == "검사 튜브" and x["src_no"].startswith("PUDelv") and Decimal(str(x["rest_qty"])) == 90
