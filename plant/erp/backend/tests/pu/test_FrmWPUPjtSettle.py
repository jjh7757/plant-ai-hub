"""프로젝트구매입고정산처리 (ERP 03 5.15절, 7.4·7.11절)."""

from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services as ac_services
from erp.modules.ac.models import AcBizClose, AcSlip
from erp.modules.da.models import DaBizUnit, DaItem
from erp.modules.pj.models import PjClose, PjSuperAuth
from erp.modules.pu.models import PuIn, PuInRow, PuSettle, PuSettleRow
from erp.modules.sy.models import SyUser

from tests.ac.slipfix import journal, rows_of

from .pu_helpers import biz_unit, ctx, cust, delv_head, delv_row, dept, emp, make_po, pj_unit, project, set_env, unit_ea, wh

P = "/api/v1/pu/FrmWPUPjtSettle"
D = "/api/v1/pu/FrmWPUPjtDelv"
IN = "/api/v1/pu/FrmWPUPjtIn"
COND = {"in_date_from": "2026-12-01", "in_date_to": "2026-12-31"}


@pytest.fixture()
def env(db):
    with ctx(), db() as s:
        p = project(s)
        u1 = pj_unit(s, p.pjt_seq, 1)
        unit = unit_ea(s).unit_seq
        # 분개의 재고자산 계정은 품목 → 품목자산분류의 처리계정이라 시연 seed의 표준 자재를 쓴다
        tube = s.scalars(select(DaItem).where(DaItem.item_no == "TB-SA210A1-508")).one()
        plate = s.scalars(select(DaItem).where(DaItem.item_no == "PL-SA516G70-25")).one()
        bu = biz_unit(s)
        e = {"pjt": p.pjt_seq, "pjt_no": p.pjt_no, "u1": u1.unit_seq, "unit": unit, "dept": dept(s).dept_seq, "emp": emp(s).emp_seq,
             "bu": bu.biz_unit_seq, "acc_unit": bu.acc_unit_seq, "c1": cust(s, 0).cust_seq, "c2": cust(s, 1).cust_seq, "wh": wh(s).wh_seq,
             "tube": tube.item_seq, "plate": plate.item_seq}
        for n in range(1, 4):
            e[f"po_t{n}"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=tube.item_seq, unit_code=unit, cust_seq=e["c1"], qty="1000")
        e["po_p1"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=plate.item_seq, unit_code=unit, cust_seq=e["c1"], qty="1000")
        e["po_c2"] = make_po(s, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=tube.item_seq, unit_code=unit, cust_seq=e["c2"], qty="1000")
        e["ev"] = code("3007", "전자세금계산서(일반과세)")
        return e


