"""프로젝트입력 (ERP 02 S15, 4.2·4.3·7.1·7.2절)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from erp.modules.co.models import CoCostCenter
from erp.modules.da.models import DaItem
from erp.modules.pj.models import PjAuth, PjBillCond, PjContractItem, PjDelivItem, PjProject, PjUnit

from .projectkit import (
    LIST, P, confirm, create_project, head_values, info_of, make_confirmed_project, ok, open_doc, save, setup_pms,
)


def test_def_and_menu(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트입력"
    assert [s["id"] for s in d["sheets"]] == ["contract", "bill", "deliv", "unit", "history"]
    assert {a["id"] for a in d["actions"]} == {"new_rev", "make_units", "copy_save"}
    assert d["attach"] is True and d["change_log"]["tables"] == ["pj_project"]
    req = {f["name"] for f in d["head"]["fields"] if f["required"]}
    assert {"pjt_name", "plan_from", "plan_to", "type_seq", "biz_unit_seq", "cust_seq", "dom_exp_cd", "resp_emp_seq",
            "resp_dept_seq", "curr_cd", "write_date"} <= req
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJProject"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# 02 7.1 첫 저장: 프로젝트번호 채번, 프로젝트 품목, 활동센터, 계약품목 한 줄
def test_first_save_creates_no_item_cost_center_and_contract_row(admin, db):
    k = save(admin, head_values(db))["key"]
    assert k["rev"] == "00"
    doc = open_doc(admin, k["pjt_seq"])
    h = doc["head"]
    assert h["pjt_no"].startswith("HRS-") and h["rev"] == "00" and h["status_cd_nm"] == "작성"
    assert h["bill_basis_cd_nm"] == "매출과연계" and h["sales_basis_cd_nm"] == "납품기준"
    assert h["cc_seq"] and h["cc_code"] == h["pjt_no"]
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == k["pjt_seq"])).one()
        it = s.get(DaItem, p.item_seq)
        assert it.item_no == p.pjt_no and it.item_name == p.pjt_name
        assert code_name(it.pjt_item_kind) == "프로젝트품목" and code_name(it.proc_type) == "사내제작" and it.pjt_seq == p.pjt_seq
        assert it.is_valued is False  # 사내제작이라 평가대상이 아니다(01 7.12절)
        cc = s.get(CoCostCenter, p.cc_seq)
        assert cc.src_pjt_seq == p.pjt_seq
    rows = doc["sheets"]["contract"]["rows"]
    assert len(rows) == 1 and rows[0]["item_nm"] == h["pjt_name"] and rows[0]["qty"] == "1" and rows[0]["serl"] == 1


# 02 4.5 번호: 같은 유형·같은 날은 번호가 올라간다
def test_pjt_no_increments(admin, db):
    a = open_doc(admin, save(admin, head_values(db, write_date="2026-12-04"))["key"]["pjt_seq"])["head"]["pjt_no"]
    b = open_doc(admin, save(admin, head_values(db, write_date="2026-12-04"))["key"]["pjt_seq"])["head"]["pjt_no"]
    assert a.startswith("HRS-261204-") and b.startswith("HRS-261204-") and a < b


def test_required_and_unique_name(admin, db):
    r = save(admin, head_values(db, plan_from=None), status=422)
    assert any(e["field"] == "plan_from" for e in r.json()["errors"])
    h = head_values(db)
    save(admin, h)
    r = save(admin, h | {"plan_from": "2026-12-16"}, status=422)  # 같은 이름
    assert any(e["field"] == "pjt_name" for e in r.json()["errors"])


def test_only_domestic(admin, db):  # 02 S15 내외구분: 1차는 내수만
    with db() as s:
        ov = code("1103", "해외", session=s)
    r = save(admin, head_values(db, dom_exp_cd=ov), status=422)
    assert any(e["field"] == "dom_exp_cd" for e in r.json()["errors"])


def test_foreign_currency_needs_rate_and_krw_amounts(admin, db):  # 02 7.2 원화 금액 = 외화 × 환율, 반올림
    r = save(admin, head_values(db, curr_cd="USD", exch_rate=None), status=422)
    assert any(e["field"] == "exch_rate" for e in r.json()["errors"])
    k = save(admin, head_values(db, curr_cd="USD", exch_rate="1350.5"))["key"]
    h = open_doc(admin, k["pjt_seq"])["head"]
    row = open_doc(admin, k["pjt_seq"])["sheets"]["contract"]["rows"][0] | {"_state": "U", "price": "100.5", "qty": "3"}
    save(admin, h, {"contract": [row]})
    r = open_doc(admin, k["pjt_seq"])["sheets"]["contract"]["rows"][0]
    assert r["amt"] == "301.5" and r["vat_amt"] == "30.15"  # 외화는 소수 둘째 자리까지 절사
    assert r["krw_amt"] == 407176 and r["krw_vat_amt"] == 40718  # 301.5 × 1350.5 = 407,175.75, 30.15 × 1350.5 = 40,717.575 → 반올림
    assert r["krw_total_amt"] == 407176 + 40718 and r["krw_price"] == "135725.25"
    assert open_doc(admin, k["pjt_seq"])["head"]["pjt_amt"] == "301.5"  # 프로젝트금액 = 계약금액 합


# 02 7.2 금액, S15 규칙 2 호기생성: 단가를 호기 수로 나누고 끝자리는 마지막 호기에 붙인다
def test_make_units_splits_price_and_creates_unit_items(admin, db):
    info = create_project(admin, db, units=3, price="1000000")
    assert len(info.unit_seqs) == 3 and len(info.contract_serls) == 3 and len(info.deliv_serls) == 3
    doc = open_doc(admin, info.pjt_seq)
    rows = doc["sheets"]["contract"]["rows"]
    assert [r["qty"] for r in rows] == ["1", "1", "1"]
    assert [r["price"] for r in rows] == ["333333", "333333", "333334"]  # 원화는 원 단위로 나누고 끝자리는 마지막 호기에
    assert sum(Decimal(r["amt"]) for r in rows) == Decimal(1000000)  # 합계가 맞는다
    assert doc["head"]["pjt_amt"] == "1000000" and doc["head"]["unit_count"] == 3
    units = doc["sheets"]["unit"]["rows"]
    assert [u["unit_no"] for u in units] == [f"{info.pjt_no}-0{i}" for i in (1, 2, 3)]
    assert units[1]["unit_name"] == f"{info.pjt_name} 2호기" and [u["deliv_plan_date"] for u in units] == ["2027-06-30"] * 3
    assert all(r["unit_cd"] for r in rows) and rows[0]["unit_cd"] == units[0]["unit_no"]
    with db() as s:
        for seq, item_seq in zip(info.unit_seqs, info.unit_item_seqs):
            it = s.get(DaItem, item_seq)
            assert code_name(it.pjt_item_kind) == "호기품목" and code_name(it.proc_type) == "사내제작" and it.pjt_seq == info.pjt_seq
            assert it.unit_order in (1, 2, 3) and it.is_valued is False
        assert not [r for r in s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == info.pjt_seq)) if r.unit_seq is None]
    assert len(doc["sheets"]["deliv"]["rows"]) == 3 and all(r["qty"] == "1" for r in doc["sheets"]["deliv"]["rows"])


def test_make_units_adds_only_missing(admin, db):
    info = create_project(admin, db, units=2, price="1000")
    r = ok(admin.post(f"{P}/actions/make_units", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"unit_count": 4}}))
    assert "2개" in r["message"]
    again = info_of(db, info.pjt_seq)
    assert len(again.unit_seqs) == 4 and again.unit_seqs[:2] == info.unit_seqs
    rows = open_doc(admin, info.pjt_seq)["sheets"]["contract"]["rows"]
    assert len(rows) == 4 and rows[3]["price"] == rows[1]["price"]  # 마지막 호기의 행을 본떠 더한다
    r = admin.post(f"{P}/actions/make_units", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"unit_count": 4}})
    assert r.status_code == 409  # 이미 호기가 4개 있다


def test_make_units_needs_unit_managed_type(admin, db):
    info = create_project(admin, db, type_name="성능개선 연구(매출제외)")
    assert info.item_seq is None  # 품목생성안함
    r = admin.post(f"{P}/actions/make_units", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"unit_count": 2}})
    assert r.status_code == 422 or r.status_code == 409  # 호기관리 유형이지만 품목생성기본값이 없다(유형에 소분류가 없음)


# S15 규칙 5, 4.2 확정 전 수정·삭제, 유형 변경 불가
def test_type_cannot_change_after_save(admin, db):
    k = save(admin, head_values(db))["key"]
    h = open_doc(admin, k["pjt_seq"])["head"]
    with db() as s:
        other = [t.type_seq for t in s.scalars(select(__import__("erp.modules.pj.models", fromlist=["PjType"]).PjType)) if t.type_seq != h["type_seq"]][0]
    r = save(admin, h | {"type_seq": other}, status=422)
    assert any(e["field"] == "type_seq" for e in r.json()["errors"])


def test_tab_not_used_by_type_is_refused(admin, db):  # 매출인식대상제외 유형은 계약품목 탭을 쓰지 않는다
    k = save(admin, head_values(db, type_name="성능개선 연구(매출제외)"))["key"]
    h = open_doc(admin, k["pjt_seq"])["head"]
    r = save(admin, h, {"contract": [{"_state": "A", "line_kind": "설명", "item_text": "시운전 지원", "qty": "1", "price": "10"}]},
             status=422)
    assert r.json()["errors"][0]["block"] == "contract"


def test_description_row_and_amounts(admin, db):  # 02 7.2 부가세 = 금액 × 10%, 원 미만 절사
    k = save(admin, head_values(db))["key"]
    h = open_doc(admin, k["pjt_seq"])["head"]
    save(admin, h, {"contract": [{"_state": "A", "line_kind": "설명", "item_text": "운전원 교육", "qty": "3", "price": "1234.5"}]})
    rows = open_doc(admin, k["pjt_seq"])["sheets"]["contract"]["rows"]
    d = next(r for r in rows if r["line_kind"] == "설명")
    assert d["item_text"] == "운전원 교육" and d["amt"] == "3704" and d["vat_amt"] == "370" and d["total_amt"] == "4074"
    assert d["serl"] == 2 and d["stock_mgmt_yn"] is False
    h = open_doc(admin, k["pjt_seq"])["head"]  # 앞 저장으로 최종작업일시가 바뀌었을 수 있으니 다시 읽는다(초가 넘어가면 낙관적 잠금에 걸린다)
    r = save(admin, h, {"contract": [{"_state": "A", "line_kind": "설명", "qty": "1", "price": "1"}]}, status=422)
    assert r.json()["errors"][0]["field"] == "item_text"


def test_bill_condition_amount_from_rate_and_dangling(admin, db):  # 02 S15 규칙 4, 7.2 청구금액
    info = create_project(admin, db, units=0, price="1000", type_name="HRSG 제작(계약금 청구)")
    h = open_doc(admin, info.pjt_seq)["head"]
    contract = open_doc(admin, info.pjt_seq)["sheets"]["contract"]["rows"][0]
    save(admin, h, {"contract": [contract | {"_state": "U", "price": "1000", "qty": "2"}],
                    "bill": [{"_state": "A", "contract_serl": contract["serl"], "bill_kind_cd": code("7004", "계약금"),
                              "bill_plan_date": "2027-01-10", "bill_rate": "30"}]})
    b = open_doc(admin, info.pjt_seq)["sheets"]["bill"]["rows"][0]
    assert b["bill_amt"] == "600" and b["bill_vat"] == "60" and b["bill_total"] == "660" and b["progress_cd_nm"] == "작성"
    assert b["item_nm"] == info.pjt_name
    h = open_doc(admin, info.pjt_seq)["head"]  # 앞 저장으로 최종작업일시가 바뀌었다(낙관적 잠금)
    r = save(admin, h, {"bill": [{"_state": "A", "contract_serl": 99, "bill_kind_cd": code("7004", "잔금"),
                                  "bill_plan_date": "2027-02-10", "bill_rate": "70"}]}, status=422)
    assert r.json()["errors"][0]["field"] == "contract_serl"


# S15 규칙 3·7
def test_delete_unit_rules(admin, db):
    info = create_project(admin, db, units=2)
    h = open_doc(admin, info.pjt_seq)["head"]
    doc = open_doc(admin, info.pjt_seq)
    u = doc["sheets"]["unit"]["rows"][1]
    # 계약·납품 행이 아직 그 호기를 쓰고 있다
    r = admin.post(f"{P}/save", json={"head": h, "sheets": {"unit": [u | {"_state": "D"}]}})
    assert r.status_code == 409 and "계약품목" in r.json()["message"]
    rows = {k: [x | {"_state": "D"} for x in doc["sheets"][k]["rows"] if x["unit_cd"] == u["unit_no"]] for k in ("contract", "deliv")}
    save(admin, h, {**rows, "unit": [u | {"_state": "D"}]})
    assert info_of(db, info.pjt_seq).unit_seqs == info.unit_seqs[:1]
    with db() as s:
        assert code_name(s.get(DaItem, info.unit_item_seqs[1]).item_status) == "중지"
        assert s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).one().unit_count == 1
    h = open_doc(admin, info.pjt_seq)["head"]
    r = admin.post(f"{P}/save", json={"head": h, "sheets": {"unit": [{"_state": "A", "unit_no": "X"}]}})
    assert r.status_code == 422  # 호기는 [호기생성]으로만


def test_delete_project_stops_items_and_cost_center(admin, db):  # S15 규칙 7
    info = create_project(admin, db, units=2)
    with db() as s:
        cc = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).one().cc_seq
        assert cc
    ok(admin.post(f"{P}/delete", json={"key": {"pjt_seq": info.pjt_seq}}))
    with db() as s:
        assert not s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).all()
        assert not s.scalars(select(PjUnit).where(PjUnit.pjt_seq == info.pjt_seq)).all()
        assert not s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == info.pjt_seq)).all()
        for item in [info.item_seq, *info.unit_item_seqs]:
            assert code_name(s.get(DaItem, item).item_status) == "중지"  # 지우지 않고 중지
        assert s.get(CoCostCenter, cc) is None


def new_rev(c, head: dict, sheets: dict | None = None, reason: str | None = "차수 변경", *, status: int = 200):
    """[차수등록]: 화면처럼 머리 전체와 탭의 바뀐 행을 같이 보낸다(Action.send = head, sheets)."""
    body = {"key": {"pjt_seq": head["pjt_seq"], "rev": head["rev"]}, "head": head, "sheets": sheets or {},
            "params": {"rev_reason": reason}}
    r = c.post(f"{P}/actions/new_rev", json=body)
    return ok(r, status) if status == 200 else r


def test_confirmed_project_cannot_be_saved_or_deleted(admin, db):
    info = make_confirmed_project(admin, db, units=1)
    h = open_doc(admin, info.pjt_seq)["head"]
    r = admin.post(f"{P}/save", json={"head": h | {"note": "x"}, "sheets": {}})
    assert r.status_code == 409 and "차수" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": {"pjt_seq": info.pjt_seq}}).status_code == 409


# 02 4.3 차수: 확정 뒤 고친 내용을 [차수등록](차수생성사유)으로 보내면 새 차수, 상태는 확정 그대로, IF-PMS-03
def test_rev_register_on_confirmed_project(admin, db):
    from plant_common.integration.outbox import dispatch_due

    calls = setup_pms(db)
    info = make_confirmed_project(admin, db, units=2, price="2000")
    doc = open_doc(admin, info.pjt_seq)
    h = doc["head"]
    c0 = doc["sheets"]["contract"]["rows"][0]
    d0 = doc["sheets"]["deliv"]["rows"][0]
    new_end = "2028-03-31"
    d = admin.get(f"{P}/def").json()["def"]
    assert next(a for a in d["actions"] if a["id"] == "new_rev")["send"] == ["head", "sheets"]
    assert "new_rev_reason" not in {f["name"] for f in d["head"]["fields"]}  # 일반 [저장]으로 새 차수가 되던 우회는 없다
    k = new_rev(admin, h | {"plan_to": new_end},
                {"contract": [c0 | {"_state": "U", "price": "1500"}], "deliv": [d0 | {"_state": "U", "deliv_plan_date": "2027-09-30"}]},
                "납기 연장")["open"]["key"]
    assert k["rev"] == "01"
    cur = open_doc(admin, info.pjt_seq)
    assert cur["head"]["rev"] == "01" and cur["head"]["status_cd_nm"] == "확정" and cur["head"]["plan_to"] == new_end
    assert cur["sheets"]["contract"]["rows"][0]["price"] == "1500" and cur["sheets"]["contract"]["rows"][0]["serl"] == c0["serl"]
    old = open_doc(admin, info.pjt_seq, "00")  # 앞 차수는 이력으로 남아 있다
    assert old["head"]["plan_to"] == "2027-12-31" and old["sheets"]["contract"]["rows"][0]["price"] == c0["price"]
    r = admin.post(f"{P}/save", json={"head": old["head"] | {"note": "y"}, "sheets": {}})
    assert r.status_code == 409  # 앞 차수는 고칠 수 없다
    with db() as s:
        revs = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq).order_by(PjProject.rev)).all()
        assert [(r.rev, r.is_current, r.rev_reason) for r in revs] == [("00", False, None), ("01", True, "납기 연장")]
    dispatch_due()
    ev = [b for p, b in calls if p.endswith("/events")]
    assert len(ev) == 1 and ev[0]["rev"] == "01" and ev[0]["state"]["name"] == "확정" and ev[0]["action"] == "차수변경"
    assert set(ev[0]["changed_items"]) == {"plan_from", "plan_to", "contract_from", "contract_to", "deliv_items"}
    assert ev[0]["plan_to"] == new_end and ev[0]["deliv_items"][0]["deliv_plan_date"] == "2027-09-30"


def test_rev_register_rules(admin, db):  # 02 4.3 바꿀 수 없는 것, 진행이 걸린 행
    info = make_confirmed_project(admin, db, units=1, price="2000")
    doc = open_doc(admin, info.pjt_seq)
    h, c0, d0 = doc["head"], doc["sheets"]["contract"]["rows"][0], doc["sheets"]["deliv"]["rows"][0]
    r = new_rev(admin, h | {"curr_cd": "USD"}, status=422)
    assert r.json()["errors"][0]["field"] == "curr_cd"
    r = new_rev(admin, h, {"contract": [{"_state": "A", "line_kind": "설명", "item_text": "더하기", "qty": "1", "price": "1"}]},
                status=422)
    assert r.json()["errors"][0]["block"] == "contract"
    r = new_rev(admin, h, {"contract": [c0 | {"_state": "D"}]}, status=409)
    assert r.status_code == 409
    # 보낸 값의 필수 검사는 액션이 한다(라우터는 send 값의 필수 검사를 하지 않는다), 차수생성사유는 입력 창의 필수
    r = new_rev(admin, h | {"pjt_name": ""}, status=422)
    assert r.json()["errors"][0] == {"block": "head", "row": None, "field": "pjt_name", "message": "프로젝트명은(는) 필수 항목입니다."}
    assert new_rev(admin, h, reason=None, status=422).json()["errors"][0]["field"] == "rev_reason"
    with db() as s:  # 납품한 납품품목: 줄이거나 지울 수 없다
        d = s.get(PjDelivItem, (info.pjt_seq, "00", d0["serl"]))
        d.deliv_qty = Decimal(1)
    r = new_rev(admin, h, {"deliv": [d0 | {"_state": "U", "price": "1"}]}, status=422)
    assert r.json()["errors"][0]["field"] == "price"
    assert new_rev(admin, h, {"deliv": [d0 | {"_state": "D"}]}, status=409).status_code == 409
    with db() as s:  # 청구가 끝난 청구조건
        s.add(PjBillCond(pjt_seq=info.pjt_seq, rev="00", serl=1, contract_serl=c0["serl"], bill_amt=Decimal(100),
                         bill_kind_cd=code("7004", "계약금", session=s), bill_plan_date=date(2027, 1, 1),
                         progress_cd=code("1018", "완료", session=s)))
    b = open_doc(admin, info.pjt_seq)["sheets"]["bill"]["rows"][0]
    assert new_rev(admin, h, {"bill": [b | {"_state": "D"}]}, status=409).status_code == 409
    r = new_rev(admin, h, {"bill": [b | {"_state": "U", "bill_amt": "10"}]}, status=422)
    assert r.json()["errors"][0]["field"] == "bill_amt"


def test_rev_register_adds_units_and_notifies_pms(admin, db):  # 02 4.3 확정 뒤 호기 추가
    from plant_common.integration.outbox import dispatch_due

    calls = setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    r = admin.post(f"{P}/actions/make_units", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"unit_count": 2}})
    assert r.status_code == 422  # 차수생성사유가 필요하다
    ok(admin.post(f"{P}/actions/make_units", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"unit_count": 2, "rev_reason": "호기 추가"}}))
    assert len(info_of(db, info.pjt_seq).unit_seqs) == 2
    assert open_doc(admin, info.pjt_seq)["head"]["rev"] == "01"
    dispatch_due()
    ev = [b for p, b in calls if p.endswith("/events")][0]
    assert ev["changed_items"] == ["deliv_items", "units"] and len(ev["units"]) == 2


def test_new_rev_action_on_draft(admin, db):  # 02 4.3 작성 상태: 현재(화면의) 내용을 새 차수로, 앞 차수는 이력
    info = create_project(admin, db, units=1)
    doc = open_doc(admin, info.pjt_seq)
    c0 = doc["sheets"]["contract"]["rows"][0]
    r = new_rev(admin, doc["head"] | {"note": "고친 비고"}, {"contract": [c0 | {"_state": "U", "price": "777"}]}, "계약 변경")
    assert r["open"] == {"program_id": "FrmWPJProject", "key": {"pjt_seq": info.pjt_seq, "rev": "01"}}
    cur = open_doc(admin, info.pjt_seq)
    assert cur["head"]["rev"] == "01" and cur["head"]["status_cd_nm"] == "작성" and cur["head"]["note"] == "고친 비고"
    assert [x["price"] for x in cur["sheets"]["contract"]["rows"]] == ["777"]  # 화면의 고친 값이 새 차수에
    old = open_doc(admin, info.pjt_seq, "00")
    assert [x["price"] for x in old["sheets"]["contract"]["rows"]] == [c0["price"]] and old["head"]["note"] != "고친 비고"
    with db() as s:
        assert s.get(PjProject, (info.pjt_seq, "01")).rev_reason == "계약 변경"
    # 머리를 보내지 않은 호출은 저장된 내용 그대로 새 차수
    ok(admin.post(f"{P}/actions/new_rev", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"rev_reason": "그대로"}}))
    assert open_doc(admin, info.pjt_seq)["head"]["rev"] == "02"
    # 완료·중단된 프로젝트는 안 된다
    with db() as s:
        s.get(PjProject, (info.pjt_seq, "02")).status_cd = code("7003", "완료", session=s)
    assert admin.post(f"{P}/actions/new_rev", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"rev_reason": "또"}}).status_code == 409


def test_copy_save(admin, db):  # S15 규칙 6: 번호·호기·확정·활동센터는 복사하지 않는다
    info = create_project(admin, db, units=2, price="900")
    r = ok(admin.post(f"{P}/actions/copy_save", json={"key": {"pjt_seq": info.pjt_seq}, "params": {"pjt_name": f"{info.pjt_name} 복사"}}))
    new = r["open"]["key"]["pjt_seq"]
    assert new != info.pjt_seq
    doc = open_doc(admin, new)
    assert doc["head"]["pjt_no"] != info.pjt_no and doc["head"]["status_cd_nm"] == "작성" and doc["head"]["cc_seq"] != open_doc(admin, info.pjt_seq)["head"]["cc_seq"]
    assert doc["sheets"]["unit"]["rows"] == [] and doc["head"]["is_confirmed"] is False
    assert [r["line_kind"] for r in doc["sheets"]["contract"]["rows"]] == []  # 호기 행은 복사하지 않는다


# 02 8.3 권한과 읽고쓰기
def test_read_only_group_cannot_save(db, make_user, login_as):
    make_user("pjrd", ["회계"])  # [PJT] 프로젝트관리 읽기
    c = login_as("pjrd")
    assert not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert c.post(f"{P}/save", json={"head": head_values(db), "sheets": {}}).status_code == 403


def test_project_not_visible_without_project_auth(admin, db, make_user, login_as):  # 02 8.3
    info = make_confirmed_project(admin, db, units=1)
    make_user("pjsales", ["영업/수출"])
    c = login_as("pjsales")
    assert c.post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": info.pjt_seq}}).status_code == 403
    with db() as s:
        from erp.modules.hr.models import HrEmp
        from erp.modules.sy.models import SyUser

        u = s.scalars(select(SyUser).where(SyUser.user_id == "pjsales")).one()
        s.add(PjAuth(pjt_seq=info.pjt_seq, emp_seq=u.emp_seq, grant_kind="수동"))
    assert c.post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": info.pjt_seq}}).status_code == 200


def test_draft_visible_to_creator_only(admin, db, make_user, login_as):  # 작성 상태에는 권한 사원이 아직 없어 작성자도 본다
    make_user("pjmaker", ["프로젝트"])
    make_user("pjother", ["프로젝트"])
    k = save(login_as("pjmaker"), head_values(db, resp_emp_seq=None, pm_emp_seq=None, resp_dept_seq=None), status=422) if False else None
    mk = login_as("pjmaker")
    with db() as s:
        from erp.modules.hr.models import HrEmp

        some = s.scalars(select(HrEmp).where(HrEmp.dept_seq.is_not(None))).first()
    k = save(mk, head_values(db, resp_emp_seq=some.emp_seq, pm_emp_seq=some.emp_seq))["key"]
    assert mk.post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": k["pjt_seq"]}}).status_code == 200
    assert login_as("pjother").post(f"{P}/query", json={"cond": {}, "key": {"pjt_seq": k["pjt_seq"]}}).status_code == 403


def test_amount_fields_are_masked_and_not_taken_without_amount_auth(admin):  # 금액 권한이 없으면 서버가 null로 보내고 입력은 받지 않는다
    from erp.modules.pj.screens.FrmWPJProject import _strip_money

    d = admin.get(f"{P}/def").json()["def"]
    amount_cols = {(s["id"], c["name"]) for s in d["sheets"] for c in s["columns"] if c.get("amount")}
    assert {("contract", "price"), ("contract", "amt"), ("deliv", "price"), ("bill", "bill_amt")} <= amount_cols
    assert {f["name"] for f in d["head"]["fields"] if f.get("amount")} == {"pjt_amt", "stock_amt", "nonstock_amt"}
    sheets = {"contract": [{"price": None, "qty": "1"}], "deliv": [{"price": None}], "bill": [{"bill_amt": None, "bill_rate": "10"}]}
    _strip_money(sheets)
    assert sheets == {"contract": [{"qty": "1"}], "deliv": [{}], "bill": [{"bill_rate": "10"}]}


def test_history_tab_and_change_log(admin, db):  # S15 진행구분 탭
    info = create_project(admin, db, units=1)
    confirm(admin, info.pjt_seq)
    hist = open_doc(admin, info.pjt_seq)["sheets"]["history"]["rows"]
    assert [h["status_cd_nm"] for h in hist] == ["작성", "확정"]


# 검토 지적 1: 호기 시트로 남의 프로젝트 호기를 고치거나 지울 수 없다(공용 save_rows가 부모 칸을 대조한다)
def test_unit_sheet_rejects_other_projects_unit(admin, db):
    a = create_project(admin, db, units=2, price="900")
    b = create_project(admin, db, units=2, price="900")
    other = open_doc(admin, b.pjt_seq)["sheets"]["unit"]["rows"][0]
    h = open_doc(admin, a.pjt_seq)["head"]
    for state, extra in (("U", {"note": "해킹"}), ("D", {})):
        r = admin.post(f"{P}/save", json={"head": h, "sheets": {"unit": [other | extra | {"_state": state}]}})
        assert r.status_code == 422, (state, r.text)
    with db() as s:
        u = s.get(PjUnit, other["unit_seq"])
        assert u is not None and u.pjt_seq == b.pjt_seq and u.note != "해킹"


# 검토 지적 4: 프로젝트 첨부도 프로젝트 권한이 없으면 목록·내려받기·추가·삭제를 할 수 없다
def test_attach_needs_project_access(admin, db, make_user, login_as):
    from erp.modules.sy.models import SyAttachGroup, SyUser

    info = make_confirmed_project(admin, db, units=1)
    up = admin.post("/api/v1/sy/attach?program_id=FrmWPJProject", files={"file": ("a.txt", b"hello", "text/plain")}, data={"sec_grade": "2"})
    assert up.status_code == 200, up.text
    g = up.json()["group_seq"]
    h = open_doc(admin, info.pjt_seq)["head"]
    with db() as s:  # 확정된 프로젝트는 저장이 막히므로 묶음을 직접 건다(첨부는 이미 만들어 둔 파일)
        for p in s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)):
            p.attach_group_seq = g
        s.get(SyAttachGroup, g).src_table = "pj_project"
    make_user("attnoproj", ["영업/수출"])  # 화면 권한은 있으나 프로젝트 권한이 없다
    c = login_as("attnoproj")
    q = {"program_id": "FrmWPJProject"}
    assert admin.get(f"/api/v1/sy/attach/{g}", params=q).status_code == 200
    assert c.get(f"/api/v1/sy/attach/{g}", params=q).status_code == 403
    assert c.get(f"/api/v1/sy/attach/{g}/1", params=q).status_code == 403
    r = c.post(f"/api/v1/sy/attach?program_id=FrmWPJProject", files={"file": ("b.txt", b"x", "text/plain")}, data={"group_seq": str(g)})
    assert r.status_code == 403
    assert c.delete(f"/api/v1/sy/attach/{g}/1", params=q).status_code == 403
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "attnoproj")).one()
        s.add(PjAuth(pjt_seq=info.pjt_seq, emp_seq=u.emp_seq, grant_kind="수동"))
    assert c.get(f"/api/v1/sy/attach/{g}", params=q).status_code == 200  # 권한을 주면 읽는다
    assert c.get(f"/api/v1/sy/attach/{g}/1", params=q).content == b"hello"


# 검토 지적 7: 작성자·책임자·PM의 예외는 작성 상태뿐이다. 확정 뒤에는 권한 사원(확정 때 책임자·PM이 자동으로 들어간다)만 본다
def test_creator_exception_ends_at_confirm(admin, db, make_user, login_as):
    from erp.modules.hr.models import HrEmp
    from erp.modules.sy.models import SyUser

    make_user("pjresp", ["프로젝트"])
    make_user("pjmaker2", ["프로젝트"])
    with db() as s:
        resp = s.scalars(select(SyUser).where(SyUser.user_id == "pjresp")).one().emp_seq
        dept = s.scalars(select(HrEmp.dept_seq).where(HrEmp.dept_seq.is_not(None))).first()
    mk, resp_c = login_as("pjmaker2"), login_as("pjresp")
    info = create_project(mk, db, units=1, resp_emp_seq=resp, pm_emp_seq=resp, resp_dept_seq=dept)
    q = {"cond": {}, "key": {"pjt_seq": info.pjt_seq}}
    assert mk.post(f"{P}/query", json=q).status_code == 200 and resp_c.post(f"{P}/query", json=q).status_code == 200  # 작성 상태
    confirm(admin, info.pjt_seq)
    with db() as s:
        autos = {a.emp_seq for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == info.pjt_seq, PjAuth.grant_kind == "자동"))}
    assert autos == {resp}  # 확정 때 책임자·PM이 권한 사원으로 들어간다
    assert resp_c.post(f"{P}/query", json=q).status_code == 200
    assert mk.post(f"{P}/query", json=q).status_code == 403  # 작성자는 확정 뒤에 권한 사원이 아니면 못 본다
    r = mk.post(f"{LIST}/query", json={"cond": {}})
    assert info.pjt_no not in str(r.json()) if r.status_code == 200 else r.status_code == 403
    with db() as s:  # 권한 사원에서 빼면 책임자도 못 본다
        for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == info.pjt_seq, PjAuth.emp_seq == resp)):
            s.delete(a)
    assert resp_c.post(f"{P}/query", json=q).status_code == 403


# 검토 지적 12: 확정 뒤 차수등록은 호기 추가만이다(호기 삭제는 막는다, 4.3절)
def test_rev_register_cannot_delete_unit(admin, db):
    setup_pms(db)
    info = make_confirmed_project(admin, db, units=2, price="2000")
    doc = open_doc(admin, info.pjt_seq)
    u = doc["sheets"]["unit"]["rows"][1]
    with db() as s:  # 계약·납품 행이 가리키지 않는 호기(예: 탭을 안 쓰는 유형)는 사용 중 검사에 걸리지 않는다
        for model in (PjContractItem, PjDelivItem):
            for x in s.scalars(select(model).where(model.unit_seq == u["unit_seq"])):
                s.delete(x)
    r = new_rev(admin, doc["head"], {"unit": [u | {"_state": "D"}]}, status=409)
    assert r.status_code == 409 and "호기" in r.json()["message"]
    assert info_of(db, info.pjt_seq).unit_seqs == info.unit_seqs


# 검토 지적 12: 차수등록 뒤에도 7.3절 확정 점검(청구비율 합 100 등)을 다시 돈다
def test_rev_register_rechecks_bill_rate_sum(admin, db):
    from .salekit import make_issue_project

    setup_pms(db)
    info = make_issue_project(admin, db, units=1)  # 계약기준: 계약품목마다 청구비율 100
    doc = open_doc(admin, info.pjt_seq)
    b = doc["sheets"]["bill"]["rows"][0]
    r = new_rev(admin, doc["head"], {"bill": [b | {"_state": "U", "bill_rate": "60"}]}, status=422)
    assert "청구비율" in r.json()["message"] or any("청구비율" in e["message"] for e in r.json().get("errors", []))
    assert open_doc(admin, info.pjt_seq)["head"]["rev"] == "00"
    new_rev(admin, doc["head"], {"bill": [b | {"_state": "U", "bill_rate": "100"}]})  # 100이면 된다


# 검토 지적 12: 중지 품목은 계약·납품품목에 새로 넣거나 품목을 바꿀 수 없다(서버 검사)
def test_stopped_item_is_rejected_in_contract_and_deliv(admin, db):
    from erp.modules.da.models import DaItem
    from .bomkit import new_std_item

    info = create_project(admin, db, units=0, price="1000")
    item = new_std_item(db)
    with db() as s:
        s.get(DaItem, item).item_status = code("1105", "중지", session=s)
    h = open_doc(admin, info.pjt_seq)["head"]
    r = save(admin, h, {"contract": [{"_state": "A", "line_kind": "품목", "item_seq": item, "qty": "1", "price": "1"}]}, status=422)
    assert r.json()["errors"][0]["field"] == "item_seq" and "중지" in r.json()["errors"][0]["message"]
    r = save(admin, h, {"deliv": [{"_state": "A", "deliv_plan_date": "2027-06-30", "item_seq": item, "qty": "1", "price": "1"}]}, status=422)
    assert r.json()["errors"][0]["field"] == "item_seq" and "중지" in r.json()["errors"][0]["message"]


# 검토 지적(01 가): 변경내역 팝업도 프로젝트 데이터 권한을 따른다(권한 없는 프로젝트의 변경 전후 값을 읽지 못한다)
def test_change_log_needs_project_auth(admin, db, make_user, login_as):
    from erp.modules.hr.models import HrEmp

    pjt = make_confirmed_project(admin, db, units=1)
    make_user("pjcl", ["영업/수출"])
    c = login_as("pjcl")
    url = "/api/v1/sy/change-log"
    prm = {"program_id": "FrmWPJProject", "table": "pj_project", "key": str(pjt.pjt_seq)}
    assert admin.get(url, params=prm).status_code == 200
    assert c.get(url, params=prm).status_code == 403
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Epjcl")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert c.get(url, params=prm).status_code == 200


# 검토 지적(01 가): 남의 미저장 첨부 묶음을 자기 프로젝트에 붙일 수 없다
def test_save_rejects_attach_group_of_other_user(admin, db, make_user, login_as):
    make_user("pjatt", ["프로젝트"])
    c = login_as("pjatt")
    up = admin.post("/api/v1/sy/attach?program_id=FrmWPJProject", files={"file": ("a.txt", b"x", "text/plain")},
                    data={"sec_grade": "2"})
    assert up.status_code == 200, up.text
    g = up.json()["group_seq"]
    r = save(c, head_values(db, attach_group_seq=g), status=422)
    assert r.status_code == 422, r.text
    mine = c.post("/api/v1/sy/attach?program_id=FrmWPJProject", files={"file": ("b.txt", b"y", "text/plain")},
                  data={"sec_grade": "2"}).json()["group_seq"]
    ok(c.post(f"{P}/save", json={"head": head_values(db, attach_group_seq=mine), "sheets": {}}))
