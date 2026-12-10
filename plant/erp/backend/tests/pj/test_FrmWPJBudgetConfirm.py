"""프로젝트예산확정처리 (ERP 02 5.4절 S29, 4.4절, 8.2절, 9절)."""

from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfOutbox
from erp.modules.pj import budget_services as bs
from erp.modules.pj import services as pj
from erp.modules.pj.models import PjAuth, PjBudget, PjProject, SlPjtProgressSales
from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyConfirmAuth, SyConfirmUse, SyUser, SyUserGroup

from .budgetkit import CONF, DOC, P, accts, budget_row, confirm_direct, gw_key, row, save_budget, submit_and_complete, with_bu
from .projectkit import make_confirmed_project
from .test_FrmWPJBudget import rev_new


@pytest.fixture()
def A(db):
    return accts(db)


@pytest.fixture()
def pjt(admin, db):
    return with_bu(db, make_confirmed_project(admin, db, units=1, price="4000000"))


@pytest.fixture()
def draft(admin, db, pjt, A):
    return save_budget(admin, pjt, [row(A["직접재료비"], 1000), row(A["운반비"], 50)])["key"]


def appr_off(db):
    with db() as s:
        s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == DOC)).one().use_yn = False  # 결재 연동을 쓰지 않는 설정


def do(c, action, *seqs, **params):
    return c.post(f"{CONF}/actions/{action}", json={"rows": [{"budget_seq": s} for s in seqs], "params": params})


