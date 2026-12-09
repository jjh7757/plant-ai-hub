"""프로젝트확정처리 (ERP 02 S18, 4.2·7.3·8.2·8.3절)와 IF-PMS-02 송신 (9절, 연동 계약 4.2절)."""

import json
from datetime import date
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.integration.outbox import dispatch_due

from erp.db import Base
from erp.modules.ifm.models import IfOutbox
from erp.modules.pj import project_services as ps
from erp.modules.pj.models import PjAuth, PjBillCond, PjBom, PjDelivItem, PjProject

from .projectkit import (
    CONFIRM, P, confirm, create_project, info_of, make_confirmed_project, ok, open_doc, project_row, save, setup_pms,
)


def _outbox(db, if_no, pjt_seq):
    with db() as s:
        rows = s.scalars(select(IfOutbox).where(IfOutbox.if_no == if_no, IfOutbox.src_seq == pjt_seq)
                         .order_by(IfOutbox.outbox_seq)).all()
        return [(code_name(r.state), r.if_key, json.loads(r.payload), r.sec_grade) for r in rows]


def test_def_and_menu(admin):
    d = admin.get(f"{CONFIRM}/def").json()["def"]
    assert d["name"] == "프로젝트확정처리" and [a["id"] for a in d["actions"]] == ["confirm", "unconfirm"]
    assert [a["label"] for a in d["actions"]] == ["일괄확정처리", "일괄확정취소"]
    assert {j["target"] for j in d["jumps"]} == {"FrmWPJOrg", "FrmWPJBudget", "FrmWPJWbs", "FrmWPJBom"}
    menu = admin.get("/api/v1/sy/menu").json()

    def walk(n):
        yield n
        for c in n.get("children", []):
            yield from walk(c)

    nodes = [x for n in menu["menu"] for x in walk(n) if x.get("program_id") == "FrmWPJProjectConfirm"]
    assert nodes and all(n.get("implemented", True) for n in nodes)


# 02 4.2 확정, 8.3 확정 때 책임자·PM을 권한 사원에 자동으로 넣는다, 9 IF-PMS-02
def test_confirm_sets_state_grants_auth_and_queues_if_pms_02(admin, db):
    calls = setup_pms(db)
    info = create_project(admin, db, units=2, price="3000000")
    q = admin.post(f"{CONFIRM}/query", json={"cond": {"pjt_no": info.pjt_no}}).json()["sheets"]["sheet1"]["rows"]
    assert len(q) == 1 and q[0]["check_result"] == "점검 통과" and q[0]["is_confirmed"] is False and q[0]["bill_state"] == "해당없음"
    assert q[0]["unit_count"] == 2 and q[0]["pjt_amt"] == "3000000"
    r = confirm(admin, info.pjt_seq)
    assert r["message"].startswith("1건을 확정")
    p = project_row(db, info.pjt_seq)
    assert code_name(p.status_cd) == "확정" and p.is_confirmed and p.confirmed_at and p.confirmed_by
    with db() as s:
        auth = s.scalars(select(PjAuth).where(PjAuth.pjt_seq == info.pjt_seq)).all()
        assert {a.emp_seq for a in auth} == {p.resp_emp_seq, p.pm_emp_seq} and all(a.grant_kind == "자동" for a in auth)
    (state, key, body, grade), = _outbox(db, "IF-PMS-02", info.pjt_seq)
    assert (state, key, grade) == ("대기", info.pjt_no, 2)
    # 9절·연동 계약 4.2절: 프로젝트번호, 차수, 프로젝트명, 유형, 매출처, 내외구분, 기간, 책임부서·책임자·PM, 납품품목(행 번호)·호기, 등급·출처. 금액은 없다
    assert {"pjt_no", "rev", "pjt_name", "type", "cust", "dom_exp", "plan_from", "plan_to", "contract_from", "contract_to",
            "resp_dept_cd", "resp_emp_no", "pm_emp_no", "deliv_items", "units", "sec_grade", "data_origin"} <= set(body)
    assert body["pjt_no"] == info.pjt_no and body["rev"] == "00" and body["dom_exp"]["name"] == "국내" and body["sec_grade"] == 2
    assert body["resp_emp_no"] and body["pm_emp_no"] and body["cust"]["cust_cd"]
    assert len(body["units"]) == 2 and body["units"][0]["unit_no"] == f"{info.pjt_no}-01"
    assert [d["serl"] for d in body["deliv_items"]] == info.deliv_serls and body["deliv_items"][0]["unit_no"] == f"{info.pjt_no}-01"
    assert body["biz_unit_cd"]  # PMS 요청: 사업단위 코드
    assert "price" not in body["deliv_items"][0] and "amt" not in body["deliv_items"][0] and "pjt_amt" not in body
    dispatch_due()
    (path, sent), = [(p_, b) for p_, b in calls if p_.endswith("/projects")]
    assert path == "/if/v1/pms/projects" and sent["pjt_no"] == info.pjt_no
    assert _outbox(db, "IF-PMS-02", info.pjt_seq)[0][0] == "성공"


