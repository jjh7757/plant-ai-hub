"""프로젝트구매품의입력 (ERP 03 5.5절, 7.1~7.5·7.8·7.9절, 결재 연동 7.9·연동 계약 5.1절)."""

import json
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key, sign_headers

from erp.modules.ifm.models import IfAccount, IfOutbox
from erp.modules.lg.models import LgStock
from erp.modules.pu.models import PuAppro, PuApproRow, PuPo, PuPoRow, PuReq, PuReqRow
from erp.modules.sy import appr
from erp.modules.pj.models import PjAuth
from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyConfirmAuth, SyConfirmUse, SyEnv, SyUser

from .pu_helpers import (
    biz_unit, bom, budget_acct, confirmed_budget, cust, ctx, dept, emp, item, make_request, pj_unit, price_row, project,
    unit_ea, wh,
)

P = "/api/v1/pu/FrmWPUPjtAppro"
PREQ = "/api/v1/pu/FrmWPUPjtReq"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        it = item(s, "고압 튜브")
        acct = budget_acct(s)
        bom(s, p.pjt_seq, it.item_seq, serl=1, total="100", budget_acct_seq=acct.budget_acct_seq)
        c1 = cust(s, 0)
        price_row(s, it.item_seq, c1.cust_seq, "1000")
        req = make_request(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=unit_ea(s).unit_seq, qty="100",
                           unit_seq=u1.unit_seq, bom_serl=1, budget_acct_seq=acct.budget_acct_seq)
        return {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "item": it.item_seq, "acct": acct.budget_acct_seq,
                "unit": unit_ea(s).unit_seq, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq, "wh": wh(s).wh_seq,
                "cust": c1.cust_seq, "req": req, "bu": biz_unit(s).biz_unit_seq}


def head(env, **kw):
    return {"biz_unit_seq": env["bu"], "appro_date": "2026-12-09", "dept_seq": env["dept"], "emp_seq": env["emp"], **kw}


def init_rows(admin, env, qty=None):
    """요청 행 → 품의 init(5.4절 Jump)을 받아 저장할 행으로 쓴다."""
    r = admin.post(f"{PREQ}/jump/to_appro", json={"rows": [{"req_seq": env["req"][0], "serl": env["req"][1]}]})
    assert r.status_code == 200, r.text
    rows = r.json()["init"]["sheets"]["items"]
    if qty is not None:
        rows[0]["appro_qty"] = qty
    return rows


def save(c, env, rows, h=None, **hkw):
    return c.post(f"{P}/save", json={"head": h or head(env, **hkw), "sheets": {"items": rows}})


def query(c, key):
    return c.post(f"{P}/query", json={"cond": {}, "key": key}).json()


def appro_of(db, seq):
    with ctx(), db() as s:
        a = s.get(PuAppro, seq)
        s.expunge(a)
        return a


def code_name(cd):
    from plant_common.codes import code_name as cn

    return cn(cd)


def req_state(db, env):
    with ctx(), db() as s:
        r = s.get(PuReqRow, env["req"])
        return r.appro_qty, code_name(r.progress)


def test_definition_matches_design(admin):  # 5.5 머리·시트·버튼
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "품의일", "품의번호", "품의부서", "품의담당자", "특이사항", "결재상태", "확정", "확정일", "금액계", "부가세계", "금액총계",
        "원화금액계", "원화부가세계", "원화금액총계", "최종작업일시", "일괄통화", "일괄환율"]  # 통화/환율일괄처리
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트", "프로젝트번호", "호기품명", "호기품번", "품명", "품번", "규격", "구매단위", "내외자구분", "구매거래처", "제조사", "요청납기일",
        "품의수량", "현재고", "통화", "환율", "단가", "금액", "부가세포함여부", "부가세율", "부가세", "금액계", "원화금액", "창고", "예산과목",
        "구매요청번호"]
    assert d["appr"] == {"doc_kind_cd": "ApprovalReqPMS", "key": "appro_seq"}
    assert [a["id"] for a in d["actions"]] == ["cancel_confirm", "default_price", "current_stock", "bulk_apply"]
    assert {a["id"]: a.get("send") for a in d["actions"]} == {"cancel_confirm": None, "default_price": ["head"],
                                                              "current_stock": ["head"], "bulk_apply": ["head", "sheets"]}


def test_jump_init_from_request_fills_defaults(admin, env):  # 5.4 → 5.5 규칙 1·2·3, 7.5 단가 기본값
    row = init_rows(admin, env)[0]
    assert row["appro_qty"] == "100" and row["from_kind"] == "PUREQ" and row["from_seq"] == env["req"][0]
    assert row["pjt_seq"] == env["pjt"] and row["unit_seq"] == env["u1"] and row["budget_acct_seq"] == env["acct"]
    assert row["cust_seq"] == env["cust"] and row["cur_code"] == "KRW" and row["price"] == "1000" and row["amt"] == "100000"
    assert row["vat_amt"] == "10000" and row["tot_amt"] == "110000" and row["krw_amt"] == 100000
    assert row["req_no"].startswith("PUPOReqT")


