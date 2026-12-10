"""프로젝트실행예산수립 (ERP 02 5.4절 S27, 4.4절, 6.6절, 7.6절, 9절 결재 연동 IF-GW-02~04)."""

from __future__ import annotations

import json
import re
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import AppError

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from erp.modules.pj import budget_services as bs
from erp.modules.pj import services as pj
from erp.modules.pj.models import PjAuth, PjBudget, PjBudgetAcct, PjProject
from erp.modules.sy import appr
from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyConfirmUse

from .budgetkit import (
    DOC, P, accts, head_of, with_bu, budget_row, budget_rows, confirm_direct, gw_event, gw_key, level1, make_bom, make_org, open_budget, row, save_budget,
    submit_and_complete,
)
from .projectkit import create_project, make_confirmed_project


@pytest.fixture()
def pjt(admin, db):
    return with_bu(db, make_confirmed_project(admin, db, units=1, price="4000000"))


@pytest.fixture()
def A(db):
    return accts(db)


def test_definition_matches_design(admin):  # 5.4 S27 머리·시트·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [a["id"] for a in d["actions"]] == ["calc", "rev_new", "rev_list"]
    assert [a["label"] for a in d["actions"]] == ["예산금액계산", "차수등록", "차수조회"]
    assert d["appr"] == {"doc_kind_cd": "PjtBudget", "key": "budget_seq"}  # 결재상신·결재상태
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "프로젝트", "프로젝트번호", "프로젝트유형", "작성일", "작성자", "작성부서", "계약금액", "실행예산번호", "차수", "차수생성사유", "확정",
        "결재상태", "예산신청합계금액", "최종작업일시"]
    sh = d["sheets"][0]
    assert [c["label"] for c in sh["columns"] if not c.get("hidden")] == ["상위예산분류", "예산과목", "예산신청금액", "계산구분", "비고"]
    cols = {c["name"]: c for c in sh["columns"]}
    assert cols["upper_class"]["readonly"] and cols["calc_kind"]["readonly"] and cols["budget_acct_seq"]["required"]
    assert cols["budget_acct_seq"]["help"] == "pj_budget_subject"
    head = {f["name"]: f for f in d["head"]["fields"]}
    assert head["pjt_seq"]["required"] and head["biz_unit_seq"]["required"]
    assert head["contract_amt"]["readonly"] and head["budget_no"]["readonly"] and head["rev"]["readonly"] and head["is_confirmed"]["readonly"]


def test_budget_subject_help_lists_only_level2(admin, db, A):  # 3.5 구조에 없는 과목·1레벨은 코드도움에 나오지 않는다
    r = admin.get("/api/v1/sy/codehelp/pj_budget_subject").json()
    names = {x["pj_budget_subject_nm"] for x in r["rows"]}
    assert names == set(A) and {"재료비", "노무비", "경비", "외주비"}.isdisjoint(names)
    with db() as s:
        s.get(PjBudgetAcct, A["기타경비"]).is_unused = True
    r = admin.get("/api/v1/sy/codehelp/pj_budget_subject").json()
    assert "기타경비" not in {x["pj_budget_subject_nm"] for x in r["rows"]}


def test_query_for_project_without_budget_returns_new_head(admin, pjt):  # 프로젝트 Jump({"cond": {"pjt_seq"}})
    q = admin.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}).json()
    h = q["head"]
    assert h["budget_seq"] is None and h["pjt_seq"] == pjt.pjt_seq and h["pjt_no"] == pjt.pjt_no and h["is_confirmed"] is False
    assert h["contract_amt"] == 4000000 and h["write_date"] and h["appr_status_nm"] == "상신전" and q["sheets"]["rows"]["rows"] == []
    assert admin.post(f"{P}/query", json={"cond": {}}).json()["head"] is None


def test_save_new_budget_numbers_totals_and_rows(admin, db, pjt, A):  # S27 규칙 1·3, 4.5 번호, 6.6, 7.6 합계
    k = save_budget(admin, pjt, [row(A["직접재료비"], 1800000), row(A["직접노무비"], 500000, note="설계 인건비")])["key"]
    q = open_budget(admin, budget_seq=k["budget_seq"])
    h, rows = q["head"], q["sheets"]["rows"]["rows"]
    assert re.fullmatch(r"20261209\d{4}", h["budget_no"]) and h["rev"] == 0 and h["is_confirmed"] is False
    assert h["appr_status_nm"] == "상신전" and h["pjt_no"] == pjt.pjt_no and h["total_amt"] == 2300000 and h["contract_amt"] == 4000000
    assert [r["budget_acct_nm"] for r in rows] == ["직접재료비", "직접노무비"] and [r["upper_class"] for r in rows] == ["재료비", "노무비"]
    assert rows[1]["note"] == "설계 인건비"
    b = budget_row(db, k["budget_seq"])
    assert b.is_current and b.status_cd == code("7003", "작성") and b.biz_unit_seq
    assert {r.calc_kind for r in budget_rows(db, k["budget_seq"]).values()} == {"입력"}  # 계산 값과 다른 금액은 입력
    q2 = admin.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}).json()  # 프로젝트로 열면 최종 차수
    assert q2["head"]["budget_seq"] == k["budget_seq"]


