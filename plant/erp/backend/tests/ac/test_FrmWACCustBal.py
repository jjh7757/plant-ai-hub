"""거래처별채권채무잔액조회 (ERP 05 5.22절, 7.6 채권·채무 잔액)."""

from datetime import date

from sqlalchemy import select

from erp.modules.ac import services
from erp.modules.ac.models import AcSlipRow

from .slipkit import acc_unit, acct, cust, make_slip, system_ctx

P = "/api/v1/ac/FrmWACCustBal"
AS_OF = date(2032, 3, 1)


def _data(db):
    """거래처 C00001: 외상매출금(10800) 전년 1000, 올해 2000·입금 500(2000을 반제)·미지정 반제 100, 선수금(25900) 300. 미승인 9999는 센다 않는다."""
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        s1 = make_slip(s, "20311220-9001", date(2031, 12, 20), [("10800", 1000, 0, "C00001", None), ("10100", 0, 1000, None, None)])
        s2 = make_slip(s, "20320210-9001", date(2032, 2, 10), [("10800", 2000, 0, "C00001", 7), ("10100", 0, 2000, None, None)])
        s3 = make_slip(s, "20320220-9001", date(2032, 2, 20), [("10100", 500, 0, None, None), ("10800", 0, 500, "C00001", None)])
        s4 = make_slip(s, "20320225-9001", date(2032, 2, 25), [("10100", 100, 0, None, None), ("10800", 0, 100, "C00001", None)])
        make_slip(s, "20320226-9001", date(2032, 2, 26), [("10100", 300, 0, None, None), ("25900", 0, 300, "C00001", None)])
        make_slip(s, "20320227-9001", date(2032, 2, 27), [("10800", 9999, 0, "C00001", None), ("10100", 0, 9999, None, None)], approved=False)
        row = s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == s3.slip_seq, AcSlipRow.serl == 2)).one()
        row.clear_slip_seq, row.clear_serl = s2.slip_seq, 1  # 입금이 2000 행을 반제
        return {"unit": unit, "cust": cust(s).cust_seq, "ar": acct(s, "10800").acct_seq, "adv": acct(s, "25900").acct_seq,
                "s1": s1.slip_seq, "s2": s2.slip_seq}


def _top(c, d, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": d["unit"], "as_of": "2032-03-01", "cust_seq": d["cust"], **cond}})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]["sheet1"]
    return {x["acct_code"]: x for x in sh["rows"]}, sh["total"]


def _detail(c, d, acct_key, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": d["unit"], "as_of": "2032-03-01", "cust_seq": d["cust"], **cond},
                                   "key": {"cust_seq": d["cust"], "acct_seq": d[acct_key]}, "from": "sheet1"})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["detail"]["rows"]


def test_def_conditions_names(acc):  # 5.22 조회조건, 02 [여신조회]가 보내는 cust_seq와 기준일(as_of)
    d = acc.get(f"{P}/def").json()["def"]
    names = [c["name"] for c in d["cond"]] + [c["name"] for c in d["cond_more"]]
    assert names == ["acc_unit_seq", "as_of", "bal_kind", "cust_seq", "acct_seq", "only_open", "pjt_seq"]
    req = {c["name"] for c in d["cond"] if c.get("required")}
    assert req == {"as_of"}  # 02의 Jump는 cust_seq만 보내므로 회계단위는 필수가 아니다
    assert d["sheets"][0]["select_query"] and d["sheets"][0]["total_row"]


def test_balance_equals_get_cust_balance_7_6(acc, db):  # 5.22 계산은 7.6절: 승인 전표만, 잔액 = get_cust_balance와 같다
    d = _data(db)
    rows, total = _top(acc, d)
    assert set(rows) == {"10800", "25900"}
    ar = rows["10800"]
    assert (ar["open_amt"], ar["inc_amt"], ar["dec_amt"], ar["bal_amt"]) == (1000, 2000, 600, 2400)  # 기초는 전년 이월
    assert rows["25900"]["bal_amt"] == 300 and rows["25900"]["inc_amt"] == 300
    with system_ctx(), db() as s:
        bal = {b.acct_code: b.balance for b in services.get_cust_balance(s, cust_seq=d["cust"], as_of=AS_OF, acc_unit_seq=d["unit"])}
    assert bal == {"10800": 2400, "25900": 300} == {k: v["bal_amt"] for k, v in rows.items()}
    assert total["bal_amt"] == 2700 and total["open_cnt"] == ar["open_cnt"] + rows["25900"]["open_cnt"]