def test_save_computes_amounts_and_updates_request(admin, db, env):  # 5.5, 7.3 금액, 7.1 요청 행 진행수량
    r = save(admin, env, init_rows(admin, env, "60"))
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    q = query(admin, key)
    h, row = q["head"], q["sheets"]["items"]["rows"][0]
    assert h["appro_no"].startswith("PUApproReq20261209") and len(h["appro_no"]) == len("PUApproReq202612090001")
    assert h["appr_status_nm"] == "상신전" and h["is_confirmed"] is False  # 결재 연동 문서는 결재가 끝나야 확정
    assert (h["amt_sum"], h["vat_sum"], h["tot_sum"]) == ("60000", "6000", "66000")
    assert (h["krw_amt_sum"], h["krw_vat_sum"], h["krw_tot_sum"]) == (60000, 6000, 66000)
    assert row["amt"] == "60000" and row["req_no"].startswith("PUPOReqT") and row["pjt_cd"] == env["pjt_no"]
    assert row["progress_nm"] == "미완료" and row["po_qty"] == "0"
    assert req_state(db, env) == (Decimal(60), "작성")
    rows2 = init_rows(admin, env, None)  # 나머지 40도 품의하면 요청 행이 완료
    assert rows2[0]["appro_qty"] == "40"
    assert save(admin, env, rows2).status_code == 200
    assert req_state(db, env) == (Decimal(100), "완료")


def test_amount_rules_vat_included_and_foreign(admin, db, env):  # 7.3
    with ctx(), db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "PU_KRW_ROUND")).one().env_value = "반올림"
    rows = init_rows(admin, env, "30")
    rows[0].update({"cur_code": "usd", "ex_rate": "1350.5", "price": "12.3456", "is_vat_incl": True, "vat_rate": "10"})
    r = save(admin, env, rows)
    assert r.status_code == 200, r.text
    q = query(admin, r.json()["key"])
    row = q["sheets"]["items"]["rows"][0]
    # 입력금액 30 × 12.3456 = 370.368 → 금액 = 370.368 × 100 ÷ 110 = 336.6982(소수 4자리 반올림), 부가세 = 입력금액 − 금액
    assert row["cur_code"] == "USD" and row["amt"] == "336.6982" and row["vat_amt"] == "33.6698" and row["tot_amt"] == "370.368"
    assert row["krw_amt"] == round(Decimal("336.6982") * Decimal("1350.5"))
    assert row["krw_vat"] == round(Decimal("33.6698") * Decimal("1350.5"))
    assert q["head"]["krw_tot_sum"] == row["krw_amt"] + row["krw_vat"]


def test_foreign_currency_needs_rate(admin, env):
    rows = init_rows(admin, env, "5")
    rows[0].update({"cur_code": "USD", "ex_rate": None})
    r = save(admin, env, rows)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "ex_rate"


def test_krw_rounding_modes():  # 7.3 PU_KRW_ROUND 절사·반올림·올림
    from erp.modules.pu import doc_common as dc

    assert [dc.to_krw("10.5", m) for m in ("절사", "반올림", "올림")] == [10, 11, 11]
    assert [dc.to_krw("-10.5", m) for m in ("절사", "반올림", "올림")] == [-10, -11, -11]
    c = dc.calc_row(qty="3", price="33.3333", ex_rate="1", vat_rate="10", is_vat_incl=False, mode="절사")
    assert c["amt"] == Decimal("99.9999") and c["vat_amt"] == Decimal("10.0000") and c["krw_amt"] == 99 and c["krw_vat"] == 10
    c = dc.calc_row(qty="3", price="33.3333", ex_rate="1", vat_rate="10", is_vat_incl=False, mode="올림")
    assert c["krw_amt"] == 100 and c["krw_vat"] == 10
    s = dc.head_sums([{"amt": "1.5", "vat_amt": "0.15", "tot_amt": "1.65", "krw_amt": 1, "krw_vat": 0},
                      {"amt": "2", "vat_amt": "0.2", "tot_amt": "2.2", "krw_amt": 2, "krw_vat": 0}])
    assert s["krw_tot_sum"] == 3 and s["amt_sum"] == Decimal("3.5") and s["tot_sum"] == Decimal("3.85")


def test_quantity_limits(admin, db, env):  # 5.5 품의수량은 미품의수량을 넘을 수 없다, 7.2
    r = save(admin, env, init_rows(admin, env, "101"))
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "appro_qty"
    assert save(admin, env, init_rows(admin, env, "70")).status_code == 200
    r = save(admin, env, init_rows(admin, env, "40"))  # 남은 30
    assert r.status_code == 422 and "미품의수량" in r.json()["errors"][0]["message"]
    assert req_state(db, env)[0] == Decimal(70)
    assert save(admin, env, init_rows(admin, env, "0")).status_code == 422


def test_request_must_be_confirmed_and_open(admin, db, env):  # 5.4 확정된 요청의 작성 행만
    rows = init_rows(admin, env)
    with ctx(), db() as s:
        s.get(PuReq, env["req"][0]).is_confirmed = False
    r = save(admin, env, rows)
    assert r.status_code == 409 and "확정된" in r.json()["message"]
    with ctx(), db() as s:
        s.get(PuReq, env["req"][0]).is_confirmed = True
        s.get(PuReqRow, env["req"]).is_stopped = True
    r = save(admin, env, rows)
    assert r.status_code == 409 and "중단" in r.json()["message"]