def test_save_rules(admin, db, pjt, A):  # S27 규칙 1·3, 확정 프로젝트만, 한 프로젝트에 한 번
    draft = create_project(admin, db, units=1)  # 작성 상태 프로젝트
    r = admin.post(f"{P}/save", json={"head": {"pjt_seq": draft.pjt_seq, "biz_unit_seq": pjt.bu, "write_date": "2026-12-09"}, "sheets": {"rows": []}})
    assert r.status_code == 409 and "확정되지 않은" in r.json()["message"]
    assert admin.post(f"{P}/save", json={"head": {"biz_unit_seq": pjt.bu, "write_date": "2026-12-09"}, "sheets": {"rows": []}}).status_code == 422
    r = admin.post(f"{P}/save", json={"head": head_of(pjt),
                                      "sheets": {"rows": [row(level1(db), 100)]}})  # 1레벨 분류
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "budget_acct_seq" and r.json()["errors"][0]["block"] == "rows"
    r = admin.post(f"{P}/save", json={"head": head_of(pjt),
                                      "sheets": {"rows": [row(A["운반비"], 1), row(A["운반비"], 2)]}})  # 같은 과목 두 번
    assert r.status_code == 422 and "이미 있습니다" in r.json()["errors"][0]["message"]
    with db() as s:
        s.get(PjBudgetAcct, A["검사비"]).is_unused = True
    r = admin.post(f"{P}/save", json={"head": head_of(pjt), "sheets": {"rows": [row(A["검사비"], 1)]}})
    assert r.status_code == 422 and "미사용" in r.json()["errors"][0]["message"]
    other = admin.post(f"{P}/save", json={"head": head_of(pjt, biz_unit_seq=99999),
                                          "sheets": {"rows": []}})
    assert other.status_code == 422 and other.json()["errors"][0]["field"] == "biz_unit_seq"
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    r = admin.post(f"{P}/save", json={"head": head_new(pjt), "sheets": {"rows": []}})  # 이미 있는 프로젝트
    assert r.status_code == 409 and "이미 있습니다" in r.json()["message"]
    assert k["budget_seq"]
    other = with_bu(db, make_confirmed_project(admin, db, units=1))  # 완료·중단된 프로젝트의 새 예산은 쓸 수 없다(4.2)
    with db() as s:
        s.scalars(select(PjProject).where(PjProject.pjt_seq == other.pjt_seq, PjProject.is_current == True)).one().status_cd = code("7003", "중단")  # noqa: E712
    r = admin.post(f"{P}/save", json={"head": head_of(other), "sheets": {"rows": []}})
    assert r.status_code == 409 and "중단" in r.json()["message"]


def head_new(pjt):
    return head_of(pjt)


def test_update_delete_rows_and_total_recomputed(admin, db, pjt, A):  # 6.6 행 저장, 7.6 합계는 서버가 다시 계산
    k = save_budget(admin, pjt, [row(A["직접재료비"], 100), row(A["운반비"], 50), row(A["검사비"], 7)])["key"]
    q = open_budget(admin, **k)
    rows = {r["budget_acct_nm"]: r for r in q["sheets"]["rows"]["rows"]}
    h = {**q["head"], "_state": "U", "total_amt": 999999999}  # 요청의 합계는 믿지 않는다
    r = admin.post(f"{P}/save", json={"head": h, "sheets": {"rows": [
        {**rows["직접재료비"], "_state": "U", "req_amt": 300, "note": "수정"}, {**rows["운반비"], "_state": "D"},
        row(A["기타경비"], 11)]}})
    assert r.status_code == 200, r.text
    q = open_budget(admin, **k)
    got = {r["budget_acct_nm"]: (r["req_amt"], r["note"]) for r in q["sheets"]["rows"]["rows"]}
    assert got == {"직접재료비": (300, "수정"), "검사비": (7, None), "기타경비": (11, None)} and q["head"]["total_amt"] == 318
    bad = {**rows["직접재료비"], "_state": "U", "budget_acct_seq": A["운반비"]}  # 과목은 못 바꾼다
    h2 = {**open_budget(admin, **k)["head"], "_state": "U"}
    r = admin.post(f"{P}/save", json={"head": h2, "sheets": {"rows": [bad]}})
    assert r.status_code == 422 and "바꿀 수 없습니다" in r.json()["errors"][0]["message"]
    gone = {**rows["운반비"], "_state": "D"}  # 이미 지운 행
    r = admin.post(f"{P}/save", json={"head": h2, "sheets": {"rows": [gone]}})
    assert r.status_code == 422


