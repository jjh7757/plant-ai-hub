"""재무제표조회 (ERP 06 5.25절, 05 5.21 시산표와 같은 금액)."""

from datetime import date

import pytest
from sqlalchemy import select

from erp.modules.ac import report_services as rs
from erp.modules.co import cost_report_services as crs
from erp.modules.co.models import CoProfitStruct

from .costkit import acc, system_ctx
from tests.ac.slipkit import make_slip

P = "/api/v1/co/FrmWCOFsList"
IND = "　"


def _q(c, a, kind="제조원가명세서", **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": "202612", "ym_to": "202612", "fs_kind": kind, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _by(rows):
    return {r["item_name"].strip(IND): r for r in rows}


@pytest.fixture()
def a(db):
    """12월 승인 전표. 제조원가명세서: 재료 1,000 / 노무 300 / 경비 100(전력 80 + 감가 20), 기초재공 500, 기말재공 900. 손익계산서: 매출 3,400, 매출원가 1,000, 판관 200."""
    with system_ctx(), db() as s:
        unit = acc(s)
        make_slip(s, "20261110-9401", date(2026, 11, 30), [("16900", 500, 0, None, None), ("25300", 0, 500, "C00001", None)])
        make_slip(s, "20261210-9401", date(2026, 12, 10), [("50100", 1000, 0, None, None), ("50300", 300, 0, None, None), ("51600", 80, 0, None, None),
                                                          ("51800", 20, 0, None, None), ("25300", 0, 1400, "C00001", None)])
        make_slip(s, "20261231-9401", date(2026, 12, 31), [("16900", 1400, 0, None, None), ("59100", 0, 1400, None, None)])
        make_slip(s, "20261231-9402", date(2026, 12, 31), [("45500", 1000, 0, None, None), ("16900", 0, 1000, None, None)])
        make_slip(s, "20261215-9403", date(2026, 12, 15), [("10800", 3740, 0, "C00001", None), ("40100", 0, 3000, None, None),
                                                          ("40400", 0, 400, None, None), ("25500", 0, 340, None, None)])
        make_slip(s, "20261220-9404", date(2026, 12, 20), [("80100", 150, 0, None, None), ("82300", 50, 0, None, None), ("25300", 0, 200, "C00001", None)])
        make_slip(s, "20261221-9404", date(2026, 12, 21), [("80100", 777, 0, None, None), ("25300", 0, 777, "C00001", None)], approved=False)
        make_slip(s, "20251210-9405", date(2025, 12, 10), [("50100", 200, 0, None, None), ("25300", 0, 200, "C00001", None)])  # 전기
        make_slip(s, "20251211-9405", date(2025, 12, 11), [("40100", 0, 90, None, None), ("10800", 90, 0, "C00001", None)])
        return unit


def test_def(admin):  # 5.25 조회조건·시트
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회"
    c = {x["name"]: x for x in d["cond"]}
    assert [x["label"] for x in d["cond"]] == ["회계단위", "기간(시작)", "기간(끝)", "재무제표종류", "승인구분"]
    assert c["fs_kind"]["required"] and [o["value"] for o in c["fs_kind"]["options"]] == ["제조원가명세서", "손익계산서"]
    assert [o["value"] for o in c["approved"]["options"]] == ["Y", "ALL"] and c["approved"]["default"] == "Y"
    sh = d["sheets"][0]
    assert [x["label"] for x in sh["columns"] if not x.get("hidden")] == ["재무제표항목", "당기 금액", "전기 금액"]
    assert sh["dblclick_jump"] == "to_ledger" and [j["id"] for j in d["jumps"]] == ["to_ledger"]


def test_cost_statement_amounts(admin, a):  # 5.25 제조원가명세서: Ⅰ~Ⅸ, 산식, 기초·기말재공품
    rows = _q(admin, a)
    by = _by(rows)
    assert [r["item_name"].strip(IND) for r in rows if r["level"] == 0] == [
        "Ⅰ.재료비", "Ⅱ.노무비", "Ⅲ.경비", "Ⅳ.당기총제조비용", "Ⅴ.기초재공품", "Ⅵ.합계", "Ⅶ.기말재공품", "Ⅷ.타계정대체", "Ⅸ.당기제품제조원가"]
    assert (by["Ⅰ.재료비"]["cur_amt"], by["Ⅱ.노무비"]["cur_amt"], by["Ⅲ.경비"]["cur_amt"]) == (1000, 300, 100)
    assert by["Ⅳ.당기총제조비용"]["cur_amt"] == 1400  # 산식 Ⅰ+Ⅱ+Ⅲ
    assert (by["Ⅴ.기초재공품"]["cur_amt"], by["Ⅵ.합계"]["cur_amt"], by["Ⅶ.기말재공품"]["cur_amt"], by["Ⅷ.타계정대체"]["cur_amt"]) == (500, 1900, 900, 0)
    assert by["Ⅸ.당기제품제조원가"]["cur_amt"] == 1900 - 900  # 산식 Ⅵ−Ⅶ−Ⅷ
    assert by["Ⅰ.재료비"]["prev_amt"] == 200 and by["Ⅳ.당기총제조비용"]["prev_amt"] == 200  # 전기 = 1년 앞 같은 기간


def test_tree_indent_and_account_rows(admin, a):  # 5.25 들여쓰기 트리: 항목 아래 매단 계정, 금액이 있는 것만
    rows = _q(admin, a)
    raw = {r["item_name"]: r for r in rows}
    assert raw["Ⅰ.재료비"]["level"] == 0 and raw[IND + "원재료비"]["level"] == 1 and raw[IND + "원재료비"]["item_kind"] == "계정과목"
    assert raw[IND + "원재료비"]["cur_amt"] == 1000 and raw[IND + "원재료비"]["prev_amt"] == 200
    names = [r["item_name"].strip(IND) for r in rows]
    assert "부재료비" not in names and "(제)상여금" not in names  # 금액이 없는 계정은 뺀다
    i = names.index("Ⅲ.경비")
    assert names[i + 1:i + 3] == ["(제)전력비", "(제)감가상각비"]
    assert {r["cur_amt"] for r in rows if r["item_name"].strip(IND) in ("(제)전력비", "(제)감가상각비")} == {80, 20}


def test_income_statement_amounts(admin, a):  # 5.25 손익계산서: 매출액 / 매출원가 / 매출총이익 / 판관비 / 영업이익
    by = _by(_q(admin, a, "손익계산서"))
    assert (by["매출액"]["cur_amt"], by["매출원가"]["cur_amt"], by["매출총이익"]["cur_amt"], by["판매비와 관리비"]["cur_amt"], by["영업이익"]["cur_amt"]) \
        == (3400, 1000, 2400, 200, 2200)
    assert by["제품매출"]["cur_amt"] == 3000 and by["용역매출"]["cur_amt"] == 400 and by["제품매출원가"]["cur_amt"] == 1000
    assert by["(판)급여"]["cur_amt"] == 150 and by["(판)하자보수비"]["cur_amt"] == 50
    assert (by["매출액"]["prev_amt"], by["영업이익"]["prev_amt"]) == (90, 90)


def test_approved_filter(admin, a):  # 5.25 승인구분: 승인만이 기본, 전체면 미승인 전표도
    assert _by(_q(admin, a, "손익계산서"))["판매비와 관리비"]["cur_amt"] == 200
    by = _by(_q(admin, a, "손익계산서", approved="ALL"))
    assert by["판매비와 관리비"]["cur_amt"] == 977 and by["영업이익"]["cur_amt"] == 3400 - 1000 - 977


def test_same_amounts_as_trial_balance(admin, db, a):  # 05 5.21 시산표와 같은 금액: 계정 행의 당기 = 시산표 당기(차변 − 대변, 잔액방향 부호), 재공품 기초·기말 = 시산표 기초·기말
    tb = {}
    with db() as s:
        rows, _tot = rs.trial_balance(s, acc_unit_seq=a, ym_from="202612", ym_to="202612")
        tb = {r["acct_name"]: r for r in rows}
    fs = {}
    for kind in ("제조원가명세서", "손익계산서"):
        fs.update({r["item_name"].strip(IND): r for r in _q(admin, a, kind) if r["item_kind"] == "계정과목"})
    assert fs
    with db() as s:
        from erp.modules.ac.models import AcAccount
        side = {x.acct_name: x.bal_side for x in s.scalars(select(AcAccount))}
    for name, r in fs.items():
        t = tb[name]
        net = t["dr_amt"] - t["cr_amt"]
        assert r["cur_amt"] == (net if side[name] == "D" else -net), name
    by = _by(_q(admin, a))
    wip = tb["재공품"]
    assert by["Ⅴ.기초재공품"]["cur_amt"] == wip["open_dr"] - wip["open_cr"] and by["Ⅶ.기말재공품"]["cur_amt"] == wip["end_dr"] - wip["end_cr"]


def test_period_range(admin, a):  # 5.25 기간 = 시작~끝 연월, 전기는 1년 앞 같은 기간
    by = _by(_q(admin, a, ym_from="202611", ym_to="202612"))
    assert by["Ⅴ.기초재공품"]["cur_amt"] == 0 and by["Ⅶ.기말재공품"]["cur_amt"] == 900  # 11월 전에는 재공 잔액이 없다
    assert by["Ⅳ.당기총제조비용"]["cur_amt"] == 1400


def test_formula_evaluator():  # 양식의 산식: 더하기·빼기·곱하기·괄호만
    assert crs.eval_formula("A-B-C", {"A": 10, "B": 3, "C": 2}) == 5
    assert crs.eval_formula("(A+B)*2", {"A": 1, "B": 2}) == 6
    assert crs.parse_vars("A=6;B=7;C=8") == {"A": 6, "B": 7, "C": 8}
    for bad in ("A/B", "__import__('os')", "A+Z"):
        with pytest.raises(Exception):
            crs.eval_formula(bad, {"A": 1, "B": 2})


def test_form_applies_by_period(admin, db, a):  # 5.25 양식: 그 종류의 기본양식(적용기간에 드는 것)
    with db() as s:
        f = crs.pick_struct(s, "손익계산서", "202612")
        assert f.is_default and f.fs_kind == "손익계산서"
        f2 = s.scalars(select(CoProfitStruct).where(CoProfitStruct.fs_kind == "제조원가명세서")).one()
        assert crs.pick_struct(s, "제조원가명세서", "202612").struct_seq == f2.struct_seq


def test_validations(admin, a):
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": "202612", "ym_to": "202611", "fs_kind": "손익계산서"}}).status_code == 422
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": "202612", "ym_to": "202612", "fs_kind": "현금흐름표"}}).status_code == 422
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "ym_from": "202612", "ym_to": "202612"}}).status_code == 422  # 재무제표종류 필수