def test_origin_values_are_inherited_not_trusted(admin, db, env):  # 5.5 프로젝트·호기·예산과목은 요청 행에서 승계
    with ctx(), db() as s:
        other_item = item(s, "다른 품목").item_seq
    rows = init_rows(admin, env, "10")
    rows[0].update({"item_seq": other_item, "pjt_seq": None, "unit_seq": None, "budget_acct_seq": None})
    r = save(admin, env, rows)
    assert r.status_code == 200, r.text
    row = query(admin, r.json()["key"])["sheets"]["items"]["rows"][0]
    assert row["item_seq"] == env["item"] and row["pjt_seq"] == env["pjt"] and row["unit_seq"] == env["u1"]
    assert row["budget_acct_seq"] == env["acct"]


def test_budget_acct_default_when_blank(admin, db):  # 5.5 예산과목이 비어 있으면 PU_BUDGET_ACCT_PU
    with ctx(), db() as s:
        p = project(s)
        it = item(s)
        acct = budget_acct(s)  # 직접재료비
        e = {"pjt": p.pjt_seq, "item": it.item_seq, "unit": unit_ea(s).unit_seq, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "cust": cust(s).cust_seq, "acct": acct.budget_acct_seq}
        e["req"] = make_request(s, pjt_seq=p.pjt_seq, item_seq=it.item_seq, unit_code=e["unit"], qty="10")
    rows = init_rows(admin, e)
    assert rows[0]["budget_acct_seq"] == e["acct"]
    rows[0]["budget_acct_seq"] = None
    rows[0]["cust_seq"] = e["cust"]
    r = save(admin, e, rows)
    assert r.status_code == 200, r.text
    assert query(admin, r.json()["key"])["sheets"]["items"]["rows"][0]["budget_acct_seq"] == e["acct"]


def test_direct_row_without_request(admin, db, env):  # 요청 없이 직접 넣은 행은 확정 프로젝트만(1.6)
    row = {"_state": "A", "pjt_seq": env["pjt"], "item_seq": env["item"], "pu_unit": env["unit"], "in_out_kind": code("5003", "내수"),
           "cust_seq": env["cust"], "due_req_date": "2026-12-31", "appro_qty": "5", "cur_code": "KRW", "price": "100"}
    r = save(admin, env, [row])
    assert r.status_code == 200, r.text
    assert query(admin, r.json()["key"])["head"]["krw_amt_sum"] == 500
    with ctx(), db() as s:
        draft = project(s, status="작성").pjt_seq
    r = save(admin, env, [{**row, "pjt_seq": draft}])
    assert r.status_code == 409 and "확정되지 않은" in r.json()["message"]


def test_editing_lock_by_approval_state(admin, db, env):  # 7.4 결재중·보류·결재완료는 수정·삭제 불가, 반려·상신전은 가능
    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]
    q = query(admin, key)
    h, row = q["head"], q["sheets"]["items"]["rows"][0]
    upd = {**row, "_state": "U", "appro_qty": "11"}
    for st in ("결재중", "보류", "결재완료"):
        with ctx(), db() as s:
            s.get(PuAppro, key["appro_seq"]).appr_status = code("1008", st)
        r = save(admin, env, [upd], h={**h, "_state": "U"})
        assert r.status_code == 409, (st, r.text)
        assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409
    with ctx(), db() as s:
        s.get(PuAppro, key["appro_seq"]).appr_status = code("1008", "반려")
    h = query(admin, key)["head"]
    assert save(admin, env, [upd], h={**h, "_state": "U"}).status_code == 200
    assert req_state(db, env)[0] == Decimal(11)  # 수량을 바꾸면 요청 행 진행수량도 갱신


def test_delete_restores_request(admin, db, env):  # 7.1
    key = save(admin, env, init_rows(admin, env, "60")).json()["key"]
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    assert req_state(db, env) == (Decimal(0), "작성")
    with ctx(), db() as s:
        assert s.get(PuAppro, key["appro_seq"]) is None


def test_po_progress_locks_rows(admin, db, env):  # 7.4 뒤 단계(발주)가 진행된 행
    key = save(admin, env, init_rows(admin, env, "50")).json()["key"]
    with ctx(), db() as s:
        s.get(PuApproRow, (key["appro_seq"], 1)).po_qty = Decimal(20)
    q = query(admin, key)
    h, row = q["head"], q["sheets"]["items"]["rows"][0]
    r = save(admin, env, [{**row, "_state": "D"}], h={**h, "_state": "U"})
    assert r.status_code == 409 and "발주" in r.json()["message"]
    r = save(admin, env, [{**row, "_state": "U", "appro_qty": "10"}], h={**h, "_state": "U"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "appro_qty"
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 409


def test_empty_new_document_rejected(admin, env):
    assert save(admin, env, []).status_code == 422


def test_without_approval_integration_confirms_on_save(admin, db, env):  # 7.9 결재를 쓰지 않는 설정이면 저장과 동시에 확정
    with ctx(), db() as s:
        s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == "ApprovalReqPMS")).one().use_yn = False
    r = save(admin, env, init_rows(admin, env, "10"))
    assert r.status_code == 200, r.text
    a = appro_of(db, r.json()["key"]["appro_seq"])
    assert a.is_confirmed and a.confirmed_at and a.confirmed_by is not None
    q = query(admin, r.json()["key"])  # 확정 뒤에도 고칠 수 있다(01 4.5)
    row = q["sheets"]["items"]["rows"][0]
    assert save(admin, env, [{**row, "_state": "U", "appro_qty": "12"}], h={**q["head"], "_state": "U"}).status_code == 200