def test_total_over_contract_warns_only(admin, pjt, A):  # 7.6 예산신청합계가 계약금액보다 크면 경고만
    r = admin.post(f"{P}/save", json={"head": head_new(pjt), "sheets": {"rows": [row(A["직접재료비"], 5000000)]}})
    assert r.status_code == 200 and "계약금액" in r.json()["message"]


def test_stale_update_is_rejected(admin, pjt, A):  # 낙관적 잠금
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    h = {**open_budget(admin, **k)["head"], "_state": "U", "updated_at": "2020-01-01T00:00:00"}
    assert admin.post(f"{P}/save", json={"head": h, "sheets": {"rows": []}}).status_code == 409


# ---------------------------------------------------------------- [예산금액계산] 7.6


def test_calc_loads_all_level2_and_fills_from_org_and_bom(admin, db, pjt, A):  # 7.6
    make_org(db, pjt.pjt_seq, 700, A["직접노무비"])
    make_org(db, pjt.pjt_seq, 300, None)  # 과목이 비면 직접노무비
    make_org(db, pjt.pjt_seq, 50, A["여비교통비"])
    make_bom(db, pjt.pjt_seq, 900, A["직접재료비"])
    make_bom(db, pjt.pjt_seq, 111, A["직접재료비"], deleted=True)  # 삭제여부 행 제외
    make_bom(db, pjt.pjt_seq, 222, A["직접재료비"], phantom=True)  # phantom 행 제외
    make_bom(db, pjt.pjt_seq, 40, A["간접재료비"])
    h = open_budget(admin, pjt_seq=pjt.pjt_seq)["head"]
    r = admin.post(f"{P}/actions/calc", json={"head": h, "sheets": {"rows": []}})
    assert r.status_code == 200, r.text
    out = r.json()
    added = {x["budget_acct_seq"]: x for x in out["rows"]["rows"]}
    assert set(added) == set(A.values())  # 예산구조의 2레벨 과목을 모두 불러온다
    assert {n: added[a]["req_amt"] for n, a in A.items() if added[a]["req_amt"]} == {"직접노무비": 1000, "여비교통비": 50, "직접재료비": 900, "간접재료비": 40}
    assert all(x["_state"] == "A" and x["calc_kind"] == "계산" for x in added.values())
    assert added[A["직접재료비"]]["upper_class"] == "재료비" and added[A["운반비"]]["req_amt"] == 0
    assert out["patch"]["head"]["total_amt"] == 1990 and out["patch"]["sheets"]["rows"] == []
    # 불러온 값을 그대로 저장하면 계산구분은 계산이다
    rows = [{**x, "_state": "A"} for x in added.values()]
    k = admin.post(f"{P}/save", json={"head": head_new(pjt), "sheets": {"rows": rows}}).json()["key"]
    assert {r.calc_kind for r in budget_rows(db, k["budget_seq"]).values()} == {"계산"}


def test_calc_does_not_overwrite_input_rows(admin, db, pjt, A):  # 7.6 사용자가 고친 행은 입력이 되고 다시 계산해도 덮어쓰지 않는다
    make_bom(db, pjt.pjt_seq, 900, A["직접재료비"])
    make_org(db, pjt.pjt_seq, 100, A["직접노무비"])
    k = save_budget(admin, pjt, [row(A["직접재료비"], 1234), row(A["직접노무비"], 100)])["key"]  # 재료비는 사용자가 넣은 값
    assert {n: r.calc_kind for n, r in zip(("재료", "노무"), sorted(budget_rows(db, k["budget_seq"]).values(), key=lambda r: r.serl))} == {
        "재료": "입력", "노무": "계산"}
    make_org(db, pjt.pjt_seq, 20, A["직접노무비"])  # 수행조직 금액이 늘었다
    q = open_budget(admin, **k)
    r = admin.post(f"{P}/actions/calc", json={"head": q["head"], "sheets": {"rows": []}})
    assert r.status_code == 200, r.text
    patch = {x["budget_acct_seq"]: x for x in r.json()["patch"]["sheets"]["rows"]}
    assert patch == {A["직접노무비"]: {"budget_acct_seq": A["직접노무비"], "req_amt": 120, "calc_kind": "계산"}}  # 입력 행은 그대로
    added = {x["budget_acct_seq"] for x in r.json()["rows"]["rows"]}
    assert A["직접재료비"] not in added and A["직접노무비"] not in added and len(added) == len(A) - 2
    # 화면에서 막 고친 값(저장 전)도 입력으로 본다
    sent = [{"_state": "U", "budget_seq": k["budget_seq"], "serl": 2, "budget_acct_seq": A["직접노무비"], "req_amt": 777}]
    r = admin.post(f"{P}/actions/calc", json={"head": q["head"], "sheets": {"rows": sent}})
    assert A["직접노무비"] not in {x["budget_acct_seq"] for x in r.json()["patch"]["sheets"]["rows"]}
    sent_del = [{"_state": "D", "budget_seq": k["budget_seq"], "serl": 1, "budget_acct_seq": A["직접재료비"]}]  # 지운 과목은 되살리지 않는다
    r = admin.post(f"{P}/actions/calc", json={"head": q["head"], "sheets": {"rows": sent_del}})
    assert A["직접재료비"] not in {x["budget_acct_seq"] for x in r.json().get("rows", {}).get("rows", [])}


