"""프로젝트구매입고입력 (ERP 03 5.13절, 7.1·7.3·7.4·7.6절)과 구매입고 생성 처리(`pu.services.create_purchase_in`, 7.6절)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound

from erp.modules.da.models import DaBizUnit
from erp.modules.lg.models import LgClose, LgStock, LgStockLedger
from erp.modules.pj.models import PjClose
from erp.modules.pu import services as pu_services
from erp.modules.pu.models import PuDelvRow, PuIn, PuInRow, PuPoRow

from .pu_helpers import (
    biz_unit, ctx, cust, delv_head, delv_row, dept, emp, item, ledger_rows, make_po, pj_unit, project, set_env, unit_ea, wh,
)

P = "/api/v1/pu/FrmWPUPjtIn"
D = "/api/v1/pu/FrmWPUPjtDelv"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        unit = unit_ea(s).unit_seq
        plain = item(s, "일반 튜브")
        insp_it = item(s, "검사 대상 튜브", in_insp_yn=True)
        e = {"pjt": p.pjt_seq, "u1": u1.unit_seq, "unit": unit, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq, "wh": wh(s).wh_seq,
             "plain": plain.item_seq, "insp_it": insp_it.item_seq}
        for name in ("plain", "insp_it"):
            e["po_" + name] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=e[name], unit_code=unit, cust_seq=e["c1"], qty="100")
        return e


def make_delv(c, env, key, qty="100", **kw):
    """납품을 저장하고 (delv_seq, serl)을 돌려준다. 자동입고는 끄고 만든다."""
    r = c.post(f"{D}/save", json={"head": delv_head(env), "sheets": {"items": [delv_row(env, env[key], qty, **kw)]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["delv_seq"], 1


def in_head(env, **kw):
    return {"biz_unit_seq": env["bu"], "in_date": "2026-12-11", "dept_seq": env["dept"], "emp_seq": env["emp"], "cust_seq": env["c1"],
            "in_out_kind": code("5003", "내수"), "cur_code": "KRW", "ex_rate": "1", **kw}


def in_row(dk, qty="100", **kw):
    r = {"_state": "A", "in_qty": qty, "from_kind": "PUDELV", "from_seq": dk[0], "from_serl": dk[1], "wh_seq": None}
    r.update(kw)
    return r


def save(c, env, rows, head=None, **hkw):
    return c.post(f"{P}/save", json={"head": head or in_head(env, **hkw), "sheets": {"items": rows}})


def open_doc(c, in_seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"in_seq": in_seq}}).json()


def delv_state(db, dk):
    with ctx(), db() as s:
        d = s.get(PuDelvRow, dk)
        return {"in_qty": d.in_qty, "progress": d.in_progress, "pass": d.pass_qty, "fail": d.fail_qty}


def po_state(db, key):
    with ctx(), db() as s:
        r = s.get(PuPoRow, key)
        return {"delv_qty": r.delv_qty, "in_qty": r.in_qty, "in": r.in_progress}


@pytest.fixture()
def manual(db):
    set_env(db, "PU_AUTO_IN_NOINSP", "0")


def test_definition_matches_design(admin):  # 5.13 머리·시트 항목, 버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트구매입고입력"
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "입고일", "입고번호", "입고부서", "입고담당자", "구매거래처", "내외자구분", "통화", "환율", "입고구분", "특이사항", "최종작업일시"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "호기품명", "품명", "품번", "규격", "단위", "입고수량", "입고단가", "입고금액", "부가세", "금액계", "창고", "LotNo",
        "용해번호", "정산여부", "납품번호"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"] and not d.get("actions")
    req = {f["name"] for f in d["head"]["fields"] if f.get("required")}
    assert {"biz_unit_seq", "in_date", "dept_seq", "emp_seq", "cust_seq"} <= req
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("required")} == {"item_seq", "item_no", "in_qty", "wh_seq"}


def test_manual_in_from_delivery_ledger_and_progress(admin, env, db, manual):  # 5.13·7.6 입고 저장 → 수불(PUIN)·납품·발주 진행, 7.3 금액
    dk = make_delv(admin, env, "po_plain", "100")
    assert delv_state(db, dk)["progress"] == code("5007", "미입고")
    init = admin.post(f"{D}/jump/to_in", json={"rows": [{"delv_seq": dk[0], "serl": dk[1]}]}).json()["init"]
    row = {k: v for k, v in init["sheets"]["items"][0].items() if v is not None} | {"_state": "A", "in_qty": "60", "in_price": "1500"}
    r = save(admin, env, [row], head=init["head"] | {"in_date": "2026-12-11"})
    assert r.status_code == 200, r.text
    in_seq = r.json()["key"]["in_seq"]
    doc = open_doc(admin, in_seq)
    h, got = doc["head"], doc["sheets"]["items"]["rows"][0]
    assert h["in_no"].startswith("PUIn") and h["in_kind_nm"] == "일반"
    assert (got["delv_seq"], got["delv_serl"], got["from_kind"], got["pjt_seq"], got["unit_seq"]) == (dk[0], dk[1], "PUDELV", env["pjt"], env["u1"])
    assert Decimal(got["in_amt"]) == 90_000 and Decimal(got["vat_amt"]) == 9_000 and Decimal(got["tot_amt"]) == 99_000  # 서버가 다시 계산
    assert got["settle_status_nm"] == "미정산" and got["delv_no"].startswith("PUDelv") and got["wh_seq"] == env["wh"]
    with ctx(), db() as s:
        led = ledger_rows(s, in_seq, 1)
        assert len(led) == 1 and led[0].qty == 60 and led[0].unit_price == 1500 and led[0].amount == 90_000 and led[0].io_date == date(2026, 12, 11)
        assert (led[0].pjt_seq, led[0].unit_seq, led[0].wh_seq) == (env["pjt"], env["u1"], env["wh"])
        st = s.get(LgStock, (env["bu"], env["wh"], env["plain"], 0, env["pjt"], env["u1"]))
        assert st.qty == 60  # 재고의 축은 (프로젝트, 호기)
    assert delv_state(db, dk) == {"in_qty": 60, "progress": code("5007", "미입고"), "pass": 0, "fail": 0}
    assert po_state(db, env["po_plain"])["in_qty"] == 60 and po_state(db, env["po_plain"])["in"] == code("5006", "미완료")
    # 나머지 40을 입고하면 납품 행 입고완료, 발주 행 입고진행 완료(7.1)
    row2 = {**row, "in_qty": "40", "in_price": "1000"}
    assert save(admin, env, [row2], head=init["head"]).status_code == 200
    assert delv_state(db, dk)["progress"] == code("5007", "입고완료")
    assert po_state(db, env["po_plain"]) == {"delv_qty": 100, "in_qty": 100, "in": code("5006", "완료")}


def test_capacity_limit_and_uninspected_not_ready(admin, env, db, manual):  # 5.12 규칙: 입고수량 합은 납품수량(미검사는 합격수량)을 넘을 수 없다
    dk = make_delv(admin, env, "po_plain", "50")
    over = save(admin, env, [in_row(dk, "51", wh_seq=env["wh"])])
    assert over.status_code == 422 and over.json()["errors"][0]["field"] == "in_qty"
    two = save(admin, env, [in_row(dk, "30", wh_seq=env["wh"]), in_row(dk, "30", wh_seq=env["wh"])])  # 한 저장 안의 합도 본다
    assert two.status_code == 422 and two.json()["errors"][0]["row"] == 0
    ik = make_delv(admin, env, "po_insp_it", "40")
    nope = save(admin, env, [in_row(ik, "10", wh_seq=env["wh"])])  # 미검사인데 합격수량이 없다
    assert nope.status_code == 422 and "합격수량" in nope.json()["errors"][0]["message"]


def test_row_rules_origin_customer_and_currency(admin, env, db, manual):  # 7.2 납품 → 입고는 같은 거래처끼리, 원천은 납품
    dk = make_delv(admin, env, "po_plain", "10")
    assert save(admin, env, [in_row(dk, "5", wh_seq=env["wh"])], cust_seq=env["c2"]).status_code == 422
    usd = save(admin, env, [in_row(dk, "5", wh_seq=env["wh"])], cur_code="USD", ex_rate="1300")
    assert usd.status_code == 422 and "통화" in usd.json()["errors"][0]["message"]
    free = save(admin, env, [{"_state": "A", "in_qty": "5", "wh_seq": env["wh"], "item_seq": env["plain"]}])
    assert free.status_code == 422 and free.json()["errors"][0]["field"] == "from_kind"


def test_edit_updates_amounts_and_ledger_and_delete_reverts(admin, env, db, manual):  # 5.13 정산 전까지 수량·단가·창고 수정, 삭제하면 수불·진행 되돌림
    dk = make_delv(admin, env, "po_plain", "100")
    r = save(admin, env, [in_row(dk, "100", wh_seq=env["wh"], in_price="1000")])
    in_seq = r.json()["key"]["in_seq"]
    assert delv_state(db, dk)["progress"] == code("5007", "입고완료")
    doc = open_doc(admin, in_seq)
    row = doc["sheets"]["items"]["rows"][0]
    row.update(_state="U", in_qty="80", in_price="1200")
    head = {**doc["head"], "in_date": "2026-12-12"}
    up = admin.post(f"{P}/save", json={"head": head, "sheets": {"items": [row]}})
    assert up.status_code == 200, up.text
    got = open_doc(admin, in_seq)["sheets"]["items"]["rows"][0]
    assert Decimal(got["in_amt"]) == 96_000 and got["krw_amt"] == 96_000 and Decimal(got["vat_amt"]) == 9_600
    with ctx(), db() as s:
        led = ledger_rows(s, in_seq)
        assert len(led) == 1 and led[0].qty == 80 and led[0].amount == 96_000 and led[0].io_date == date(2026, 12, 12)  # 같은 원천 키로 고쳐 쓴다
        assert s.get(LgStock, (env["bu"], env["wh"], env["plain"], 0, env["pjt"], env["u1"])).qty == 80
    assert delv_state(db, dk)["progress"] == code("5007", "미입고") and po_state(db, env["po_plain"])["in"] == code("5006", "미완료")
    d = admin.post(f"{P}/delete", json={"key": {"in_seq": in_seq}})
    assert d.status_code == 200, d.text
    with ctx(), db() as s:
        assert ledger_rows(s, in_seq) == [] and s.get(PuIn, in_seq) is None
        assert s.get(LgStock, (env["bu"], env["wh"], env["plain"], 0, env["pjt"], env["u1"])).qty == 0
    assert delv_state(db, dk)["in_qty"] == 0 and po_state(db, env["po_plain"])["in_qty"] == 0


def test_row_delete_in_save_reverts_ledger(admin, env, db, manual):  # 행삭제도 수불을 되돌린다
    dk = make_delv(admin, env, "po_plain", "100")
    r = save(admin, env, [in_row(dk, "30", wh_seq=env["wh"]), in_row(dk, "20", wh_seq=env["wh"])])
    in_seq = r.json()["key"]["in_seq"]
    doc = open_doc(admin, in_seq)
    gone = {**doc["sheets"]["items"]["rows"][1], "_state": "D"}
    assert admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [gone]}}).status_code == 200
    with ctx(), db() as s:
        assert [x.qty for x in ledger_rows(s, in_seq)] == [30]
    assert delv_state(db, dk)["in_qty"] == 30


def test_settled_rows_are_locked(admin, env, db, manual):  # 7.4 정산된 행(처리 중 포함)은 수정·삭제 불가
    dk = make_delv(admin, env, "po_plain", "10")
    in_seq = save(admin, env, [in_row(dk, "10", wh_seq=env["wh"])]).json()["key"]["in_seq"]
    with ctx(), db() as s:
        r = s.get(PuInRow, (in_seq, 1))
        r.settle_status = code("5008", "정산")
    doc = open_doc(admin, in_seq)
    row = doc["sheets"]["items"]["rows"][0]
    assert row["locked"] is True
    row.update(_state="U", in_price="1")
    up = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [row]}})
    assert up.status_code == 409 and "정산" in up.json()["message"]
    assert admin.post(f"{P}/save", json={"head": {**doc["head"], "in_date": "2026-12-13"}, "sheets": {"items": []}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": {"in_seq": in_seq}}).status_code == 409
    with ctx(), db() as s:  # 처리 중(settle_seq만 있음)도 같다
        r = s.get(PuInRow, (in_seq, 1))
        r.settle_status, r.settle_seq, r.settle_serl = code("5008", "미정산"), 99, 1
    assert admin.post(f"{P}/delete", json={"key": {"in_seq": in_seq}}).status_code == 409


def test_ledger_closed_month_blocks_save_edit_delete(admin, env, db, manual):  # 7.4 수불마감된 달 입고일
    dk = make_delv(admin, env, "po_plain", "20")
    in_seq = save(admin, env, [in_row(dk, "10", wh_seq=env["wh"])]).json()["key"]["in_seq"]
    with ctx(), db() as s:
        s.add(LgClose(biz_unit_seq=env["bu"], close_ym="202612", close_kind=code("6040", "제상품"), is_closed=True))
    new = save(admin, env, [in_row(dk, "5", wh_seq=env["wh"])])
    assert new.status_code == 409 and "수불마감" in new.json()["message"]
    doc = open_doc(admin, in_seq)
    row = {**doc["sheets"]["items"]["rows"][0], "_state": "U", "in_qty": "9"}
    assert admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [row]}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": {"in_seq": in_seq}}).status_code == 409
    with ctx(), db() as s:
        assert [x.qty for x in ledger_rows(s, in_seq)] == [10]


def test_project_closed_month_blocks_project_in(admin, env, db, manual):  # 7.4·1.6 프로젝트마감된 달의 프로젝트 행 입고
    dk = make_delv(admin, env, "po_plain", "20")
    with ctx(), db() as s:
        s.add(PjClose(biz_unit_seq=env["bu"], close_ym="202612", is_closed=True, is_mh_closed=False))
    r = save(admin, env, [in_row(dk, "10", wh_seq=env["wh"])])
    assert r.status_code == 409 and "프로젝트마감" in r.json()["message"]


def test_rw_permission(admin, env, make_user, login_as, db, manual):  # 읽기만 있는 그룹은 저장할 수 없다
    dk = make_delv(admin, env, "po_plain", "10")
    make_user("reader_in", ["프로젝트"])
    c = login_as("reader_in")
    assert c.get(f"{P}/def").status_code == 200
    assert c.post(f"{P}/save", json={"head": in_head(env), "sheets": {"items": [in_row(dk, "1", wh_seq=env["wh"])]}}).status_code == 403


# ---------------------------------------------------------------- 구매입고 생성 처리 (7.6절, 04 수입검사입력이 부른다)


def _inspected_delv(admin, env):
    return make_delv(admin, env, "po_insp_it", "100")


def create(db, dk, *, insp=(7, 1), pass_qty="90", fail_qty="10", **kw):
    with ctx(), db() as s:
        key = pu_services.create_purchase_in(s, delv_seq=dk[0], delv_serl=dk[1], insp_seq=insp[0], insp_serl=insp[1],
                                             pass_qty=Decimal(pass_qty), fail_qty=Decimal(fail_qty), **kw)
        return None if key is None else (key.in_seq, key.serl, key.ref)


def test_create_purchase_in_auto_makes_in_ledger_progress(admin, env, db):  # 7.6 PU_AUTO_IN_PASS 켜짐: 합격수량으로 입고(검사자동), 납품 행 결과
    dk = _inspected_delv(admin, env)
    out = create(db, dk, in_date=date(2026, 12, 15))
    assert out is not None and out[2] == f"{out[0]}:{out[1]}"
    with ctx(), db() as s:
        pin = s.get(PuIn, out[0])
        row = s.get(PuInRow, (out[0], out[1]))
        assert pin.in_kind == code("5012", "검사자동") and pin.in_date == date(2026, 12, 15) and pin.in_no.startswith("PUIn")
        assert (pin.dept_seq, pin.emp_seq, pin.cust_seq) == (env["dept"], env["emp"], env["c1"])
        assert (row.from_kind, row.from_seq, row.from_serl, row.delv_seq, row.delv_serl) == ("QCINSP", 7, 1, dk[0], dk[1])
        assert row.in_qty == 90 and row.krw_amt == 90_000 and row.pjt_seq == env["pjt"] and row.unit_seq == env["u1"]
        led = ledger_rows(s, out[0], out[1])
        assert len(led) == 1 and led[0].qty == 90 and led[0].amount == 90_000 and led[0].io_date == date(2026, 12, 15)
        d = s.get(PuDelvRow, dk)
        assert (d.pass_qty, d.fail_qty, d.in_qty) == (90, 10, 90)
        assert d.in_progress == code("5007", "입고완료")  # 입고수량 + 불합격수량 ≥ 납품수량
    assert po_state(db, env["po_insp_it"]) == {"delv_qty": 100, "in_qty": 90, "in": code("5006", "미완료")}
    doc = open_doc(admin, out[0])  # 이 화면에서 조회된다
    assert doc["head"]["in_kind_nm"] == "검사자동" and doc["sheets"]["items"]["rows"][0]["locked"] is False


def test_create_purchase_in_auto_off_keeps_pass_on_delivery(admin, env, db):  # 7.6 PU_AUTO_IN_PASS 꺼짐: 입고 없이 합격·불합격수량만, 납품품목조회에 입고 대상
    set_env(db, "PU_AUTO_IN_PASS", "0")
    dk = _inspected_delv(admin, env)
    assert create(db, dk, pass_qty="80", fail_qty="20") is None
    assert delv_state(db, dk) == {"in_qty": 0, "progress": code("5007", "미입고"), "pass": 80, "fail": 20}
    with ctx(), db() as s:
        assert s.scalars(select(PuInRow).where(PuInRow.delv_seq == dk[0])).first() is None
    init = admin.post(f"{D}/jump/to_in", json={"rows": [{"delv_seq": dk[0], "serl": dk[1]}]})  # 합격수량이 입고 대상
    assert init.status_code == 200, init.text
    assert Decimal(init.json()["init"]["sheets"]["items"][0]["in_qty"]) == 80
    r = save(admin, env, [in_row(dk, "80", wh_seq=env["wh"])])
    assert r.status_code == 200, r.text
    assert save(admin, env, [in_row(dk, "1", wh_seq=env["wh"])]).status_code == 422  # 합격수량을 넘는 입고
    assert delv_state(db, dk)["progress"] == code("5007", "입고완료")


def test_create_purchase_in_zero_pass_and_failed_only(admin, env, db):  # 합격 0이면 입고 없음, 불합격만으로 진행이 끝날 수 있다
    dk = _inspected_delv(admin, env)
    assert create(db, dk, pass_qty="0", fail_qty="100") is None
    assert delv_state(db, dk)["progress"] == code("5007", "입고완료") and delv_state(db, dk)["fail"] == 100


def test_create_purchase_in_rules(admin, env, db):  # 오류: 없는 납품 행, 음수, 중복, 납품수량 초과
    dk = _inspected_delv(admin, env)
    with pytest.raises(NotFound):
        create(db, (999999, 1))
    with pytest.raises(Invalid):
        create(db, dk, pass_qty="-1", fail_qty="0")
    with pytest.raises(Conflict, match="납품수량"):
        create(db, dk, pass_qty="101", fail_qty="0")
    assert create(db, dk, pass_qty="60", fail_qty="0") is not None
    with pytest.raises(Conflict, match="이미"):
        create(db, dk, pass_qty="10", fail_qty="0")  # 같은 검사 키
    assert create(db, dk, insp=(8, 1), pass_qty="30", fail_qty="0") is not None  # 나눠 검사하면 쌓는다
    with pytest.raises(Conflict, match="납품수량"):
        create(db, dk, insp=(9, 1), pass_qty="20", fail_qty="0")
    assert delv_state(db, dk)["pass"] == 90 and delv_state(db, dk)["in_qty"] == 90


def test_create_purchase_in_closed_month_rolls_back(admin, env, db):  # 7.4 수불마감된 달이면 막고 납품 행 결과도 남기지 않는다
    dk = _inspected_delv(admin, env)
    with ctx(), db() as s:
        s.add(LgClose(biz_unit_seq=env["bu"], close_ym="202612", close_kind=code("6040", "제상품"), is_closed=True))
    with pytest.raises(Conflict, match="수불마감"):
        create(db, dk, in_date=date(2026, 12, 20))
    assert delv_state(db, dk)["pass"] == 0


def test_inspection_in_rows_keep_quantity(admin, env, db):  # [자체] 수입검사로 만들어진 입고는 수량 변경·삭제 불가, 단가는 고칠 수 있다
    dk = _inspected_delv(admin, env)
    out = create(db, dk, pass_qty="100", fail_qty="0")
    doc = open_doc(admin, out[0])
    row = {**doc["sheets"]["items"]["rows"][0], "_state": "U", "in_qty": "50"}
    bad = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [row]}})
    assert bad.status_code == 422 and bad.json()["errors"][0]["field"] == "in_qty"
    ok = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [{**row, "in_qty": "100", "in_price": "1100"}]}})
    assert ok.status_code == 200, ok.text
    assert open_doc(admin, out[0])["sheets"]["items"]["rows"][0]["krw_amt"] == 110_000
    assert admin.post(f"{P}/delete", json={"key": {"in_seq": out[0]}}).status_code == 409
    gone = admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [{**row, "_state": "D"}]}})
    assert gone.status_code == 409


def test_pending_list_no_create_purchase_in():  # create_purchase_in은 구현됐다. cancel_purchase_in(2차)만 남는다
    assert "create_purchase_in" not in pu_services.PENDING and "cancel_purchase_in" in pu_services.PENDING


_ = LgStockLedger


def _close_purchase(db, env):
    from erp.modules.ac.models import AcBizClose

    with ctx(), db() as s:
        acc_unit = s.scalars(select(DaBizUnit).where(DaBizUnit.biz_unit_seq == env["bu"])).one().acc_unit_seq
        s.add(AcBizClose(acc_unit_seq=acc_unit, yyyymm="202612", biz_kind="PURCHASE", is_closed=True))


def test_acc_purchase_close_blocks_save_edit_delete(admin, env, db, manual):  # 7.4 05 업무마감(구매/외주)이 걸린 달의 입고는 신규·수정·삭제 불가(05 7.5)
    dk = make_delv(admin, env, "po_plain", "20")
    in_seq = save(admin, env, [in_row(dk, "10", wh_seq=env["wh"])]).json()["key"]["in_seq"]
    _close_purchase(db, env)
    new = save(admin, env, [in_row(dk, "5", wh_seq=env["wh"])])
    assert new.status_code == 409 and "구매/외주마감" in new.json()["message"]
    doc = open_doc(admin, in_seq)
    row = {**doc["sheets"]["items"]["rows"][0], "_state": "U", "in_qty": "9"}
    assert admin.post(f"{P}/save", json={"head": doc["head"], "sheets": {"items": [row]}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": {"in_seq": in_seq}}).status_code == 409
    with ctx(), db() as s:
        assert [x.qty for x in ledger_rows(s, in_seq)] == [10]


def test_acc_purchase_close_blocks_auto_in_and_inspection_in(admin, env, db):  # 자동입고(납품자동)·수입검사 자동입고도 같은 검사를 지난다
    _close_purchase(db, env)
    r = admin.post(f"{D}/save", json={"head": delv_head(env), "sheets": {"items": [delv_row(env, env["po_plain"], "10")]}})  # 무검사 + 자동입고
    assert r.status_code == 409 and "구매/외주마감" in r.json()["message"], r.text