def test_confirmed_project_is_a_lookup_target(admin, db):  # 4.2 작성은 코드도움에 나오지 않고 확정은 나온다
    info = create_project(admin, db, units=1)
    ctx = '{"biz_unit_seq": null}'
    rows = admin.get("/api/v1/sy/codehelp/pjt", params={"q": info.pjt_no}).json()["rows"]
    assert rows == []
    confirm(admin, info.pjt_seq)
    rows = admin.get("/api/v1/sy/codehelp/pjt", params={"q": info.pjt_no}).json()["rows"]
    assert [r["pjt_cd"] for r in rows] == [info.pjt_no]
    _ = ctx


# 02 7.3 확정 점검: 하나라도 걸리면 사유를 적고 확정하지 않는다
def test_check_no_units(admin, db):
    info = create_project(admin, db, units=0)
    row = admin.post(f"{CONFIRM}/query", json={"cond": {"pjt_no": info.pjt_no}}).json()["sheets"]["sheet1"]["rows"][0]
    assert "호기가 없습니다." in row["check_result"]
    r = confirm(admin, info.pjt_seq, status=409)
    assert "호기가 없습니다" in r.json()["message"]
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "작성"
    assert _outbox(db, "IF-PMS-02", info.pjt_seq) == []


def test_check_delivery_items_and_dates(admin, db):
    info = create_project(admin, db, units=2)
    with db() as s:
        d = s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == info.pjt_seq)).first()
        d.deliv_plan_date = None
        s.delete(s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == info.pjt_seq, PjDelivItem.serl != d.serl)).first())
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).one()
        why = ps.confirm_check(s, p)
    assert "납품예정일이 비어 있는 납품품목이 있습니다." in why
    assert any("납품품목이 없는 호기" in w for w in why)
    with db() as s:
        for d in s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == info.pjt_seq)):
            s.delete(d)
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).one()
        assert "납품품목이 없습니다." in ps.confirm_check(s, p)


def test_check_period_and_contract_rows(admin, db):
    info = create_project(admin, db, units=1)
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).one()
        p.plan_to = date(2026, 1, 1)
        from erp.modules.pj.models import PjContractItem

        for c in s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == info.pjt_seq)):
            s.delete(c)
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq)).one()
        why = ps.confirm_check(s, p)
    assert "계약품목이 없습니다." in why and "계획종료일이 계획시작일보다 앞섭니다." in why


def test_check_bill_rates_for_contract_based_type(admin, db):  # 계약기준이면 계약품목마다 청구비율 합이 100
    info = create_project(admin, db, units=1, price="1000", type_name="HRSG 제작(계약금 청구)")
    row = admin.post(f"{CONFIRM}/query", json={"cond": {"pjt_no": info.pjt_no}}).json()["sheets"]["sheet1"]["rows"][0]
    assert row["bill_state"] == "미작성" and "청구조건이 없습니다." in row["check_result"]
    doc = open_doc(admin, info.pjt_seq)
    c = doc["sheets"]["contract"]["rows"][0]
    kinds = [code("7004", "계약금"), code("7004", "잔금")]
    save(admin, doc["head"], {"bill": [{"_state": "A", "contract_serl": c["serl"], "bill_kind_cd": kinds[0], "bill_plan_date": "2027-01-10",
                                        "bill_rate": "30"}]})
    row = admin.post(f"{CONFIRM}/query", json={"cond": {"pjt_no": info.pjt_no}}).json()["sheets"]["sheet1"]["rows"][0]
    assert "청구비율 합이 100이 아닌 계약품목이 1건" in row["check_result"]
    save(admin, open_doc(admin, info.pjt_seq)["head"], {"bill": [{"_state": "A", "contract_serl": c["serl"], "bill_kind_cd": kinds[1],
                                                               "bill_plan_date": "2027-06-10", "bill_rate": "70"}]})
    row = admin.post(f"{CONFIRM}/query", json={"cond": {"pjt_no": info.pjt_no}}).json()["sheets"]["sheet1"]["rows"][0]
    assert row["bill_state"] == "작성" and row["check_result"] == "점검 통과"
    confirm(admin, info.pjt_seq)