def test_calc_rejected_for_confirmed_or_locked_budget(admin, db, pjt, A):
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    head = open_budget(admin, **k)["head"]
    with db() as s:
        s.get(PjBudget, k["budget_seq"]).appr_status = code("1008", "결재중")
    assert admin.post(f"{P}/actions/calc", json={"head": head, "sheets": {"rows": []}}).status_code == 409
    with db() as s:
        s.get(PjBudget, k["budget_seq"]).appr_status = code("1008", "상신전")
    confirm_direct(db, k["budget_seq"])
    r = admin.post(f"{P}/actions/calc", json={"head": head, "sheets": {"rows": []}})
    assert r.status_code == 409 and "차수등록" in r.json()["message"]
    assert admin.post(f"{P}/actions/calc", json={"head": {}, "sheets": {}}).status_code == 422  # 프로젝트 없음


# ---------------------------------------------------------------- 결재 연동 (규칙 4)


@pytest.fixture()
def gw(db, make_user, pjt):
    make_user("bgt_drafter", ["프로젝트"])
    with db() as s:  # 기안자는 이 프로젝트의 권한 사원이다(결재상신도 프로젝트 데이터 권한을 본다, 8.3절)
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ebgt_drafter")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    return {"sk": gw_key(db), "actor": "Ebgt_drafter"}


def test_submit_body_and_full_approval_flow(client, admin, db, pjt, A, gw, login_as):  # 규칙 4 본문·확정, 연동 계약 4.1·5.1
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        pm_no = s.get(HrEmp, p.pm_emp_seq).emp_no
    k = save_budget(admin, pjt, [row(A["직접재료비"], 1800000), row(A["직접노무비"], 400000, note="설계")])["key"]
    b = budget_row(db, k["budget_seq"])
    drafter = login_as("bgt_drafter")
    base, done = submit_and_complete(client, drafter, gw["sk"], b.budget_seq, b.budget_no, actor=gw["actor"])
    assert done.status_code == 200, done.text
    sent = appr.gw().calls[0][1]
    assert sent["doc_kind_cd"] == DOC and sent["erp_doc_no"] == b.budget_no and sent["gw_form_cd"] == "ERP_PJT_BGT"
    assert sent["amount"] == 2200000 and sent["pjt_no"] == pjt.pjt_no and sent["pjt_pm_emp_no"] == pm_no and sent["appr_round"] == 1
    assert re.fullmatch(r"실행예산_.+_" + b.budget_no, sent["title"]) or sent["title"] == f"실행예산__{b.budget_no}"
    hv = {h["key"]: h["value"] for h in sent["body"]["head"]}
    assert [h["key"] for h in sent["body"]["head"]] == ["pjt", "rev", "contract_amt", "total_amt"]
    assert hv["rev"] == 0 and hv["contract_amt"] == 4000000 and hv["total_amt"] == 2200000 == sent["amount"]  # 결재 금액 = 합계
    assert pjt.pjt_no in hv["pjt"]
    spec = sent["body"]["spec"]
    assert [c["key"] for c in spec["cols"]] == ["upper_class", "budget_acct", "req_amt", "remark"]  # 계산구분은 싣지 않는다
    assert spec["rows"] == [{"upper_class": "재료비", "budget_acct": "직접재료비", "req_amt": 1800000, "remark": ""},
                            {"upper_class": "노무비", "budget_acct": "직접노무비", "req_amt": 400000, "remark": "설계"}]
    assert spec["total"] == {"req_amt": 2200000}
    b = budget_row(db, b.budget_seq)  # 완료 → 예산확정
    assert b.is_confirmed and b.status_cd == code("7003", "확정") and b.appr_status == code("1008", "결재완료") and b.confirmed_at
    with db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "결재완료") and link.confirm_result == "성공"
        reply = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")).one().payload)
        assert reply["reply_kind"] == "확정성공" and reply["result"]["budget_no"] == b.budget_no and reply["result"]["rev"] == 0
        assert b.confirmed_by is not None  # 확정자는 완료 이벤트의 실제 처리자
        from erp.modules.sy.models import SyUser

        assert s.get(SyUser, b.confirmed_by).user_id == "bgt_drafter"
        amounts = pj.confirmed_budget_amounts(s, pjt.pjt_seq)  # 03·06이 읽는 값과 같다
        assert amounts["budget_no"] == b.budget_no and amounts["rev"] == 0 and amounts["total_amt"] == 2200000
        assert amounts["rows"] == {A["직접재료비"]: 1800000, A["직접노무비"]: 400000}
    q = open_budget(admin, budget_seq=b.budget_seq)  # 결재완료 문서는 고칠 수 없다
    r = admin.post(f"{P}/save", json={"head": {**q["head"], "_state": "U"}, "sheets": {"rows": []}})
    assert r.status_code == 409


