"""회계실적집계조회 (ERP 06 5.18절, 7.3절). 결산 결과 테이블에 행을 직접 넣어 조회·합계·조건·Jump를 본다."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoCostAcct, CoCostCenter
from erp.modules.da.models import DaAccUnit

from tests.co.resultkit import (acc_unit, cc_cost, cost_acct, cost_centers, extra_cost_acct, ledger_slip, make_run)
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/co/FrmWCOAcctSumList"
YM = "202612"
D = date(2026, 12, 10)


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    with db() as s:
        acc = acc_unit(s)
        run = make_run(s, acc, YM)
        a_mfg = cost_acct(s, cost_type="제조")
        a_sga = extra_cost_acct(s, "T판관 시험계정", "판관")
        common = cost_centers(s, "프로젝트공통")
        indirect = cost_centers(s, "프로젝트간접")
        a_mfg_seq, a_sga_seq, acct_seq = a_mfg.cost_acct_seq, a_sga.cost_acct_seq, a_mfg.acct_seq
        # 코스트센터 A(프로젝트공통): 제조 300 + 프로젝트로 지정된 제조 200 + 판관 50
        ccA, ccB = common[0], indirect[0]
        cc_cost(s, run, ccA, a_mfg_seq, "자체발생", 300)
        cc_cost(s, run, ccA, a_mfg_seq, "자체발생", 200, pjt=pjt.pjt_seq, unit=pjt.unit_seqs[0], is_pjt=True)
        cc_cost(s, run, ccA, a_sga_seq, "자체발생", 50)
        # 코스트센터 B(프로젝트간접): 제조 1000만. 배부 행은 이 화면에 쓰이지 않는다
        cc_cost(s, run, ccB, a_mfg_seq, "자체발생", 1000)
        cc_cost(s, run, ccB, a_mfg_seq, "배부함", 400, counter=ccA)
        cc_cost(s, run, ccA, a_mfg_seq, "배부받음", 400, counter=ccB)
        # 전표: A에 700(승인), B에 1000(승인). 걸러져야 하는 것 4개
        ledger_slip(s, "20261210-9001", D, ccA, acct_seq, 700)
        ledger_slip(s, "20261211-9002", D, ccB, acct_seq, 1000)
        ledger_slip(s, "20261212-9003", D, ccA, acct_seq, 5000, approved=False)  # 미승인
        ledger_slip(s, "20261101-9004", date(2026, 11, 30), ccA, acct_seq, 6000)  # 다른 달
        ledger_slip(s, "20261213-9005", D, ccA, acct_seq, 7000, close_run_seq=run)  # 결산 전표
        others = list(s.scalars(select(DaAccUnit.acc_unit_seq).where(DaAccUnit.acc_unit_seq != acc)))
        if others:  # 다른 회계단위의 전표는 세지 않는다
            ledger_slip(s, "20261214-9006", D, ccA, acct_seq, 8000).acc_unit_seq = others[0]
    return {"acc": acc, "run": run, "ccA": ccA, "ccB": ccB, "pjt": pjt, "a_mfg": a_mfg_seq, "a_sga": a_sga_seq, "common": common}


def _q(c, env, key=None, frm=None, **cond):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"], "yyyymm": YM, **cond}, "key": key, "from": frm})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _top(c, env, **cond):
    return {x["cc_seq"]: x for x in _q(c, env, **cond)["top"]["rows"]}


def test_def(admin):  # 5.18 조회조건·열
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월", "부서분류", "제조비용과 판관비용 함께 입력된 데이터 조회"]
    sheets = {s["id"]: s for s in d["sheets"]}
    assert [c["label"] for c in sheets["top"]["columns"]] == [
        "코스트센터분류", "코스트센터", "제조비용", "판관비용", "프로젝트제조비용", "프로젝트판관비용", "총금액", "원가항목비용", "회계발생금액", "차이금액"]
    assert [c["label"] for c in sheets["slips"]["columns"] if not c.get("hidden")] == ["계정과목", "비용구분", "차변금액", "대변금액", "잔액", "전표행번호"]
    assert [c["label"] for c in sheets["costs"]["columns"]] == ["원가계정과목", "제조/판관구분", "원가계정종류", "금액", "원가항목비용"]
    assert sheets["top"]["total_row"] and sheets["top"]["select_query"] and sheets["slips"]["dblclick_jump"] == "to_slip"
    assert [j["target"] for j in d["jumps"]] == ["FrmWACSlip"]


def test_top_rows_follow_the_rules(admin, env):  # 5.18 규칙: 제조·판관·프로젝트제조·원가항목비용·회계발생·차이
    rows = _top(admin, env)
    a, b = rows[env["ccA"]], rows[env["ccB"]]
    assert (a["mfg_amt"], a["sga_amt"], a["pjt_mfg_amt"], a["pjt_sga_amt"], a["total_amt"], a["item_amt"]) == (500, 50, 200, 0, 550, 200)
    assert a["ledger_amt"] == 700 and a["diff_amt"] == 150  # 회계발생 − 총금액(전표를 고친 뒤 재집계하지 않았다)
    assert (b["mfg_amt"], b["sga_amt"], b["total_amt"], b["ledger_amt"], b["diff_amt"]) == (1000, 0, 1000, 1000, 0)
    assert a["cc_cd"] and a["cc_nm"] and a["cc_class_nm"] == "프로젝트공통" and b["cc_class_nm"] == "프로젝트간접"  # 배부 행(배부함·배부받음)은 세지 않는다


def test_total_row(admin, env):  # 5.18 TOTAL 행
    sh = _q(admin, env)["top"]
    assert sh["total"]["cc_nm"] == "TOTAL"
    assert sh["total"]["mfg_amt"] == 1500 and sh["total"]["sga_amt"] == 50 and sh["total"]["total_amt"] == 1550
    assert sh["total"]["ledger_amt"] == 1700 and sh["total"]["diff_amt"] == 150 and sh["total"]["item_amt"] == 200


def test_no_run_gives_empty(admin, env):  # 그 달 결산 실행이 없으면 빈 결과
    sh = _q(admin, env, yyyymm="202701")
    assert sh["top"]["rows"] == [] and "total" not in sh["top"]


def test_class_and_both_conditions(admin, db, env):  # 5.18 조회조건: 부서분류, 제조·판관 함께
    with db() as s:
        common, indirect = code("8001", "프로젝트공통", session=s), code("8001", "프로젝트간접", session=s)
    assert set(_top(admin, env, cc_class=common)) == {env["ccA"]}
    assert set(_top(admin, env, cc_class=indirect)) == {env["ccB"]}
    assert set(_top(admin, env, both_only=True)) == {env["ccA"]}  # 제조비용과 판관비용이 함께 있는 코스트센터만
    assert set(_top(admin, env, both_only=False)) == {env["ccA"], env["ccB"]}


def test_ledger_only_counts_approved_in_scope_rows_of_the_month(admin, env):  # 7.3: 승인 전표, 그 달, 결산 전표 제외, 이 회계단위
    # fixture가 걸러져야 할 것(미승인·다른 달·결산 전표·다른 회계단위)을 넣었다 — 합이 700이면 모두 걸러진 것이다
    assert _top(admin, env)[env["ccA"]]["ledger_amt"] == 700


def test_ledger_row_without_cost_center_result_still_shows(admin, db, env):  # 결산이 집계하지 못한 코스트센터도 차이로 보인다
    with db() as s:
        cc = cost_centers(s, "프로젝트공통", 2)[1]
        ledger_slip(s, "20261215-9010", D, cc, s.get(CoCostAcct, env["a_mfg"]).acct_seq, 123)
    row = _top(admin, env)[cc]
    assert (row["total_amt"], row["ledger_amt"], row["diff_amt"]) == (0, 123, 123)


def test_detail_sheets_for_the_chosen_row(admin, env):  # 5.18 아래 왼쪽·오른쪽 (위 행 더블클릭)
    sh = _q(admin, env, key={"cc_seq": env["ccA"]}, frm="top")
    assert set(sh) == {"slips", "costs"}  # 위 시트는 다시 그리지 않는다
    slips = sh["slips"]["rows"]
    assert [(x["slip_row_no"], x["dr_amt"], x["cr_amt"], x["bal_amt"]) for x in slips] == [("20261210-9001-1", 700, 0, 700)]
    assert slips[0]["acct_cd"] and slips[0]["acct_nm"] and slips[0]["cost_type_nm"]
    costs = {x["cost_acct_seq"]: x for x in sh["costs"]["rows"]}
    assert (costs[env["a_mfg"]]["amt"], costs[env["a_mfg"]]["item_amt"]) == (500, 200)
    assert (costs[env["a_sga"]]["amt"], costs[env["a_sga"]]["item_amt"]) == (50, 0)
    assert costs[env["a_mfg"]]["cost_type_nm"] == "제조" and costs[env["a_sga"]]["cost_type_nm"] == "판관"
    assert costs[env["a_mfg"]]["cost_acct_nm"] and costs[env["a_sga"]]["cost_elem_nm"] == "경비"
    other = _q(admin, env, key={"cc_seq": env["ccB"]}, frm="top")
    assert [x["amt"] for x in other["costs"]["rows"]] == [1000]  # 배부 행은 원가계정별 금액에 나오지 않는다


def test_jump_to_slip(admin, env):  # 5.18 아래 왼쪽 행 더블클릭 → 전표입력
    slips = _q(admin, env, key={"cc_seq": env["ccA"]}, frm="top")["slips"]["rows"]
    r = admin.post(f"{P}/jump/to_slip", json={"rows": slips[:1]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWACSlip" and r.json()["key"] == {"slip_seq": slips[0]["slip_seq"]}
    assert admin.post(f"{P}/jump/to_slip", json={"rows": []}).status_code == 422
    q = admin.post("/api/v1/ac/FrmWACSlip/query", json={"cond": {}, "key": r.json()["key"]})  # 그 전표 화면이 같은 키로 열린다
    assert q.status_code == 200 and q.json()["head"]["slip_no"] == "20261210-9001"


def test_required_conditions_and_permissions(admin, make_user, login_as, env):  # 8절
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"]}}).status_code == 422
    make_user("co_acc10", ["회계"])
    assert _top(login_as("co_acc10"), env)  # 회계는 읽기
    make_user("co_pm10", ["프로젝트"])
    assert login_as("co_pm10").get(f"{P}/def").status_code == 403  # 프로젝트 PM은 프로젝트별원가조회·재공현황·매출원가조회만 읽는다