def test_batch_partial_and_all_failed(admin, db):
    good = create_project(admin, db, units=1)
    bad = create_project(admin, db, units=0)
    r = confirm(admin, good.pjt_seq, bad.pjt_seq)
    assert r["result"]["done"] == [{"pjt_no": good.pjt_no}] and "1건은 확정하지 못했습니다" in r["message"]
    assert code_name(project_row(db, good.pjt_seq).status_cd) == "확정"
    assert code_name(project_row(db, bad.pjt_seq).status_cd) == "작성"
    r = confirm(admin, good.pjt_seq, status=409)  # 이미 확정
    assert "작성 상태가 아닙니다" in r.json()["message"]


# 02 8.2 확정 권한
def test_confirm_needs_confirm_auth(admin, db, make_user, login_as):
    info = create_project(admin, db, units=1)
    make_user("pjnoconf", ["프로젝트"])
    c = login_as("pjnoconf")
    with db() as s:
        from erp.modules.sy.models import SyUser

        u = s.scalars(select(SyUser).where(SyUser.user_id == "pjnoconf")).one()
        s.add(PjAuth(pjt_seq=info.pjt_seq, emp_seq=u.emp_seq, grant_kind="수동"))
    r = c.post(f"{CONFIRM}/actions/confirm", json={"rows": [{"pjt_seq": info.pjt_seq}]})
    assert r.status_code == 403
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "작성"


def test_confirm_function_off_means_save_confirms(admin, db):  # 02 4.2: 확정 기능을 쓰지 않는 회사는 저장과 동시에 확정
    from erp.modules.sy.models import SyConfirmUse

    with db() as s:
        s.get(SyConfirmUse, code("1020", "프로젝트", session=s)).use_yn = False
    info = create_project(admin, db, units=1)
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "작성"  # 첫 저장 때는 호기가 없어 점검에 걸렸다
    save(admin, open_doc(admin, info.pjt_seq)["head"])  # 호기를 만든 뒤의 저장이 확정한다
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "확정"
    r = admin.post(f"{CONFIRM}/actions/confirm", json={"rows": [{"pjt_seq": info.pjt_seq}]})
    assert r.status_code == 409 and "확정기능을 쓰지 않습니다" in r.json()["message"]


# 02 4.2 확정취소: 프로젝트를 원천으로 한 문서가 있으면 불가
def test_unconfirm(admin, db):
    info = make_confirmed_project(admin, db, units=1)
    with db() as s:
        s.add(PjBom(pjt_seq=info.pjt_seq, serl=1, bom_level="1"))
    r = admin.post(f"{CONFIRM}/actions/unconfirm", json={"rows": [{"pjt_seq": info.pjt_seq}]})
    assert r.status_code == 409 and "재료자원" in r.json()["message"]
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "확정"
    with db() as s:
        s.delete(s.get(PjBom, (info.pjt_seq, 1)))
    r = ok(admin.post(f"{CONFIRM}/actions/unconfirm", json={"rows": [{"pjt_seq": info.pjt_seq}]}))
    assert r["result"]["done"] == [{"pjt_no": info.pjt_no}]
    p = project_row(db, info.pjt_seq)
    assert code_name(p.status_cd) == "작성" and not p.is_confirmed and p.confirmed_at is None
    with db() as s:
        assert not s.scalars(select(PjAuth).where(PjAuth.pjt_seq == info.pjt_seq)).all()  # 자동으로 넣은 권한은 거둔다
    assert admin.post(f"{P}/delete", json={"key": {"pjt_seq": info.pjt_seq}}).status_code == 200  # 작성으로 돌아와 지울 수 있다


