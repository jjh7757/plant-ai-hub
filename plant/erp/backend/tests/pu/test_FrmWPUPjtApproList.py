"""프로젝트구매품의품목조회 (ERP 03 5.6절, 7.1·7.2절)."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.pj.models import PjAuth
from erp.modules.pu.models import PuAppro, PuApproRow, PuPo, PuPoDueHist, PuPoRow
from erp.modules.sy.models import SyUser

from .pu_helpers import biz_unit, budget_acct, cust, ctx, dept, emp, item, pj_unit, project, unit_ea

P = "/api/v1/pu/FrmWPUPjtApproList"


def _appro(s, env, *, no, cust_seq, cur="KRW", qty="100", confirmed=True, price="1000", in_out="내수", item_seq=None, pjt_seq=None,
           serl_rows=1):
    a = PuAppro(appro_no=no, doc_kind="PJT", appro_date=date(2026, 12, 9), dept_seq=env["dept"], emp_seq=env["emp"],
                biz_unit_seq=env["bu"], is_confirmed=confirmed, appr_status=code("1008", "결재완료" if confirmed else "상신전"))
    s.add(a)
    s.flush()
    for n in range(1, serl_rows + 1):
        amt = Decimal(qty) * Decimal(price)
        s.add(PuApproRow(appro_seq=a.appro_seq, serl=n, pjt_seq=pjt_seq or env["pjt"], unit_seq=env["u1"],
                         item_seq=item_seq or env["item"], pu_unit=env["unit"], in_out_kind=code("5003", in_out), cust_seq=cust_seq,
                         due_req_date=date(2026, 12, 31), appro_qty=Decimal(qty), cur_code=cur, ex_rate=Decimal(1),
                         price=Decimal(price), amt=amt, vat_amt=amt / 10, tot_amt=amt * Decimal("1.1"), krw_amt=int(amt),
                         krw_vat=int(amt / 10), vat_rate=Decimal(10), po_qty=Decimal(0), progress=code("5006", "미완료"),
                         budget_acct_seq=env["acct"], wh_seq=None))
    s.flush()
    return a.appro_seq


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        it = item(s, "고압 튜브")
        acct = budget_acct(s)
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "u1": u1.unit_seq, "item": it.item_seq,
             "acct": acct.budget_acct_seq, "unit": unit_ea(s).unit_seq, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": biz_unit(s).biz_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq}
        e["a1"] = _appro(s, e, no="PUApproReqT0001", cust_seq=e["c1"])
        e["a2"] = _appro(s, e, no="PUApproReqT0002", cust_seq=e["c1"], qty="50")
        e["a3"] = _appro(s, e, no="PUApproReqT0003", cust_seq=e["c2"], qty="10")
        e["a4"] = _appro(s, e, no="PUApproReqT0004", cust_seq=e["c1"], qty="10", cur="USD")
        e["a5"] = _appro(s, e, no="PUApproReqT0005", cust_seq=e["c1"], qty="10", confirmed=False)
        return e


def q(c, env, **cond):
    base = {"biz_unit_seq": env["bu"], "appro_date_from": "2026-12-01", "appro_date_to": "2026-12-31", "appro_no": "PUApproReqT"}
    r = c.post(f"{P}/query", json={"cond": {**base, **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["list"]


def key(env, n):
    return {"appro_seq": env[f"a{n}"], "serl": 1}


def test_definition_matches_design(admin):  # 5.6 조회조건·시트 항목, 버튼, Jump
    d = admin.get(f"{P}/def").json()["def"]
    assert [f["label"] for f in d["cond"]] == [
        "사업단위", "품의일(부터)", "품의일(까지)", "품의번호", "품의부서", "품의담당자", "구매거래처", "요청납기일", "내외자구분", "진행상태",
        "품목자산분류", "품명", "품번", "구매요청번호", "프로젝트명", "프로젝트번호", "호기"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "중단", "품의번호", "품의일", "구매거래처", "프로젝트명", "프로젝트번호", "호기품명", "품명", "품번", "규격", "품의수량", "발주수량",
        "미발주수량", "통화", "단가", "품의금액", "부가세", "금액계", "납기", "진행상태"]
    assert d["buttons"] == ["query", "save"]
    assert [j["target"] for j in d["jumps"]] == ["FrmWPUPjtPo"]
    assert [a["id"] for a in d["actions"]] == ["bulk_po", "delete_po"]
    assert {f["name"]: f.get("default") for f in d["cond"]}["progress"] == "미완료"


def test_query_rows_and_total(admin, env):
    out = q(admin, env)
    assert [r["appro_no"] for r in out["rows"]] == [f"PUApproReqT000{n}" for n in range(1, 6)]
    r1 = out["rows"][0]
    assert r1["appro_qty"] == "100" and r1["po_qty"] == "0" and r1["unpo_qty"] == "100" and r1["amt"] == "100000"
    assert r1["pjt_cd"] == env["pjt_no"] and r1["pjt_nm"] == env["pjt_name"] and r1["cust_nm"] and r1["progress_nm"] == "미완료"
    assert r1["item_no"].startswith("TPU-") and r1["spec"] == "규격X" and r1["unit_nm"] == "1호기" and r1["is_confirmed"] is True
    assert out["total"]["appro_qty"] == "180" and out["total"]["unpo_qty"] == "180"


def test_filters(admin, env, db):
    assert [r["appro_no"] for r in q(admin, env, cust_seq=env["c2"])["rows"]] == ["PUApproReqT0003"]
    assert len(q(admin, env, pjt_no=env["pjt_no"])["rows"]) == 5 and q(admin, env, pjt_no="NOPE")["rows"] == []
    assert len(q(admin, env, item_no="TPU-")["rows"]) == 5
    assert q(admin, env, appro_date_from="2026-12-10")["rows"] == []
    assert len(q(admin, env, unit_seq=env["u1"])["rows"]) == 5
    assert len(q(admin, env, due_req_date="2026-12-31")["rows"]) == 5
    with ctx(), db() as s:
        r = s.get(PuApproRow, (env["a1"], 1))
        r.po_qty, r.progress = Decimal(100), code("5006", "완료")
        s.get(PuApproRow, (env["a2"], 1)).is_stopped = True
    assert [x["appro_no"] for x in q(admin, env, progress="완료")["rows"]] == ["PUApproReqT0001"]
    assert [x["appro_no"] for x in q(admin, env, progress="중단")["rows"]] == ["PUApproReqT0002"]
    assert len(q(admin, env, progress="미완료")["rows"]) == 3 and len(q(admin, env, progress="전체")["rows"]) == 5


def test_stop_check_save(admin, env, db):  # 5.6 저장(중단 체크 저장)
    row = [r for r in q(admin, env)["rows"] if r["appro_no"] == "PUApproReqT0002"][0]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**row, "_state": "U", "is_stopped": True}]}})
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        x = s.get(PuApproRow, (env["a2"], 1))
        assert x.is_stopped and x.stopped_at and x.stopped_by is not None
    stopped = q(admin, env, progress="중단")["rows"][0]
    assert stopped["is_stopped"] is True
    r = admin.post(f"{P}/jump/to_po", json={"rows": [stopped]})  # 중단한 행은 발주로 넘길 수 없다
    assert r.status_code == 409 and "중단" in r.json()["message"]
    with ctx(), db() as s:
        x = s.get(PuApproRow, (env["a2"], 1))
        x.is_stopped, x.po_qty = False, Decimal(50)
    done = q(admin, env, progress="전체")["rows"][1]
    r = admin.post(f"{P}/save", json={"head": None, "sheets": {"list": [{**done, "_state": "U", "is_stopped": True}]}})
    assert r.status_code == 422 and "발주가 끝난" in r.json()["errors"][0]["message"]


def test_jump_to_po_same_vendor_inout_currency(admin, env):  # 5.6 같은 거래처·내외자구분·통화끼리만, 확정된 품의의 미완료 행만
    rows = q(admin, env)["rows"]
    pick = lambda *ns: [r for r in rows if r["appro_no"] in [f"PUApproReqT000{n}" for n in ns]]  # noqa: E731
    r = admin.post(f"{P}/jump/to_po", json={"rows": pick(1, 2)})
    assert r.status_code == 200, r.text
    assert r.json()["program_id"] == "FrmWPUPjtPo"
    init = r.json()["init"]
    assert [x["po_qty"] for x in init["sheets"]["items"]] == ["100", "50"]
    assert all(x["from_kind"] == "PUAPPRO" for x in init["sheets"]["items"])
    assert init["head"]["cust_seq"] == env["c1"] and init["head"]["cur_code"] == "KRW" and init["head"]["amd_rev"] == 0
    assert init["sheets"]["items"][0]["due_date"] == "2026-12-31" and init["sheets"]["items"][0]["amt"] == "100000"
    for bad in ((1, 3), (1, 4)):  # 거래처가 다르거나 통화가 다르면 넘기지 않는다
        r = admin.post(f"{P}/jump/to_po", json={"rows": pick(*bad)})
        assert r.status_code == 409 and "같은 행끼리만" in r.json()["message"]
    r = admin.post(f"{P}/jump/to_po", json={"rows": pick(5)})  # 확정되지 않은 품의
    assert r.status_code == 409 and "확정된 품의" in r.json()["message"]
    assert admin.post(f"{P}/jump/to_po", json={"rows": []}).status_code == 404


def test_bulk_po_groups_by_vendor_inout_currency(admin, env, db):  # 5.6 [프로젝트구매발주일괄생성]
    rows = [r for r in q(admin, env)["rows"] if r["appro_no"] in ("PUApproReqT0001", "PUApproReqT0002", "PUApproReqT0003", "PUApproReqT0004")]
    r = admin.post(f"{P}/actions/bulk_po", json={"rows": rows})
    assert r.status_code == 200, r.text
    nos = r.json()["result"]["po_nos"]
    assert len(nos) == 3 and all(n.startswith("PUPO") for n in nos)
    with ctx(), db() as s:
        pos = {p.po_no: p for p in s.scalars(select(PuPo).where(PuPo.po_no.in_(nos)))}
        main = [p for p in pos.values() if p.cust_seq == env["c1"] and p.cur_code == "KRW"][0]
        assert main.is_bulk and main.po_date == date(2026, 12, 9) and main.amd_rev == 0 and main.doc_kind == "PJT"
        prs = list(s.scalars(select(PuPoRow).where(PuPoRow.po_seq == main.po_seq).order_by(PuPoRow.serl)))
        assert [x.po_qty for x in prs] == [Decimal(100), Decimal(50)]
        assert all(x.due_date == date(2026, 12, 31) == x.orig_due_date and x.from_kind == "PUAPPRO" for x in prs)
        assert all(x.delv_progress == code("5006", "미완료") for x in prs)
        assert main.supply_qty == 150 and main.krw_amt_sum == 150000 and main.krw_vat_sum == 15000 and main.krw_tot_sum == 165000
        assert prs[0].amt == 100000 and prs[0].vat_amt == 10000 and prs[0].krw_amt == 100000
        a1 = s.get(PuApproRow, (env["a1"], 1))
        assert a1.po_qty == 100 and a1.progress == code("5006", "완료")
    # 발주가 끝난 행은 다시 넘어가지 않는다(미완료만)
    again = q(admin, env, progress="전체")["rows"]
    r = admin.post(f"{P}/actions/bulk_po", json={"rows": [x for x in again if x["appro_no"] == "PUApproReqT0001"]})
    assert r.status_code == 409 and "잔량" in r.json()["message"]
    assert len(q(admin, env)["rows"]) == 1  # 미완료는 확정 안 된 5번뿐


def test_delete_bulk_po(admin, env, db):  # 5.6 [프로젝트구매발주삭제]: 일괄 생성된 발주만, 납품이 진행되면 불가
    rows = [r for r in q(admin, env)["rows"] if r["appro_no"] in ("PUApproReqT0001", "PUApproReqT0002")]
    po_no = admin.post(f"{P}/actions/bulk_po", json={"rows": rows}).json()["result"]["po_nos"][0]
    all_rows = [r for r in q(admin, env, progress="전체")["rows"] if r["appro_no"] in ("PUApproReqT0001", "PUApproReqT0002")]
    with ctx(), db() as s:
        po = s.scalars(select(PuPo).where(PuPo.po_no == po_no)).one()
        pr = s.get(PuPoRow, (po.po_seq, 1))
        pr.delv_qty = Decimal(10)
    r = admin.post(f"{P}/actions/delete_po", json={"rows": all_rows})
    assert r.status_code == 409 and "납품이 진행" in r.json()["message"]
    with ctx(), db() as s:
        pr = s.get(PuPoRow, (po.po_seq, 1))
        pr.delv_qty = Decimal(0)
        s.flush()
        s.add(PuPoDueHist(po_seq=po.po_seq, po_serl=1, chg_no=1, before_due_date=date(2026, 12, 31), after_due_date=date(2027, 1, 5),
                          chg_reason=code("5009", "사양 변경"), entry_screen="납기정보등록", biz_unit_seq=env["bu"]))
    r = admin.post(f"{P}/actions/delete_po", json={"rows": all_rows})
    assert r.status_code == 409 and "납기 변경 이력" in r.json()["message"]
    with ctx(), db() as s:
        s.delete(s.scalars(select(PuPoDueHist)).first())
    r = admin.post(f"{P}/actions/delete_po", json={"rows": all_rows})
    assert r.status_code == 200, r.text
    with ctx(), db() as s:
        assert s.scalars(select(PuPo).where(PuPo.po_no == po_no)).first() is None
        a1 = s.get(PuApproRow, (env["a1"], 1))
        assert a1.po_qty == 0 and a1.progress == code("5006", "미완료")  # 발주수량을 되돌린다
    assert admin.post(f"{P}/actions/delete_po", json={"rows": all_rows}).status_code == 409  # 지울 발주가 없다


def test_non_bulk_po_not_deleted_here(admin, env, db):  # 5.6 일괄 생성이 아닌 발주는 발주입력에서 지운다
    rows = [r for r in q(admin, env)["rows"] if r["appro_no"] == "PUApproReqT0001"]
    po_no = admin.post(f"{P}/actions/bulk_po", json={"rows": rows}).json()["result"]["po_nos"][0]
    with ctx(), db() as s:
        s.scalars(select(PuPo).where(PuPo.po_no == po_no)).one().is_bulk = False
    r = admin.post(f"{P}/actions/delete_po", json={"rows": q(admin, env, progress="전체")["rows"][:1]})
    assert r.status_code == 409 and "일괄 생성된 발주가 아니라" in r.json()["message"]


def test_project_data_permission(make_user, login_as, admin, env, db):  # 8.1
    make_user("pu_pm6", ["프로젝트"])
    c = login_as("pu_pm6")
    assert q(c, env)["rows"] == []
    with ctx(), db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "pu_pm6")).one()
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=u.emp_seq))
    assert len(q(c, env)["rows"]) == 5
    assert c.post(f"{P}/actions/bulk_po", json={"rows": q(c, env)["rows"][:1]}).status_code == 403  # 읽기만


def test_buyer_can_bulk_po_but_needs_project_permission(make_user, login_as, env):
    make_user("pu_b7", ["구매/수입"])
    c = login_as("pu_b7")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is True
    rows = [r for r in q(c, env)["rows"] if r["appro_no"] == "PUApproReqT0001"]
    assert rows == []  # 프로젝트권한도 슈퍼 권한도 없으면 그 프로젝트의 행이 보이지 않는다
    r = c.post(f"{P}/actions/bulk_po", json={"rows": [{"appro_seq": env["a1"], "serl": 1}]})
    assert r.status_code == 403