def test_submit_rules(client, admin, db, pjt, A, gw, login_as):  # 행이 없으면 상신할 수 없다, 권한
    k = save_budget(admin, pjt, [])["key"]
    drafter = login_as("bgt_drafter")
    r = drafter.post(f"/api/v1/sy/appr/{DOC}/{k['budget_seq']}/submit")
    assert r.status_code == 409 and "행이 없는" in r.json()["message"]
    assert budget_row(db, k["budget_seq"]).appr_status == code("1008", "상신전")  # 상신하지 못했으니 그대로


def test_editing_lock_by_approval_state(admin, db, pjt, A):  # 규칙 4 결재중·보류이면 고칠 수 없고, 반려이면 고쳐서 다시 상신
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    for st in ("결재중", "보류", "결재완료"):
        with db() as s:
            s.get(PjBudget, k["budget_seq"]).appr_status = code("1008", st)
        q = open_budget(admin, **k)
        r = admin.post(f"{P}/save", json={"head": {**q["head"], "_state": "U"}, "sheets": {"rows": []}})
        assert r.status_code == 409, (st, r.text)
        assert admin.post(f"{P}/delete", json={"key": k}).status_code == 409
    with db() as s:
        s.get(PjBudget, k["budget_seq"]).appr_status = code("1008", "반려")
    q = open_budget(admin, **k)
    assert admin.post(f"{P}/save", json={"head": {**q["head"], "_state": "U"}, "sheets": {"rows": [
        {**q["sheets"]["rows"]["rows"][0], "_state": "U", "req_amt": 9}]}}).status_code == 200


def test_confirm_failure_in_flow_keeps_it_in_approval(client, admin, db, pjt, A, gw, login_as):  # 연동 계약 5.1 확정 실패는 결재중에 머문다
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    b = budget_row(db, k["budget_seq"])
    assert login_as("bgt_drafter").post(f"/api/v1/sy/appr/{DOC}/{b.budget_seq}/submit").status_code == 200
    base = {"appr_doc_id": f"GW-{b.budget_no}-1", "doc_kind_cd": DOC, "erp_doc_no": b.budget_no, "appr_round": 1}
    assert gw_event(client, gw["sk"], base, 1, "상신", actor_emp_no=gw["actor"], drafter_emp_no=gw["actor"]).status_code == 200
    with db() as s:  # 상신 뒤 프로젝트가 완료됐다(상신 때는 열려 있어야 한다)
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.status_cd = code("7003", "완료")
    done = gw_event(client, gw["sk"], base, 2, "완료", appr_doc_no="BGT-0001", final_approver_emp_no=gw["actor"],
                    final_actor_emp_no=gw["actor"])
    assert done.status_code == 200, done.text
    b = budget_row(db, k["budget_seq"])
    assert not b.is_confirmed and b.appr_status == code("1008", "결재중")
    with db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "확정실패") and "완료" in link.confirm_error
        reply = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")).one().payload)
        assert reply["reply_kind"] == "확정실패" and "완료" in reply["reason"]


# ---------------------------------------------------------------- 차수 (규칙 5)


@pytest.fixture()
def confirmed(admin, db, pjt, A):
    k = save_budget(admin, pjt, [row(A["직접재료비"], 1000), row(A["직접노무비"], 500)])["key"]
    confirm_direct(db, k["budget_seq"])
    return k


def rev_new(c, key, reason, rows=None):
    q = open_budget(c, **key)
    return c.post(f"{P}/actions/rev_new", json={"key": key, "head": {**q["head"], "rev_reason": reason}, "sheets": {"rows": rows or []}})