# ---------------------------------------------------------------- 예산 통제 (7.8)


def _budget_on(db, amount=None, env=None):
    with ctx(), db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == "PU_BUDGET_CTRL")).one().env_value = "1"
        if amount is not None:
            confirmed_budget(s, env["pjt"], env["acct"], amount)


def test_budget_control_requires_confirmed_budget(admin, db, env):  # 7.8 5 실행예산이 확정되지 않았으면 저장하지 않는다
    _budget_on(db)
    r = save(admin, env, init_rows(admin, env, "10"))
    assert r.status_code == 409 and "실행예산" in r.json()["message"]
    with ctx(), db() as s:
        assert s.scalars(select(PuAppro)).first() is None  # 저장하지 않았다


def test_budget_control_limit_message(admin, db, env):  # 7.8 5 "예산과목 ○○ 잔액 □□원 초과"
    _budget_on(db, 150000, env)
    with ctx(), db() as s:
        e2 = make_request(s, pjt_seq=env["pjt"], item_seq=env["item"], unit_code=env["unit"], qty="100", unit_seq=env["u1"],
                          budget_acct_seq=env["acct"])
    assert save(admin, env, init_rows(admin, env, "100")).status_code == 200  # 100,000원
    rows = admin.post(f"{PREQ}/jump/to_appro", json={"rows": [{"req_seq": e2[0], "serl": 1}]}).json()["init"]["sheets"]["items"]
    rows[0]["appro_qty"] = "60"
    r = save(admin, env, rows)
    assert r.status_code == 409
    assert "예산과목 직접재료비 잔액 50,000원 초과" in r.json()["message"]
    rows[0]["appro_qty"] = "50"
    assert save(admin, env, rows).status_code == 200  # 정확히 한도


def test_budget_used_excludes_rejected_and_stopped_remainder(admin, db, env):  # 7.8 4
    from erp.modules.pu.appro_services import used_budget_amount

    _budget_on(db, 1_000_000, env)
    key = save(admin, env, init_rows(admin, env, "50")).json()["key"]  # 50,000원
    with ctx(), db() as s:
        assert used_budget_amount(s, env["pjt"], env["acct"], exclude_appro=None) == 50000
        assert used_budget_amount(s, env["pjt"], env["acct"], exclude_appro=key["appro_seq"]) == 0  # 자기 문서는 뺀다
        s.get(PuAppro, key["appro_seq"]).appr_status = code("1008", "반려")
        assert used_budget_amount(s, env["pjt"], env["acct"], exclude_appro=None) == 0  # 반려된 품의는 넣지 않는다
        s.get(PuAppro, key["appro_seq"]).appr_status = code("1008", "상신전")
        r = s.get(PuApproRow, (key["appro_seq"], 1))
        r.is_stopped, r.po_qty = True, Decimal(20)  # 중단: 미발주 잔량 30/50의 금액을 뺀다
        assert used_budget_amount(s, env["pjt"], env["acct"], exclude_appro=None) == 20000
        s.rollback()


def test_budget_control_off_by_default(admin, env):
    assert save(admin, env, init_rows(admin, env, "100")).status_code == 200  # 실행예산 없이도 저장


# ---------------------------------------------------------------- 확정·확정취소 (7.9)


def test_confirm_appro_service(admin, db, env):
    from plant_common.errors import NotFound

    from erp.modules.pu import services

    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]
    with ctx(), db() as s:
        out = services.confirm_appro(s, key["appro_seq"], 7)
        a = s.get(PuAppro, key["appro_seq"])
        assert a.is_confirmed and a.confirmed_by == 7 and a.confirmed_at and out["appro_no"] == a.appro_no
        assert out["confirmed_by"] == 7 and out["confirmed_at"] == a.confirmed_at.isoformat()
        assert services.confirm_appro(s, key["appro_seq"], 9) == out  # 이미 확정이면 같은 결과
        with pytest.raises(NotFound):
            services.confirm_appro(s, 999999, 1)
        s.rollback()


def test_confirm_budget_failure_keeps_reason_and_is_not_confirmed(admin, db, env):  # 7.9 (1) 확정 때 한 번 더, 사유는 confirm_fail_msg
    from plant_common.errors import AppError

    from erp.modules.pu import services

    key = save(admin, env, init_rows(admin, env, "100")).json()["key"]
    _budget_on(db, 50000, env)  # 저장 뒤에 예산이 줄었다고 보자
    with ctx(), db() as s:
        with pytest.raises(AppError) as ei:
            services.confirm_appro(s, key["appro_seq"], 1)
        assert "잔액" in ei.value.message
        a = s.get(PuAppro, key["appro_seq"])
        assert not a.is_confirmed and "잔액" in a.confirm_fail_msg
        s.rollback()


