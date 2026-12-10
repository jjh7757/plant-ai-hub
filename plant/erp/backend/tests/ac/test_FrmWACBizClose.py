"""업무마감 (ERP 05 5.19절 점검·마감·마감취소, 7.5절 마감 통제, 8절 Action권한)."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict
from plant_common.integration.iflog import result_value

from erp.modules.ac import services
from erp.modules.ac.models import AcBizClose
from erp.modules.co.models import CoClose, CoCloseRun
from erp.modules.da.models import DaBizUnit
from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.lg.models import LgClose
from erp.modules.pd.models import PdWorkResult
from erp.modules.pj.models import SlPjtInvoice, SlPjtReceipt, SlPjtTaxBill
from erp.modules.pu.models import PuInRow
from tests.pu import pu_helpers as ph

from .slipkit import acc_unit, make_slip, system_ctx

P = "/api/v1/ac/FrmWACBizClose"


def _unit(db):
    with system_ctx(), db() as s:
        return acc_unit(s).acc_unit_seq


def _body(unit, ym, **kw):
    return {"cond": {"acc_unit_seq": unit, "yyyymm": ym}, **kw}


def _rows(c, unit, ym):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "yyyymm": ym}})
    assert r.status_code == 200, r.text
    return {x["biz_kind"]: x for x in r.json()["sheets"]["biz"]["rows"]}


def _act(c, unit, ym, act, *kinds):
    return c.post(f"{P}/actions/{act}", json=_body(unit, ym, rows=[{"biz_kind": k} for k in kinds]))


def _detail(c, unit, ym, kind):
    r = c.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "yyyymm": ym}, "key": {"biz_kind": kind}, "from": "biz"})
    assert r.status_code == 200, r.text
    return {x["item_name"]: x for x in r.json()["sheets"]["detail"]["rows"]}


def _biz_unit(s):
    return ph.biz_unit(s)


def test_def_rows_and_action_cd(acc, db):  # 5.19 시트 다섯 행, 버튼 [점검][마감][마감취소], Jump 점검내역
    d = acc.get(f"{P}/def").json()["def"]
    assert d["kind"] == "처리" and [a["id"] for a in d["actions"]] == ["check", "close", "cancel"]
    assert [j["id"] for j in d["jumps"]] == ["to_detail"] and all(a["send"] == ["cond"] for a in d["actions"])
    names = {c["name"]: c for c in d["cond"]}
    assert names["acc_unit_seq"]["required"] and names["yyyymm"]["required"]
    rows = _rows(acc, _unit(db), "203101")
    assert list(rows) == ["PURCHASE", "SALES", "PRODUCTION", "LOGISTICS", "ACCEXP"]
    assert [r["biz_label"] for r in rows.values()] == ["구매/외주마감", "영업매출마감", "생산실적마감", "물류(수불)마감", "회계비용전표마감"]
    assert not any(r["is_closed"] for r in rows.values())


def test_action_permission_needs_ac_bizclose(make_user, login_as, db):  # 8 Action권한 AC.BIZCLOSE: 읽기만 있는 그룹은 버튼이 없다
    make_user("buyer", ["구매/수입"])
    c = login_as("buyer")
    assert c.get(f"{P}/def").status_code == 403  # [결산] 회계결산은 구매/수입 그룹에 권한이 없다


def test_accexp_check_close_blocked_then_closed_and_cancel_7_5(acc, db):  # 5.19 ①③ 회계비용전표: 미승인 비용 전표가 0건이어야 마감, 7.5 마감 뒤 날짜 차단
    unit = _unit(db)
    with system_ctx(), db() as s:
        slip = make_slip(s, "20310305-9001", date(2031, 3, 5), [("50100", 10, 0, None, None), ("10100", 0, 10, None, None)], approved=False)
        make_slip(s, "20310305-9002", date(2031, 3, 5), [("10100", 5, 0, None, None), ("25300", 0, 5, "C00003", None)], approved=False)  # 비용 아님
        slip_seq = slip.slip_seq
    r = _act(acc, unit, "203103", "check", "ACCEXP")
    assert r.status_code == 200 and "회계비용전표마감 1건" in r.json()["message"], r.text
    row = _rows(acc, unit, "203103")["ACCEXP"]
    assert row["check_cnt"] == 1 and row["checked_at"] and not row["is_closed"]
    det = _detail(acc, unit, "203103", "ACCEXP")["미승인 비용 전표"]
    assert det["count"] == 1 and det["level"] == "차단" and "20310305-9001" in det["detail"] and det["jump_program"] == "FrmWACSlipList"
    r = _act(acc, unit, "203103", "close", "ACCEXP")
    assert r.status_code == 409 and "1건" in r.json()["message"]
    with system_ctx(), db() as s:
        s.get(type(slip), slip_seq).is_approved = True
    assert _act(acc, unit, "203103", "close", "ACCEXP").status_code == 200
    row = _rows(acc, unit, "203103")["ACCEXP"]
    assert row["is_closed"] and row["closed_at"] and row["closed_by_nm"] and row["check_cnt"] == 0
    with system_ctx(), db() as s:  # 7.5 업무마감(회계비용전표): 마감연월 날짜는 assert_open이 막고 get_close_status가 같은 칸을 읽는다
        with pytest.raises(Conflict, match="회계비용전표마감"):
            services.assert_open(s, date(2031, 3, 20), "ACCEXP", acc_unit_seq=unit)
        assert services.get_close_status(s, on_date=date(2031, 3, 1), acc_unit_seq=unit).biz["ACCEXP"] is True
        assert services.get_close_status(s, on_date=date(2031, 4, 1), acc_unit_seq=unit).biz["ACCEXP"] is False
        services.assert_open(s, date(2031, 4, 20), "ACCEXP", acc_unit_seq=unit)
    assert _act(acc, unit, "203103", "close", "ACCEXP").status_code == 409  # 이미 마감
    assert _act(acc, unit, "203103", "cancel", "ACCEXP").status_code == 200
    with system_ctx(), db() as s:
        services.assert_open(s, date(2031, 3, 20), "ACCEXP", acc_unit_seq=unit)
        assert _rows(acc, unit, "203103")["ACCEXP"]["is_closed"] is False
    assert _act(acc, unit, "203103", "cancel", "ACCEXP").status_code == 409  # 마감되지 않은 업무


def test_cancel_blocked_after_cost_close_started_5_19_4(acc, db):  # 5.19 ④ 원가 결산이 시작되면 업무마감 취소는 막힌다
    unit = _unit(db)
    assert _act(acc, unit, "203102", "close", "ACCEXP").status_code == 200
    with system_ctx(), db() as s:
        s.add(CoCloseRun(acc_unit_seq=unit, yyyymm="203102", close_kind=code("8004", "PJT", session=s), status=code("8005", "진행중", session=s)))
    r = _act(acc, unit, "203102", "cancel", "ACCEXP")
    assert r.status_code == 409 and "원가 결산" in r.json()["message"]
    with system_ctx(), db() as s:  # 결산 결과를 지우면(미실행) 취소할 수 있다
        run = s.scalars(select(CoCloseRun).where(CoCloseRun.yyyymm == "203102")).one()
        run.status = code("8005", "미실행", session=s)
    assert _act(acc, unit, "203102", "cancel", "ACCEXP").status_code == 200


def test_purchase_check_unsettled_in_and_settle_without_slip_5_19(acc, db):  # 5.19 구매/외주: 정산 안 된 입고, 전표 없는 정산
    from erp.modules.pu.models import PuSettle
    from erp.modules.os.models import OsSettle

    with ph.ctx(), db() as s:
        it, u, cu = ph.item(s), ph.unit_ea(s), ph.cust(s)
        biz = _biz_unit(s)
        unit = biz.acc_unit_seq
        in_seq, serl = ph.make_in(s, delv_key=(1, 1), qty="3", cust_seq=cu.cust_seq, item_seq=it.item_seq, unit_code=u.unit_seq,
                                  in_date=date(2031, 4, 10))
        st = PuSettle(settle_no="TPSET-1", doc_kind="PJT", acc_date=date(2031, 4, 11), cust_seq=cu.cust_seq, tax_inv_date=date(2031, 4, 11),
                      evid_code="3007001", settle_unit="5013001",
                      biz_unit_seq=biz.biz_unit_seq)
        os_ = OsSettle(settle_no="TOSET-1", settle_date=date(2031, 4, 12), cust_seq=cu.cust_seq, emp_seq=1, dept_seq=1, biz_unit_seq=biz.biz_unit_seq)
        s.add_all([st, os_])
        s.flush()
        ids = (in_seq, st.settle_seq, os_.settle_seq)
    det = _detail(acc, unit, "203104", "PURCHASE")
    assert det["정산 안 된 구매입고"]["count"] == 1 and det["전표 없는 구매입고정산"]["count"] == 1 and det["전표 없는 외주정산"]["count"] == 1
    assert det["정산 안 된 구매입고"]["jump_program"] == "FrmWPUPjtSettle" and det["전표 없는 외주정산"]["jump_program"] is None
    assert _act(acc, unit, "203104", "close", "PURCHASE").status_code == 409
    with ph.ctx(), db() as s:  # 정산하고 전표를 달면 0건
        row = s.get(PuInRow, (ids[0], 1))
        row.settle_status = code("5008", "정산", session=s)
        s.get(PuSettle, ids[1]).slip_seq = 9001
        s.get(OsSettle, ids[2]).slip_seq = 9002
    assert _act(acc, unit, "203104", "close", "PURCHASE").status_code == 200
    with ph.ctx(), db() as s:
        with pytest.raises(Conflict, match="구매/외주마감"):
            services.assert_open(s, date(2031, 4, 30), "PURCHASE", acc_unit_seq=unit)


def test_sales_check_shipped_invoice_tax_bill_receipt_5_19(acc, db):  # 5.19 영업매출: 전표 없는 출고 거래명세서·세금계산서·입금
    with ph.ctx(), db() as s:
        biz = _biz_unit(s)
        unit = biz.acc_unit_seq
        inv = SlPjtInvoice(inv_no="TINV-1", inv_date=date(2031, 5, 8), is_shipped=True, biz_unit_seq=biz.biz_unit_seq)
        inv2 = SlPjtInvoice(inv_no="TINV-2", inv_date=date(2031, 5, 9), is_shipped=False, biz_unit_seq=biz.biz_unit_seq)  # 출고 전은 세지 않는다
        bill = SlPjtTaxBill(bill_kind="매출", bill_no="TBILL-1", bill_date=date(2031, 5, 10), biz_unit_seq=biz.biz_unit_seq)
        rc = SlPjtReceipt(rcpt_no="TRC-1", rcpt_date=date(2031, 5, 11), biz_unit_seq=biz.biz_unit_seq)
        s.add_all([inv, inv2, bill, rc])
        s.flush()
        ids = (inv.inv_seq, bill.bill_seq, rc.rcpt_seq)
    det = _detail(acc, unit, "203105", "SALES")
    assert [(k, v["count"]) for k, v in det.items()] == [("전표 없는 출고 거래명세서", 1), ("세금계산서가 없는 출고 거래명세서(세금계산서매출)", 0),
                                                         ("전표 없는 세금계산서", 1), ("전표 없는 입금", 1), ("전표 없는 진행률 매출", 0)]
    assert _act(acc, unit, "203105", "close", "SALES").status_code == 409
    # 점검내역 Jump: 열 화면이 있으면 그 화면(문서 하나는 key, 조회는 cond), 건이 0이면 거절
    r = acc.post(f"{P}/jump/to_detail", json={"rows": [det["전표 없는 출고 거래명세서"]]})
    assert r.status_code == 200 and r.json() == {"program_id": "FrmWPJInvoice", "key": {"inv_seq": ids[0]}}
    r = acc.post(f"{P}/jump/to_detail", json={"rows": [det["전표 없는 세금계산서"]]}).json()
    assert r["program_id"] == "FrmWPJTaxBillList" and r["cond"]["bill_date_from"] == "2031-05-01" and r["cond"]["bill_date_to"] == "2031-05-31"
    assert acc.post(f"{P}/jump/to_detail", json={"rows": [det["전표 없는 진행률 매출"]]}).status_code == 422
    with ph.ctx(), db() as s:
        s.get(SlPjtInvoice, ids[0]).slip_seq = 1
        s.get(SlPjtTaxBill, ids[1]).slip_seq = 2
        s.get(SlPjtReceipt, ids[2]).slip_seq = 3
    assert _act(acc, unit, "203105", "close", "SALES").status_code == 200
    with ph.ctx(), db() as s:
        with pytest.raises(Conflict, match="영업매출마감"):
            services.assert_open(s, date(2031, 5, 31), "SALES", acc_unit_seq=unit)


def test_sales_check_tax_bill_sales_invoice_is_not_blocked_5_19(acc, db):
    """5.19 영업매출: 거래명세서매출시점이 세금계산서매출인 거래명세서는 전표를 가질 수 없다(매출은 세금계산서(매출)의 전표가 잡는다).
    그런 거래명세서를 '전표 없는 출고 거래명세서'로 세면 영업매출마감이 영원히 막힌다. 세금계산서가 아직 없으면 경고로만 알린다."""
    with ph.ctx(), db() as s:
        biz = _biz_unit(s)
        unit = biz.acc_unit_seq
        by_bill = code("7006", "세금계산서매출", session=s)
        inv = SlPjtInvoice(inv_no="TINV-B1", inv_date=date(2031, 6, 8), is_shipped=True, biz_unit_seq=biz.biz_unit_seq, sales_point_cd=by_bill)
        s.add(inv)
        s.flush()
        inv_seq = inv.inv_seq
    det = _detail(acc, unit, "203106", "SALES")
    assert det["전표 없는 출고 거래명세서"]["count"] == 0
    warn = det["세금계산서가 없는 출고 거래명세서(세금계산서매출)"]
    assert warn["count"] == 1 and warn["level"] == "경고" and "TINV-B1" in (warn.get("docs") or warn.get("detail") or str(warn))
    with ph.ctx(), db() as s:  # 세금계산서(전표 있음)가 그 거래명세서 행에서 만들어지면 경고도 사라진다
        from erp.modules.pj.models import SlPjtTaxBillRow

        bill = SlPjtTaxBill(bill_kind="매출", bill_no="TBILL-B1", bill_date=date(2031, 6, 8), biz_unit_seq=_biz_unit(s).biz_unit_seq, slip_seq=9101)
        s.add(bill)
        s.flush()
        s.add(SlPjtTaxBillRow(bill_seq=bill.bill_seq, serl=1, from_kind="SLINV", from_seq=inv_seq, from_serl=1))
    det = _detail(acc, unit, "203106", "SALES")
    assert det["세금계산서가 없는 출고 거래명세서(세금계산서매출)"]["count"] == 0
    assert _act(acc, unit, "203106", "close", "SALES").status_code == 200


def test_production_check_cancel_releases_hold_5_19_5(acc, db):  # 5.19 생산실적: MES 수신 오류·생산입고 대기, ⑤ 취소하면 보류된 수신을 푼다
    unit = _unit(db)
    with system_ctx(), db() as s:
        biz = _biz_unit(s)
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-MES-03", if_key="R-1", erp_result=result_value("실패"),
                    created_at=datetime(2031, 7, 5, 9, 0)))
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-MES-02", if_key="X", erp_result=result_value("실패"),
                    created_at=datetime(2031, 7, 5, 9, 0)))  # 실적 수신이 아니다
        s.add(PdWorkResult(result_no="TWR-1", source=code("6013", "MES", session=s), work_date=date(2031, 7, 6), wo_seq=1, item_seq=1,
                           in_status=code("6015", "입고대기", session=s), biz_unit_seq=biz.biz_unit_seq))
        s.add(PdWorkResult(result_no="TWR-2", source=code("6013", "MES", session=s), work_date=date(2031, 7, 6), wo_seq=1, item_seq=1,
                           in_status=code("6015", "입고대기", session=s), is_canceled=True, biz_unit_seq=biz.biz_unit_seq))  # 취소된 실적
    det = _detail(acc, unit, "203107", "PRODUCTION")
    assert [(k, v["count"]) for k, v in det.items()] == [("MES 수신 오류(실적·공수·입고대상·자재투입)", 1), ("생산입고 대기 실적", 1)]
    assert det["생산입고 대기 실적"]["jump_program"] == "FrmWPDProdInWait"
    assert _act(acc, unit, "203107", "close", "PRODUCTION").status_code == 409
    with system_ctx(), db() as s:  # 뒤에 성공한 기록이 있으면 풀린 오류, 입고가 끝나면 0건
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-MES-03", if_key="R-1", erp_result=result_value("성공"),
                    created_at=datetime(2031, 7, 6, 9, 0)))
        s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == "TWR-1")).one().in_status = code("6015", "입고완료", session=s)
    assert _act(acc, unit, "203107", "close", "PRODUCTION").status_code == 200
    with system_ctx(), db() as s:
        with pytest.raises(Conflict, match="생산실적마감"):
            services.assert_open(s, date(2031, 7, 15), "PRODUCTION", acc_unit_seq=unit)
        s.add(IfOutbox(direction=code("1025", "받음", session=s), if_no="IF-MES-03", if_key="R-2", state=code("1010", "보류", session=s),
                       hold_reason="생산실적마감 203107"))
        s.add(IfOutbox(direction=code("1025", "받음", session=s), if_no="IF-MES-03", if_key="R-3", state=code("1010", "보류", session=s),
                       hold_reason="생산실적마감 203108"))  # 다른 달의 보류는 그대로
    r = _act(acc, unit, "203107", "cancel", "PRODUCTION")
    assert r.status_code == 200 and r.json()["result"]["released"] == 1
    with system_ctx(), db() as s:
        st = {o.if_key: o.state for o in s.scalars(select(IfOutbox).where(IfOutbox.if_key.in_(["R-2", "R-3"])))}
        assert st["R-2"] == code("1010", "대기", session=s) and st["R-3"] == code("1010", "보류", session=s)


def test_logistics_close_calls_04_and_shows_its_checks_5_19_2(acc, db):  # 5.19 ② 물류(수불): 04 수불마감을 부르고 04 점검을 차단·경고 그대로 보인다
    unit = _unit(db)
    with system_ctx(), db() as s:
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-MES-02", if_key="E-1", erp_result=result_value("실패"),
                    created_at=datetime(2031, 9, 3, 9, 0)))
        s.flush()
    det = _detail(acc, unit, "203109", "LOGISTICS")
    assert [(v["level"], v["count"]) for v in det.values()] == [("차단", 1), ("차단", 0), ("경고", 0), ("경고", 0), ("경고", 0), ("경고", 0)]
    assert det["MES 수신 오류"]["jump_program"] == "FrmWIFLogList"
    row = _rows(acc, unit, "203109")["LOGISTICS"]
    assert row["check_cnt"] == 1  # 차단 건수만
    r = _act(acc, unit, "203109", "close", "LOGISTICS")
    assert r.status_code == 409 and "MES 수신 오류" in r.json()["message"]
    with system_ctx(), db() as s:  # 오류를 푼다(뒤에 성공 기록)
        s.add(IfLog(direction=code("1025", "받음", session=s), if_no="IF-MES-02", if_key="E-1", erp_result=result_value("성공"),
                    created_at=datetime(2031, 9, 4, 9, 0)))
    assert _act(acc, unit, "203109", "close", "LOGISTICS").status_code == 200
    with system_ctx(), db() as s:
        closed = list(s.scalars(select(LgClose).where(LgClose.close_ym == "203109", LgClose.is_closed.is_(True))))
        units = list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == unit, DaBizUnit.use_yn.is_(True))))
        assert {c.biz_unit_seq for c in closed} == set(units) and len(closed) == 2 * len(units)  # 자재·제상품 둘 다
        assert services.get_close_status(s, on_date=date(2031, 9, 1), acc_unit_seq=unit).biz["LOGISTICS"] is True
        assert s.scalars(select(AcBizClose).where(AcBizClose.biz_kind == "LOGISTICS")).first() is None  # 05 테이블에는 저장하지 않는다
    row = _rows(acc, unit, "203109")["LOGISTICS"]
    assert row["is_closed"] and row["closed_at"] and row["closed_by_nm"]
    assert _act(acc, unit, "203109", "close", "LOGISTICS").status_code == 409
    assert _act(acc, unit, "203109", "cancel", "LOGISTICS").status_code == 200
    with system_ctx(), db() as s:
        assert services.get_close_status(s, on_date=date(2031, 9, 1), acc_unit_seq=unit).biz["LOGISTICS"] is False


def test_logistics_cancel_blocked_after_cost_close_5_19_4(acc, db):  # 5.19 ④ 04 수불마감 취소도 원가마감이 끝난 달은 막힌다
    unit = _unit(db)
    assert _act(acc, unit, "203110", "close", "LOGISTICS").status_code == 200
    with system_ctx(), db() as s:
        s.add(CoClose(acc_unit_seq=unit, yyyymm="203110", close_kind=code("8004", "PJT", session=s), is_closed=True))
    r = _act(acc, unit, "203110", "cancel", "LOGISTICS")
    assert r.status_code == 409 and "원가" in r.json()["message"]
    with system_ctx(), db() as s:
        assert services.get_close_status(s, on_date=date(2031, 10, 1), acc_unit_seq=unit).biz["LOGISTICS"] is True


def test_several_rows_all_or_nothing_and_input_checks(acc, db):  # 5.19 여러 행 마감은 하나라도 막히면 아무것도 마감하지 않는다. 행·조건 검사
    unit = _unit(db)
    with system_ctx(), db() as s:
        make_slip(s, "20311105-9001", date(2031, 11, 5), [("50100", 10, 0, None, None), ("10100", 0, 10, None, None)], approved=False)
    r = _act(acc, unit, "203111", "close", "ACCEXP", "SALES")
    assert r.status_code == 409
    assert _rows(acc, unit, "203111")["SALES"]["is_closed"] is False
    assert acc.post(f"{P}/actions/close", json=_body(unit, "203111", rows=[])).status_code == 422  # 행을 고르지 않음
    assert acc.post(f"{P}/actions/close", json={"rows": [{"biz_kind": "SALES"}]}).status_code == 422  # 조건이 오지 않음
    assert _act(acc, unit, "203111", "close", "NOPE").status_code == 422
    assert acc.post(f"{P}/query", json={"cond": {"acc_unit_seq": unit, "yyyymm": "2031-13"}}).status_code == 422


def test_closing_change_is_logged(acc, db):  # 6.16 끝: 마감과 취소 이력은 변경 이력으로 남는다
    from erp.modules.sy.models import SyDataChangeLog

    unit = _unit(db)
    assert _act(acc, unit, "203112", "close", "ACCEXP").status_code == 200
    assert _act(acc, unit, "203112", "cancel", "ACCEXP").status_code == 200
    with db() as s:
        logs = list(s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "ac_biz_close")))
        assert [l.work_kind for l in logs] == ["추가", "수정"] and "is_closed" in logs[1].changes