def lst(c, pjt):
    r = c.post(f"{CONF}/query", json={"cond": {"biz_unit_seq": pjt.bu, "pjt_seq": pjt.pjt_seq}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]["rows"]


def amounts(db, pjt):
    with db() as s:
        return pj.confirmed_budget_amounts(s, pjt.pjt_seq)


def test_definition_matches_design(admin):  # 5.4 S29 조건·왼쪽 시트·오른쪽
    d = admin.get(f"{CONF}/def").json()["def"]
    assert d["kind"] == "처리" and d["buttons"] == ["query"] and d["layout"]["left"] == ["list"]
    cond = {f["name"]: f for f in d["cond"]}
    assert [f["label"] for f in d["cond"]] == ["사업단위", "프로젝트유형", "프로젝트", "프로젝트번호"] and cond["biz_unit_seq"]["required"]
    lst_ = next(s for s in d["sheets"] if s["id"] == "list")
    assert [c["label"] for c in lst_["columns"] if not c.get("hidden")] == [
        "확정", "확정일", "확정자", "작성일", "프로젝트", "차수", "차수생성사유", "결재상태", "신청금액합계"]
    assert lst_["select_query"] is True and all(c["readonly"] for c in lst_["columns"] if not c.get("hidden"))
    rows = next(s for s in d["sheets"] if s["id"] == "rows")
    assert [c["label"] for c in rows["columns"] if not c.get("hidden")] == ["상위예산분류", "예산과목", "예산신청금액", "비고"]
    assert [a["id"] for a in d["actions"]] == ["confirm", "unconfirm", "rev_list"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == ["프로젝트", "프로젝트번호"]


def test_list_and_detail(admin, db, pjt, A, draft):  # 왼쪽 시트와 행을 고르면 오른쪽
    rows = lst(admin, pjt)
    assert len(rows) == 1
    r = rows[0]
    assert r["budget_seq"] == draft["budget_seq"] and r["is_confirmed"] is False and r["rev"] == 0 and r["total_amt"] == 1050
    assert r["pjt_cd"] == pjt.pjt_no and r["appr_status_nm"] == "상신전" and r["confirmed_by_nm"] is None
    d = admin.post(f"{CONF}/query", json={"cond": {"biz_unit_seq": pjt.bu}, "key": {"budget_seq": draft["budget_seq"]}, "from": "list"}).json()
    assert d["head"]["pjt_no"] == pjt.pjt_no and "list" not in d["sheets"]
    assert [(x["upper_class"], x["budget_acct_nm"], x["req_amt"]) for x in d["sheets"]["rows"]["rows"]] == [
        ("재료비", "직접재료비", 1000), ("경비", "운반비", 50)]
    assert admin.post(f"{CONF}/query", json={"cond": {"biz_unit_seq": pjt.bu}, "key": {"budget_seq": 999999}}).status_code == 404
    assert admin.post(f"{CONF}/query", json={"cond": {}}).status_code == 422  # 사업단위는 필수


def test_list_shows_only_latest_rev_and_filters(admin, db, pjt, A, draft):
    confirm_direct(db, draft["budget_seq"])
    new = rev_new(admin, draft, "증액").json()["open"]["key"]
    rows = lst(admin, pjt)
    assert [(r["rev"], r["budget_seq"]) for r in rows] == [(1, new["budget_seq"])] and rows[0]["rev_reason"] == "증액"
    r = admin.post(f"{CONF}/query", json={"cond": {"biz_unit_seq": pjt.bu, "pjt_no": "NOPE"}}).json()
    assert r["sheets"]["list"]["rows"] == []


def test_confirm_is_blocked_while_approval_integration_is_in_use(admin, db, pjt, A, draft):  # 규칙: 결재 문서로 연결돼 있으면 확정은 결재완료로만
    r = do(admin, "confirm", draft["budget_seq"])
    assert r.status_code == 409 and "전자결재" in r.json()["message"]
    assert not budget_row(db, draft["budget_seq"]).is_confirmed and amounts(db, pjt) is None


def test_confirm_without_approval_integration(admin, db, pjt, A, draft):  # 결재를 쓰지 않는 설정에서는 이 화면이 확정한다
    appr_off(db)
    r = do(admin, "confirm", draft["budget_seq"])
    assert r.status_code == 200, r.text
    assert r.json()["result"]["done"][0]["rev"] == 0 and "1건을 확정" in r.json()["message"]
    b = budget_row(db, draft["budget_seq"])
    assert b.is_confirmed and b.status_cd == code("7003", "확정") and b.confirmed_at and b.confirmed_by is not None
    row_ = lst(admin, pjt)[0]
    assert row_["is_confirmed"] is True and row_["confirmed_at"] and row_["confirmed_by_nm"]
    a = amounts(db, pjt)  # 화면이 쓰는 칸과 03·06이 읽는 함수가 같다
    assert a["budget_seq"] == draft["budget_seq"] and a["total_amt"] == 1050 and a["rows"] == {accts(db)["직접재료비"]: 1000, accts(db)["운반비"]: 50}
    assert do(admin, "confirm", draft["budget_seq"]).status_code == 200  # 이미 확정이면 같은 결과(멱등)
    assert do(admin, "confirm").status_code == 422  # 고른 행이 없다


def test_confirm_authority_and_feature_switch(admin, db, pjt, A, draft, make_user, login_as):  # 8.2 확정 권한
    appr_off(db)
    make_user("cf_pm", ["프로젝트"])
    pm = login_as("cf_pm")
    with db() as s:
        emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == "Ecf_pm")).one()
        s.add(PjAuth(pjt_seq=pjt.pjt_seq, emp_seq=emp.emp_seq, grant_kind="수동"))
    assert pm.get(f"{CONF}/def").json()["auth"]["can_rw"]
    assert do(pm, "confirm", draft["budget_seq"]).status_code == 403  # 확정권한 등록이 없다
    with db() as s:
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "프로젝트")).one()
        s.add(SyConfirmAuth(confirm_target=code("1020", "프로젝트실행예산"), group_seq=g.group_seq, can_confirm=True, can_cancel=False))
    assert do(pm, "confirm", draft["budget_seq"]).status_code == 200
    assert do(pm, "unconfirm", draft["budget_seq"]).status_code == 403  # 확정취소 권한은 따로다
    with db() as s:
        s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == code("1020", "프로젝트실행예산"))).one().can_cancel = True
    assert do(pm, "unconfirm", draft["budget_seq"]).status_code == 200
    with db() as s:  # 확정기능을 쓰지 않으면 이 화면으로 확정하지 않는다(저장 때 확정)
        s.get(SyConfirmUse, code("1020", "프로젝트실행예산")).use_yn = False
    r = do(admin, "confirm", draft["budget_seq"])
    assert r.status_code == 409 and "확정기능" in r.json()["message"]