def test_save_confirmed_is_blocked_but_rev_new_makes_next_rev(admin, db, pjt, A, confirmed):  # 규칙 5, 4.4
    q = open_budget(admin, **confirmed)
    assert admin.post(f"{P}/save", json={"head": {**q["head"], "_state": "U"}, "sheets": {"rows": []}}).status_code == 409
    assert admin.post(f"{P}/delete", json={"key": confirmed}).status_code == 409
    mat = next(r for r in q["sheets"]["rows"]["rows"] if r["budget_acct_nm"] == "직접재료비")
    r = rev_new(admin, confirmed, "", [{**mat, "_state": "U", "req_amt": 1500}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "rev_reason"
    r = rev_new(admin, confirmed, "수량 증가", [{**mat, "_state": "U", "req_amt": 1500}, row(A["운반비"], 30)])
    assert r.status_code == 200, r.text
    new = r.json()["open"]["key"]
    assert r.json()["open"]["program_id"] == "FrmWPJBudget" and r.json()["result"]["rev"] == 1
    old, cur = budget_row(db, confirmed["budget_seq"]), budget_row(db, new["budget_seq"])
    assert not old.is_current and old.is_confirmed and cur.is_current and not cur.is_confirmed and cur.rev == 1  # 앞 차수는 이력
    assert cur.budget_no != old.budget_no and cur.rev_reason == "수량 증가" and cur.appr_status == code("1008", "상신전")
    assert cur.status_cd == code("7003", "작성") and cur.total_amt == 2030 and old.total_amt == 1500 and cur.contract_amt == 4000000
    assert {a: r.req_amt for a, r in budget_rows(db, cur.budget_seq).items()} == {A["직접재료비"]: 1500, A["직접노무비"]: 500, A["운반비"]: 30}
    assert {a: r.req_amt for a, r in budget_rows(db, old.budget_seq).items()} == {A["직접재료비"]: 1000, A["직접노무비"]: 500}  # 앞 차수는 그대로
    with db() as s:  # 새 차수가 확정되기 전까지 03·06은 앞 확정 차수를 쓴다
        assert pj.confirmed_budget_amounts(s, pjt.pjt_seq)["rev"] == 0
        assert pj.confirmed_budget_amounts(s, pjt.pjt_seq)["rows"][A["직접재료비"]] == 1000
    q = admin.post(f"{P}/query", json={"cond": {"pjt_seq": pjt.pjt_seq}}).json()  # 프로젝트로 열면 최종 차수
    assert q["head"]["budget_seq"] == new["budget_seq"] and q["head"]["rev"] == 1
    old_q = open_budget(admin, **confirmed)  # 앞 차수도 열어 볼 수 있다
    assert old_q["head"]["rev"] == 0
    assert admin.post(f"{P}/save", json={"head": {**old_q["head"], "_state": "U"}, "sheets": {"rows": []}}).status_code == 409  # 고칠 수는 없다
    again = rev_new(admin, new, "또")  # 확정되지 않은 최종 차수는 차수등록이 아니라 저장
    assert again.status_code == 409 and "확정된 최종 차수" in again.json()["message"]
    assert rev_new(admin, confirmed, "앞 차수에서").status_code == 409
    confirm_direct(db, new["budget_seq"])  # 새 차수를 확정하면 그 금액이 쓰인다
    with db() as s:
        a = pj.confirmed_budget_amounts(s, pjt.pjt_seq)
        assert a["rev"] == 1 and a["rows"][A["직접재료비"]] == 1500 and a["total_amt"] == 2030


def test_delete_new_rev_restores_previous_as_current(admin, db, pjt, A, confirmed):  # 규칙 5 지우면 앞 차수가 최종 차수
    new = rev_new(admin, confirmed, "사유").json()["open"]["key"]
    assert admin.post(f"{P}/delete", json={"key": confirmed}).status_code == 409  # 앞 차수·확정 차수는 못 지운다
    assert admin.post(f"{P}/delete", json={"key": new}).status_code == 200
    assert budget_row(db, confirmed["budget_seq"]).is_current
    with db() as s:
        assert s.get(PjBudget, new["budget_seq"]) is None
        assert pj.confirmed_budget_amounts(s, pjt.pjt_seq)["rev"] == 0


def test_rev_new_rules(admin, db, pjt, A, confirmed):  # 확정 프로젝트만, 목록
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.status_cd = code("7003", "완료")
    r = rev_new(admin, confirmed, "사유")
    assert r.status_code == 409 and "완료" in r.json()["message"]
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        p.status_cd = code("7003", "확정")
    assert rev_new(admin, confirmed, "사유").status_code == 200
    r = admin.post(f"{P}/actions/rev_list", json={"key": confirmed, "head": {"pjt_seq": pjt.pjt_seq}})
    revs = r.json()["result"]["revs"]
    assert [(x["rev"], x["is_confirmed"], x["is_current"]) for x in revs] == [(0, True, False), (1, False, True)]
    assert revs[1]["rev_reason"] == "사유" and revs[0]["appr_status"] == "상신전"
    assert admin.post(f"{P}/actions/rev_new", json={"head": {}, "sheets": {}}).status_code == 409  # 조회하지 않고


def test_delete_unconfirmed(admin, db, pjt, A):  # 작성 상태는 지울 수 있다
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 200
    with db() as s:
        assert s.get(PjBudget, k["budget_seq"]) is None
    save_budget(admin, pjt, [row(A["운반비"], 6)])  # 지운 뒤에는 새로 만들 수 있다


def test_confirm_on_save_when_confirm_feature_off(admin, db, pjt, A):  # 4.2 확정기능을 쓰지 않는 회사는 저장과 동시에 확정
    with db() as s:
        s.get(SyConfirmUse, code("1020", "프로젝트실행예산")).use_yn = False
    r = admin.post(f"{P}/save", json={"head": head_new(pjt), "sheets": {"rows": [row(A["운반비"], 5)]}})
    assert r.status_code == 200 and "확정" in r.json()["message"]
    b = budget_row(db, r.json()["key"]["budget_seq"])
    assert b.is_confirmed and b.status_cd == code("7003", "확정") and b.confirmed_by is not None


def test_confirm_service_rules(admin, db, pjt, A):  # 확정 실패 사유: 최종 차수 아님, 앞 차수 미확정, 프로젝트 완료·중단
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    with db() as s:
        b = s.get(PjBudget, k["budget_seq"])
        b.is_current = False
        with pytest.raises(AppError) as e:
            bs.confirm_budget(s, b.budget_seq, None)
        assert "최종 차수가 아니라" in e.value.message
        b.is_current = True
        s.add(PjBudget(pjt_seq=pjt.pjt_seq, rev=1, is_current=True, budget_no="TX-0001", is_confirmed=False))
        b.is_current = False
        s.flush()
        nxt = s.scalars(select(PjBudget).where(PjBudget.rev == 1, PjBudget.pjt_seq == pjt.pjt_seq)).one()
        with pytest.raises(AppError) as e:
            bs.confirm_budget(s, nxt.budget_seq, None)
        assert "앞 차수" in e.value.message and "확정되지 않아" in e.value.message
        s.rollback()


def test_permissions_and_project_auth(admin, db, pjt, A, make_user, login_as):  # 8.1 실행예산 메뉴, 8.3 프로젝트 데이터 권한
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    for uid, group in (("bgt_cost", "원가"), ("bgt_sales", "영업/수출"), ("bgt_pm", "프로젝트"), ("bgt_none", "회계")):
        make_user(uid, [group])
    cost, sales, pm = login_as("bgt_cost"), login_as("bgt_sales"), login_as("bgt_pm")
    for c in (cost, sales):  # 원가·영업은 읽기만
        a = c.get(f"{P}/def").json()
        assert a["auth"]["can_read"] and not a["auth"]["can_rw"]
        assert a["def"]["actions"][-1]["id"] == "rev_list" and [x["id"] for x in a["def"]["actions"]] == ["rev_list"]
        assert c.post(f"{P}/save", json={"head": head_new(pjt), "sheets": {"rows": []}}).status_code == 403
        assert c.post(f"{P}/delete", json={"key": k}).status_code == 403
    assert cost.post(f"{P}/query", json={"cond": {}, "key": k}).status_code == 403  # 프로젝트권한이 없다
    with db() as s:
        for uid in ("bgt_cost", "bgt_pm"):
            emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == f"E{uid}")).one()
            s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert cost.post(f"{P}/query", json={"cond": {}, "key": k}).status_code == 200
    q = open_budget(pm, **k)
    assert pm.post(f"{P}/save", json={"head": {**q["head"], "_state": "U"}, "sheets": {"rows": [
        {**q["sheets"]["rows"]["rows"][0], "_state": "U", "req_amt": 77}]}}).status_code == 200
    assert budget_rows(db, k["budget_seq"])[A["운반비"]].req_amt == 77


