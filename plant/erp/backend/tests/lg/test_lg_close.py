"""ERP 04 7.10절 수불마감: 점검·마감 처리·마감 취소."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.integration.iflog import result_value

from erp.modules.da.models import DaBizUnit
from erp.modules.co.models import CoClose
from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.lg import services
from erp.modules.lg.models import LgClose, LgCount
from erp.modules.pd.models import PdWorkResult
from erp.modules.qc import services as qc_services
from tests.lg.ledgerhelp import ctx, new_item, rec, whs

YM = "203001"  # 시연 seed와 겹치지 않는 달
D30 = date(2030, 1, 10)


def _units(s):
    return list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == 1, DaBizUnit.use_yn.is_(True))
                          .order_by(DaBizUnit.biz_unit_seq)))


def _closed_rows(s, kind="자재", ym=YM):
    return list(s.scalars(select(LgClose).where(LgClose.close_ym == ym, LgClose.close_kind == code("6040", kind, session=s),
                                                LgClose.is_closed.is_(True)).order_by(LgClose.biz_unit_seq)))


def _checks(s, **kw):
    return {c.name: c for c in services.ledger_close_check(s, ym=YM, close_kind="자재", **kw)}


def test_close_by_acc_unit_writes_every_biz_unit(db):  # 7.10 05·06은 회계단위로 부른다
    with ctx(), db() as s:
        units = _units(s)
        assert len(units) >= 2
        res = services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert res.biz_units == units and res.already is False and res.ym == YM and res.close_kind == "자재"
        rows = _closed_rows(s)
        assert [r.biz_unit_seq for r in rows] == units and all(r.closed_at and r.reopened_at is None for r in rows)
        assert all(services.is_ledger_closed(s, biz_unit_seq=u, ym=YM, close_kind="자재") for u in units)
        assert not services.is_ledger_closed(s, biz_unit_seq=units[0], ym=YM, close_kind="제상품")  # 마감구분별
        again = services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")  # 이미 마감 → 통과
        assert again.already is True and again.biz_units == []
        s.rollback()


def test_close_skips_already_closed_biz_unit(db):  # 7.10 이미 마감된 사업단위는 건너뛴다
    with ctx(), db() as s:
        units = _units(s)
        services.close_ledger(s, biz_unit_seq=units[0], ym=YM, close_kind="제상품")
        res = services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="제상품")
        assert res.biz_units == units[1:] and res.already is False
        s.rollback()


def test_close_arguments_are_validated(db):  # 7.10 인자 조합
    with ctx(), db() as s:
        for kw in (dict(), dict(acc_unit_seq=1, biz_unit_seq=1), dict(acc_unit_seq=999), dict(biz_unit_seq=999)):
            with pytest.raises(Invalid):
                services.close_ledger(s, ym=YM, close_kind="자재", **kw)
        with pytest.raises(Invalid):
            services.close_ledger(s, acc_unit_seq=1, ym="2030-01", close_kind="자재")
        with pytest.raises(Invalid):
            services.close_ledger(s, acc_unit_seq=1, ym="203013", close_kind="자재")
        with pytest.raises(Invalid):
            services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="원가")
        with pytest.raises(Invalid):
            services.ledger_close_check(s, ym=YM, close_kind="자재")
        s.rollback()


def test_closed_month_then_record_is_blocked_and_reopen_unblocks(db):  # 7.10 마감 뒤 기록 차단, 마감취소
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-K1"), whs(s)
        services.close_ledger(s, biz_unit_seq=w1.biz_unit_seq, ym=YM, close_kind="자재")
        with pytest.raises(services.LedgerClosedError):
            rec(s, item, w1, "1", d=D30)
        res = services.reopen_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert res.biz_units == [w1.biz_unit_seq] and res.already is False
        row = s.get(LgClose, (w1.biz_unit_seq, YM, code("6040", "자재", session=s)))
        assert row is not None and row.is_closed is False and row.reopened_at is not None and row.closed_at is not None
        rec(s, item, w1, "1", d=D30)  # 행은 남기고 열린다
        again = services.reopen_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")  # 마감되지 않은 곳은 건너뜀
        assert again.already is True and again.biz_units == []
        services.close_ledger(s, biz_unit_seq=w1.biz_unit_seq, ym=YM, close_kind="자재")  # 다시 마감하면 reopened_*를 비운다
        assert row.is_closed is True and row.reopened_at is None and row.reopened_by is None
        s.rollback()


def test_reopen_blocked_after_cost_close(db):  # 7.10 마감취소는 06의 제조원가마감이 안 된 달만
    with ctx(), db() as s:
        services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        s.add(CoClose(acc_unit_seq=1, yyyymm=YM, close_kind=code("8004", "PJT", session=s), is_closed=True))
        s.flush()
        with pytest.raises(Conflict, match="원가"):
            services.reopen_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert len(_closed_rows(s)) == len(_units(s))  # 아무것도 열리지 않았다
        s.get(CoClose, (1, YM, code("8004", "PJT", session=s))).is_closed = False
        s.flush()
        services.reopen_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert _closed_rows(s) == []
        s.rollback()


def test_check_lists_six_items_with_levels(db):  # 7.10 점검 항목 여섯, 앞 둘은 차단 나머지는 경고
    with ctx(), db() as s:
        cs = services.ledger_close_check(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert [(c.name, c.level, c.count) for c in cs] == [
            ("MES 수신 오류", "차단", 0), ("MES 수신 보류", "차단", 0), ("입고대기 실적", "경고", 0),
            ("미확정 재고실사", "경고", 0), ("미검사 검사의뢰", "경고", 0), ("미출고 출고요청", "경고", 0)]
        s.rollback()


def _if_log(s, key, result, no="IF-MES-03", at=datetime(2030, 1, 15, 9, 0)):
    s.add(IfLog(direction=code("1025", "받음", session=s), if_no=no, if_key=key, erp_result=result_value(result), created_at=at))
    s.flush()


def test_mes_receive_error_blocks_close(db):  # 7.10 MES 수신 오류는 차단
    with ctx(), db() as s:
        _if_log(s, "R-100", "실패")
        c = _checks(s, acc_unit_seq=1)["MES 수신 오류"]
        assert c.level == "차단" and c.count == 1 and "R-100" in c.detail
        with pytest.raises(Conflict, match="MES 수신 오류"):
            services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert _closed_rows(s) == []
        # 같은 연동 키가 뒤에 성공하면 풀린 오류다
        _if_log(s, "R-100", "성공", at=datetime(2030, 1, 16, 9, 0))
        assert _checks(s, acc_unit_seq=1)["MES 수신 오류"].count == 0
        # 다른 달의 오류, 보내는 방향·MES 아닌 연동의 실패는 세지 않는다
        _if_log(s, "R-200", "실패", at=datetime(2030, 2, 3, 9, 0))
        _if_log(s, "R-300", "실패", no="IF-PMS-07")
        s.add(IfLog(direction=code("1025", "보냄", session=s), if_no="IF-MES-02", if_key="W1", erp_result=result_value("실패"),
                    created_at=datetime(2030, 1, 15, 9, 0)))
        s.flush()
        assert _checks(s, acc_unit_seq=1)["MES 수신 오류"].count == 0
        # 대기열의 실패도 센다
        s.add(IfOutbox(direction=code("1025", "받음", session=s), if_no="IF-MES-06", if_key="R-400",
                       state=code("1010", "실패", session=s), created_at=datetime(2030, 1, 20, 9, 0)))
        s.flush()
        assert _checks(s, acc_unit_seq=1)["MES 수신 오류"].count == 1
        res = None
        with pytest.raises(Conflict):
            res = services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert res is None
        s.rollback()


def test_mes_hold_blocks_close_and_release_unblocks(db):  # 7.10 MES 수신 보류는 차단
    with ctx(), db() as s:
        ob = IfOutbox(direction=code("1025", "받음", session=s), if_no="IF-MES-03", if_key="R-500",
                      state=code("1010", "보류", session=s), hold_reason=f"생산실적마감 {YM}", created_at=datetime(2030, 2, 2, 9, 0))
        s.add(ob)  # 보류 사유에 그 달이 있으면 받은 날이 다음 달이어도 센다
        s.flush()
        c = _checks(s, acc_unit_seq=1)["MES 수신 보류"]
        assert c.level == "차단" and c.count == 1
        with pytest.raises(Conflict, match="MES 수신 보류"):
            services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="제상품")
        ob.state = code("1010", "취소", session=s)
        s.flush()
        assert services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="제상품").biz_units
        s.rollback()


def _result(s, no, item, bu, **kw):
    s.add(PdWorkResult(result_no=no, source=code("6013", "MES", session=s), work_date=D30, wo_seq=1, item_seq=item.item_seq,
                       in_status=code("6015", "입고대기", session=s), biz_unit_seq=bu, **kw))


def test_warning_checks_do_not_block(db):  # 7.10 입고대기·미확정 실사·미검사 의뢰는 경고
    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-K2"), whs(s)
        bu = w1.biz_unit_seq
        _result(s, "T-RES-K1", item, bu)
        _result(s, "T-RES-K2", item, bu, is_canceled=True)  # 취소된 실적은 세지 않는다
        s.add(LgCount(count_no="T-CNT-K1", count_date=D30, wh_seq=w1.wh_seq, status=code("1018", "작성", session=s), biz_unit_seq=bu))
        s.add(LgCount(count_no="T-CNT-K2", count_date=D30, wh_seq=w1.wh_seq, status=code("1018", "확정", session=s), biz_unit_seq=bu))
        s.flush()
        qc_services.create_insp_req(s, insp_kind="최종검사", src_kind="PDRES", src_seq=987001, item_seq=item.item_seq,
                                    req_qty=Decimal(1), req_date=D30, biz_unit_seq=bu)
        cs = _checks(s, acc_unit_seq=1)
        assert [(cs[n].level, cs[n].count) for n in ("입고대기 실적", "미확정 재고실사", "미검사 검사의뢰")] == [("경고", 1)] * 3
        other = [u for u in _units(s) if u != bu][0]  # 사업단위로 부르면 그 사업단위의 것만 센다
        assert _checks(s, biz_unit_seq=other)["입고대기 실적"].count == 0
        assert _checks(s, biz_unit_seq=bu)["입고대기 실적"].count == 1
        res = services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")  # 경고만 있으면 마감된다
        assert res.biz_units and {c.name: c.count for c in res.checks}["미확정 재고실사"] == 1
        s.rollback()


# ---------------------------------------------------------------- 7.10 미출고 출고요청 (02 `unissued_out_requests`)

def test_unissued_out_request_is_sixth_warning_and_does_not_block(db, monkeypatch):  # 7.10 출고요청 중 미출고 수량은 경고
    from erp.modules.pj import matout_services
    from erp.modules.pj.matout_services import UnissuedOutReqs

    seen = []

    def fake(s, *, biz_unit_seqs, ym):
        seen.append((list(biz_unit_seqs), ym))
        return UnissuedOutReqs(row_count=3, doc_count=2, qty=Decimal("12.5"), req_nos=["R-1", "R-2"])

    monkeypatch.setattr(matout_services, "unissued_out_requests", fake)
    with ctx(), db() as s:
        units = _units(s)
        cs = services.ledger_close_check(s, acc_unit_seq=1, ym=YM, close_kind="자재")
        assert cs[-1].name == "미출고 출고요청" and cs[-1].level == "경고" and cs[-1].count == 3
        assert "요청 2건" in cs[-1].detail and "12.5" in cs[-1].detail and "R-1, R-2" in cs[-1].detail
        assert seen == [(units, YM)]  # 회계단위의 사업단위 전체와 연월을 넘긴다
        res = services.close_ledger(s, acc_unit_seq=1, ym=YM, close_kind="자재")  # 경고라 마감을 막지 않는다
        assert res.biz_units == units and res.checks[-1].count == 3
        s.rollback()


def test_unissued_out_request_counts_real_requests(db):  # 7.10 02의 출고요청이 있으면 그 달·사업단위의 남은 수량만 센다(가짜 없이)
    from erp.modules.pj.models import PjMatOutReq, PjMatOutReqRow

    with ctx(), db() as s:
        item, (w1, _) = new_item(s, "T-L-K9"), whs(s)
        bu = w1.biz_unit_seq
        other = [u for u in _units(s) if u != bu][0]

        def req(no, d, biz, qty, done, stopped=False):
            h = PjMatOutReq(req_no=no, req_kind="출고요청", req_date=d, biz_unit_seq=biz)
            s.add(h)
            s.flush()
            s.add(PjMatOutReqRow(req_seq=h.req_seq, serl=1, item_seq=item.item_seq, req_qty=Decimal(qty), done_qty=Decimal(done), is_stopped=stopped))

        req("T-REQ-K9A", D30, bu, 10, 4)  # 남음 6
        req("T-REQ-K9B", D30, bu, 5, 5)  # 다 나감
        req("T-REQ-K9C", D30, bu, 5, 0, stopped=True)  # 중단
        req("T-REQ-K9D", date(2030, 2, 3), bu, 5, 0)  # 다른 달
        req("T-REQ-K9E", D30, other, 8, 0)  # 다른 사업단위
        s.flush()
        c = _checks(s, biz_unit_seq=bu)["미출고 출고요청"]
        assert c.level == "경고" and c.count == 1 and "T-REQ-K9A" in c.detail and "6" in c.detail
        assert _checks(s, biz_unit_seq=other)["미출고 출고요청"].count == 1
        assert _checks(s, acc_unit_seq=1)["미출고 출고요청"].count == 2
        s.rollback()
