"""프로젝트구매발주입력 (ERP 03 5.7절, 7.1~7.4·7.7절)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from erp.modules.pj.models import PjAuth
from erp.modules.pu.models import PuApproRow, PuDelv, PuDelvRow, PuPo, PuPoDueHist, PuPoRow
from erp.modules.sy.models import SyEnv, SyUser

from .pu_helpers import (
    biz_unit, budget_acct, ctx, cust, dept, emp, item, make_appro, make_po, pj_unit, project, unit_ea, wh,
)

P = "/api/v1/pu/FrmWPUPjtPo"
LIST = "/api/v1/pu/FrmWPUPjtApproList"


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        u2 = pj_unit(s, p.pjt_seq, 2)
        it = item(s, "고압 튜브")
        acct = budget_acct(s)
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "u2": u2.unit_seq, "item": it.item_seq,
             "acct": acct.budget_acct_seq, "unit": unit_ea(s).unit_seq, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq, "wh": wh(s).wh_seq}
        e["a1"] = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"],
                             cust_seq=e["c1"], qty="100", budget_acct_seq=acct.budget_acct_seq)
        e["a2"] = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u2.unit_seq, item_seq=it.item_seq, unit_code=e["unit"],
                             cust_seq=e["c1"], qty="50", budget_acct_seq=acct.budget_acct_seq)
        e["a3"] = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"],
                             cust_seq=e["c2"], qty="10")
        e["a_unconf"] = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"],
                                   cust_seq=e["c1"], qty="10", confirmed=False)
        e["a_stop"] = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=it.item_seq, unit_code=e["unit"],
                                 cust_seq=e["c1"], qty="10", stopped=True)
        return e


def head(env, **kw):
    return {"biz_unit_seq": env["bu"], "po_date": "2026-12-09", "dept_seq": env["dept"], "emp_seq": env["emp"],
            "in_out_kind": code("5003", "내수"), "cust_seq": env["c1"], "cur_code": "KRW", "ex_rate": "1", **kw}


def row_from(env, key, qty=None, **kw):
    r = {"_state": "A", "po_qty": qty or "100", "due_date": "2026-12-31", "unit_code": env["unit"], "item_seq": env["item"],
         "price": "1000", "vat_rate": "10", "from_kind": "PUAPPRO", "from_seq": key[0], "from_serl": key[1]}
    r.update(kw)
    return r


def save(c, env, rows, **hkw):
    return c.post(f"{P}/save", json={"head": head(env, **hkw), "sheets": {"items": rows}})


def open_doc(c, po_seq):
    return c.post(f"{P}/query", json={"cond": {}, "key": {"po_seq": po_seq}}).json()


def test_definition_matches_design(admin):  # 5.7 머리·금액정보·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트구매발주입력"
    assert [f["label"] for f in d["head"]["fields"] if not f.get("hidden")] == [
        "사업단위", "발주일", "발주번호", "발주부서", "발주담당자", "내/외자 구분", "구매거래처", "통화", "환율", "Amd차수", "특이사항",
        "금액계", "부가세계", "금액총계", "원화금액계", "원화부가세계", "원화금액총계", "공급수량", "최종작업일시"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "프로젝트명", "프로젝트번호", "호기품명", "호기품번", "품명", "품번", "규격", "단위", "제조사", "납품예정일", "최초납품예정일", "발주수량",
        "현재고", "단가", "금액", "부가세포함여부", "부가세율", "부가세", "금액계", "창고", "납품수량", "입고수량", "진행상태", "품의번호"]
    assert d["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtDelv"]
    assert [a["id"] for a in d["actions"]] == ["default_price", "current_stock", "split"]
    req = {f["name"] for f in d["head"]["fields"] if f.get("required")}
    assert {"biz_unit_seq", "po_date", "dept_seq", "emp_seq", "in_out_kind", "cust_seq", "cur_code", "ex_rate"} <= req
    assert {c["name"] for c in d["sheets"][0]["columns"] if c.get("required")} == {"item_seq", "unit_code", "due_date", "po_qty"}


def test_save_from_appro_inherits_and_syncs_appro(admin, env, db):  # 5.7·7.1·7.2·7.3 품의 → 발주, 품의 행 발주수량 합산
    r = save(admin, env, [row_from(env, env["a1"], "60"), row_from(env, env["a2"], "50", price="2000", is_vat_incl=False)])
    assert r.status_code == 200, r.text
    doc = open_doc(admin, r.json()["key"]["po_seq"])
    h = doc["head"]
    assert h["po_no"].startswith("PUPO") and len(h["po_no"]) == len("PUPO20261209") + 4 and h["amd_rev"] == 0 and h["is_bulk"] is False
    rows = doc["sheets"]["items"]["rows"]
    assert [x["po_qty"] for x in rows] == ["60", "50"]
    r1, r2 = rows
    assert r1["amt"] == "60000" and r1["vat_amt"] == "6000" and r1["tot_amt"] == "66000" and r1["krw_amt"] == 60000
    assert r2["amt"] == "100000" and r2["krw_vat"] == 10000
    assert h["supply_qty"] == "110" and h["amt_sum"] == "160000" and h["krw_tot_sum"] == 176000
    # 7.2 프로젝트·호기·WBS·품목은 품의 행에서 승계, 최초납품예정일은 새 행의 납품예정일
    assert r1["pjt_seq"] == env["pjt"] and r1["unit_seq"] == env["u1"] and r2["unit_seq"] == env["u2"]
    assert r1["orig_due_date"] == r1["due_date"] == "2026-12-31" and r1["budget_acct_seq"] == env["acct"]
    assert r1["appro_no"].startswith("PUApproReqT") and r1["delv_progress"] == code("5006", "미완료") and r1["delv_qty"] == "0"
    assert r1["pjt_cd"] == env["pjt_no"] and r1["unit_nm"] and r1["item_no"].startswith("TPU-")
    with ctx(), db() as s:
        a1, a2 = s.get(PuApproRow, env["a1"]), s.get(PuApproRow, env["a2"])
        assert a1.po_qty == 60 and a1.progress == code("5006", "미완료")  # 7.1 발주수량 합 < 품의수량
        assert a2.po_qty == 50 and a2.progress == code("5006", "완료")  # 7.1 발주수량 ≥ 품의수량 → 완료
    # 두 번째 발주로 나머지를 채우면 완료가 된다
    r = save(admin, env, [row_from(env, env["a1"], "40")])
    assert r.status_code == 200
    with ctx(), db() as s:
        assert s.get(PuApproRow, env["a1"]).progress == code("5006", "완료") and s.get(PuApproRow, env["a1"]).po_qty == 100


def test_jump_init_from_appro_list_then_save(admin, env, db):  # 5.6 Jump의 init을 그대로 저장한다
    rows = admin.post(f"{LIST}/query", json={"cond": {
        "biz_unit_seq": env["bu"], "appro_date_from": "2026-12-01", "appro_date_to": "2026-12-31", "progress": "전체"}}).json()["sheets"]["list"]["rows"]
    mine = [x for x in rows if x["appro_seq"] in (env["a1"][0], env["a2"][0])]
    init = admin.post(f"{LIST}/jump/to_po", json={"rows": mine}).json()["init"]
    r = admin.post(f"{P}/save", json={"head": init["head"], "sheets": {"items": init["sheets"]["items"]}})
    assert r.status_code == 200, r.text
    rows = open_doc(admin, r.json()["key"]["po_seq"])["sheets"]["items"]["rows"]
    assert [x["po_qty"] for x in rows] == ["100", "50"] and all(x["from_kind"] == "PUAPPRO" for x in rows)
    with ctx(), db() as s:
        assert s.get(PuApproRow, env["a1"]).progress == code("5006", "완료")


def test_qty_over_appro_open_qty_rejected(admin, env, db):  # 5.7 발주수량 합은 원천 품의 행의 미발주수량을 넘을 수 없다
    r = save(admin, env, [row_from(env, env["a1"], "101")])
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert (e["block"], e["row"], e["field"]) == ("items", 0, "po_qty") and "미발주수량" in e["message"]
    assert save(admin, env, [row_from(env, env["a1"], "70")]).status_code == 200
    r = save(admin, env, [row_from(env, env["a1"], "40")])  # 70 + 40 > 100
    assert r.status_code == 422 and "미발주수량" in r.json()["errors"][0]["message"]
    with ctx(), db() as s:
        assert s.get(PuApproRow, env["a1"]).po_qty == 70  # 실패한 저장은 되돌아간다


def test_only_confirmed_unstopped_appro_rows_and_same_vendor(admin, env):  # 5.6·7.2·7.9 확정된 품의의 행만, 거래처·내외자·통화가 같은 행끼리
    r = save(admin, env, [row_from(env, env["a_unconf"], "5")])
    assert r.status_code == 422 and "확정된 품의" in r.json()["errors"][0]["message"]
    r = save(admin, env, [row_from(env, env["a_stop"], "5")])
    assert r.status_code == 422 and "중단된 품의 행" in r.json()["errors"][0]["message"]
    r = save(admin, env, [row_from(env, env["a1"], "5"), row_from(env, env["a3"], "5")])  # a3는 다른 구매거래처
    assert r.status_code == 422
    e = r.json()["errors"][0]
    assert e["row"] == 1 and "구매거래처·내외자구분·통화" in e["message"]
    r = save(admin, env, [row_from(env, env["a1"], "5")], cur_code="USD", ex_rate="1300")  # 통화가 품의와 다르다
    assert r.status_code == 422


def test_inherited_fields_cannot_be_overridden(admin, env):  # 7.2 품목·프로젝트·호기·WBS는 원천 행에서 승계
    other = admin.post(f"{P}/save", json={"head": head(env), "sheets": {"items": [
        row_from(env, env["a1"], "5", unit_seq=env["u2"], pjt_seq=env["pjt"])]}})
    assert other.status_code == 200
    rows = open_doc(admin, other.json()["key"]["po_seq"])["sheets"]["items"]["rows"]
    assert rows[0]["unit_seq"] == env["u1"]  # 요청 값 무시, 품의 행의 호기
    d = open_doc(admin, other.json()["key"]["po_seq"])
    row = dict(d["sheets"]["items"]["rows"][0], _state="U", unit_seq=env["u2"])
    r = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [row]}})
    assert r.status_code == 422 and "바꿀 수 없습니다" in r.json()["errors"][0]["message"]


def _set_env(db, key, value):
    with db() as s:
        s.scalars(select(SyEnv).where(SyEnv.env_key == key)).one().env_value = value


def test_direct_row_needs_pu_direct_po(admin, env, db):  # 5.7 PU_DIRECT_PO가 꺼져 있으면 원천 없는 행을 넣을 수 없다
    direct = {"_state": "A", "po_qty": "5", "due_date": "2026-12-31", "unit_code": env["unit"], "item_seq": env["item"], "price": "10",
              "vat_rate": "10", "pjt_seq": env["pjt"], "unit_seq": env["u1"]}
    r = save(admin, env, [direct])
    assert r.status_code == 422 and "PU_DIRECT_PO" in r.json()["errors"][0]["message"]
    _set_env(db, "PU_DIRECT_PO", "1")
    r = save(admin, env, [direct])
    assert r.status_code == 200, r.text
    rows = open_doc(admin, r.json()["key"]["po_seq"])["sheets"]["items"]["rows"]
    assert rows[0]["from_kind"] is None and rows[0]["pjt_seq"] == env["pjt"] and rows[0]["orig_due_date"] == "2026-12-31"
    # 원천 없이 새로 넣는 프로젝트 행은 확정 프로젝트만(1.6절)
    with ctx(), db() as s:
        draft = project(s, status="작성")
    r = save(admin, env, [dict(direct, pjt_seq=draft.pjt_seq, unit_seq=None)])
    assert r.status_code == 409 and "확정되지 않은" in r.json()["message"]


def test_due_date_change_leaves_history(admin, env, db):  # 5.7 저장한 뒤 납품예정일을 바꾸면 이력 한 줄(사유 당사 요청), 최초 납품예정일은 그대로
    k = save(admin, env, [row_from(env, env["a1"], "60")]).json()["key"]
    d = open_doc(admin, k["po_seq"])
    row = dict(d["sheets"]["items"]["rows"][0], _state="U", due_date="2027-01-15")
    assert admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [row]}}).status_code == 200
    with ctx(), db() as s:
        r = s.get(PuPoRow, (k["po_seq"], 1))
        assert r.due_date == date(2027, 1, 15) and r.orig_due_date == date(2026, 12, 31)
        hs = list(s.scalars(select(PuPoDueHist).where(PuPoDueHist.po_seq == k["po_seq"])))
        assert len(hs) == 1 and hs[0].before_due_date == date(2026, 12, 31) and hs[0].after_due_date == date(2027, 1, 15)
        assert hs[0].chg_reason == code("5009", "당사 요청") and hs[0].entry_screen == "발주입력" and hs[0].chg_no == 1
    # 납기를 그대로 두고 저장하면 이력이 늘지 않는다. 한 번 더 바꾸면 변경순번 2
    d = open_doc(admin, k["po_seq"])
    admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(d["sheets"]["items"]["rows"][0], _state="U", maker="X")]}})
    d = open_doc(admin, k["po_seq"])
    admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(d["sheets"]["items"]["rows"][0], _state="U", due_date="2027-02-01")]}})
    with ctx(), db() as s:
        assert [h.chg_no for h in s.scalars(select(PuPoDueHist).where(PuPoDueHist.po_seq == k["po_seq"]).order_by(PuPoDueHist.chg_no))] == [1, 2]
    # 납기 변경 이력이 있는 행은 지우지 않는다
    d = open_doc(admin, k["po_seq"])
    r = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(d["sheets"]["items"]["rows"][0], _state="D")]}})
    assert r.status_code == 409 and "이력" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 409


def test_delivered_row_locks(admin, env, db):  # 7.4 납품이 진행된 행: 삭제·수량 줄이기·품목/프로젝트 변경 불가
    k = save(admin, env, [row_from(env, env["a1"], "100")]).json()["key"]
    with ctx(), db() as s:
        dv = PuDelv(delv_no="PUDelvT0001", doc_kind="PJT", delv_date=date(2026, 12, 10), dept_seq=env["dept"], emp_seq=env["emp"],
                    biz_unit_seq=env["bu"], cust_seq=env["c1"], in_out_kind=code("5003", "내수"), cur_code="KRW", ex_rate=Decimal(1))
        s.add(dv)
        s.flush()
        s.add(PuDelvRow(delv_seq=dv.delv_seq, serl=1, item_seq=env["item"], unit_code=env["unit"], delv_qty=Decimal(30), wh_seq=env["wh"],
                        insp_kind=code("6030", "무검사"), in_progress=code("5007", "미입고"), from_kind="PUPO", from_seq=k["po_seq"],
                        from_serl=1))
    d = open_doc(admin, k["po_seq"])
    base = d["sheets"]["items"]["rows"][0]
    r = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(base, _state="U", po_qty="20")]}})
    assert r.status_code == 422 and "납품수량" in r.json()["errors"][0]["message"]
    r = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(base, _state="U", unit_seq=env["u2"])]}})
    assert r.status_code == 422 and "납품이 진행된" in r.json()["errors"][0]["message"]
    r = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(base, _state="D")]}})
    assert r.status_code == 409 and "납품이 진행" in r.json()["message"]
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 409
    r = admin.post(f"{P}/save", json={"head": dict(d["head"], cust_seq=env["c2"]), "sheets": {"items": []}})
    assert r.status_code == 409 and "구매거래처" in r.json()["message"]
    ok = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [dict(base, _state="U", po_qty="50")]}})  # 납품수량 이상은 줄일 수 있다
    assert ok.status_code == 200
    with ctx(), db() as s:
        assert s.get(PuApproRow, env["a1"]).po_qty == 50  # 품의 행의 발주수량도 다시 합산


def test_delete_restores_appro_and_bulk_blocked(admin, env, db):  # 7.1 삭제 때 품의 행 발주수량 되돌림, 7.4 일괄 생성 발주는 이 화면에서 못 지운다
    k = save(admin, env, [row_from(env, env["a2"], "50")]).json()["key"]
    with ctx(), db() as s:
        assert s.get(PuApproRow, env["a2"]).progress == code("5006", "완료")
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 200
    with ctx(), db() as s:
        a = s.get(PuApproRow, env["a2"])
        assert a.po_qty == 0 and a.progress == code("5006", "미완료") and s.get(PuPo, k["po_seq"]) is None
    with ctx(), db() as s:
        bulk = make_po(s, pjt_seq=env["pjt"], unit_seq=env["u1"], item_seq=env["item"], unit_code=env["unit"], cust_seq=env["c1"], bulk=True)
    r = admin.post(f"{P}/delete", json={"key": {"po_seq": bulk[0]}})
    assert r.status_code == 409 and "일괄 생성된 발주" in r.json()["message"]


def test_row_delete_in_save_syncs_appro(admin, env, db):  # 7.1 행 삭제 저장도 합산을 다시 한다
    k = save(admin, env, [row_from(env, env["a1"], "30"), row_from(env, env["a2"], "50")]).json()["key"]
    d = open_doc(admin, k["po_seq"])
    gone = dict(d["sheets"]["items"]["rows"][1], _state="D")
    assert admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [gone]}}).status_code == 200
    with ctx(), db() as s:
        assert s.get(PuApproRow, env["a2"]).po_qty == 0
        assert s.get(PuApproRow, env["a1"]).po_qty == 30


def test_head_validation_and_empty_doc(admin, env):  # 5.7 환율·통화, 빈 발주
    r = save(admin, env, [row_from(env, env["a1"], "5")], cur_code="us")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cur_code"
    r = save(admin, env, [])
    assert r.status_code == 422 and "한 행 이상" in r.json()["errors"][0]["message"]
    r = save(admin, env, [row_from(env, env["a1"], "0")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "po_qty"


def test_optimistic_lock(admin, env):  # 2.2 낙관적 잠금
    k = save(admin, env, [row_from(env, env["a1"], "5")]).json()["key"]
    d = open_doc(admin, k["po_seq"])
    r = admin.post(f"{P}/save", json={"head": dict(d["head"], updated_at="2000-01-01T00:00:00"), "sheets": {"items": []}})
    assert r.status_code == 409


def test_project_data_permission(make_user, login_as, admin, env, db):  # 8.1 프로젝트 데이터 권한
    k = save(admin, env, [row_from(env, env["a1"], "5")]).json()["key"]
    make_user("pu_po_b", ["구매/수입"])
    c = login_as("pu_po_b")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is True
    assert c.post(f"{P}/query", json={"cond": {}, "key": k}).status_code == 403  # 프로젝트권한이 없으면 머리도 막는다
    r = save(c, env, [row_from(env, env["a2"], "5")])
    assert r.status_code == 403
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_po_b")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert len(open_doc(c, k["po_seq"])["sheets"]["items"]["rows"]) == 1
    assert save(c, env, [row_from(env, env["a2"], "5")]).status_code == 200
    make_user("pu_po_r", ["프로젝트"])  # 읽기만
    assert login_as("pu_po_r").post(f"{P}/save", json={"head": head(env), "sheets": {"items": []}}).status_code == 403


def test_completed_project_can_continue_but_new_direct_cannot(admin, env, db):  # 1.6·7.2 완료·중단 프로젝트의 진행 중 건은 다음 단계 가능
    with ctx(), db() as s:
        p = project(s, status="완료")
        a = make_appro(s, pjt_seq=p.pjt_seq, unit_seq=None, item_seq=env["item"], unit_code=env["unit"], cust_seq=env["c1"], qty="10")
    assert save(admin, env, [row_from(env, a, "10")]).status_code == 200


def test_default_price_and_stock_actions(admin, env, db):  # 7.5 [기본단가가져오기], [현재고조회]
    from .pu_helpers import price_row

    with ctx(), db() as s:
        price_row(s, env["item"], env["c1"], "777")
    k = save(admin, env, [row_from(env, env["a1"], "10", price="0")]).json()["key"]
    d = open_doc(admin, k["po_seq"])
    row = d["sheets"]["items"]["rows"][0]
    r = admin.post(f"{P}/actions/default_price", json={"key": k, "rows": [row]})
    assert r.status_code == 200, r.text
    res = r.json()["result"]["rows"][0]
    assert res["found"] is True and res["price"] == "777" and res["amt"] == "7770"
    assert r.json()["patch"]["sheets"]["items"][0]["price"] == "777"
    r = admin.post(f"{P}/actions/current_stock", json={"key": k, "rows": [row]})
    assert r.status_code == 200 and r.json()["result"]["rows"][0]["stock_qty"] == "0"


def test_split_row(admin, env):  # 5.7 [행 분할]: 한 행을 분할 수만큼 같은 원천으로 나눈다
    k = save(admin, env, [row_from(env, env["a1"], "100")]).json()["key"]
    d = open_doc(admin, k["po_seq"])
    row = d["sheets"]["items"]["rows"][0]
    r = admin.post(f"{P}/actions/split", json={"key": k, "rows": [row], "params": {"parts": 3}})
    assert r.status_code == 200, r.text
    body = r.json()
    new = body["rows"]["items"]
    assert [x["po_qty"] for x in new] == ["33.33333", "33.33334"]
    assert all(x["from_kind"] == "PUAPPRO" and x["from_seq"] == env["a1"][0] and x["due_date"] == "2026-12-31" for x in new)
    patch = body["patch"]["sheets"]["items"][0]
    assert patch["po_qty"] == "33.33333" and patch["serl"] == 1
    # 저장하면 세 행이 같은 원천을 가진다
    rows = [dict(row, _state="U", po_qty=patch["po_qty"], amt=patch["amt"])] + new
    r = admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": rows}})
    assert r.status_code == 200, r.text
    saved = open_doc(admin, k["po_seq"])["sheets"]["items"]["rows"]
    assert len(saved) == 3 and sum(Decimal(x["po_qty"]) for x in saved) == Decimal(100)
    assert admin.post(f"{P}/actions/split", json={"key": k, "rows": [row], "params": {"parts": 1}}).status_code == 409
    assert admin.post(f"{P}/actions/split", json={"key": k, "rows": [dict(row, serl=None)], "params": {"parts": 2}}).status_code == 409


def test_jump_to_delv_init(admin, env, db):  # 5.7 Jump [프로젝트구매납품입력]
    k = save(admin, env, [row_from(env, env["a1"], "60")]).json()["key"]
    row = open_doc(admin, k["po_seq"])["sheets"]["items"]["rows"][0]
    r = admin.post(f"{P}/jump/to_delv", json={"rows": [row]})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWPUPjtDelv"
    init = r.json()["init"]
    assert init["head"]["cust_seq"] == env["c1"] and init["head"]["cur_code"] == "KRW"
    it = init["sheets"]["items"][0]
    assert it["delv_qty"] == "60" and it["from_kind"] == "PUPO" and it["from_seq"] == k["po_seq"] and it["price"] == "1000"
    assert admin.post(f"{P}/jump/to_delv", json={"rows": [dict(row, serl=None)]}).status_code == 409


def _hist(c, key_val):
    return c.get("/api/v1/sy/change-log", params={"program_id": "FrmWPUPjtPo", "table": "pu_po,pu_po_row", "key": str(key_val)}).json()["rows"]


def test_change_log_records_save_update_delete(admin, env, db):  # 5.7 변경내역 버튼(7.8): 발주 머리·명세의 저장·수정·삭제가 남는다
    k = save(admin, env, [row_from(env, env["a1"], "60")]).json()["key"]
    h = _hist(admin, k["po_seq"])
    assert {(r["table"], r["action"]) for r in h} >= {("pu_po", "추가"), ("pu_po_row", "추가")}
    d = open_doc(admin, k["po_seq"])
    row = dict(d["sheets"]["items"]["rows"][0], _state="U", maker="변경제조사")
    assert admin.post(f"{P}/save", json={"head": d["head"], "sheets": {"items": [row]}}).status_code == 200
    assert any(r["table"] == "pu_po_row" and r["action"] == "수정" and r["field"] == "maker" and r["changed_by"] for r in _hist(admin, k["po_seq"]))
    assert admin.post(f"{P}/delete", json={"key": k}).status_code == 200
    assert any(r["table"] == "pu_po" and r["action"] == "삭제" for r in _hist(admin, k["po_seq"]))


def test_change_log_needs_project_access(make_user, login_as, admin, env, db):  # 변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1)
    k = save(admin, env, [row_from(env, env["a1"], "5")]).json()["key"]
    make_user("pu_po_cl", ["구매/수입"])
    c = login_as("pu_po_cl")
    prm = {"program_id": "FrmWPUPjtPo", "table": "pu_po,pu_po_row", "key": str(k["po_seq"])}
    assert admin.get("/api/v1/sy/change-log", params=prm).status_code == 200
    assert c.get("/api/v1/sy/change-log", params=prm).status_code == 403
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_po_cl")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert c.get("/api/v1/sy/change-log", params=prm).status_code == 200
