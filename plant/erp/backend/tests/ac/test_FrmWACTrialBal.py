"""시산표조회 (ERP 05 5.21절)."""

from datetime import date

from sqlalchemy import select

from erp.modules.ac.models import AcSlipRow

from .slipkit import acc_unit, make_slip, system_ctx

P = "/api/v1/ac/FrmWACTrialBal"


def _data(db, *, unbalanced=False):
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        make_slip(s, "20320110-9001", date(2032, 1, 10), [("10100", 1000, 0, None, None), ("25300", 0, 1000, "C00003", None)])
        make_slip(s, "20320210-9001", date(2032, 2, 10), [("10100", 500, 0, None, None), ("25300", 0, 500, "C00003", None)])
        make_slip(s, "20320212-9001", date(2032, 2, 12), [("10100", 0, 100, None, None), ("25300", 100, 0, "C00003", None)], approved=False)
        if unbalanced:
            make_slip(s, "20320213-9001", date(2032, 2, 13), [("10100", 7, 0, None, None)], approved=False)
        return unit


def _q(c, unit, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "ym_from": "203202", "ym_to": "203202", **cond}})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]["sheet1"]
    return {x["acct_code"]: x for x in sh["rows"]}, sh["total"]


def test_def_conditions(acc):  # 5.21 조회조건 회계단위*, 기간*(시작~끝 연월), 승인구분(승인만·전체)
    d = acc.get(f"{P}/def").json()["def"]
    c = {x["name"]: x for x in d["cond"]}
    assert d["kind"] == "조회" and c["acc_unit_seq"]["required"] and c["ym_from"]["required"] and c["ym_to"]["required"]
    assert [o["value"] for o in c["approved"]["options"]] == ["Y", "ALL"] and c["approved"]["default"] == "Y"
    assert d["sheets"][0]["total_row"] and d["sheets"][0]["dblclick_jump"] == "to_ledger"


def test_opening_period_and_closing_approved_only(acc, db):  # 5.21 기초·당기·기말, 승인만이면 미승인 전표는 센다 않는다
    unit = _data(db)
    rows, total = _q(acc, unit)
    cash, liab = rows["10100"], rows["25300"]
    assert (cash["open_dr"], cash["open_cr"], cash["dr_amt"], cash["cr_amt"], cash["end_dr"], cash["end_cr"]) == (1000, 0, 500, 0, 1500, 0)
    assert (liab["open_dr"], liab["open_cr"], liab["dr_amt"], liab["cr_amt"], liab["end_dr"], liab["end_cr"]) == (0, 1000, 0, 500, 0, 1500)
    assert total["acct_name"] == "합계" and total["end_dr"] == total["end_cr"] == 1500 and total["balanced"] is True


def test_all_includes_unapproved_5_21(acc, db):  # 5.21 승인구분 전체: 미승인 전표도 센다
    unit = _data(db)
    rows, total = _q(acc, unit, approved="ALL")
    cash = rows["10100"]
    assert (cash["dr_amt"], cash["cr_amt"], cash["end_dr"], cash["end_cr"]) == (500, 100, 1400, 0)
    assert rows["25300"]["end_cr"] == 1400 and total["balanced"] is True


def test_period_range_and_accounts_without_amounts_are_left_out(acc, db):  # 5.21 기간은 연월 범위, 금액이 없는 계정은 뺀다
    unit = _data(db)
    rows, total = _q(acc, unit, ym_from="203201", ym_to="203202")
    assert rows["10100"]["open_dr"] == 0 and rows["10100"]["dr_amt"] == 1500 and rows["10100"]["end_dr"] == 1500
    rows, _ = _q(acc, unit, ym_from="203112", ym_to="203112")
    assert rows == {}  # 앞선 달에는 전표가 없고 기초도 0
    rows, _ = _q(acc, unit, ym_from="203205", ym_to="203205")
    assert set(rows) == {"10100", "25300"} and rows["10100"]["dr_amt"] == 0 and rows["10100"]["end_dr"] == 1500  # 이월만 있는 달


def test_unbalanced_total_is_flagged_red_5_21(acc, db):  # 5.21 합계에서 차변 합 ≠ 대변 합이면 balanced가 거짓(화면이 빨간색)
    unit = _data(db, unbalanced=True)
    _, total = _q(acc, unit, approved="ALL")
    assert total["balanced"] is False and total["end_dr"] != total["end_cr"]
    _, total = _q(acc, unit)  # 승인만이면 미승인 불균형은 안 보인다
    assert total["balanced"] is True


def test_validation_and_jump_to_ledger(acc, db):  # 5.21 기간 검사, 행 더블클릭 → 계정별원장조회
    unit = _data(db)
    r = acc.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "ym_from": "203203", "ym_to": "203201"}})
    assert r.status_code == 422
    assert acc.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "ym_from": "20321", "ym_to": "203201"}}).status_code == 422
    sh = acc.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "ym_from": "203201", "ym_to": "203202", "approved": "ALL"}}).json()["sheets"]["sheet1"]
    row = next(r for r in sh["rows"] if r["acct_code"] == "10100")
    j = acc.post(f"{P}/jump/to_ledger", json={"rows": [row]})
    assert j.status_code == 200
    assert j.json() == {"program_id": "FrmWACLedger", "cond": {"acc_unit_seq": unit, "acct_date_from": "2032-01-01", "acct_date_to": "2032-02-29",
                                                               "acct_seq": row["acct_seq"], "approved": "ALL"}}
    assert acc.post(f"{P}/jump/to_ledger", json={"rows": []}).status_code == 422
