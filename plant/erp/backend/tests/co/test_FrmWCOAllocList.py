"""배부내역조회 (ERP 06 5.19절, 7.4·7.6절). 결산 결과 테이블에 행을 직접 넣어 노드별 조회·세부·비율·권한을 본다."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.co.models import CoAllocMethod

from tests.co.resultkit import (acc_unit, activity_center, cc_cost, cost_acct, cost_centers, extra_cost_acct, make_run, pjt_cost, unit_cost)
from tests.pj.projectkit import make_confirmed_project

P = "/api/v1/co/FrmWCOAllocList"
YM = "202612"


@pytest.fixture()
def env(admin, db):
    pjt = make_confirmed_project(admin, db, units=2)
    u1, u2 = pjt.unit_seqs
    with db() as s:
        acc = acc_unit(s)
        run = make_run(s, acc, YM)
        a1 = cost_acct(s).cost_acct_seq
        a2 = extra_cost_acct(s, "T경비 시험계정", "제조", "경비").cost_acct_seq
        c1, = cost_centers(s, "프로젝트공통", 1)
        i1, i2 = cost_centers(s, "프로젝트간접", 2)
        act = activity_center(s, pjt.pjt_seq)
        m1 = CoAllocMethod(acc_unit_seq=acc, yyyymm=YM, scope=code("8004", "PJT", session=s), step_no=1, alloc_name="공통 지정", method=code("8008", "지정법", session=s), sort_no=1)
        m2 = CoAllocMethod(acc_unit_seq=acc, yyyymm=YM, scope=code("8004", "PJT", session=s), step_no=2, alloc_name="간접 자원동인",
                           method=code("8008", "자원동인법", session=s), sort_no=1)
        s.add_all([m1, m2])
        s.flush()
        m1s, m2s = m1.method_seq, m2.method_seq
        # 1단계: 공통 C1 자체발생 13,000 → I1 6,000(30%), I2 4,000(20%), 프로젝트 활동센터 3,000(15%)
        cc_cost(s, run, c1, a1, "자체발생", 13000)
        for to, amt, rate, pj in ((i1, 6000, "30", None), (i2, 4000, "20", None), (act, 3000, "15", pjt.pjt_seq)):
            cc_cost(s, run, c1, a1, "배부함", amt, counter=to, pjt=pj, method=m1s, basis=rate, rate=rate)
            cc_cost(s, run, to, a1, "배부받음", amt, counter=c1, pjt=pj, method=m1s, basis=rate, rate=rate)
        # 2단계: 간접 I1 자체발생 노무 46,000·경비 14,000, 호기로 30,000 배부(공수 600:400)
        cc_cost(s, run, i1, a1, "자체발생", 46000)
        cc_cost(s, run, i1, a2, "자체발생", 14000)
        for u, h, rate, a_amt, e_amt in ((u1, "600", "30", 13800, 4200), (u2, "400", "20", 9200, 2800)):
            for a, amt in ((a1, a_amt), (a2, e_amt)):
                cc_cost(s, run, i1, a, "배부함", amt, counter=act, pjt=pjt.pjt_seq, unit=u, method=m2s, basis=h, rate=rate)
                cc_cost(s, run, act, a, "배부받음", amt, counter=i1, pjt=pjt.pjt_seq, unit=u, method=m2s, basis=h, rate=rate)
        # 방법 없는 배부(미등록 코스트센터의 기준 배부): I2 자체발생 5,000 → 활동센터 100
        cc_cost(s, run, i2, a1, "자체발생", 5000)
        cc_cost(s, run, i2, a1, "배부함", 100, counter=act, pjt=pjt.pjt_seq, basis="1", rate="100")
        # 프로젝트 → 호기: 공통 원가 18,000(자재출고 10,000 + 직접전표 5,000 + 코스트센터배부 3,000), 호기에 9,000씩
        pjt_cost(s, run, YM, pjt.pjt_seq, None, a1, "자재출고", 10000)
        pjt_cost(s, run, YM, pjt.pjt_seq, None, a1, "직접전표", 5000)
        pjt_cost(s, run, YM, pjt.pjt_seq, None, a2, "코스트센터배부", 3000)
        pjt_cost(s, run, YM, pjt.pjt_seq, None, a1, "호기배부", -18000)  # 공통에서 빠지는 음수 행
        pjt_cost(s, run, YM, pjt.pjt_seq, None, a1, "직접전표", 7777, provisional=True)  # 일일 잠정은 세지 않는다
        for u, rate in ((u1, "50"), (u2, "50")):
            pjt_cost(s, run, YM, pjt.pjt_seq, u, a1, "호기배부", 9000)
            unit_cost(s, run, YM, pjt.pjt_seq, u, "경비", alloc_amt=9000, basis="계약금액비율", value="1200000000", rate=rate)
    return {"acc": acc, "run": run, "a1": a1, "a2": a2, "c1": c1, "i1": i1, "i2": i2, "act": act, "pjt": pjt, "m1": m1s, "m2": m2s}


def _q(c, env, key=None, frm=None, ym=YM):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"], "yyyymm": ym}, "key": key, "from": frm})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]


def _top(c, env, node, ym=YM):
    return _q(c, env, {"node_id": node}, "tree", ym)["top"]["rows"]


def _detail(c, env, node, cc, pjt=None):
    return _q(c, env, {"node_id": node, "from_cc_seq": cc, "pjt_seq": pjt}, "top")


def test_def(admin):  # 5.19 시트 열
    d = admin.get(f"{P}/def").json()["def"]
    assert [c["label"] for c in d["cond"]] == ["회계단위", "원가연월"]
    sheets = {x["id"]: x for x in d["sheets"]}
    assert [c["label"] for c in sheets["top"]["columns"] if not c.get("hidden")] == [
        "보내는 코스트센터", "배부방법", "자체발생액", "배부받은금액", "배부대상금액", "배부한금액", "차액"]
    assert [c["label"] for c in sheets["detail"]["columns"]] == ["보내는 코스트센터", "원가계정과목", "자체발생액", "배부받은금액", "배부대상금액"]
    assert [c["label"] for c in sheets["targets"]["columns"]] == ["받는 코스트센터", "프로젝트번호", "호기품명", "원가계정과목", "배부받은금액", "배부기준값", "비율"]
    assert d["layout"]["left"] == ["tree"] and sheets["tree"]["select_query"] and sheets["top"]["select_query"]


def test_tree_nodes(admin, env):  # 5.19 왼쪽 트리 네 노드
    tree = _q(admin, env)["tree"]["rows"]
    assert [n["node_label"] for n in tree] == ["프로젝트공통 → 프로젝트간접/직접 배부", "프로젝트간접 → 프로젝트직접 배부", "프로젝트 → 호기 배부", "코스트센터배부리스트확인"]
    assert [n["node_id"] for n in tree] == ["N1", "N2", "N3", "N4"]
    sh = _q(admin, env)
    assert "top" not in sh  # 노드를 고르기 전에는 위 시트가 비어 있다


def test_no_run_gives_empty(admin, env):
    assert _top(admin, env, "N1", "202701") == [] and _top(admin, env, "N3", "202701") == []


def test_step1_node(admin, env):  # 7.4 1단계: 공통 → 간접/직접
    (r,) = _top(admin, env, "N1")
    assert r["from_cc_seq"] == env["c1"] and r["from_cc_nm"] and r["method_nm"] == "지정법"
    assert (r["own_amt"], r["recv_amt"], r["target_amt"], r["alloc_amt"], r["diff_amt"]) == (13000, 0, 13000, 13000, 0)


def test_step2_node_counts_what_was_received_in_step1(admin, env):  # 7.4 배부대상금액 = 자체발생액 + 배부받은금액
    (r,) = _top(admin, env, "N2")
    assert r["from_cc_seq"] == env["i1"] and r["method_nm"] == "자원동인법"
    assert (r["own_amt"], r["recv_amt"], r["target_amt"], r["alloc_amt"], r["diff_amt"]) == (60000, 6000, 66000, 30000, 36000)  # 차액 = 대상 − 배부한


def test_list_node_has_both_steps_and_unmethoded_rows(admin, env):  # 5.19 코스트센터배부리스트확인
    rows = {r["from_cc_seq"]: r for r in _top(admin, env, "N4")}
    assert set(rows) == {env["c1"], env["i1"], env["i2"]}
    assert (rows[env["c1"]]["alloc_amt"], rows[env["c1"]]["method_nm"]) == (13000, "지정법")
    assert (rows[env["i1"]]["alloc_amt"], rows[env["i1"]]["recv_amt"]) == (30000, 6000)
    i2 = rows[env["i2"]]  # 방법 없는 배부는 이 노드에만 나오고 배부방법이 비어 있다
    assert (i2["own_amt"], i2["recv_amt"], i2["target_amt"], i2["alloc_amt"], i2["method_nm"]) == (5000, 4000, 9000, 100, None)
    assert env["i2"] not in {r["from_cc_seq"] for r in _top(admin, env, "N2")} | {r["from_cc_seq"] for r in _top(admin, env, "N1")}


def test_detail_by_cost_account(admin, env):  # 5.19 아래 왼쪽: 원가계정마다 자체발생·배부받은·배부대상
    sh = _detail(admin, env, "N2", env["i1"])
    assert set(sh) == {"detail", "targets"}
    by = {x["cost_acct_seq"]: x for x in sh["detail"]["rows"]}
    assert (by[env["a1"]]["own_amt"], by[env["a1"]]["recv_amt"], by[env["a1"]]["target_amt"]) == (46000, 6000, 52000)
    assert (by[env["a2"]]["own_amt"], by[env["a2"]]["recv_amt"], by[env["a2"]]["target_amt"]) == (14000, 0, 14000)
    assert by[env["a1"]]["from_cc_nm"] and by[env["a1"]]["cost_acct_nm"]
    first = _detail(admin, env, "N1", env["c1"])["detail"]["rows"]
    assert [(x["own_amt"], x["recv_amt"], x["target_amt"]) for x in first] == [(13000, 0, 13000)]


def test_targets_show_amount_basis_and_rate(admin, env):  # 5.19 아래 오른쪽: 받는 대상의 배부받는 금액과 비율
    pjt = env["pjt"]
    rows = _detail(admin, env, "N2", env["i1"])["targets"]["rows"]
    assert len(rows) == 4 and {r["to_cc_seq"] for r in rows} == {env["act"]}
    got = {(r["unit_seq"], r["cost_acct_seq"]): r for r in rows}
    r = got[(pjt.unit_seqs[0], env["a1"])]
    assert (r["recv_amt"], r["basis_value"], r["rate"]) == (13800, "600", "30") and r["pjt_cd"] == pjt.pjt_no and r["unit_nm"] and r["to_cc_nm"]
    assert got[(pjt.unit_seqs[1], env["a2"])]["recv_amt"] == 2800
    # 1단계는 코스트센터와 프로젝트 활동센터로
    t1 = _detail(admin, env, "N1", env["c1"])["targets"]["rows"]
    assert {(x["to_cc_seq"], x["recv_amt"], x["rate"]) for x in t1} == {(env["i1"], 6000, "30"), (env["i2"], 4000, "20"), (env["act"], 3000, "15")}
    assert next(x for x in t1 if x["to_cc_seq"] == env["act"])["pjt_cd"] == pjt.pjt_no
    # 다른 단계의 행은 섞이지 않는다
    assert all(x["to_cc_seq"] != env["act"] or x["unit_seq"] is None for x in t1)


def test_project_to_unit_node(admin, env):  # 7.6 프로젝트 → 호기 배부
    pjt = env["pjt"]
    (r,) = _top(admin, env, "N3")
    assert (r["from_cc_seq"], r["pjt_seq"], r["method_nm"]) == (env["act"], pjt.pjt_seq, "계약금액비율")
    assert (r["own_amt"], r["recv_amt"], r["target_amt"], r["alloc_amt"], r["diff_amt"]) == (15000, 3000, 18000, 18000, 0)  # 잠정 행·음수 행은 세지 않는다
    sh = _detail(admin, env, "N3", env["act"], pjt.pjt_seq)
    by = {x["cost_acct_seq"]: x for x in sh["detail"]["rows"]}
    assert (by[env["a1"]]["own_amt"], by[env["a1"]]["recv_amt"]) == (15000, 0) and (by[env["a2"]]["own_amt"], by[env["a2"]]["recv_amt"]) == (0, 3000)
    t = {x["unit_seq"]: x for x in sh["targets"]["rows"]}
    assert set(t) == set(pjt.unit_seqs)
    assert (t[pjt.unit_seqs[0]]["recv_amt"], t[pjt.unit_seqs[0]]["basis_value"], t[pjt.unit_seqs[0]]["rate"]) == (9000, "1200000000", "50")
    assert t[pjt.unit_seqs[0]]["pjt_cd"] == pjt.pjt_no and t[pjt.unit_seqs[0]]["unit_nm"]


def test_unit_node_hides_projects_without_unit_allocation(admin, db, env):
    other = make_confirmed_project(admin, db, units=1)
    with db() as s:
        pjt_cost(s, env["run"], YM, other.pjt_seq, None, env["a1"], "직접전표", 500)  # 호기 배부가 일어나지 않은 프로젝트
    assert [r["pjt_seq"] for r in _top(admin, env, "N3")] == [env["pjt"].pjt_seq]


def test_project_data_authority_filters_rows(admin, make_user, login_as, env):  # 02 8.3: 권한 없는 프로젝트의 행은 빠진다
    make_user("co_cost3", ["원가"])
    c = login_as("co_cost3")
    rows = _detail(c, env, "N2", env["i1"])["targets"]["rows"]
    assert rows == []  # 모든 행이 그 프로젝트의 호기 행이다
    t1 = _detail(c, env, "N1", env["c1"])["targets"]["rows"]
    assert {x["to_cc_seq"] for x in t1} == {env["i1"], env["i2"]}  # 프로젝트가 없는 행(코스트센터)은 보인다
    assert _detail(c, env, "N3", env["act"], env["pjt"].pjt_seq)["targets"]["rows"] == []
    assert len(_detail(admin, env, "N2", env["i1"])["targets"]["rows"]) == 4


def test_unknown_node_and_permissions(admin, make_user, login_as, env):  # 8절: 원가 RW, 회계 R
    assert _top(admin, env, "N9") == []
    assert admin.post(f"{P}/query", json={"cond": {"acc_unit_seq": env["acc"]}}).status_code == 422
    make_user("co_acc11", ["회계"])
    c = login_as("co_acc11")
    assert [r["from_cc_seq"] for r in _top(c, env, "N1")] == [env["c1"]]
    make_user("co_pm11", ["프로젝트"])
    assert login_as("co_pm11").get(f"{P}/def").status_code == 403


def test_unit_node_amounts_follow_project_authority(admin, make_user, login_as, env):  # 02 8.3: N3의 프로젝트별 금액도 권한 거름을 탄다
    make_user("co_cost4", ["원가"])
    c = login_as("co_cost4")
    assert len(_top(admin, env, "N3")) == 1
    assert _top(c, env, "N3") == []
    assert _detail(c, env, "N3", env["act"], env["pjt"].pjt_seq)["detail"]["rows"] == []
    assert _detail(admin, env, "N3", env["act"], env["pjt"].pjt_seq)["detail"]["rows"] != []


def test_detail_of_project_activity_center_follows_project_authority(admin, make_user, login_as, env):  # 02 8.3: 프로젝트 활동센터를 키로 직접 불러도 권한 없는 프로젝트의 금액은 안 나온다
    make_user("co_cost5", ["원가"])
    c = login_as("co_cost5")
    for node in ("N1", "N2", "N4"):
        assert _detail(c, env, node, env["act"])["detail"]["rows"] == []
    assert _detail(admin, env, "N2", env["act"])["detail"]["rows"] != []  # 권한이 있으면 보인다
    # 코스트센터 단위 합계는 원가 화면 권한만으로 본다(프로젝트를 식별하지 않는 행)
    assert [r["alloc_amt"] for r in _top(c, env, "N1")] == [r["alloc_amt"] for r in _top(admin, env, "N1")] == [13000]
    assert all(r["pjt_seq"] is None for r in _top(c, env, "N1") + _top(c, env, "N2") + _top(c, env, "N4"))