def _event(client, sk, payload: dict, serl: int, kind: str, **extra):
    body = json.dumps({**payload, "event_serl": serl, "event_kind": kind, "event_at": clock.now().isoformat(), **extra}).encode()
    return client.post("/if/v1/gw/approval-events", content=body, headers=sign_headers("gw-to-erp", sk, body, method="POST", url="/if/v1/gw/approval-events"))


@pytest.fixture()
def gw(db, make_user, env):
    with ctx(), db() as s:
        raw = accounts.issue_key(s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one())
    make_user("pu_drafter", ["구매/수입"])
    with ctx(), db() as s:  # 결재상신·결재상태도 문서의 행 프로젝트 권한을 본다(8.1): 기안자는 이 프로젝트의 권한 사원이다
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=s.scalars(select(SyUser).where(SyUser.user_id == "pu_drafter")).one().emp_seq))
    return {"sk": derive_sign_key(raw)}


def _submit_and_complete(client, c, gw, key, appro_no):
    r = c.post(f"/api/v1/sy/appr/ApprovalReqPMS/{key['appro_seq']}/submit")
    assert r.status_code == 200, r.text
    base = {"appr_doc_id": f"GW-{appro_no}", "doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": appro_no, "appr_round": 1}
    assert _event(client, gw["sk"], base, 1, "상신", actor_emp_no="Epu_drafter", drafter_emp_no="Epu_drafter").status_code == 200
    return base, _event(client, gw["sk"], base, 2, "완료", appr_doc_no="PUR-0001", final_approver_emp_no="Epu_drafter",
                        final_actor_emp_no="Epu_drafter")


def dept_name(db, env):
    from erp.modules.da.models import DaDept

    with ctx(), db() as s:
        return s.get(DaDept, env["dept"]).dept_name


def test_submit_body_and_full_approval_flow(client, admin, db, env, gw, login_as):  # 5.5 결재 본문, 7.9 확정, 5.1 상태
    key = save(admin, env, init_rows(admin, env, "100"), remark="급하다").json()["key"]
    a = appro_of(db, key["appro_seq"])
    c = login_as("pu_drafter")
    _, done = _submit_and_complete(client, c, gw, key, a.appro_no)
    assert done.status_code == 200, done.text
    sent = appr.gw().calls[0][1]
    assert sent["doc_kind_cd"] == "ApprovalReqPMS" and sent["erp_doc_no"] == a.appro_no and sent["gw_form_cd"] == "ERP_PJT_PUR"
    assert sent["amount"] == 100000 and sent["title"] == f"구매품의_{dept_name(db, env)}_{a.appro_no}"
    assert sent["pjt_no"] == env["pjt_no"]
    assert [h["key"] for h in sent["body"]["head"]] == ["appr_no", "appr_date", "appr_dept", "appr_emp", "total_qty", "total_krw",
                                                        "total_amt", "total_vat", "remark"]
    hv = {h["key"]: h["value"] for h in sent["body"]["head"]}
    assert hv["total_qty"] == "100" and hv["total_krw"] == 100000 and hv["total_amt"] == 110000 and hv["total_vat"] == 10000
    assert hv["remark"] == "급하다" and hv["appr_no"] == a.appro_no and sent["amount"] == hv["total_krw"]
    assert [x["key"] for x in sent["body"]["spec"]["cols"]] == [
        "no", "pjt_no", "unit_no", "item_name", "item_no", "spec", "unit", "currency", "qty", "price", "amount", "due_date",
        "vendor", "remark"]
    row = sent["body"]["spec"]["rows"][0]
    assert row["pjt_no"] == env["pjt_no"] and row["unit_no"].startswith("U") and row["item_name"] == "고압 튜브"
    assert row["qty"] == "100" and row["price"] == "1000" and row["amount"] == "100000" and row["due_date"] == "2026-12-31"
    assert sent["body"]["spec"]["total"] == {"qty": "100", "amount": "100000"}
    a = appro_of(db, key["appro_seq"])  # 완료 → 확정
    assert a.is_confirmed and a.appr_status == code("1008", "결재완료") and a.confirm_fail_msg is None
    with ctx(), db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "결재완료") and link.confirm_result == "성공"
        reply = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")).one().payload)
        assert reply["reply_kind"] == "확정성공" and reply["result"]["appro_no"] == a.appro_no
        assert reply["result"]["confirmed_by"] is not None
    q = query(admin, key)  # 결재완료 문서는 고칠 수 없다
    r = save(admin, env, [{**q["sheets"]["items"]["rows"][0], "_state": "U", "appro_qty": "5"}], h={**q["head"], "_state": "U"})
    assert r.status_code == 409


def test_body_picks_largest_project_and_pm(db, env, admin):  # 5.5 프로젝트번호 = 원화금액 합이 가장 큰 프로젝트, PM 사번
    from erp.modules.pu import services

    with ctx(), db() as s:
        p2 = project(s)
        p2.pm_emp_seq = emp(s).emp_seq
        it = item(s)
    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]  # 10,000원
    with ctx(), db() as s:
        s.add(PuApproRow(appro_seq=key["appro_seq"], serl=2, pjt_seq=p2.pjt_seq, item_seq=it.item_seq, pu_unit=env["unit"],
                         in_out_kind=code("5003", "내수"), cust_seq=env["cust"], due_req_date=date(2026, 12, 31),
                         appro_qty=Decimal(1), cur_code="KRW", price=Decimal(50000), amt=Decimal(50000), krw_amt=50000,
                         progress=code("5006", "미완료")))
        s.flush()
        b = services.build_appro_body(s, key["appro_seq"])
        assert b.pjt_no == p2.pjt_no and b.pjt_pm_emp_no == emp(s).emp_no
        assert [r["no"] for r in b.spec["rows"]] == [1, 2]
        s.rollback()


