"""재무/원가계정별금액비교조회 (ERP 06 5.24절, 7.3·7.10절, 8절)."""

from datetime import date

from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac.models import AcSlipRow

from .costkit import YM, acc, cc_cost, close_run, system_ctx
from tests.ac.slipfix import other_cc
from tests.ac.slipkit import acct, make_slip

P = "/api/v1/co/FrmWCOFsCompareList"


def _q(c, a, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "yyyymm": YM, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _slip(s, no, d, rows, approved=True):
    """rows: (계정코드, 차변, 코스트센터|None). 대변은 미지급금(원가 범위 밖) 한 줄로 맞춘다."""
    total = sum(r[1] for r in rows)
    slip = make_slip(s, no, d, [(cd, dr, 0, None, None) for cd, dr, _ in rows] + [("25300", 0, total, "C00001", None)], approved=approved)
    for i, (_cd, _dr, cc) in enumerate(rows, start=1):
        if cc is not None:
            s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == slip.slip_seq, AcSlipRow.serl == i)).one().cc_seq = cc.cc_seq
    s.flush()
    return slip


def _data(db, *, with_run=True):
    """12월: (제)급여 = A센터 54 + B센터 10 + 센터 없음 3, (제)전력비 = A센터 8. 원가: 급여 A 54, B 9(1 모자람), 전력비 A 8."""
    with system_ctx(), db() as s:
        a = acc(s)
        ca, cb = other_cc(s, "TCC-A"), other_cc(s, "TCC-B")
        d = date(2026, 12, 20)
        _slip(s, "20261220-9301", d, [("50300", 54, ca), ("50300", 10, cb), ("50300", 3, None), ("51600", 8, ca)])
        _slip(s, "20261221-9301", date(2026, 12, 21), [("50300", 500, ca)], approved=False)  # 미승인은 센다 않는다
        _slip(s, "20261101-9301", date(2026, 11, 1), [("50300", 700, ca)])  # 다른 달
        _slip(s, "20261222-9301", date(2026, 12, 22), [("80100", 5, ca)])  # 판관 계정은 원가 범위 밖
        if with_run:
            run = close_run(s)
            cc_cost(s, run, ca, "(제)급여(제조)", 54)
            cc_cost(s, run, cb, "(제)급여(제조)", 9)
            cc_cost(s, run, ca, "(제)전력비(제조)", 8)
            cc_cost(s, run, ca, "(제)급여(제조)", 999, kind="배부받음")  # 자체발생만 센다
        return a, ca.cc_seq, cb.cc_seq, acct(s, "50300").acct_seq, acct(s, "51600").acct_seq, code("3001", "제조", session=s)


def test_def(admin):  # 5.24 조회조건 + 시트 셋(왼쪽·오른쪽 위·오른쪽 아래)
    d = admin.get(f"{P}/def").json()["def"]
    assert d["kind"] == "조회" and d["layout"]["left"] == ["acct"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "계정과목", "비용구분"]
    assert d["cond"][1]["required"]
    left, right_top, right_low = d["sheets"]
    assert [x["label"] for x in left["columns"] if not x.get("hidden")] == ["계정코드", "계정과목", "비용구분", "재무회계금액", "원가금액", "차이금액"]
    assert [x["label"] for x in right_top["columns"] if not x.get("hidden")] == ["코스트센터코드", "코스트센터", "재무회계금액", "원가금액", "차이금액"]
    assert [x["label"] for x in right_low["columns"] if not x.get("hidden")] == ["원가계정과목", "금액"]
    assert left["select_query"] and right_top["select_query"]


def test_left_sheet_fin_vs_cost(admin, db):  # 5.24: 재무회계금액(승인 전표) − 원가금액(회계실적 집계) = 차이금액
    a, ca, cb, sal, pwr, ct = _data(db)
    sh = _q(admin, a)
    rows = {r["acct_code"]: r for r in sh["acct"]["rows"]}
    assert set(rows) == {"50300", "51600"}  # (판)급여 80100은 원가계정범위 밖
    s1, p1 = rows["50300"], rows["51600"]
    assert (s1["fin_amt"], s1["cost_amt"], s1["diff_amt"], s1["cost_type"], s1["cost_type_nm"]) == (67, 63, 4, ct, "제조")
    assert (p1["fin_amt"], p1["cost_amt"], p1["diff_amt"]) == (8, 8, 0)
    t = sh["acct"]["total"]
    assert (t["acct_name"], t["fin_amt"], t["cost_amt"], t["diff_amt"]) == ("합계", 75, 71, 4)
    assert sh["cc"]["rows"] == [] and sh["cost_acct"]["rows"] == []