def test_save_needs_project_auth_for_new_budget(admin, db, pjt, A, make_user, login_as):  # 8.3 저장할 때 다시 검사한다(화면을 거치지 않은 API 호출)
    make_user("bgt_pm2", ["프로젝트"])
    pm = login_as("bgt_pm2")
    r = pm.post(f"{P}/save", json={"head": head_new(pjt), "sheets": {"rows": [row(A["운반비"], 1)]}})
    assert r.status_code == 403 and pjt.pjt_no in r.json()["message"]


def test_amounts_hidden_without_amount_auth_are_not_saved(admin, db, pjt, A):  # 금액 권한이 없으면 보낸 금액을 받지 않는다
    d = admin.get(f"{P}/def").json()["def"]  # 금액 권한이 없으면 서버가 null로 보낸다(amount 표시). 저장 규칙은 서비스로 시험한다
    assert {f["name"] for f in d["head"]["fields"] if f.get("amount")} == {"contract_amt", "total_amt"}
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("amount")} == {"req_amt"}
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    with db() as s:
        b = s.get(PjBudget, k["budget_seq"])
        rows = [{"_state": "U", "serl": 1, "budget_acct_seq": A["운반비"], "req_amt": 999}, row(A["검사비"], 8)]
        bs.apply_rows(s, b, rows, amounts_visible=False)
        got = {r.budget_acct_seq: r.req_amt for r in bs.rows_of(s, b.budget_seq)}
        assert got == {A["운반비"]: 5, A["검사비"]: 0}
        s.rollback()