def test_confirm_failure_in_flow_keeps_reason(client, admin, db, env, gw, login_as):  # 7.8 6 확정 때 초과하면 실패하고 결재중에 머문다
    key = save(admin, env, init_rows(admin, env, "100")).json()["key"]
    _budget_on(db, 10000, env)
    a = appro_of(db, key["appro_seq"])
    c = login_as("pu_drafter")
    _, done = _submit_and_complete(client, c, gw, key, a.appro_no)
    assert done.status_code == 200, done.text
    a = appro_of(db, key["appro_seq"])
    assert not a.is_confirmed and a.appr_status == code("1008", "결재중")
    assert "잔액" in (a.confirm_fail_msg or "")  # savepoint 되돌림 뒤에도 사유가 남는다
    with ctx(), db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "확정실패") and "잔액" in link.confirm_error
        reply = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04")).one().payload)
        assert reply["reply_kind"] == "확정실패" and "잔액" in reply["reason"]
    with ctx(), db() as s:  # 예산을 늘리고 [확정재실행]하면 확정된다
        from plant_common.web import Principal

        from erp.modules.pj.models import PjBudgetRow

        s.scalars(select(PjBudgetRow)).first().req_amt = 1_000_000
        link = s.scalars(select(SyApprLink)).one()
        out = appr.reconfirm(link.link_seq, Principal(user_seq=1, user_id="admin", user_name="admin", is_admin=True), session=s)
        assert "확정했습니다" in out["message"]
        x = s.get(PuAppro, key["appro_seq"])
        assert x.confirm_fail_msg is None and x.is_confirmed


def test_cancel_confirm_flow(client, admin, db, env, gw, login_as):  # 7.9 확정취소
    from erp.modules.hr.seed.s400_people import DEMO_PASSWORD
    from erp.modules.pu.programs import ENV_WRITER_USER_ID

    key = save(admin, env, init_rows(admin, env, "100")).json()["key"]
    a = appro_of(db, key["appro_seq"])
    c = login_as("pu_drafter")
    _submit_and_complete(client, c, gw, key, a.appro_no)
    ask = lambda cl, **p: cl.post(f"{P}/actions/cancel_confirm", json={"key": key, "params": p})  # noqa: E731
    assert ask(c, reason="x").status_code == 403  # 확정권한(확정취소)이 없으면
    with ctx(), db() as s:  # 구매팀장도 그 프로젝트의 권한이 있어야 문서를 다룬다(seed에 슈퍼 권한이 없다)
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=s.scalars(select(SyUser).where(SyUser.user_id == ENV_WRITER_USER_ID)).one().emp_seq))
    chief = login_as(ENV_WRITER_USER_ID, DEMO_PASSWORD)
    with ctx(), db() as s:  # 발주로 넘어간 행이 있으면 불가
        po = PuPo(po_no="PUPOT0001", doc_kind="PJT", po_date=date(2026, 12, 9), dept_seq=env["dept"], emp_seq=env["emp"],
                  in_out_kind=code("5003", "내수"), cust_seq=env["cust"], cur_code="KRW", biz_unit_seq=env["bu"])
        s.add(po)
        s.flush()
        s.add(PuPoRow(po_seq=po.po_seq, serl=1, item_seq=env["item"], unit_code=env["unit"], due_date=date(2026, 12, 31),
                      orig_due_date=date(2026, 12, 31), po_qty=Decimal(100), delv_progress=code("5006", "미완료"),
                      in_progress=code("5006", "미완료"), from_kind="PUAPPRO", from_seq=key["appro_seq"], from_serl=1))
        po_seq = po.po_seq
    r = ask(chief, reason="수량 변경")
    assert r.status_code == 409 and "발주로 넘어간" in r.json()["message"]
    assert appro_of(db, key["appro_seq"]).is_confirmed
    with ctx(), db() as s:
        s.delete(s.get(PuPoRow, (po_seq, 1)))
        s.flush()
        s.delete(s.get(PuPo, po_seq))
    r = ask(chief, reason="수량 변경")
    assert r.status_code == 200, r.text
    a = appro_of(db, key["appro_seq"])
    assert not a.is_confirmed and a.confirmed_at is None and a.confirmed_by is None and a.appr_status == code("1008", "상신전")
    with ctx(), db() as s:
        link = s.scalars(select(SyApprLink)).one()
        assert link.link_status == code("1009", "확정취소")
        replies = [json.loads(o.payload) for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04").order_by(IfOutbox.outbox_seq))]
        assert [x["reply_kind"] for x in replies] == ["확정성공", "확정취소"] and replies[1]["reason"] == "수량 변경"
    q = query(admin, key)  # 고친 뒤 다시 상신하면 회차가 올라간다
    assert save(admin, env, [{**q["sheets"]["items"]["rows"][0], "_state": "U", "appro_qty": "90"}],
                h={**q["head"], "_state": "U"}).status_code == 200
    assert c.post(f"/api/v1/sy/appr/ApprovalReqPMS/{key['appro_seq']}/submit").json()["result"]["appr_round"] == 2


def test_cancel_confirm_without_approval_link(admin, db, env):  # 결재 연동을 쓰지 않아 저장 때 확정된 품의의 확정취소
    with ctx(), db() as s:
        s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == "ApprovalReqPMS")).one().use_yn = False
    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]
    assert appro_of(db, key["appro_seq"]).is_confirmed
    r = admin.post(f"{P}/actions/cancel_confirm", json={"key": key, "params": {}})
    assert r.status_code == 200, r.text
    a = appro_of(db, key["appro_seq"])
    assert not a.is_confirmed and a.confirmed_by is None
    assert admin.post(f"{P}/actions/cancel_confirm", json={"key": key, "params": {}}).status_code == 409  # 확정되지 않은 품의