def test_open_items_and_longest_days_7_6(acc, db):  # 7.6 건별 미반제: 발생 − 반제, 경과일수 = 기준일 − 발생일
    d = _data(db)
    ar = _top(acc, d)[0]["10800"]
    assert ar["open_cnt"] == 2  # 전년 1000(미반제)과 올해 2000(500 반제, 1500 남음)
    assert ar["max_days"] == (AS_OF - date(2031, 12, 20)).days
    det = _detail(acc, d, "ar")
    by = {r["slip_no"]: r for r in det}
    assert (by["20311220-9001"]["gen_amt"], by["20311220-9001"]["clear_amt"], by["20311220-9001"]["rem_amt"]) == (1000, 0, 1000)
    two = by["20320210-9001"]
    assert (two["gen_amt"], two["clear_amt"], two["rem_amt"], two["elapsed_days"]) == (2000, 500, 1500, (AS_OF - date(2032, 2, 10)).days)
    assert two["pjt_cd"] is not None or two["pjt_seq"] == 7
    un = next(r for r in det if r["slip_no"] is None)  # 미지정 반제
    assert un["clear_amt"] == 100 and un["rem_amt"] == -100 and un["note"] == "미지정 반제"
    assert sum(r["rem_amt"] for r in det) == ar["bal_amt"]  # 아래 시트의 잔액 합 = 위 시트 잔액
    assert [r["slip_no"] for r in _detail(acc, d, "adv")] == ["20320226-9001"]  # 채무는 대변 행이 발생


def test_as_of_date_is_respected_and_cleared_item_drops_out(acc, db):  # 5.22 기준일 이후 전표는 세지 않는다
    d = _data(db)
    ar = _top(acc, d, as_of="2032-02-15")[0]["10800"]
    assert (ar["inc_amt"], ar["dec_amt"], ar["bal_amt"], ar["open_cnt"]) == (2000, 0, 3000, 2)
    assert "25900" not in _top(acc, d, as_of="2032-02-15")[0]
    with system_ctx(), db() as s:  # 반제를 끝까지 채우면 그 건은 미반제에서 빠진다
        s3 = s.scalars(select(AcSlipRow).where(AcSlipRow.clear_slip_seq == d["s2"])).one()
        s3.cr_amt = 2000
    ar = _top(acc, d)[0]["10800"]
    assert ar["open_cnt"] == 1 and [r["rem_amt"] for r in _detail(acc, d, "ar") if r["slip_no"] == "20320210-9001"] == [0]


def test_filters_bal_kind_acct_only_open_and_project(acc, db):  # 5.22 채권채무구분·계정과목·잔액 있는 것만·프로젝트
    d = _data(db)
    assert set(_top(acc, d, bal_kind="AR")[0]) == {"10800"} and set(_top(acc, d, bal_kind="AP")[0]) == {"25900"}
    assert set(_top(acc, d, acct_seq=d["adv"])[0]) == {"25900"}
    assert _top(acc, d, pjt_seq=7)[0]["10800"]["bal_amt"] == 2000 - 0  # 프로젝트 7 행만(입금 행에는 프로젝트가 없다)
    with system_ctx(), db() as s:
        make_slip(s, "20320228-9001", date(2032, 2, 28), [("10800", 0, 2400, "C00001", None), ("10100", 2400, 0, None, None)])
    rows, _ = _top(acc, d, only_open=True)
    assert set(rows) == {"25900"}  # 외상매출금은 잔액 0이라 빠진다
    assert _top(acc, d)[0]["10800"]["bal_amt"] == 0


def test_cond_from_credit_inquiry_jump_without_acc_unit(acc, db):  # 02 [여신조회]: cond {cust_seq}만 와도 조회된다(기준일은 오늘)
    d = _data(db)
    r = acc.post(f"{P}/query", json={"cond": {"cust_seq": d["cust"], "as_of": "2032-03-01"}})
    assert r.status_code == 200 and {x["acct_code"] for x in r.json()["sheets"]["sheet1"]["rows"]} == {"10800", "25900"}
    assert acc.post(f"{P}/query", json={"cond": {"cust_seq": d["cust"]}}).status_code == 422  # 기준일은 필수


def test_jump_to_slip_and_unspecified_row_rejected(acc, db):  # 5.22 발생 전표로 Jump(미지정 반제 행은 전표가 없다)
    d = _data(db)
    det = _detail(acc, d, "ar")
    j = acc.post(f"{P}/jump/to_slip", json={"rows": [det[0]]})
    assert j.status_code == 200 and j.json() == {"program_id": "FrmWACSlip", "key": {"slip_seq": d["s1"]}}
    un = next(r for r in det if r["slip_no"] is None)
    assert acc.post(f"{P}/jump/to_slip", json={"rows": [un]}).status_code == 422


def test_read_permission_for_sales_group(make_user, login_as, db):  # 8 [회계] 채권채무결제는 영업/수출 그룹도 읽을 수 있다
    d = _data(db)
    make_user("seller", ["영업/수출"])
    c = login_as("seller")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] is True
    assert c.post(f"{P}/query", json={"cond": {"as_of": "2032-03-01", "cust_seq": d["cust"]}}).status_code == 200