def deliver(c, env, keys, qtys, price="1000", **hkw):
    """납품을 저장하면 무검사 자동입고가 입고 문서 하나를 만든다. (in_seq, [행 번호]) 를 돌려준다."""
    rows = [delv_row(env, env[k], q, price=price, insp_kind=code("6030", "무검사")) for k, q in zip(keys, qtys)]  # 시연 자재는 수입검사 대상이라 무검사로 바꿔 자동입고시킨다
    r = c.post(f"{D}/save", json={"head": delv_head(env, **hkw), "sheets": {"items": rows}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["delv_seq"]


def in_of(db, delv_seq):
    with ctx(), db() as s:
        rows = list(s.scalars(select(PuInRow).where(PuInRow.delv_seq == delv_seq).order_by(PuInRow.in_seq, PuInRow.serl)))
        return [(r.in_seq, r.serl) for r in rows]


def head(env, **kw):
    return {"acc_date": "2026-12-15", "tax_inv_date": "2026-12-12", "evid_code": env["ev"], "settle_unit": code("5014", "건별"), **kw}


def query(c, env, **cond):
    r = c.post(f"{P}/query", json={"cond": {"biz_unit_seq": env["bu"], **COND, **cond}})
    assert r.status_code == 200, r.text
    return r.json()


def sel(keys):
    return [{"in_seq": a, "serl": b} for a, b in keys]


def settle(c, env, keys, h=None, sheets=None):
    return c.post(f"{P}/actions/settle", json={"rows": sel(keys), "head": h or head(env), "sheets": sheets or {}})


def post_slip(c, settle_seq):
    key = {"origin_kind": "PUSETTLE", "origin_seq": settle_seq}
    q = c.post("/api/v1/ac/FrmWACSlipAuto/query", json={"cond": {}, "key": key})
    assert q.status_code == 200, q.text
    r = c.post("/api/v1/ac/FrmWACSlipAuto/save", json={"head": q.json()["head"], "sheets": {}})
    assert r.status_code == 200, r.text
    return r.json()["key"]["slip_seq"]


def settle_of(db, settle_seq):
    with ctx(), db() as s:
        st = s.get(PuSettle, settle_seq)
        return {"slip_seq": st.slip_seq, "slip_no": st.slip_no, "canceled": st.is_canceled, "krw": (st.krw_amt_sum, st.krw_vat_sum),
                "unit": st.settle_unit, "cust": st.cust_seq}


def in_status(db, key):
    with ctx(), db() as s:
        r = s.get(PuInRow, key)
        return (r.settle_status, r.settle_seq, r.settle_serl)


def test_definition_matches_design(admin):  # 5.15 조회조건·전표정보·시트 항목, Action
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "프로젝트구매입고정산처리" and d["buttons"] == ["query"]
    assert [f["label"] for f in d["cond"]] == [
        "사업단위", "입고일(부터)", "입고일(까지)", "입고번호", "입고부서", "입고담당자", "구매거래처", "전표처리여부", "구매담당자", "내외자구분", "제조사",
        "프로젝트명", "프로젝트번호"]
    assert next(f for f in d["cond"] if f["name"] == "settle_state")["default"] == "미처리"
    assert [f["label"] for f in d["head"]["fields"]] == [
        "회계일", "세금계산서일", "증빙", "지급예정일", "출납방법", "정산단위", "원화금액 합계", "원화부가세계", "적요"]
    assert {f["name"] for f in d["head"]["fields"] if f.get("required")} == {"acc_date", "tax_inv_date", "evid_code", "settle_unit"}
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "입고일", "입고번호", "구매거래처", "프로젝트", "프로젝트번호", "호기품명", "품명", "품번", "규격", "내외자구분", "통화", "환율", "입고단가", "입고수량",
        "입고금액", "부가세", "금액계", "세금계산서일", "전표번호"]
    assert d["sheets"][0]["total_row"] is True
    assert [a["label"] for a in d["actions"]] == ["분개전표처리", "정산취소"]
    assert d["actions"][0]["send"] == ["head", "sheets"] and all(a["scope"] == "rows" for a in d["actions"])


def test_query_unsettled_total_and_filters(admin, env, db):  # 5.15 전표처리여부 기본 미처리, 첫 행 합계, 원화 합계
    d1 = deliver(admin, env, ["po_t1", "po_p1"], ["10", "20"])
    d2 = deliver(admin, env, ["po_c2"], ["5"], cust_seq=env["c2"])
    res = query(admin, env, pjt_no=env["pjt_no"])
    rows = res["sheets"]["list"]["rows"]
    assert len(rows) == 3 and {r["settle_status_nm"] for r in rows} == {"미정산"}
    assert Decimal(res["sheets"]["list"]["total"]["in_qty"]) == 35 and Decimal(res["sheets"]["list"]["total"]["in_amt"]) == 35_000
    assert res["head"]["krw_amt_sum"] == 35_000 and res["head"]["krw_vat_sum"] == 3_500 and res["head"]["settle_unit_nm"] == "건별"
    r0 = next(r for r in rows if r["cust_seq"] == env["c1"])
    assert r0["in_no"].startswith("PUIn") and r0["pjt_cd"] == env["pjt_no"] and r0["slip_no"] is None and r0["cur_code"] == "KRW"
    assert [r["cust_seq"] for r in query(admin, env, pjt_no=env["pjt_no"], cust_seq=env["c2"])["sheets"]["list"]["rows"]] == [env["c2"]]
    assert query(admin, env, pjt_no=env["pjt_no"], settle_state="처리")["sheets"]["list"]["rows"] == []
    assert query(admin, env, pjt_no="없는번호")["sheets"]["list"]["rows"] == []
    assert query(admin, env, in_date_from="2026-11-01", in_date_to="2026-11-30", pjt_no=env["pjt_no"])["sheets"]["list"]["rows"] == []
    assert d1 and d2


def test_settle_per_doc_creates_settle_and_opens_slip_window(admin, env, db):  # 5.15 [분개전표처리] → pu_settle + 전표 창, 저장하면 정산·전표번호
    delv_seq = deliver(admin, env, ["po_t1", "po_p1"], ["10", "20"], price="1000")
    keys = in_of(db, delv_seq)
    res = settle(admin, env, keys)
    assert res.status_code == 200, res.text
    body = res.json()
    seq = body["result"]["settle_seq"]
    assert body["open"] == {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": "PUSETTLE", "origin_seq": seq}}
    with ctx(), db() as s:
        st = s.get(PuSettle, seq)
        assert st.settle_no.startswith("PUSettle") and st.acc_date.isoformat() == "2026-12-15" and st.tax_inv_date.isoformat() == "2026-12-12"
        assert (st.cust_seq, st.evid_code, st.settle_unit, st.is_canceled, st.slip_seq) == (env["c1"], env["ev"], code("5014", "건별"), False, None)
        assert (st.krw_amt_sum, st.krw_vat_sum) == (30_000, 3_000) and st.biz_unit_seq == env["bu"]
        srows = list(s.scalars(select(PuSettleRow).where(PuSettleRow.settle_seq == seq).order_by(PuSettleRow.serl)))
        assert [(x.from_kind, x.from_seq, x.from_serl, x.qty, x.krw_amt, x.krw_vat, x.pjt_seq, x.unit_seq, x.tax_inv_date.isoformat())
                for x in srows] == [("PUIN", keys[0][0], keys[0][1], 10, 10_000, 1_000, env["pjt"], env["u1"], "2026-12-12"),
                                    ("PUIN", keys[1][0], keys[1][1], 20, 20_000, 2_000, env["pjt"], env["u1"], "2026-12-12")]
    assert in_status(db, keys[0]) == (code("5008", "미정산"), seq, 1) and in_status(db, keys[1])[1:] == (seq, 2)  # 처리 중: 아직 정산이 아니다
    # 처리 중인 입고 행은 입고입력에서 고칠 수 없다(7.4)
    doc = admin.post(f"{IN}/query", json={"cond": {}, "key": {"in_seq": keys[0][0]}}).json()
    row = {**doc["sheets"]["items"]["rows"][0], "_state": "U", "in_price": "5"}
    assert admin.post(f"{IN}/save", json={"head": doc["head"], "sheets": {"items": [row]}}).status_code == 409
    # 전표 창 저장 → 정산에 전표번호, 입고 행 정산 (7.11 분개: 차 재고자산·부가세대급금 / 대 외상매입금)
    slip_seq = post_slip(admin, seq)
    got = settle_of(db, seq)
    assert got["slip_seq"] == slip_seq and got["slip_no"]
    assert in_status(db, keys[0])[0] == code("5008", "정산") and in_status(db, keys[1])[0] == code("5008", "정산")
    with ctx(), db() as s:
        j = journal(s, slip_seq)
        assert [(a, dr, cr) for a, dr, cr, _ in j] == [("15300", 10_000, 0), ("15300", 20_000, 0), ("13500", 3_000, 0), ("25100", 0, 33_000)] or \
            sorted(a for a, *_ in j) == ["13500", "15300", "15300", "25100"]
        assert sum(dr for _, dr, _, _ in j) == sum(cr for _, _, cr, _ in j) == 33_000
        slip = s.get(AcSlip, slip_seq)
        assert (slip.origin_kind, slip.origin_seq, slip.acct_date.isoformat()) == ("PUSETTLE", seq, "2026-12-15")
        assert {x.cust_seq for x in rows_of(s, slip_seq)} == {env["c1"]} and {x.origin_serl for x in rows_of(s, slip_seq)} >= {1, 2}
    after = query(admin, env, pjt_no=env["pjt_no"], settle_state="처리")["sheets"]["list"]["rows"]  # 처리 목록에 전표번호
    assert {r["slip_no"] for r in after} == {got["slip_no"]} and query(admin, env, pjt_no=env["pjt_no"])["sheets"]["list"]["rows"] == []


def test_per_vendor_unit_groups_docs_and_first_group_only(admin, env, db):  # 5.15 정산단위: 구매처별은 거래처, 건별은 입고 건. 한 번에 전표 한 장
    d1 = deliver(admin, env, ["po_t1"], ["10"])
    d2 = deliver(admin, env, ["po_t2"], ["20"])
    d3 = deliver(admin, env, ["po_c2"], ["5"], cust_seq=env["c2"])
    k1, k2, k3 = in_of(db, d1)[0], in_of(db, d2)[0], in_of(db, d3)[0]
    res = settle(admin, env, [k1, k2, k3], head(env, settle_unit=code("5014", "구매처별")))
    assert res.status_code == 200, res.text
    seq = res.json()["result"]["settle_seq"]
    assert "나머지 1개 묶음" in res.json()["message"]
    got = settle_of(db, seq)
    assert got["cust"] == env["c1"] and got["krw"] == (30_000, 3_000) and got["unit"] == code("5014", "구매처별")
    assert in_status(db, k1)[1] == seq and in_status(db, k2)[1] == seq and in_status(db, k3)[1] is None  # 다른 거래처는 그대로
    post_slip(admin, seq)
    assert in_status(db, k1)[0] == code("5008", "정산")
    res2 = settle(admin, env, [k3], head(env, settle_unit=code("5014", "건별")))  # 남은 묶음은 다시 누른다
    assert res2.status_code == 200 and "나머지" not in res2.json()["message"]
    # 건별: 서로 다른 입고 건은 묶지 않는다
    d4 = deliver(admin, env, ["po_t3"], ["7"])
    d5 = deliver(admin, env, ["po_p1"], ["8"])
    k4, k5 = in_of(db, d4)[0], in_of(db, d5)[0]
    res3 = settle(admin, env, [k4, k5], head(env))
    assert res3.status_code == 200 and "나머지 1개 묶음" in res3.json()["message"]
    assert in_status(db, k4)[1] is not None and in_status(db, k5)[1] is None


def test_redo_discards_unposted_settle(admin, env, db):  # 전표를 저장하지 않고 창을 닫은 처리 중 정산은 다시 누르면 지우고 새로 만든다
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    s1 = settle(admin, env, keys, head(env, summary="처음")).json()["result"]["settle_seq"]
    s2 = settle(admin, env, keys, head(env, summary="다시")).json()["result"]["settle_seq"]
    with ctx(), db() as s:
        mine = list(s.scalars(select(PuSettle).where(PuSettle.settle_seq.in_([s1, s2]))))
        assert [x.summary for x in mine] == ["다시"]  # 옛 정산은 지워지고 하나만 남는다(SQLite는 번호를 다시 쓸 수 있어 개수로 본다)
        assert len(list(s.scalars(select(PuSettleRow).where(PuSettleRow.settle_seq == s2)))) == 1
    assert in_status(db, keys[0])[1] == s2


def test_required_head_and_validations(admin, env, db):  # 전표정보 필수, 선택 행, 이미 정산된 행
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    bad = admin.post(f"{P}/actions/settle", json={"rows": sel(keys), "head": {"acc_date": "2026-12-15"}, "sheets": {}})
    assert bad.status_code == 422
    assert {(e["block"], e["field"]) for e in bad.json()["errors"]} == {("head", "tax_inv_date"), ("head", "evid_code"), ("head", "settle_unit")}
    assert settle(admin, env, []).status_code == 422
    assert settle(admin, env, [(999999, 1)]).status_code == 404
    seq = settle(admin, env, keys).json()["result"]["settle_seq"]
    post_slip(admin, seq)
    again = settle(admin, env, keys)
    assert again.status_code == 409 and "이미 정산" in again.json()["message"]


def test_row_tax_date_from_sheet_edit(admin, env, db):  # 세금계산서일은 행별로 고칠 수 있다(비우면 머리 값)
    keys = in_of(db, deliver(admin, env, ["po_t1", "po_p1"], ["10", "20"]))
    edited = {"list": [{"_state": "U", "in_seq": keys[1][0], "serl": keys[1][1], "tax_inv_date": "2026-12-20"}]}
    seq = settle(admin, env, keys, sheets=edited).json()["result"]["settle_seq"]
    with ctx(), db() as s:
        got = {x.serl: x.tax_inv_date.isoformat() for x in s.scalars(select(PuSettleRow).where(PuSettleRow.settle_seq == seq))}
    assert got == {1: "2026-12-12", 2: "2026-12-20"}
    row = next(r for r in query(admin, env, pjt_no=env["pjt_no"])["sheets"]["list"]["rows"] if r["serl"] == keys[1][1] and r["in_seq"] == keys[1][0])
    assert row["tax_inv_date"] == "2026-12-20"


def test_closed_months_block_settle_7_4(admin, env, db):  # 7.4 회계 월마감된 달 회계일, 프로젝트마감된 달
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    with ctx(), db() as s:
        s.add(AcBizClose(acc_unit_seq=env["acc_unit"], yyyymm="202612", biz_kind="PURCHASE", is_closed=True))
    r = settle(admin, env, keys)
    assert r.status_code == 409 and "구매/외주마감" in r.json()["message"]
    assert settle(admin, env, keys, head(env, acc_date="2027-01-05")).status_code == 200  # 다른 달은 된다
    with ctx(), db() as s:
        s.get(AcBizClose, (env["acc_unit"], "202612", "PURCHASE")).is_closed = False
        s.add(PjClose(biz_unit_seq=env["bu"], close_ym="202612", is_closed=True, is_mh_closed=False))
    r2 = settle(admin, env, keys, head(env, acc_date="2026-12-16"))
    assert r2.status_code == 409 and "프로젝트마감" in r2.json()["message"]


def test_cancel_only_after_slip_deleted(admin, env, db):  # 5.15 [정산취소]: 전표가 05에서 삭제된 정산만, 취소하면 입고 행 미정산
    keys = in_of(db, deliver(admin, env, ["po_t1", "po_p1"], ["10", "20"]))
    seq = settle(admin, env, keys).json()["result"]["settle_seq"]
    slip_seq = post_slip(admin, seq)
    c = admin.post(f"{P}/actions/cancel", json={"rows": sel(keys[:1])})
    assert c.status_code == 409 and "전표" in c.json()["message"]
    assert in_status(db, keys[0])[0] == code("5008", "정산")
    # 전표입력에서 삭제(승인취소 → 삭제) → 05가 정산의 전표 칸을 비운다
    assert admin.post("/api/v1/ac/FrmWACSlip/actions/cancel_approve", json={"key": {"slip_seq": slip_seq}}).status_code == 200
    assert admin.post("/api/v1/ac/FrmWACSlip/delete", json={"key": {"slip_seq": slip_seq}}).status_code == 200
    assert settle_of(db, seq)["slip_seq"] is None
    shown = query(admin, env, pjt_no=env["pjt_no"], settle_state="처리")["sheets"]["list"]["rows"]
    assert len(shown) == 2 and {r["slip_no"] for r in shown} == {None}
    ok = admin.post(f"{P}/actions/cancel", json={"rows": sel(keys[:1])})  # 고른 행이 속한 정산 전체
    assert ok.status_code == 200, ok.text
    assert settle_of(db, seq)["canceled"] is True
    assert in_status(db, keys[0]) == (code("5008", "미정산"), None, None) and in_status(db, keys[1]) == (code("5008", "미정산"), None, None)
    assert len(query(admin, env, pjt_no=env["pjt_no"])["sheets"]["list"]["rows"]) == 2  # 다시 미처리 목록
    again = settle(admin, env, keys)  # 취소한 행은 새 정산이 된다
    assert again.status_code == 200 and again.json()["result"]["settle_seq"] != seq
    assert admin.post(f"{P}/actions/cancel", json={"rows": sel([(999999, 1)])}).status_code == 404


def test_cancel_unposted_draft_and_not_settled_rows(admin, env, db):  # 전표를 저장하지 못한 처리 중 정산은 지운다, 정산 안 된 행은 거절
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    nope = admin.post(f"{P}/actions/cancel", json={"rows": sel(keys)})
    assert nope.status_code == 409 and "정산된 행이 아닙니다" in nope.json()["message"]
    seq = settle(admin, env, keys).json()["result"]["settle_seq"]
    ok = admin.post(f"{P}/actions/cancel", json={"rows": sel(keys)})
    assert ok.status_code == 200 and "처리 중이던" in ok.json()["message"]
    with ctx(), db() as s:
        assert s.get(PuSettle, seq) is None
    assert in_status(db, keys[0]) == (code("5008", "미정산"), None, None)


def test_cancel_blocked_by_closed_account_month(admin, env, db):  # 7.4 회계 월마감된 달 회계일의 정산취소
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    seq = settle(admin, env, keys).json()["result"]["settle_seq"]
    with ctx(), db() as s:
        s.add(AcBizClose(acc_unit_seq=env["acc_unit"], yyyymm="202612", biz_kind="PURCHASE", is_closed=True))
    r = admin.post(f"{P}/actions/cancel", json={"rows": sel(keys)})
    assert r.status_code == 409 and "구매/외주마감" in r.json()["message"]
    assert settle_of(db, seq)["canceled"] is False


def test_slip_origin_registration_keeps_all_three_handlers():  # 05의 등록은 원천 종류마다 덮어쓰므로 03의 등록 한 곳에 세 처리가 다 있다
    from erp.modules.pu.codehelps import links  # noqa: F401

    h = ac_services.SLIP_ORIGINS["PUSETTLE"]
    assert h.build_request is not None and h.on_posted is not None and h.on_deleted is not None


def test_build_request_rejects_canceled_settle(admin, env, db):  # 취소된 정산으로는 전표를 만들 수 없다
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    seq = settle(admin, env, keys).json()["result"]["settle_seq"]
    with ctx(), db() as s:
        s.get(PuSettle, seq).is_canceled = True
    q = admin.post("/api/v1/ac/FrmWACSlipAuto/query", json={"cond": {}, "key": {"origin_kind": "PUSETTLE", "origin_seq": seq}})
    assert q.status_code == 409


def test_permissions(admin, env, db, make_user, login_as):  # 읽기 그룹은 처리 불가(403), 회계 그룹은 정산만 쓴다(8.1)
    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    make_user("reader_st", ["인사"])  # PUR-005 권한이 없는 그룹
    assert login_as("reader_st").post(f"{P}/actions/settle", json={"rows": sel(keys), "head": head(env), "sheets": {}}).status_code == 403
    uid = make_user("acc_st", ["회계"])
    with db() as s:
        s.add(PjSuperAuth(emp_seq=s.get(SyUser, uid).emp_seq))
    c = login_as("acc_st")
    assert c.get(f"{P}/def").json()["auth"]["can_rw"] is True
    r = settle(c, env, keys)
    assert r.status_code == 200, r.text


_ = (PuIn, DaBizUnit, set_env)


def test_settle_write_is_accounting_only_and_cancel_needs_action_auth(admin, env, db, make_user, login_as):  # 8.1 구매/수입은 읽기, [정산취소]는 Action권한 PU.SETTLE.CANCEL
    from sqlalchemy import delete

    from erp.modules.sy.models import SyAction, SyActionAuth

    keys = in_of(db, deliver(admin, env, ["po_t1"], ["10"]))
    uid = make_user("buyer_st", ["구매/수입"])
    with db() as s:
        s.add(PjSuperAuth(emp_seq=s.get(SyUser, uid).emp_seq))
    buyer = login_as("buyer_st")
    assert buyer.get(f"{P}/def").json()["auth"]["can_rw"] is False
    assert buyer.post(f"{P}/query", json={"cond": {**COND, "biz_unit_seq": env["bu"]}}).status_code == 200  # 읽기는 된다
    assert buyer.post(f"{P}/actions/settle", json={"rows": sel(keys), "head": head(env), "sheets": {}}).status_code == 403
    assert buyer.post(f"{P}/actions/cancel", json={"rows": sel(keys)}).status_code == 403
    # 회계 그룹이라도 Action권한을 빼면 [정산취소]는 거절된다(화면 쓰기 권한만으로는 안 된다)
    uid2 = make_user("acc_st2", ["회계"])
    with db() as s:
        s.add(PjSuperAuth(emp_seq=s.get(SyUser, uid2).emp_seq))
    acc = login_as("acc_st2")
    assert acc.post(f"{P}/actions/cancel", json={"rows": sel([(999999, 1)])}).status_code == 404  # 권한은 통과(없는 행이라 404)
    with db() as s:
        a = s.scalars(select(SyAction).where(SyAction.action_cd == "PU.SETTLE.CANCEL")).one()
        s.execute(delete(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq))
    r = acc.post(f"{P}/actions/cancel", json={"rows": sel([(999999, 1)])})
    assert r.status_code == 403, r.text
    assert settle(acc, env, keys).status_code == 200  # 정산 자체는 회계 그룹이 쓴다


def test_cancel_needs_access_to_every_row_of_the_settle(admin, env, db, make_user, login_as):  # 8.1 정산 전체를 취소하므로 그 정산의 모든 행에 프로젝트 권한
    from erp.modules.pj.models import PjAuth

    with ctx(), db() as s:
        p2 = project(s)
        env["po_x"] = make_po(s, pjt_seq=p2.pjt_seq, item_seq=env["tube"], unit_code=env["unit"], cust_seq=env["c1"], qty="1000")
    delv = deliver(admin, env, ["po_t1", "po_x"], ["10", "10"])  # 한 입고 문서에 두 프로젝트의 행
    keys = in_of(db, delv)
    assert len(keys) == 2
    seq = settle(admin, env, keys).json()["result"]["settle_seq"]
    uid = make_user("acc_part", ["회계"])
    with db() as s:
        s.add(PjAuth(pjt_seq=env["pjt"], emp_seq=s.get(SyUser, uid).emp_seq))
    c = login_as("acc_part")
    r = c.post(f"{P}/actions/cancel", json={"rows": sel(keys[:1])})  # 자기 프로젝트의 행만 골라도 정산 전체가 취소된다
    assert r.status_code == 403, r.text
    assert settle_of(db, seq)["canceled"] is False