def test_confirm_target_seed_and_doc_link(db):  # 확정권한 대상업무 `구매품의`와 문서설정 연결(seed s635)
    with ctx(), db() as s:
        cd = code("1020", "구매품의")
        assert s.get(SyConfirmUse, cd).use_yn is True
        for doc in ("ApprovalReqPMS", "ApprovalReq"):
            assert s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == doc)).one().confirm_target == cd
        assert s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == cd,
                                                      SyConfirmAuth.can_cancel == True)).first()  # noqa: E712


# ---------------------------------------------------------------- 처리 버튼과 권한


def test_default_price_and_stock_actions(admin, db, env):  # 5.5 [기본단가가져오기] 7.5, [현재고조회]
    with ctx(), db() as s:
        s.add(LgStock(biz_unit_seq=env["bu"], wh_seq=env["wh"], item_seq=env["item"], lot_seq=0, pjt_seq=0, unit_seq=0, qty=Decimal(7)))
        s.add(LgStock(biz_unit_seq=env["bu"], wh_seq=env["wh"], item_seq=env["item"], lot_seq=0, pjt_seq=env["pjt"], unit_seq=0,
                      qty=Decimal(3)))
    # 저장된 행은 키(appro_seq, serl), 새 행은 화면 틀이 붙인 _rid로 되짚는다. 응답 patch(규격 2.6절)
    rows = [{"appro_seq": 5, "serl": 1, "item_seq": env["item"], "pu_unit": env["unit"], "appro_qty": "10", "vat_rate": "10"},
            {"_rid": "r9", "item_seq": env["item"] + 9999, "pu_unit": env["unit"], "appro_qty": "10"},
            {"_rid": "r10", "item_seq": env["item"], "pu_unit": env["unit"], "appro_qty": "2", "vat_rate": "10"}]
    r = admin.post(f"{P}/actions/default_price", json={"rows": rows, "head": head(env)}).json()
    got = r["patch"]["sheets"]["items"]
    assert "result" not in r and [(x.get("serl"), x.get("_rid")) for x in got] == [(1, None), (None, "r10")]  # 단가가 없는 행은 그대로
    assert got[0]["appro_seq"] == 5 and got[0]["price"] == "1000" and got[0]["cust_seq"] == env["cust"] and got[0]["amt"] == "10000"
    assert got[0]["cust_cd"] and got[0]["cust_nm"] and got[0]["pu_unit_cd"] and got[1]["amt"] == "2000" and got[1]["vat_amt"] == "200"
    assert "found" not in got[0]
    r = admin.post(f"{P}/actions/current_stock", json={"head": head(env), "rows": [
        {"appro_seq": 5, "serl": 1, "item_seq": env["item"], "wh_seq": None, "pjt_seq": None},
        {"_rid": "r3", "item_seq": env["item"], "wh_seq": None, "pjt_seq": str(env["pjt"])}]}).json()
    assert [(x.get("serl"), x.get("_rid"), x["stock_qty"]) for x in r["patch"]["sheets"]["items"]] == [(1, None, "7"), (None, "r3", "3")]
    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]
    assert query(admin, key)["sheets"]["items"]["rows"][0]["stock_qty"] == "3"  # 프로젝트 행은 프로젝트 재고