def test_read_only_group_cannot_process(admin, db, pjt, A, draft, make_user, login_as):  # 8.1 영업은 읽기
    appr_off(db)
    make_user("cf_sales", ["영업/수출"])
    c = login_as("cf_sales")
    a = c.get(f"{CONF}/def").json()
    assert a["auth"]["can_read"] and not a["auth"]["can_rw"] and [x["id"] for x in a["def"]["actions"]] == ["rev_list"]
    assert do(c, "confirm", draft["budget_seq"]).status_code == 403
    assert do(c, "unconfirm", draft["budget_seq"]).status_code == 403
    assert c.post(f"{CONF}/query", json={"cond": {"biz_unit_seq": pjt.bu}}).json()["sheets"]["list"]["rows"] == []  # 프로젝트권한이 없다


def test_confirm_partial_failure_reports_reason(admin, db, pjt, A, draft):  # 고른 행마다 따로 처리한다
    appr_off(db)
    other = with_bu(db, make_confirmed_project(admin, db, units=1))
    k2 = save_budget(admin, other, [row(A["운반비"], 3)])["key"]
    with db() as s:
        s.scalars(select(PjProject).where(PjProject.pjt_seq == other.pjt_seq, PjProject.is_current == True)).one().status_cd = code("7003", "완료")  # noqa: E712
    r = do(admin, "confirm", draft["budget_seq"], k2["budget_seq"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["result"]["done"]) == 1 and len(out["result"]["failed"]) == 1 and "완료" in out["result"]["failed"][0]["reasons"][0]
    assert budget_row(db, draft["budget_seq"]).is_confirmed and not budget_row(db, k2["budget_seq"]).is_confirmed
    r = do(admin, "confirm", k2["budget_seq"])  # 모두 못 하면 409
    assert r.status_code == 409 and "확정하지 못했습니다" in r.json()["message"]


def test_unconfirm_only_latest_rev_and_falls_back_to_previous(admin, db, pjt, A, draft):  # S29 확정취소는 최종 차수만
    appr_off(db)
    do(admin, "confirm", draft["budget_seq"])
    new = rev_new(admin, draft, "증액", [{"_state": "A", "budget_acct_seq": A["검사비"], "req_amt": 7}]).json()["open"]["key"]
    do(admin, "confirm", new["budget_seq"])
    assert amounts(db, pjt)["rev"] == 1 and amounts(db, pjt)["total_amt"] == 1057
    r = do(admin, "unconfirm", draft["budget_seq"])  # 앞 차수는 확정취소할 수 없다
    assert r.status_code == 409 and "최종 차수" in r.json()["message"]
    assert budget_row(db, draft["budget_seq"]).is_confirmed
    r = do(admin, "unconfirm", new["budget_seq"], reason="재검토")
    assert r.status_code == 200, r.text
    b = budget_row(db, new["budget_seq"])
    assert not b.is_confirmed and b.confirmed_at is None and b.confirmed_by is None and b.status_cd == code("7003", "작성")
    assert b.appr_status == code("1008", "상신전")
    assert amounts(db, pjt)["rev"] == 0 and amounts(db, pjt)["total_amt"] == 1050  # 앞 확정 차수가 다시 쓰인다
    assert do(admin, "unconfirm", new["budget_seq"]).status_code == 409  # 확정되지 않은 차수


def test_unconfirm_blocked_when_progress_sales_used_it(admin, db, pjt, A, draft):  # S29 뒤 단계(진행률 매출)에 쓰였으면 불가
    appr_off(db)
    do(admin, "confirm", draft["budget_seq"])
    with db() as s:
        s.add(SlPjtProgressSales(pjt_seq=pjt.pjt_seq, sales_ym="202701", budget_seq=draft["budget_seq"], biz_unit_seq=pjt.bu))
    r = do(admin, "unconfirm", draft["budget_seq"])
    assert r.status_code == 409 and "진행률 매출" in r.json()["message"]
    assert budget_row(db, draft["budget_seq"]).is_confirmed


def _grant(db, user_id: str, pjt_seq: int) -> None:
    with db() as s:
        emp = s.scalars(select(SyUser).where(SyUser.user_id == user_id)).one().emp_seq
        s.add(PjAuth(pjt_seq=pjt_seq, emp_seq=emp, grant_kind="수동"))


def test_unconfirm_approved_document_goes_through_approval_engine(client, admin, db, pjt, A, draft, make_user, login_as):  # 결재완료 문서의 확정취소
    make_user("cf_drafter", ["프로젝트"])
    _grant(db, "cf_drafter", pjt.pjt_seq)  # 결재상신도 프로젝트 데이터 권한을 본다(8.3절)
    sk = gw_key(db)
    b = budget_row(db, draft["budget_seq"])
    submit_and_complete(client, login_as("cf_drafter"), sk, b.budget_seq, b.budget_no, actor="Ecf_drafter")
    assert budget_row(db, b.budget_seq).appr_status == code("1008", "결재완료")
    r = do(admin, "unconfirm", b.budget_seq, reason="금액 오류")
    assert r.status_code == 200, r.text
    b = budget_row(db, b.budget_seq)
    assert not b.is_confirmed and b.appr_status == code("1008", "상신전") and b.status_cd == code("7003", "작성")
    with db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "확정취소")
        replies = [json.loads(o.payload) for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04").order_by(IfOutbox.outbox_seq))]
        assert [x["reply_kind"] for x in replies] == ["확정성공", "확정취소"] and replies[1]["reason"] == "금액 오류"
    # 고친 뒤 다시 상신하면 회차가 올라간다
    assert login_as("cf_drafter").post(f"/api/v1/sy/appr/{DOC}/{b.budget_seq}/submit").json()["result"]["appr_round"] == 2


def test_unconfirm_approved_document_blocked_by_progress_sales(client, admin, db, pjt, A, draft, make_user, login_as):
    make_user("cf_drafter2", ["프로젝트"])
    _grant(db, "cf_drafter2", pjt.pjt_seq)  # 결재상신도 프로젝트 데이터 권한을 본다(8.3절)
    b = budget_row(db, draft["budget_seq"])
    submit_and_complete(client, login_as("cf_drafter2"), gw_key(db), b.budget_seq, b.budget_no, actor="Ecf_drafter2")
    with db() as s:
        s.add(SlPjtProgressSales(pjt_seq=pjt.pjt_seq, sales_ym="202701", budget_seq=b.budget_seq, biz_unit_seq=pjt.bu))
    r = do(admin, "unconfirm", b.budget_seq)
    assert r.status_code == 409 and "다음 단계" in r.json()["message"]
    assert budget_row(db, b.budget_seq).is_confirmed


def test_rev_list_action(admin, db, pjt, A, draft):  # [차수조회]
    appr_off(db)
    do(admin, "confirm", draft["budget_seq"])
    rev_new(admin, draft, "증액")
    r = admin.post(f"{CONF}/actions/rev_list", json={"key": {"budget_seq": draft["budget_seq"]}})
    assert r.status_code == 200
    revs = r.json()["result"]["revs"]
    assert [(x["rev"], x["is_confirmed"], x["is_current"], x["total_amt"]) for x in revs] == [(0, True, False, 1050), (1, False, True, 1050)]
    assert admin.post(f"{CONF}/actions/rev_list", json={}).status_code == 422


def test_project_data_permission_on_process(admin, db, pjt, A, draft, make_user, login_as):  # 8.3 처리할 때 다시 검사
    appr_off(db)
    make_user("cf_pm3", ["프로젝트"])
    with db() as s:
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "프로젝트")).one()
        s.add(SyConfirmAuth(confirm_target=code("1020", "프로젝트실행예산"), group_seq=g.group_seq, can_confirm=True, can_cancel=True))
    pm = login_as("cf_pm3")
    r = do(pm, "confirm", draft["budget_seq"])
    assert r.status_code == 403 and pjt.pjt_no in r.json()["message"]
    _ = (date, bs, PjBudget, SyUser)
