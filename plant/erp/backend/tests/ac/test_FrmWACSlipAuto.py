"""전표입력(자동전표) 창 (ERP 05 5.16절, 4.4절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code

from erp.modules.ac import services
from erp.modules.ac.models import AcSlip

from .slipfix import cust, item, req
from .slipkit import system_ctx

P = "/api/v1/ac/FrmWACSlipAuto"
L = services.AutoSlipLine


@pytest.fixture()
def origin(db):
    """원천 종류 TSTORG: 원천 키 n이면 구매매입정산 n원어치(부가세 10%). 저장되면 posted에 남는다."""
    posted = []
    with db() as s:
        c2, it = cust(s, "C00002").cust_seq, item(s, "TB-SA210A1-508").item_seq
        ev = code("3007", "전자세금계산서(일반과세)")

    def build(s, seq):
        return req(s, "구매매입정산처리", [L({"SUPPLY": seq, "VAT": seq // 10}, cust_seq=c2, item_seq=it, evidence_cd=ev)],
                   origin=("TSTORG", seq))

    services.register_slip_origin("TSTORG", on_posted=lambda s, o, sl, no: posted.append((o, sl, no)), build_request=build)
    yield posted
    services.SLIP_ORIGINS.pop("TSTORG", None)


def test_def(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "전표입력(자동전표)" and d["buttons"] == ["query", "save", "delete_row", "delete"]
    assert [a["id"] for a in d["actions"]] == ["approve", "cancel_approve", "to_origin"] and d["appr"]["doc_kind_cd"] == "Slip"


def test_preview_then_save_4_4(acc, origin, db):  # [전표처리] → 창(미리보기) → 적요만 고쳐 저장 → 자동승인, on_posted
    key = {"origin_kind": "TSTORG", "origin_seq": 1000}
    q = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    h = q["head"]
    assert h["slip_seq"] is None and h["slip_no"] is None and h["slip_type_nm"] == "구매매입정산처리" and h["origin_kind"] == "TSTORG"
    rows = q["sheets"]["rows"]["rows"]
    assert [(r["acct_cd"], r["dr_amt"], r["cr_amt"]) for r in rows] == [("15300", 1000, 0), ("13500", 100, 0), ("25100", 0, 1100)]
    with db() as s:
        assert s.scalars(select(AcSlip).where(AcSlip.origin_kind == "TSTORG")).first() is None  # 미리보기는 저장하지 않는다
    r = acc.post(f"{P}/save", json={"head": h, "sheets": {"rows": [{**rows[0], "_state": "U", "summary": "12월 원재료 매입"}]}})
    assert r.status_code == 200, r.text
    assert "승인했습니다" in r.json()["message"]
    seq = r.json()["key"]["slip_seq"]
    q2 = acc.post(f"{P}/query", json={"cond": {}, "key": {"slip_seq": seq}}).json()
    assert q2["head"]["is_approved"] and q2["sheets"]["rows"]["rows"][0]["summary"] == "12월 원재료 매입"
    assert origin == [(1000, seq, q2["head"]["slip_no"])]
    # 같은 원천으로 다시 열면 만든 전표를 보인다
    again = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()["head"]
    assert again["slip_seq"] == seq


def test_amount_and_date_locked_5_16(acc, origin):  # 계정금액 변경불가·회계일 변경불가는 서버가 거절한다
    key = {"origin_kind": "TSTORG", "origin_seq": 2000}
    q = acc.post(f"{P}/query", json={"cond": {}, "key": key}).json()
    rows = q["sheets"]["rows"]["rows"]
    r = acc.post(f"{P}/save", json={"head": q["head"], "sheets": {"rows": [{**rows[0], "_state": "U", "dr_amt": 999}]}})
    assert r.status_code == 409 and "계정금액 변경불가" in r.json()["message"]
    r = acc.post(f"{P}/save", json={"head": {**q["head"], "acct_date": "2026-12-20"}, "sheets": {}})
    assert r.status_code == 409 and "회계일 변경불가" in r.json()["message"]
    r = acc.post(f"{P}/save", json={"head": q["head"], "sheets": {"rows": [{**rows[0], "_state": "D"}]}})
    assert r.status_code == 409  # 행을 지우면 계정금액이 바뀐다
    r = acc.post(f"{P}/save", json={"head": q["head"], "sheets": {"mgmt": [{"_state": "U", "serl": 3, "mgmt_no": 1, "mgmt_value": "C00002-1"}]}})
    assert r.status_code == 200, r.text  # 관리항목은 늘 고칠 수 있다


def test_system_journal_type_read_only_5_16(acc, db):  # 시스템분개 유형은 창에서 저장하지 않는다
    from .slipfix import acct, project

    with system_ctx(), db() as s:
        p, _, _ = project(s, "HRS-A001")
        a59 = acct(s, "59100").acct_seq
        pjt = p.pjt_seq

    services.register_slip_origin("TSTORG", build_request=lambda s, seq: req(s, "프로젝트원가전표",
                                                                             [L({"COST": 10}, pjt_seq=pjt, acct_seq=a59)],
                                                                             origin=("TSTORG", seq)))
    try:
        q = acc.post(f"{P}/query", json={"cond": {}, "key": {"origin_kind": "TSTORG", "origin_seq": 1}}).json()
        assert [r["acct_cd"] for r in q["sheets"]["rows"]["rows"]] == ["16900", "59100"]
        r = acc.post(f"{P}/save", json={"head": q["head"], "sheets": {}})
        assert r.status_code == 409 and "시스템분개" in r.json()["message"]
        with system_ctx(), db() as s:
            res = services.create_auto_slip(s, req(s, "프로젝트원가전표", [L({"COST": 10}, pjt_seq=pjt, acct_seq=a59)],
                                                   origin=("TSTORG", 1)))
        h = acc.post(f"{P}/query", json={"cond": {}, "key": {"slip_seq": res.slip_seq}}).json()["head"]
        r = acc.post(f"{P}/save", json={"head": {**h, "remark": "고침"}, "sheets": {}})
        assert r.status_code == 409 and "변경할 수 없습니다" in r.json()["message"]  # 전표에서 변경불가
    finally:
        services.SLIP_ORIGINS.pop("TSTORG", None)


def test_unregistered_origin_conflict(acc):
    r = acc.post(f"{P}/query", json={"cond": {}, "key": {"origin_kind": "NOPE", "origin_seq": 1}})
    assert r.status_code == 409 and "전표처리" in r.json()["message"]