def test_bulk_apply_currency_and_rate(admin, db, env):  # 5.5 통화/환율일괄처리 [일괄적용], 7.3 금액
    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]
    q = query(admin, key)
    h, saved = q["head"], q["sheets"]["items"]["rows"][0]
    new_row = {"_state": "A", "_rid": "r7", "item_seq": env["item"], "appro_qty": "1", "price": "50", "vat_rate": "10"}
    # 필수 검사는 액션이 한다: 통화가 없으면, 외화인데 환율이 없으면 422(머리 칸)
    r = admin.post(f"{P}/actions/bulk_apply", json={"head": h, "sheets": {"items": []}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "bulk_cur_code"
    r = admin.post(f"{P}/actions/bulk_apply", json={"head": h | {"bulk_cur_code": "usd"}, "sheets": {"items": []}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "bulk_ex_rate"
    # 저장된 행(화면에서 단가를 고친 값) + 새 행 모두에 통화·환율을 넣고 금액과 머리 금액정보를 다시 계산
    r = admin.post(f"{P}/actions/bulk_apply", json={"head": h | {"bulk_cur_code": "usd", "bulk_ex_rate": "1300.5"}, "sheets": {"items": [
        saved | {"_state": "U", "_rid": "r1", "price": "2"}, new_row]}})
    assert r.status_code == 200, r.text
    p = r.json()["patch"]
    rows = p["sheets"]["items"]
    assert [(x.get("serl"), x["_rid"], x["cur_code"], x["ex_rate"]) for x in rows] == [
        (saved["serl"], "r1", "USD", "1300.5"), (None, "r7", "USD", "1300.5")]
    assert rows[0]["appro_seq"] == key["appro_seq"] and rows[0]["amt"] == "20" and rows[0]["krw_amt"] == 26010
    assert rows[1]["amt"] == "50" and rows[1]["krw_amt"] == 65025
    assert p["head"]["bulk_cur_code"] == "USD" and p["head"]["amt_sum"] == "70" and p["head"]["krw_amt_sum"] == 26010 + 65025
    # 저장은 사용자가 한다: DB는 그대로
    assert query(admin, key)["sheets"]["items"]["rows"][0]["cur_code"] == "KRW"
    # 삭제 표시한 행은 빼고, 원화면 환율 1
    r = admin.post(f"{P}/actions/bulk_apply", json={"head": h | {"bulk_cur_code": "KRW"}, "sheets": {"items": [saved | {"_state": "D"}]}})
    assert r.json()["patch"]["sheets"]["items"] == [] and r.json()["patch"]["head"]["bulk_ex_rate"] == "1"


def test_permissions(make_user, login_as, env, admin):  # 8.1 구매팀 읽고쓰기, 설계·PM 읽기, 협력사 없음
    make_user("pu_b3", ["구매/수입"])
    make_user("pu_pm3", ["프로젝트"])
    make_user("pu_v3", ["협력사"], ext=True)
    assert login_as("pu_b3").get(f"{P}/def").json()["auth"]["can_rw"] is True
    pm = login_as("pu_pm3")
    assert pm.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert save(pm, env, init_rows(admin, env, "1")).status_code == 403
    assert login_as("pu_v3").get(f"{P}/def").status_code == 403


def test_query_without_key(admin, env):
    key = save(admin, env, init_rows(admin, env, "10")).json()["key"]
    assert admin.post(f"{P}/query", json={"cond": {}}).json()["head"]["appro_seq"] == key["appro_seq"]
    assert admin.post(f"{P}/query", json={"cond": {"appro_seq": 99999999}}).json()["head"] is None


def _hist(c, key_val):
    return c.get("/api/v1/sy/change-log", params={"program_id": "FrmWPUPjtAppro", "table": "pu_appro,pu_appro_row", "key": str(key_val)}).json()["rows"]


def test_change_log_records_save_update_delete(admin, db, env):  # 5.5 변경내역 버튼(7.8): 품의 머리·명세의 저장·수정·삭제가 남는다
    key = save(admin, env, init_rows(admin, env, "60")).json()["key"]
    h = _hist(admin, key["appro_seq"])
    assert {(r["table"], r["action"]) for r in h} >= {("pu_appro", "추가"), ("pu_appro_row", "추가")}
    q = query(admin, key)
    row = {**q["sheets"]["items"]["rows"][0], "_state": "U", "appro_qty": "50"}
    assert save(admin, env, [row], h={**q["head"], "_state": "U"}).status_code == 200
    assert any(r["table"] == "pu_appro_row" and r["action"] == "수정" and r["field"] == "appro_qty" and r["changed_by"] for r in _hist(admin, key["appro_seq"]))
    assert admin.post(f"{P}/delete", json={"key": key}).status_code == 200
    assert any(r["table"] == "pu_appro" and r["action"] == "삭제" for r in _hist(admin, key["appro_seq"]))


def test_change_log_needs_project_access(admin, db, env, make_user, login_as):  # 변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1)
    key = save(admin, env, init_rows(admin, env, "100")).json()["key"]
    make_user("pu_ap_cl", ["구매/수입"])
    prm = {"program_id": "FrmWPUPjtAppro", "table": "pu_appro,pu_appro_row", "key": str(key["appro_seq"])}
    assert admin.get("/api/v1/sy/change-log", params=prm).status_code == 200
    assert login_as("pu_ap_cl").get("/api/v1/sy/change-log", params=prm).status_code == 403


def test_appr_submit_and_status_need_project_access(admin, db, env, gw, make_user, login_as):  # 결재상신·결재상태도 문서의 행 프로젝트 전부에 권한이 있어야 한다(8.1)
    key = save(admin, env, init_rows(admin, env, "100")).json()["key"]
    make_user("pu_noauth_ap", ["구매/수입"])
    c = login_as("pu_noauth_ap")  # 구매/수입 그룹이지만 이 프로젝트의 권한은 없다
    for url, method in ((f"/api/v1/sy/appr/ApprovalReqPMS/{key['appro_seq']}/status", "get"),
                        (f"/api/v1/sy/appr/ApprovalReqPMS/{key['appro_seq']}/submit", "post"),
                        ("/api/v1/sy/appr/ApprovalReqPMS/99999999/status", "get")):
        assert getattr(c, method)(url).status_code == 403, url