def test_source_tables_exist():  # 확정취소가 읽는 문서 테이블 이름이 바뀌면 여기서 알린다
    for name in ps.SOURCE_TABLES:
        t = Base.metadata.tables.get(name)
        assert t is not None and "pjt_seq" in t.c, name


def test_unconfirm_blocked_by_other_module_doc(admin, db):  # 다른 모듈(04 생산계획)의 문서가 있으면 막는다
    from sqlalchemy import insert

    info = make_confirmed_project(admin, db, units=1)
    with db() as s:
        s.execute(insert(Base.metadata.tables["pd_plan"]).values(pjt_seq=info.pjt_seq, plan_no="T-PLAN-1", item_seq=info.item_seq, plan_qty=1, is_semi_target=False, is_confirmed=False, is_wo_created=False, is_stopped=False))
    r = admin.post(f"{CONFIRM}/actions/unconfirm", json={"rows": [{"pjt_seq": info.pjt_seq}]})
    assert r.status_code == 409 and "생산계획" in r.json()["message"]


def test_pms_user_not_found_requeues_after_user_sync(admin, db):  # 연동 계약 4.2: IF-PMS-02 422는 사용자 동기화 뒤 다시 보낸다
    def reject(req):
        return httpx.Response(422, json={"result": "rejected", "errors": [{"code": "user_not_found", "message": "PM 없음"}]})

    calls = setup_pms(db, reject)
    info = make_confirmed_project(admin, db, units=1)
    dispatch_due()
    assert len(calls) == 1
    (state, _key, _body, _g), = _outbox(db, "IF-PMS-02", info.pjt_seq)
    assert state == "대기"  # 다시 보낼 차례
    with db() as s:
        row = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-02", IfOutbox.src_seq == info.pjt_seq)).one()
        assert "사용자 동기화" in row.last_error
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-01", IfOutbox.state == code("1010", "대기"))).first() is not None


def test_pms_other_4xx_is_failed_without_retry(admin, db):
    calls = setup_pms(db, lambda req: httpx.Response(409, json={"result": "rejected", "errors": [{"code": "X", "message": "거절"}]}))
    info = make_confirmed_project(admin, db, units=1)
    dispatch_due()
    dispatch_due()
    assert len(calls) == 1 and _outbox(db, "IF-PMS-02", info.pjt_seq)[0][0] == "실패"
    assert code_name(project_row(db, info.pjt_seq).status_cd) == "확정"  # 확정은 되돌리지 않는다(9절)


def test_reconfirm_after_unconfirm_requeues_if_pms_02(admin, db):  # 확정취소 뒤 다시 확정하면 같은 연동 키로 다시 쌓는다(대기 건은 대체)
    setup_pms(db)
    info = make_confirmed_project(admin, db, units=1)
    ok(admin.post(f"{CONFIRM}/actions/unconfirm", json={"rows": [{"pjt_seq": info.pjt_seq}]}))
    confirm(admin, info.pjt_seq)
    states = [s for s, *_ in _outbox(db, "IF-PMS-02", info.pjt_seq)]
    assert states == ["취소", "대기"]


def test_create_payload_deliv_kind_and_qty_unit_only_when_present(admin, db):  # PMS 요청: deliv_kind_name·qty_unit 추가
    from erp.modules.da.models import DaUnit

    info = make_confirmed_project(admin, db, units=1)
    with db() as s:
        p = s.scalars(select(PjProject).where(PjProject.pjt_seq == info.pjt_seq, PjProject.is_current == True)).one()  # noqa: E712
        rows = s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == info.pjt_seq, PjDelivItem.rev == p.rev)).all()
        for d in rows:
            d.deliv_kind_cd, d.qty_unit_seq = None, None
        s.flush()
        assert all("deliv_kind_name" not in d and "qty_unit" not in d for d in ps.build_create_payload(s, p)["deliv_items"])
        u = s.scalars(select(DaUnit)).first()
        rows[0].deliv_kind_cd, rows[0].qty_unit_seq = code("7005", "예정일"), u.unit_seq
        s.flush()
        got = [d for d in ps.build_create_payload(s, p)["deliv_items"] if d["serl"] == rows[0].serl][0]
        assert got["deliv_kind_name"] == "예정일" and got["qty_unit"] == u.unit_name