_ = (SyApprDocCfg, Decimal, gw_event)


# 검토 지적 5: 프로젝트 권한이 없는 사람은 실행예산을 결재상신할 수 없고, 완료·중단 프로젝트의 실행예산은 상신할 수 없다
def test_submit_needs_project_access_and_open_project(client, admin, db, pjt, A, gw, login_as):
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    url = f"/api/v1/sy/appr/{DOC}/{k['budget_seq']}/submit"
    with db() as s:  # 기안자(프로젝트 그룹)의 프로젝트 권한을 뺀다
        for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == pjt.pjt_seq)):
            s.delete(a)
    drafter = login_as("bgt_drafter")
    r = drafter.post(url)
    assert r.status_code == 403 and pjt.pjt_no in r.json()["message"]
    assert budget_row(db, k["budget_seq"]).appr_status == code("1008", "상신전")
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ebgt_drafter")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
        for p in s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq)):
            p.status_cd = code("7003", "완료")
    r = drafter.post(url)
    assert r.status_code == 409 and "완료" in r.json()["message"]


# 검토 지적 8: 완료·중단된 프로젝트의 작성 차수 실행예산은 고치거나 지울 수 없다(4.2절)
def test_budget_of_done_project_is_locked(admin, db, pjt, A):
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    for state in ("완료", "중단"):
        with db() as s:
            for p in s.scalars(select(PjProject).where(PjProject.pjt_seq == pjt.pjt_seq)):
                p.status_cd = code("7003", state)
        q = open_budget(admin, **k)
        r = admin.post(f"{P}/save", json={"head": q["head"], "sheets": {"rows": [q["sheets"]["rows"]["rows"][0] | {"_state": "U", "req_amt": 99}]}})
        assert r.status_code == 409 and state in r.json()["message"], state
        assert admin.post(f"{P}/delete", json={"key": k}).status_code == 409
        assert budget_rows(db, k["budget_seq"])[A["운반비"]].req_amt == 5


# 검토 지적(01 가): 변경내역 팝업도 문서의 프로젝트 데이터 권한을 본다. 복합 키의 `%`로 전 문서 기록을 읽을 수 없다
def test_change_log_needs_project_access(admin, db, pjt, A, make_user, login_as):
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    make_user("bgt_cl", ["원가"])  # 실행예산 화면은 읽을 수 있지만 이 프로젝트의 권한은 없다
    c = login_as("bgt_cl")
    url = "/api/v1/sy/change-log"

    def p(tb, key=None):
        return {"program_id": "FrmWPJBudget", "table": tb, "key": str(key or k["budget_seq"])}

    for tb in ("pj_budget", "pj_budget_row", "pj_budget,pj_budget_row"):
        assert c.get(url, params=p(tb)).status_code == 403, tb
        assert admin.get(url, params=p(tb)).status_code == 200, tb
    assert c.get(url, params=p("pj_budget", 99999999)).status_code == 403  # 없는 문서를 가리켜도 권한 없는 사람은 거절
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ebgt_cl")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert c.get(url, params=p("pj_budget")).status_code == 200
    r = admin.get(url, params=p("pj_budget_row", "%"))  # 복합 키 테이블에서 `%`가 전 문서를 고르지 않는다
    assert r.status_code != 200 or r.json()["rows"] == []


# 검토 지적(01 가): 결재상태도 프로젝트 데이터 권한을 본다. 없는 문서와 권한 없는 문서는 같은 403
def test_appr_status_needs_project_access(client, admin, db, pjt, A, gw, login_as):
    k = save_budget(admin, pjt, [row(A["운반비"], 5)])["key"]
    with db() as s:
        for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == pjt.pjt_seq)):
            s.delete(a)
    drafter = login_as("bgt_drafter")
    assert drafter.get(f"/api/v1/sy/appr/{DOC}/{k['budget_seq']}/status").status_code == 403
    assert drafter.get(f"/api/v1/sy/appr/{DOC}/99999999/status").status_code == 403
    assert drafter.post(f"/api/v1/sy/appr/{DOC}/99999999/submit").status_code == 403
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ebgt_drafter")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert drafter.get(f"/api/v1/sy/appr/{DOC}/{k['budget_seq']}/status").status_code == 200
