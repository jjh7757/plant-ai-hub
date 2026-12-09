"""ERP 04 6.5절 검사의뢰 생성 처리."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid

from erp.modules.da.models import DaBizUnit, DaCust
from erp.modules.pu.models import PuDelv
from erp.modules.qc import services
from erp.modules.qc.models import QcInspReq
from tests.lg.ledgerhelp import new_item

D = date(2026, 12, 8)


def _ctx():
    return ctxmod.use(user_seq=None, actor_kind="system", actor_label="test")


def _req(s, seq):
    return s.get(QcInspReq, seq)


def test_create_new_incoming_request_reads_cust_from_delivery(db):  # 6.5 새로 만들기, 거래처는 원천 납품 행에서
    with _ctx(), db() as s:
        item = new_item(s, "T-Q-A1", lot=True)
        cust = s.scalars(select(DaCust).order_by(DaCust.cust_seq)).first()
        bu = s.scalars(select(DaBizUnit).order_by(DaBizUnit.biz_unit_seq)).first()
        d = PuDelv(delv_no="T-DELV-Q1", doc_kind="DLV", delv_date=D, dept_seq=1, emp_seq=1, cust_seq=cust.cust_seq,
                   in_out_kind="1234567", cur_code="KRW", biz_unit_seq=bu.biz_unit_seq)
        s.add(d)
        s.flush()
        seq = services.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=d.delv_seq, src_serl=1,
                                       item_seq=item.item_seq, req_qty=Decimal("12.5"), req_date=D, lot_seq=None,
                                       pjt_seq=501, unit_seq=11)
        r = _req(s, seq)
        assert r.insp_req_no and len(r.insp_req_no) >= 8  # QC_INSP_REQ 채번
        assert (r.req_date, r.insp_kind, r.insp_status) == (D, code("6031", "수입검사", session=s), code("6030", "미검사", session=s))
        assert (r.src_kind, r.src_seq, r.src_serl) == ("PUDELV", d.delv_seq, 1)
        assert (r.cust_seq, r.biz_unit_seq, r.item_seq) == (cust.cust_seq, bu.biz_unit_seq, item.item_seq)
        assert (r.req_qty, r.insp_qty, r.pjt_seq, r.unit_seq) == (Decimal("12.5"), 0, 501, 11)
        s.rollback()


def test_numbers_increase_and_kind_accepts_code_value(db):  # 6.5 채번, 검사종류는 코드값도 받는다
    with _ctx(), db() as s:
        item = new_item(s, "T-Q-A2")
        a = services.create_insp_req(s, insp_kind=code("6031", "수입검사", session=s), src_kind="PUDELV", src_seq=880001, src_serl=1,
                                     item_seq=item.item_seq, req_qty=Decimal(1), req_date=D, biz_unit_seq=1, cust_seq=5)
        b = services.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=880001, src_serl=2,
                                     item_seq=item.item_seq, req_qty=Decimal(1), req_date=D, biz_unit_seq=1)
        assert _req(s, a).insp_req_no < _req(s, b).insp_req_no and _req(s, a).cust_seq == 5  # 거래처를 주면 그 값
        assert _req(s, b).cust_seq is None  # 원천 납품이 없으면 비어 있다
        s.rollback()


def test_final_insp_request_for_work_result(db):  # 6.5 최종검사는 PDRES, src_serl은 비운다
    with _ctx(), db() as s:
        item = new_item(s, "T-Q-A3")
        seq = services.create_insp_req(s, insp_kind="최종검사", src_kind="PDRES", src_seq=880100, src_serl=7,
                                       item_seq=item.item_seq, req_qty=Decimal(3), req_date=D, biz_unit_seq=2)
        r = _req(s, seq)
        assert (r.insp_kind, r.src_serl, r.biz_unit_seq) == (code("6031", "최종검사", session=s), None, 2)
        again = services.create_insp_req(s, insp_kind="최종검사", src_kind="PDRES", src_seq=880100, item_seq=item.item_seq,
                                         req_qty=Decimal(4), req_date=D)
        assert again == seq and _req(s, seq).req_qty == Decimal("4")  # src_serl 없이 같은 원천 키로 다시 불러도 같은 의뢰
        s.rollback()


def test_same_source_key_updates_instead_of_creating(db):  # 6.5 같은 원천 키: 수량·Lot·프로젝트·호기를 고치고 그 키를 돌려준다
    with _ctx(), db() as s:
        item = new_item(s, "T-Q-B1")
        kw = dict(insp_kind="수입검사", src_kind="PUDELV", src_seq=880201, src_serl=1, item_seq=item.item_seq, req_date=D, biz_unit_seq=1)
        a = services.create_insp_req(s, req_qty=Decimal(5), **kw)
        no = _req(s, a).insp_req_no
        b = services.create_insp_req(s, req_qty=Decimal(8), lot_seq=33, pjt_seq=501, unit_seq=12, **kw)
        r = _req(s, a)
        assert b == a and (r.req_qty, r.lot_seq, r.pjt_seq, r.unit_seq, r.insp_req_no) == (Decimal(8), 33, 501, 12, no)
        assert len(list(s.scalars(select(QcInspReq).where(QcInspReq.src_seq == 880201)))) == 1
        s.rollback()


def test_started_request_cannot_be_changed(db):  # 6.5 검사가 시작된 의뢰는 막고 사유를 돌려준다
    with _ctx(), db() as s:
        item = new_item(s, "T-Q-C1")
        kw = dict(insp_kind="수입검사", src_kind="PUDELV", item_seq=item.item_seq, req_date=D, biz_unit_seq=1)
        a = services.create_insp_req(s, src_seq=880301, src_serl=1, req_qty=Decimal(5), **kw)
        _req(s, a).insp_qty = Decimal("2")  # 검사수량 누계가 생김
        with pytest.raises(Conflict, match="검사가 시작"):
            services.create_insp_req(s, src_seq=880301, src_serl=1, req_qty=Decimal(6), **kw)
        _req(s, a).insp_qty = Decimal(0)
        _req(s, a).insp_status = code("6030", "합격", session=s)  # 검사구분이 미검사가 아님
        with pytest.raises(Conflict):
            services.create_insp_req(s, src_seq=880301, src_serl=1, req_qty=Decimal(6), **kw)
        assert _req(s, a).req_qty == Decimal(5)
        s.rollback()


def test_invalid_inputs(db):  # 6.5 종류·원천 종류 조합, 수량
    with _ctx(), db() as s:
        item = new_item(s, "T-Q-D1")
        base = dict(src_seq=1, src_serl=1, item_seq=item.item_seq, req_qty=Decimal(1), req_date=D, biz_unit_seq=1)
        for kw in (dict(insp_kind="수입검사", src_kind="PDRES"), dict(insp_kind="최종검사", src_kind="PUDELV"),
                   dict(insp_kind="공정검사", src_kind="PDRES"), dict(insp_kind="없는검사", src_kind="PDRES"),
                   dict(insp_kind="수입검사", src_kind="PUDELV", req_qty=Decimal(0)),
                   dict(insp_kind="수입검사", src_kind="PUDELV", req_qty=Decimal("-1")),
                   dict(insp_kind="수입검사", src_kind="PUDELV", src_serl=None),
                   dict(insp_kind="수입검사", src_kind="PUDELV", item_seq=999999)):
            with pytest.raises(Invalid):
                services.create_insp_req(s, **{**base, **kw})
        assert list(s.scalars(select(QcInspReq).where(QcInspReq.src_seq == 1, QcInspReq.item_seq == item.item_seq))) == []
        s.rollback()