def test_without_aggregation_cost_is_zero(admin, db):  # 5.24: 원가금액은 회계실적 집계를 해야 나온다
    a, *_ = _data(db, with_run=False)
    rows = {r["acct_code"]: r for r in _q(admin, a)["acct"]["rows"]}
    assert (rows["50300"]["fin_amt"], rows["50300"]["cost_amt"], rows["50300"]["diff_amt"]) == (67, 0, 67)


def test_conditions_account_and_cost_type(admin, db):  # 5.24 조회조건 계정과목·비용구분
    a, ca, cb, sal, pwr, ct = _data(db)
    assert [r["acct_code"] for r in _q(admin, a, acct_seq=pwr)["acct"]["rows"]] == ["51600"]
    assert [r["acct_code"] for r in _q(admin, a, cost_type=ct)["acct"]["rows"]] == ["50300", "51600"]
    assert _q(admin, a, cost_type=code("3001", "판관"))["acct"]["rows"] == []


def test_cost_center_sheet(admin, db):  # 5.24 오른쪽 위: 선택 계정의 코스트센터별 같은 열
    a, ca, cb, sal, pwr, ct = _data(db)
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "yyyymm": YM}, "key": {"acct_seq": sal, "cost_type": ct}, "from": "acct"})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]
    assert "acct" not in sh  # 왼쪽 목록은 다시 그리지 않는다
    rows = {x["cc_seq"]: x for x in sh["cc"]["rows"]}
    assert (rows[ca]["fin_amt"], rows[ca]["cost_amt"], rows[ca]["diff_amt"], rows[ca]["cc_code"]) == (54, 54, 0, "TCC-A")
    assert (rows[cb]["fin_amt"], rows[cb]["cost_amt"], rows[cb]["diff_amt"]) == (10, 9, 1)
    assert (rows[0]["cc_name"], rows[0]["fin_amt"], rows[0]["cost_amt"], rows[0]["diff_amt"]) == ("코스트센터 없음", 3, 0, 3)
    assert sh["cc"]["total"]["fin_amt"] == 67 and sh["cc"]["total"]["diff_amt"] == 4
    assert sh["cost_acct"]["rows"] == []


def test_cost_account_sheet(admin, db):  # 5.24 오른쪽 아래: 선택한 계정·코스트센터의 원가계정과목, 금액
    a, ca, cb, sal, pwr, ct = _data(db)
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "yyyymm": YM}, "key": {"acct_seq": sal, "cost_type": ct, "cc_seq": ca}, "from": "cc"})
    assert r.status_code == 200, r.text
    sh = r.json()["sheets"]
    assert set(sh) == {"cost_acct"}
    assert [(x["cost_acct_nm"], x["amt"]) for x in sh["cost_acct"]["rows"]] == [("(제)급여(제조)", 54)]  # 배부받음 999는 뺀다
    r = admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a, "yyyymm": YM}, "key": {"acct_seq": pwr, "cost_type": ct, "cc_seq": ca}, "from": "cc"})
    assert [(x["cost_acct_nm"], x["amt"]) for x in r.json()["sheets"]["cost_acct"]["rows"]] == [("(제)전력비(제조)", 8)]


def test_other_month_and_account_unit(admin, db):  # 5.24 원가연월, 회계단위
    a, *_ = _data(db)
    nov = {r["acct_code"]: r for r in _q(admin, a, yyyymm="202611")["acct"]["rows"]}
    assert nov["50300"]["fin_amt"] == 700 and nov["50300"]["cost_amt"] == 0
    assert _q(admin, 999999)["acct"]["rows"] == []


def test_validation(admin, db):
    a, *_ = _data(db)
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": a}}).status_code == 422  # 원가연월 필수


def test_permissions(make_user, login_as, db):  # 8절: 원가·회계 그룹은 읽는다. 프로젝트 PM은 이 화면을 못 연다
    make_user("acc24", ["회계"])
    make_user("pm24", ["프로젝트"])
    make_user("none24", [])
    assert login_as("acc24").get(f"{P}/def").json()["auth"]["can_read"] is True
    assert login_as("pm24").get(f"{P}/def").status_code == 403
    assert login_as("none24").get(f"{P}/def").status_code == 403
