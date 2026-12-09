"""IF-MES-05 ① 자재 식별 확인 수신 (ERP 04 6.6절 `lg_lot`, 7.5절 "입고등록 수신", 9.1절). 주소 `POST /if/v1/erp/mes/material-ids`."""

from datetime import datetime

import pytest
from sqlalchemy import select

from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfLog
from erp.modules.lg import services as lg
from erp.modules.lg.models import LgLot, LgStockLedger
from erp.modules.pj.models import PjMatOut
from tests.pd.plankit import emp_no, mes_in, sys_ctx  # noqa: F401

from . import ledgerhelp as h

PATH = "/if/v1/erp/mes/material-ids"


@pytest.fixture()
def lot(db):
    with sys_ctx(), db() as s:
        item = h.new_item(s, "TMI-1", lot=True)
        seq = lg.register_lot(s, item_seq=item.item_seq, lot_no="L-MI-1", src_kind="PUDELV", src_seq=1, heat_no="HT-100", mill_cert_no="MC-1")
        return {"lot_seq": seq, "item_no": item.item_no, "lot_no": "L-MI-1"}


def body(lot, tag="MI202701050001", seq=1, **kw):
    d = {"tag_no": tag, "seq_no": seq, "item_no": lot["item_no"], "qty": "12.5", "unit_cd": "EA", "lot_no": lot["lot_no"], "heat_no": "HT-100",
         "verify_result": "일치", "cert_heat_no": "HT-100", "verified_emp_no": None, "verified_at": "2027-01-05T10:20:30", "out_no": None, "out_serl": None}
    d.update(kw)
    return d


def get(db, lot_seq):
    with db() as s:
        x = s.get(LgLot, lot_seq)
        s.expunge(x)
        return x


def test_match_saves_mes_columns_without_ledger(db, lot, mes_in):  # 7.5 ① 수불 없이 Lot의 대조 항목을 마지막 값으로 저장한다
    with db() as s:
        n_ledger = len(list(s.scalars(select(LgStockLedger))))
    emp = emp_no(db)
    r = mes_in(PATH, body(lot, verified_emp_no=emp))
    assert r.status_code == 200 and r.json()["processed"] == 1 and r.json()["warnings"] == [], r.text
    x = get(db, lot["lot_seq"])
    assert (x.mes_tag_no, x.mes_tag_seq_no, x.heat_checked) == ("MI202701050001", 1, True)
    assert (x.mes_verify_result, x.mes_cert_heat_no, x.mes_verified_at) == ("일치", "HT-100", datetime(2027, 1, 5, 10, 20, 30))
    with db() as s:
        assert x.mes_verified_emp_seq == s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == emp)).one()
        assert len(list(s.scalars(select(LgStockLedger)))) == n_ledger


def test_heat_mismatch_warns_and_marks_unchecked(db, lot, mes_in):  # 7.5 다르면 "용해번호 불일치"를 수신 경고로, 반영은 한다
    r = mes_in(PATH, body(lot, heat_no="HT-999", verify_result="불일치"))
    assert r.status_code == 200 and any("용해번호 불일치" in w for w in r.json()["warnings"])
    x = get(db, lot["lot_seq"])
    assert x.heat_checked is False and x.mes_verify_result == "불일치" and x.mes_tag_no == "MI202701050001"
    with db() as s:  # 연동 기록에는 경고로 남는다
        log = s.scalars(select(IfLog).where(IfLog.if_no == "IF-MES-05").order_by(IfLog.log_seq.desc())).first()
        assert log is not None and "용해번호 불일치" in (log.warn_detail or "")


def test_heat_compare_ignores_case_and_space(db, lot, mes_in):
    r = mes_in(PATH, body(lot, heat_no=" ht-100 "))
    assert r.json()["warnings"] == [] and get(db, lot["lot_seq"]).heat_checked is True


def test_lot_without_heat_no_cannot_be_compared(db, mes_in):  # Lot에 용해번호가 없으면 대조할 수 없다는 경고
    with sys_ctx(), db() as s:
        item = h.new_item(s, "TMI-2", lot=True)
        seq = lg.register_lot(s, item_seq=item.item_seq, lot_no="L-MI-2", src_kind="PUDELV", src_seq=1)
        no = item.item_no
    r = mes_in(PATH, body({"item_no": no, "lot_no": "L-MI-2"}))
    assert r.status_code == 200 and len(r.json()["warnings"]) == 1
    assert get(db, seq).heat_checked is False


def test_same_tag_older_seq_ignored_other_tag_replaces(db, lot, mes_in):  # 같은 식별표 번호는 작거나 같은 순번을 무시, 다른 식별표는 새 마지막 값
    mes_in(PATH, body(lot, seq=3))
    r = mes_in(PATH, body(lot, seq=3, verify_result="불일치"))
    assert r.json()["skipped"] == 1 and get(db, lot["lot_seq"]).mes_verify_result == "일치"
    r = mes_in(PATH, body(lot, seq=2, verify_result="불일치"))
    assert r.json()["skipped"] == 1
    r = mes_in(PATH, body(lot, seq=4))
    assert r.json()["processed"] == 1 and get(db, lot["lot_seq"]).mes_tag_seq_no == 4
    r = mes_in(PATH, body(lot, tag="MI202701050002", seq=1, verify_result="불일치", heat_no="X"))  # 다른 식별표는 순번이 낮아도 새 마지막 값
    assert r.json()["processed"] == 1
    x = get(db, lot["lot_seq"])
    assert (x.mes_tag_no, x.mes_tag_seq_no, x.mes_verify_result) == ("MI202701050002", 1, "불일치")


def test_out_no_links_to_issue_row(db, lot, mes_in):  # 출고번호·행을 02 출고 행 키로 남긴다. 못 찾으면 경고
    with sys_ctx(), db() as s:
        out = PjMatOut(out_no="TMI-OUT-1")
        s.add(out)
        s.flush()
        out_seq = out.out_seq
    r = mes_in(PATH, body(lot, out_no="TMI-OUT-1", out_serl=2))
    assert r.json()["warnings"] == []
    x = get(db, lot["lot_seq"])
    assert (x.mes_out_seq, x.mes_out_serl) == (out_seq, 2)
    r = mes_in(PATH, body(lot, seq=2, out_no="NOPE-OUT", out_serl=1))
    assert any("출고번호" in w for w in r.json()["warnings"])
    x = get(db, lot["lot_seq"])
    assert (x.mes_out_seq, x.mes_out_serl) == (None, None)


def test_bad_body_and_unknown_lot(db, lot, mes_in):  # 422 invalid_body, 404 lot_not_found
    assert mes_in(PATH, body(lot, verify_result="맞음")).status_code == 422
    assert mes_in(PATH, body(lot, seq_no=None, seq=None)).status_code == 422
    assert mes_in(PATH, {**body(lot), "tag_no": None}).status_code == 422
    r = mes_in(PATH, body({"item_no": lot["item_no"], "lot_no": "NOPE"}))
    assert r.status_code == 404 and r.json()["code"] == "lot_not_found"
    r = mes_in(PATH, body({"item_no": "NO-SUCH-ITEM", "lot_no": "L-MI-1"}))
    assert r.status_code == 404