def test_jump_to_ledger(admin, a):  # 5.25 Jump: 계정 행 → 계정별원장조회
    rows = _q(admin, a)
    acct_row = next(r for r in rows if r["item_name"].strip(IND) == "원재료비")
    r = admin.post(f"{P}/jump/to_ledger", json={"rows": [acct_row]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["program_id"] == "FrmWACLedger" and body["cond"]["acct_seq"] == acct_row["acct_seq"] and body["cond"]["acc_unit_seq"] == a
    assert body["cond"]["acct_date_from"] == "2026-12-01" and body["cond"]["acct_date_to"] == "2026-12-31"
    head = next(r for r in rows if r["item_name"].strip(IND) == "Ⅰ.재료비")
    assert admin.post(f"{P}/jump/to_ledger", json={"rows": [head]}).status_code == 422


def test_permissions(make_user, login_as, a):  # 8절: 회계는 읽는다, 프로젝트 PM은 못 연다
    make_user("acc25", ["회계"])
    make_user("pm25", ["프로젝트"])
    c = login_as("acc25")
    assert c.get(f"{P}/def").json()["auth"]["can_read"] is True
    assert _by(_q(c, a, "손익계산서"))["매출액"]["cur_amt"] == 3400
    assert login_as("pm25").get(f"{P}/def").status_code == 403
