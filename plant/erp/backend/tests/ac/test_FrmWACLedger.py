"""계정별원장조회 (ERP 05 5.23절)."""

from datetime import date

from sqlalchemy import select

from erp.modules.ac.models import AcAccount

from .slipkit import acc_unit, acct, make_slip, system_ctx

P = "/api/v1/ac/FrmWACLedger"


def _data(db):
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        a = make_slip(s, "20320110-9001", date(2032, 1, 10), [("10100", 1000, 0, None, None), ("25300", 0, 1000, "C00003", None)])
        b = make_slip(s, "20320210-9001", date(2032, 2, 10), [("10100", 500, 0, None, None), ("25300", 0, 500, "C00003", None)])
        c = make_slip(s, "20320212-9001", date(2032, 2, 12), [("10100", 0, 100, None, None), ("25300", 100, 0, "C00004", 7)], approved=False)
        d = make_slip(s, "20320215-9001", date(2032, 2, 15), [("10100", 0, 50, None, None), ("25300", 50, 0, "C00003", None)])
        return {"unit": unit, "cash": acct(s, "10100").acct_seq, "liab": acct(s, "25300").acct_seq, "b": b.slip_seq, "c": c.slip_seq,
                "liab_side": acct(s, "25300").bal_side}


def _q(c, d, acct_key="cash", **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": d["unit"], "acct_date_from": "2032-02-01", "acct_date_to": "2032-02-28",
                                            "acct_seq": d[acct_key], **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]


def test_def_conditions_and_columns(acc):  # 5.23 조건 회계단위*·기간*·계정과목*, 시트 열
    d = acc.get(f"{P}/def").json()["def"]
    req = {c["name"] for c in d["cond"] if c.get("required")}
    assert req == {"acc_unit_seq", "acct_date_from", "acct_date_to", "acct_seq"}
    assert {c["name"] for c in d["cond_more"]} == {"cust_seq", "pjt_seq", "unit_seq", "cc_seq"}
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "회계일", "전표번호", "행번호", "적요", "거래처", "프로젝트번호", "호기품명", "코스트센터", "차변", "대변", "잔액"]
    assert d["sheets"][0]["total_row"] and d["jumps"][0]["target"] == "FrmWACSlip"


def test_carry_forward_running_balance_and_total(acc, db):  # 5.23 첫 행은 이월, 잔액(누계), 승인 전표만
    d = _data(db)
    sh = _q(acc, d)
    rows = sh["rows"]
    assert rows[0]["summary"] == "이월" and rows[0]["balance"] == 1000 and rows[0]["slip_seq"] is None
    assert [(r["slip_no"], r["dr_amt"], r["cr_amt"], r["balance"]) for r in rows[1:]] == [("20320210-9001", 500, 0, 1500), ("20320215-9001", 0, 50, 1450)]
    assert sh["total"]["dr_amt"] == 500 and sh["total"]["cr_amt"] == 50 and sh["total"]["balance"] == 1450  # 미승인(c)은 빠진다


def test_all_includes_unapproved_and_balance_follows_account_side(acc, db):  # 5.23 승인구분 전체, 잔액은 계정의 잔액방향이 +
    d = _data(db)
    rows = _q(acc, d, approved="ALL")["rows"]
    assert [r["balance"] for r in rows] == [1000, 1500, 1400, 1350]
    liab = _q(acc, d, "liab")["rows"]  # 25300: 대변 쪽이 +(부채)인지 계정에서 읽는다
    sign = 1 if d["liab_side"] == "D" else -1
    assert liab[0]["balance"] == sign * -1000 and liab[1]["balance"] == sign * (-1000 - 500)


def test_row_filters_apply_to_carry_and_body_5_23(acc, db):  # 5.23 거래처·프로젝트 조건은 이월과 본문 모두에
    d = _data(db)
    rows = _q(acc, d, "liab", approved="ALL", cust_seq=_cust(db, "C00004"))["rows"]
    assert [r["slip_no"] for r in rows[1:]] == ["20320212-9001"] and rows[0]["balance"] == 0
    assert [r["slip_no"] for r in _q(acc, d, "liab", approved="ALL", pjt_seq=7)["rows"][1:]] == ["20320212-9001"]
    assert _q(acc, d, "liab", approved="ALL", pjt_seq=8)["rows"][1:] == []
    shown = _q(acc, d, "liab", approved="ALL", pjt_seq=7)["rows"][1]
    assert shown["cust_cd"] == "C00004" and shown["pjt_seq"] == 7


def _cust(db, cd):
    from erp.modules.da.models import DaCust

    with db() as s:
        return s.scalars(select(DaCust).where(DaCust.cust_cd == cd)).one().cust_seq


def test_jump_to_slip_and_carry_row_rejected(acc, db):  # 5.23 행 더블클릭 → 전표입력, 이월 행은 전표가 없다
    d = _data(db)
    rows = _q(acc, d)["rows"]
    j = acc.post(f"{P}/jump/to_slip", json={"rows": [rows[1]]})
    assert j.status_code == 200 and j.json() == {"program_id": "FrmWACSlip", "key": {"slip_seq": d["b"]}}
    assert acc.post(f"{P}/jump/to_slip", json={"rows": [rows[0]]}).status_code == 422


def test_validation(acc, db):  # 5.23 기간·필수 조건 검사
    d = _data(db)
    r = acc.post(f"{P}/query", json={"cond": {"acc_unit_seq": d["unit"], "acct_date_from": "2032-03-01", "acct_date_to": "2032-02-01", "acct_seq": d["cash"]}})
    assert r.status_code == 422
    r = acc.post(f"{P}/query", json={"cond": {"acc_unit_seq": d["unit"], "acct_date_from": "2032-02-01", "acct_date_to": "2032-02-28"}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "acct_seq"
