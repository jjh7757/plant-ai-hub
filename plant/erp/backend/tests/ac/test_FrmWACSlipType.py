"""전표유형등록 (ERP 05 5.12절)."""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict

from erp.modules.ac import services
from erp.modules.ac.models import AcAutoSlipAcct, AcSlip, AcSlipType

from .slipfix import req
from .slipkit import make_slip, system_ctx

P = "/api/v1/ac/FrmWACSlipType"
L = services.AutoSlipLine


def _rows(c, **cond):
    r = c.post(f"{P}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def _row(c, name):
    return next(r for r in _rows(c) if r["slip_type_name"] == name)


def _save(c, rows):
    return c.post(f"{P}/save", json={"head": None, "sheets": {"sheet1": rows}})


def _new(**kw):
    return {"_state": "A", "slip_type_name": "시험유형", "type_kind": code("3002", "영업관리"), "journal_method": code("3003", "자동분개"),
            "use_yn": True, **kw}


def test_definition_and_query(acc):  # 5.12 조회조건·시트 열
    d = acc.get(f"{P}/def").json()["def"]
    assert [f["name"] for f in d["cond"]] == ["type_kind", "slip_type_name"]
    cols = [c["name"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert cols == ["slip_type_name", "type_kind", "journal_method", "origin_program", "ctl_no_amt_change", "ctl_no_date_change", "auto_approve",
                    "ctl_no_edit", "ctl_no_delete", "need_appr", "is_close_slip", "use_yn"]
    rows = _rows(acc)
    assert len(rows) >= 20 and rows[0]["slip_type_name"] == "일반전표" and rows[0]["origin_program"] == "FrmWACSlip"
    assert rows[0]["type_kind_nm"] == "일반관리" and rows[0]["journal_method_nm"] == "수기분개" and rows[0]["need_appr"]
    assert {r["slip_type_name"] for r in _rows(acc, type_kind=code("3002", "결산관리"))} >= {"기초잔액"}
    assert [r["slip_type_name"] for r in _rows(acc, slip_type_name="세금계산서")] == ["세금계산서매출", "세금계산서청구"]


def test_seed_resave_is_unchanged(acc, db):  # 화면으로 다시 저장해도 seed 20개가 같다
    def snap():
        with db() as s:
            return [tuple(getattr(t, c.key) for c in AcSlipType.__table__.columns if c.key not in ("updated_at", "updated_by"))
                    for t in s.scalars(select(AcSlipType).order_by(AcSlipType.slip_type_seq))]

    before = snap()
    assert len(before) >= 20
    r = _save(acc, [{**x, "_state": "U"} for x in _rows(acc)])
    assert r.status_code == 200, r.text
    assert snap() == before


def test_rule_system_type_only_rename(acc):  # 5.12 규칙: 시스템 유형은 지울 수 없고 이름만 바꾼다
    tax = _row(acc, "세금계산서매출")
    r = _save(acc, [{**tax, "_state": "D"}])
    assert r.status_code == 409 and "시스템 전표유형" in r.json()["message"]
    r = _save(acc, [{**tax, "_state": "U", "auto_approve": False}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "auto_approve"
    r = _save(acc, [{**tax, "_state": "U", "use_yn": False}])
    assert r.status_code == 422
    assert _save(acc, [{**tax, "_state": "U", "slip_type_name": "세금계산서매출(개명)"}]).status_code == 200
    assert _row(acc, "세금계산서매출(개명)")["auto_approve"] is True
    assert _save(acc, [{**_row(acc, "세금계산서매출(개명)"), "_state": "U", "slip_type_name": "세금계산서매출"}]).status_code == 200


def test_add_update_delete_and_validation(acc):
    assert _save(acc, [_new(origin_program="FrmWACSlip", ctl_no_amt_change=True)]).status_code == 200
    row = _row(acc, "시험유형")
    assert row["is_system"] is False and row["ctl_no_amt_change"] and row["origin_program"] == "FrmWACSlip"
    assert _save(acc, [{**row, "_state": "U", "slip_type_name": "시험유형2", "ctl_no_delete": True, "need_appr": True}]).status_code == 200
    row = _row(acc, "시험유형2")
    assert row["ctl_no_delete"] and row["need_appr"]
    assert _save(acc, [{**row, "_state": "D"}]).status_code == 200
    assert all(r["slip_type_name"] != "시험유형2" for r in _rows(acc))
    r = _save(acc, [_new(slip_type_name="일반전표")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "slip_type_name"
    r = _save(acc, [_new(slip_type_name="화면없음", origin_program="FrmWNoSuchScreen")])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "origin_program"
    r = _save(acc, [_new(slip_type_name="중복새유형"), _new(slip_type_name="중복새유형")])
    assert r.status_code == 422
    r = _save(acc, [_new(slip_type_name="종류없음", type_kind=None)])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "type_kind"


def test_rule_slip_used_type_locked(acc, db):  # 지시: 전표가 쓴 전표유형은 삭제·핵심 속성 변경 불가
    with system_ctx(), db() as s:
        make_slip(s, "20261204-8804", date(2026, 12, 4), [("10100", 5, 0, None, None), ("25300", 0, 5, "C00003", None)])
    gen = _row(acc, "일반전표")
    r = _save(acc, [{**gen, "_state": "D"}])
    assert r.status_code == 409 and "전표에 쓰여" in r.json()["message"]
    r = _save(acc, [{**gen, "_state": "U", "journal_method": code("3003", "자동분개")}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "journal_method"
    r = _save(acc, [{**gen, "_state": "U", "need_appr": False}])
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "need_appr"
    assert _save(acc, [{**gen, "_state": "U", "ctl_no_date_change": True, "use_yn": True}]).status_code == 200  # 통제 체크는 바꿀 수 있다
    assert _save(acc, [{**_row(acc, "일반전표"), "_state": "U", "ctl_no_date_change": False}]).status_code == 200


def test_rule_type_with_settings_cannot_be_deleted(acc, db):
    assert _save(acc, [_new(slip_type_name="설정있는유형")]).status_code == 200
    row = _row(acc, "설정있는유형")
    with db() as s:
        s.add(AcAutoSlipAcct(slip_type_seq=row["slip_type_seq"], serl=1, dr_cr="D", amt_source="TOTAL", acct_rule="CONFIG", cfg_kind="RECV_ACCT"))
    r = _save(acc, [{**row, "_state": "D"}])
    assert r.status_code == 409 and "자동전표계정설정" in r.json()["message"]


def test_saved_controls_drive_auto_slip(acc, db):  # 저장한 유형의 자동승인 체크를 자동전표 처리가 읽는다
    assert _save(acc, [_new(slip_type_name="시험자동", auto_approve=True)]).status_code == 200
    row = _row(acc, "시험자동")
    with system_ctx(), db() as s:
        seq = row["slip_type_seq"]
        a = {x: services.find_account(s, x).acct_seq for x in ("10100", "40400", "25500")}
        for i, (dc, src, ac) in enumerate((("D", "TOTAL", "10100"), ("C", "SUPPLY", "40400"), ("C", "VAT", "25500")), start=1):
            s.add(AcAutoSlipAcct(slip_type_seq=seq, serl=i, dr_cr=dc, amt_source=src, acct_rule="FIXED", acct_seq=a[ac], summary_fmt="{원천일} 시험",
                                 cust_source="NONE", cc_source="NONE", cost_item_source="NONE", evidence_source="NONE", group_rule="ROW"))
        s.flush()
        r1 = services.create_auto_slip(s, req(s, "시험자동", [L({"SUPPLY": 1000, "VAT": 100})], origin=("TSTORG", 71)))
        assert r1.is_approved and r1.acct_slip_no  # 자동승인
        s.commit()
    assert _save(acc, [{**_row(acc, "시험자동"), "_state": "U", "auto_approve": False}]).status_code == 200
    with system_ctx(), db() as s:
        r2 = services.create_auto_slip(s, req(s, "시험자동", [L({"SUPPLY": 2000, "VAT": 200})], origin=("TSTORG", 72)))
        assert r2.saved and not r2.is_approved and not r2.acct_slip_no
        assert s.get(AcSlip, r2.slip_seq).dr_total == 2200
        s.commit()
    # 사용 중지한 유형·수기분개로 바꾼 유형으로는 자동전표를 만들 수 없다(자동전표 처리가 유형의 사용여부·분개방법을 읽는다)
    assert _save(acc, [{**_row(acc, "시험자동"), "_state": "U", "use_yn": False}]).status_code == 200
    with system_ctx(), db() as s:
        with pytest.raises(Conflict, match="사용 중지"):
            services.create_auto_slip(s, req(s, "시험자동", [L({"SUPPLY": 5, "VAT": 0})], origin=("TSTORG", 73)))
    assert _save(acc, [_new(slip_type_name="시험수기로")]).status_code == 200
    assert _save(acc, [{**_row(acc, "시험수기로"), "_state": "U", "journal_method": code("3003", "수기분개")}]).status_code == 200
    with system_ctx(), db() as s:
        with pytest.raises(Conflict, match="수기분개"):
            services.create_auto_slip(s, req(s, "시험수기로", [L({"SUPPLY": 5, "VAT": 0})], origin=("TSTORG", 74)))


def test_permissions(make_user, login_as):
    make_user("cost5", ["원가"])
    c = login_as("cost5")
    assert not c.get(f"{P}/def").json()["auth"]["can_rw"]
    assert _save(c, [_new()]).status_code == 403
