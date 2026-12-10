"""자동전표 만들기·지우기·승인 (ERP 05 3.5·4.4·7.1~7.5절, ac/services.py의 계약 처리).

전표유형별 분개는 7.2절 표의 차변·대변·CC·원가항목과 대조한다(금액은 7.2절의 시연 프로젝트 예).
"""

from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound

from erp.modules.ac import services
from erp.modules.ac.models import AcBizClose, AcClose, AcSlip

from .slipfix import acc_unit, acct, cust, item, journal, project, other_cc, req, rows_of, slip_type
from .slipkit import system_ctx

L = services.AutoSlipLine


@pytest.fixture()
def origin_calls():
    """시험용 원천 종류 TSTORG의 알림을 모은다(끝나면 등록을 지운다)."""
    calls = []
    services.register_slip_origin("TSTORG", on_posted=lambda s, o, sl, no: calls.append(("posted", o, sl, no)),
                                  on_deleted=lambda s, o, sl: calls.append(("deleted", o, sl)) or True)
    yield calls
    services.SLIP_ORIGINS.pop("TSTORG", None)


# ---------------------------------------------------------------- 7.2절 유형별 분개


def test_purchase_settle_7_2_no2(db, origin_calls):  # 7.2 #2 구매매입정산처리: 원재료·부가세대급금 / 외상매입금(거래처). CC·원가항목 없음
    with system_ctx(), db() as s:
        c2 = cust(s, "C00002").cust_seq
        ev = code("3007", "전자세금계산서(일반과세)")
        lines = [L({"SUPPLY": 20_000_000, "VAT": 2_000_000}, cust_seq=c2, item_seq=item(s, "TB-SA210A1-508").item_seq, evidence_cd=ev,
                   origin_serl=1),
                 L({"SUPPLY": 11_200_000, "VAT": 1_120_000}, cust_seq=c2, item_seq=item(s, "TB-SA210A1-508").item_seq, evidence_cd=ev,
                   origin_serl=2)]
        r = services.create_auto_slip(s, req(s, "구매매입정산처리", lines, origin=("TSTORG", 11)))
        assert r.saved and r.slip_no.startswith("20261215-") and len(r.slip_no) == 13
        assert r.is_approved and r.acct_slip_no.startswith("20261215-")  # 자동승인(3.5절)
        # 원재료는 행별, 부가세는 건별(한 행), 외상매입금은 거래처별(한 행)
        assert journal(s, r.slip_seq) == [("15300", 20_000_000, 0, "C00002"), ("15300", 11_200_000, 0, "C00002"),
                                          ("13500", 3_120_000, 0, "C00002"), ("25100", 0, 34_320_000, "C00002")]
        rows = rows_of(s, r.slip_seq)
        assert all(x.cc_seq is None and x.cost_item_kind is None and x.pjt_seq is None for x in rows)
        assert rows[2].evidence_cd == ev and rows[0].evidence_cd is None  # 증빙원천: 부가세·채무 행만
        assert [x.origin_serl for x in rows] == [1, 2, None, None]
        assert rows[3].mgmt1_value == "C00002"  # 관리항목 거래처(값원천 거래처) = 거래처코드
        slip = s.get(AcSlip, r.slip_seq)
        assert (slip.origin_kind, slip.origin_seq, slip.dr_total, slip.cr_total) == ("TSTORG", 11, 34_320_000, 34_320_000)
        assert origin_calls == [("posted", 11, r.slip_seq, r.slip_no)]  # on_posted
        s.rollback()


def test_tax_bill_sales_7_2_no3(db):  # 7.2 #3 세금계산서매출: 외상매출금 / 제품매출·부가세예수금, 원가항목 = 행의 호기(채권은 프로젝트)
    with system_ctx(), db() as s:
        p, (u1, u2), _ = project(s, "HRS-T001")
        c1 = cust(s).cust_seq
        lines = [L({"SUPPLY": 1_200_000_000, "VAT": 120_000_000}, cust_seq=c1, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq,
                   item_seq=u1.item_seq, summary_vars={"세금계산서번호": "TB-0001"})]
        r = services.create_auto_slip(s, req(s, "세금계산서매출", lines, origin=("SLTAXBILL", 901)))
        assert journal(s, r.slip_seq) == [("10800", 1_320_000_000, 0, "C00001"), ("40100", 0, 1_200_000_000, "C00001"),
                                          ("25500", 0, 120_000_000, "C00001")]
        recv, sales, vat = rows_of(s, r.slip_seq)
        assert (code("3004", "프로젝트"), p.pjt_seq, p.pjt_seq, None) == (recv.cost_item_kind, recv.cost_item_seq, recv.pjt_seq, recv.unit_seq)
        assert (code("3004", "호기"), u1.unit_seq, p.pjt_seq, u1.unit_seq) == (sales.cost_item_kind, sales.cost_item_seq, sales.pjt_seq,
                                                                             sales.unit_seq)  # 7.3절
        assert vat.cost_item_kind is None and vat.pjt_seq is None
        assert "HRS-T001" in recv.summary and "2026-12-15" in recv.summary  # 적요형식 {원천일} {거래처} {프로젝트번호}
        assert recv.mgmt2_value == "TB-0001" and vat.mgmt1_value == "TB-0001"  # 관리항목 세금계산서번호
        assert all(x.cc_seq is None for x in (recv, sales, vat))  # 매출·채권 행은 비용 행이 아니라 CC를 맞추지 않는다
        s.rollback()


def test_receipt_7_2_no4_clears_bill_and_advance(db):  # 7.2 #4 입금: 입금구분 계정 / 외상매출금(반제). 선수 입금은 선수금. 7.6 잔액
    with system_ctx(), db() as s:
        p, (u1, _), _ = project(s, "HRS-T002")
        c1 = cust(s).cust_seq
        bill = services.create_auto_slip(s, req(s, "세금계산서매출", [L({"SUPPLY": 1_200_000_000, "VAT": 120_000_000}, cust_seq=c1,
                                                                    pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=u1.item_seq)],
                                                origin=("SLTAXBILL", 902), d=date(2026, 12, 15)))
        rcv = rows_of(s, bill.slip_seq)[0]
        bank = code("3005", "보통예금")
        r = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 500_000_000}, cust_seq=c1, pjt_seq=p.pjt_seq, recv_kind=bank,
                                                          clear_slip_seq=rcv.slip_seq, clear_serl=rcv.serl)],
                                             origin=("SLRECEIPT", 903), d=date(2026, 12, 28)))
        assert journal(s, r.slip_seq) == [("10300", 500_000_000, 0, "C00001"), ("10800", 0, 500_000_000, "C00001")]
        dr, cr = rows_of(s, r.slip_seq)
        assert (cr.clear_slip_seq, cr.clear_serl) == (rcv.slip_seq, rcv.serl) and dr.clear_slip_seq is None  # 반제는 채권 행에만
        assert cr.pjt_seq == p.pjt_seq and cr.cost_item_kind == code("3004", "프로젝트")
        bal = services.get_cust_balance(s, cust_seq=c1, as_of=date(2026, 12, 31), acct_seqs=[acct(s, "10800").acct_seq])
        assert bal[0].balance == 820_000_000  # 7.6절 예
        # 세금계산서 없는 선수 입금 → 선수금(settle_kind)
        adv = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 100_000_000}, cust_seq=c1, recv_kind=code("3005", "현금"),
                                                            settle_kind="ADVANCE_ACCT")], origin=("SLRECEIPT", 904)))
        assert journal(s, adv.slip_seq) == [("10100", 100_000_000, 0, "C00001"), ("25900", 0, 100_000_000, "C00001")]
        # 반제 대상도 선수 구분도 없으면 외상매출금 대변의 미지정 반제
        un = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 1_000}, cust_seq=c1, recv_kind=bank)], origin=("SLRECEIPT", 905)))
        assert journal(s, un.slip_seq)[1] == ("10800", 0, 1_000, "C00001") and rows_of(s, un.slip_seq)[1].clear_slip_seq is None
        s.rollback()


def test_invoice_sales_7_2_no10_second_phase_type(db):  # 7.2 #10 출고매출(2차 유형): 선수금 / 제품매출, 원가항목 = 호기
    with system_ctx(), db() as s:
        t = slip_type(s, "출고매출")
        with pytest.raises(Conflict, match="사용 중지"):  # 2차 유형은 사용 중지(3.5절 차수)
            services.create_auto_slip(s, req(s, "출고매출", [L({"SUPPLY": 1})]))
        t.use_yn = True
        p, (u1, _), _ = project(s, "HRS-T003")
        r = services.create_auto_slip(s, req(s, "출고매출", [L({"SUPPLY": 1_200_000_000}, cust_seq=cust(s).cust_seq, pjt_seq=p.pjt_seq,
                                                            unit_seq=u1.unit_seq, item_seq=u1.item_seq)], origin=("SLINV", 906)))
        assert journal(s, r.slip_seq) == [("25900", 1_200_000_000, 0, "C00001"), ("40100", 0, 1_200_000_000, "C00001")]
        assert all(x.unit_seq == u1.unit_seq and x.cost_item_kind == code("3004", "호기") for x in rows_of(s, r.slip_seq))
        s.rollback()


def test_tax_bill_claim_7_2_no11_settle_kind(db):  # 7.2 #11 세금계산서청구: 정산계정 = 선수금(납품기준) 또는 미수금(진행률)
    with system_ctx(), db() as s:
        slip_type(s, "세금계산서청구").use_yn = True
        p, _, _ = project(s, "HRS-T004")
        base = dict(cust_seq=cust(s).cust_seq, pjt_seq=p.pjt_seq)
        a = services.create_auto_slip(s, req(s, "세금계산서청구", [L({"SUPPLY": 100, "VAT": 10}, **base)], origin=("SLTAXBILL", 907)))
        assert [j[:3] for j in journal(s, a.slip_seq)] == [("10800", 110, 0), ("25900", 0, 100), ("25500", 0, 10)]
        b = services.create_auto_slip(s, req(s, "세금계산서청구", [L({"SUPPLY": 100, "VAT": 10}, settle_kind="PROG_RECV_ACCT", **base)],
                                             origin=("SLTAXBILL", 908)))
        assert [j[:3] for j in journal(s, b.slip_seq)] == [("10800", 110, 0), ("12000", 0, 100), ("25500", 0, 10)]
        s.rollback()


def test_project_cost_slip_7_2_no7_close_slip(db):  # 7.2 #7 프로젝트원가전표(06 결산): 재공품 / 집합계정 3개, 원가항목 = 프로젝트
    with system_ctx(), db() as s:
        p, _, cc = project(s, "HRS-T005")
        lines = [L({"COST": 52_880_000}, pjt_seq=p.pjt_seq, acct_seq=acct(s, "59100").acct_seq),
                 L({"COST": 26_000_000}, pjt_seq=p.pjt_seq, acct_seq=acct(s, "59200").acct_seq),
                 L({"COST": 58_200_000}, pjt_seq=p.pjt_seq, acct_seq=acct(s, "59300").acct_seq)]
        r = services.create_auto_slip(s, req(s, "프로젝트원가전표", lines, origin=("COCLOSE", 77), close_run_seq=77, d=date(2026, 12, 31)))
        assert journal(s, r.slip_seq) == [("16900", 137_080_000, 0, None), ("59100", 0, 52_880_000, None),
                                          ("59200", 0, 26_000_000, None), ("59300", 0, 58_200_000, None)]
        assert not r.is_approved and r.acct_slip_no is None  # 결산 전표는 자동승인 끔(3.5절)
        rows = rows_of(s, r.slip_seq)
        assert all(x.cc_seq == cc.cc_seq and x.pjt_seq == p.pjt_seq and x.cost_item_kind == code("3004", "프로젝트") for x in rows)
        assert s.get(AcSlip, r.slip_seq).close_run_seq == 77
        # 결산처리 화면이 저장 뒤 같은 사용자 이름으로 승인(3.5절). 기표불가 집합계정도 결산전표 유형이라 승인 검사를 지난다(7.1절)
        ar = services.approve_slip(s, r.slip_seq, user_seq=None)
        assert ar.acct_slip_no.startswith("20261231-")
        s.rollback()


def test_material_transfer_7_2_no6_and_cogs_no8(db):  # 7.2 #6 재료비대체(원재료비/원재료, CC = 활동센터, 원가항목 = 호기), #8 매출원가
    with system_ctx(), db() as s:
        p, (u1, _), cc = project(s, "HRS-T006")
        mat = item(s, "TB-SA210A1-508").item_seq
        r = services.create_auto_slip(s, req(s, "프로젝트재료비대체", [L({"COST": 52_880_000}, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq,
                                                                         item_seq=mat)], origin=("COCLOSE", 78)))
        assert journal(s, r.slip_seq) == [("50100", 52_880_000, 0, None), ("15300", 0, 52_880_000, None)]
        d, c = rows_of(s, r.slip_seq)
        assert d.cc_seq == cc.cc_seq and d.unit_seq == u1.unit_seq and d.cost_type == code("3001", "제조")
        assert c.cc_seq is None and c.cost_item_kind is None
        m = services.create_auto_slip(s, req(s, "프로젝트매출원가전표", [L({"COST": 361_762_857}, pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq)],
                                             origin=("COCLOSE", 79)))
        assert journal(s, m.slip_seq) == [("45500", 361_762_857, 0, None), ("16900", 0, 361_762_857, None)]
        assert all(x.unit_seq == u1.unit_seq for x in rows_of(s, m.slip_seq))
        s.rollback()


# ---------------------------------------------------------------- 4.4절 흐름과 오류


def test_preview_and_draft_save_4_4(db, origin_calls):  # 자동분개: preview → 창에서 적요를 고쳐 저장
    with system_ctx(), db() as s:
        c2 = cust(s, "C00002").cust_seq
        rq = req(s, "구매매입정산처리", [L({"SUPPLY": 1_000, "VAT": 100}, cust_seq=c2, item_seq=item(s, "TB-SA210A1-508").item_seq)])
        pv = services.create_auto_slip(s, rq, preview=True)
        assert not pv.saved and pv.slip_seq is None and len(pv.draft.rows) == 3
        assert s.scalars(select(AcSlip).where(AcSlip.origin_kind == "TSTORG")).first() is None and origin_calls == []
        pv.draft.rows[0].summary = "고친 적요"
        r = services.create_auto_slip(s, rq, draft=pv.draft)
        assert rows_of(s, r.slip_seq)[0].summary == "고친 적요"
        # 5.16절 통제: 계정금액 변경불가·회계일 변경불가
        rq2 = req(s, "구매매입정산처리", rq.lines, origin=("TSTORG", 2))
        d2 = services.create_auto_slip(s, rq2, preview=True).draft
        d2.rows[0].dr_amt += 1
        d2.rows[2].cr_amt += 1
        with pytest.raises(Conflict, match="계정금액 변경불가"):
            services.create_auto_slip(s, rq2, draft=d2)
        d3 = services.create_auto_slip(s, rq2, preview=True).draft
        d3.head.acct_date = date(2026, 12, 16)
        with pytest.raises(Conflict, match="회계일 변경불가"):
            services.create_auto_slip(s, rq2, draft=d3)
        s.rollback()


def test_create_errors(db):  # 4.4 같은 원천에 전표 하나, 수기분개 유형 불가, 없는 유형·회계단위, 계정 결정 실패(Invalid)
    with system_ctx(), db() as s:
        c1 = cust(s).cust_seq
        line = L({"RECEIPT": 10}, cust_seq=c1, recv_kind=code("3005", "현금"))
        services.create_auto_slip(s, req(s, "입금", [line], origin=("SLRECEIPT", 1)))
        with pytest.raises(Conflict, match="이미 있습니다"):
            services.create_auto_slip(s, req(s, "입금", [line], origin=("SLRECEIPT", 1)))
        with pytest.raises(Conflict, match="수기분개"):
            services.create_auto_slip(s, req(s, "일반전표", [line], origin=("SLRECEIPT", 2)))
        with pytest.raises(NotFound):
            services.create_auto_slip(s, req(s, "없는유형", [line], origin=("SLRECEIPT", 3)))
        with pytest.raises(NotFound):
            services.create_auto_slip(s, services.AutoSlipRequest("입금", 99999, date(2026, 12, 1), "SLRECEIPT", 4, [line]))
        with pytest.raises(Invalid):
            services.create_auto_slip(s, req(s, "입금", [], origin=("SLRECEIPT", 5)))
        with pytest.raises(Invalid) as e:  # 입금구분이 없어 입금구분 계정을 못 정한다
            services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, cust_seq=c1)], origin=("SLRECEIPT", 6)))
        assert e.value.errors[0].block == "lines" and e.value.errors[0].row == 0 and e.value.errors[0].field == "recv_kind"
        with pytest.raises(Invalid) as e:  # 7.1 거래처필수: 채권 계정에 거래처가 없다
            services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, recv_kind=code("3005", "현금"))], origin=("SLRECEIPT", 7)))
        assert any(x.field == "cust_seq" and x.block == "rows" for x in e.value.errors)
        s.rollback()


def test_7_3_cost_item_cc_switch_notice(db):  # 7.3 원가항목이 프로젝트·호기인 비용 행의 CC는 활동센터로 바꾸고 알린다
    with system_ctx(), db() as s:
        slip_type(s, "외주정산처리").use_yn = True
        p, (u1, _), cc = project(s, "HRS-T007")
        gen = other_cc(s)
        rq = req(s, "외주정산처리", [L({"SUPPLY": 30_000_000, "VAT": 3_000_000}, cust_seq=cust(s, "C00002").cust_seq, pjt_seq=p.pjt_seq,
                                     unit_seq=u1.unit_seq, cc_seq=gen.cc_seq, acct_seq=acct(s, "53300").acct_seq)], origin=("OSSETTLE", 1))
        r = services.create_auto_slip(s, rq)
        first = rows_of(s, r.slip_seq)[0]
        assert first.cc_seq == cc.cc_seq and first.unit_seq == u1.unit_seq and first.pjt_seq == p.pjt_seq
        assert any("활동센터" in n for n in r.draft.notices)
        assert journal(s, r.slip_seq) == [("53300", 30_000_000, 0, "C00002"), ("13500", 3_000_000, 0, "C00002"),
                                          ("25100", 0, 33_000_000, "C00002")]
        s.rollback()


def test_7_1_unit_of_unconfirmed_project_rejected(db):  # 7.1 원가항목 호기가 확정된 프로젝트의 호기가 아니면 거절
    with system_ctx(), db() as s:
        p, (u1, _), _ = project(s, "HRS-T008", status="작성")
        with pytest.raises(Invalid, match="확정"):
            services.create_auto_slip(s, req(s, "세금계산서매출", [L({"SUPPLY": 100, "VAT": 10}, cust_seq=cust(s).cust_seq,
                                                                  pjt_seq=p.pjt_seq, unit_seq=u1.unit_seq, item_seq=u1.item_seq)]))
        s.rollback()


def test_7_1_not_postable_only_close_slip(db):  # 7.1 기표가능: 집합계정은 결산전표 유형만
    with system_ctx(), db() as s:
        slip_type(s, "외주정산처리").use_yn = True
        p, _, _ = project(s, "HRS-T009")
        with pytest.raises(Invalid, match="기표할 수 없습니다"):
            services.create_auto_slip(s, req(s, "외주정산처리", [L({"SUPPLY": 10, "VAT": 1}, cust_seq=cust(s).cust_seq, pjt_seq=p.pjt_seq,
                                                                  acct_seq=acct(s, "59100").acct_seq)], origin=("OSSETTLE", 2)))
        s.rollback()


# ---------------------------------------------------------------- 7.5 마감


def test_7_5_input_close_and_close_slip_exception(db):
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        s.add(AcClose(acc_unit_seq=unit, yyyymm="202612", input_closed=True))
        s.flush()
        c1 = cust(s).cust_seq
        with pytest.raises(Conflict, match="전표입력 월마감"):
            services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, cust_seq=c1, recv_kind=code("3005", "현금"))]))
        p, _, _ = project(s, "HRS-T010")  # 결산전표 유형은 전표입력 월마감의 예외
        r = services.create_auto_slip(s, req(s, "프로젝트원가전표", [L({"COST": 5}, pjt_seq=p.pjt_seq, acct_seq=acct(s, "59100").acct_seq)],
                                             origin=("COCLOSE", 80)))
        assert r.saved
        s.get(AcClose, (unit, "202612")).approve_closed = True  # 전표승인 월마감도 결산전표는 예외
        s.flush()
        services.approve_slip(s, r.slip_seq, user_seq=None)
        s.get(AcClose, (unit, "202612")).super_closed = True  # 회계SuperUser 월마감은 예외 없음
        s.flush()
        with pytest.raises(Conflict, match="SuperUser"):
            services.cancel_slip_approval(s, r.slip_seq, user_seq=1)
        s.rollback()


def test_7_5_acc_expense_close_only_cost_accounts(db):  # 7.5 회계비용전표마감: 비용구분 있는 계정의 전표만
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        s.add(AcBizClose(acc_unit_seq=unit, yyyymm="202612", biz_kind="ACCEXP", is_closed=True))
        s.flush()
        c1 = cust(s).cust_seq
        r = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, cust_seq=c1, recv_kind=code("3005", "현금"))]))
        assert r.saved  # 비용 계정이 없다
        slip_type(s, "외주정산처리").use_yn = True
        p, _, _ = project(s, "HRS-T011")
        with pytest.raises(Conflict, match="회계비용전표마감"):
            services.create_auto_slip(s, req(s, "외주정산처리", [L({"SUPPLY": 10, "VAT": 1}, cust_seq=c1, pjt_seq=p.pjt_seq,
                                                                  acct_seq=acct(s, "53300").acct_seq)], origin=("OSSETTLE", 3)))
        s.rollback()


def test_7_5_cost_close_blocks_close_slip(db, monkeypatch):  # 7.5 원가마감(06 co_close)이 끝나면 결산전표를 바꿀 수 없다
    from erp.modules.co import services as co_services

    monkeypatch.setattr(co_services, "is_cost_closed", lambda s, **kw: True)
    with system_ctx(), db() as s:
        p, _, _ = project(s, "HRS-T012")
        with pytest.raises(Conflict, match="원가마감"):
            services.create_auto_slip(s, req(s, "프로젝트원가전표", [L({"COST": 5}, pjt_seq=p.pjt_seq, acct_seq=acct(s, "59100").acct_seq)],
                                             origin=("COCLOSE", 81)))
        s.rollback()


# ---------------------------------------------------------------- 4.4 지우기, 5.18·7.4 승인·승인취소


def _allow_delete_on_05(s, slip) -> None:
    """그 전표의 유형에서 "전표에서 삭제불가" 통제를 끈다(05 화면에서 지울 수 있는 유형으로 본다). 테스트는 끝에 롤백한다."""
    from erp.modules.ac import slip_services as ss

    ss.slip_type_of(s, slip).ctl_no_delete = False
    s.flush()


def test_delete_auto_slip_4_4(db, origin_calls):
    with system_ctx(), db() as s:
        c1 = cust(s).cust_seq
        r = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, cust_seq=c1, recv_kind=code("3005", "현금"))]))
        res = services.delete_auto_slip(s, r.slip_seq, origin_kind="TSTORG", origin_seq=1)
        assert not res.ok and "승인" in res.reason  # 자동승인된 전표는 먼저 승인취소
        assert not services.delete_auto_slip(s, r.slip_seq, origin_kind="TSTORG", origin_seq=2).ok  # 원천이 다르다
        services.cancel_slip_approval(s, r.slip_seq, user_seq=None)
        slip = s.get(AcSlip, r.slip_seq)
        assert not slip.is_approved and slip.acct_slip_no is None
        # 입금 전표유형은 "전표에서 삭제불가"다: 05 쪽에서 온 삭제(notify_origin=True)는 거절되고 전표가 남는다(4.4절)
        res = services.delete_auto_slip(s, r.slip_seq, origin_kind="TSTORG", origin_seq=1, notify_origin=True)
        assert not res.ok and "삭제불가" in res.reason and s.get(AcSlip, r.slip_seq) is not None
        _allow_delete_on_05(s, slip)  # 삭제 가능 유형(구매매입정산처리·외주정산처리처럼 통제가 꺼진 유형)이면 05가 지우고 원천에 알린다
        res = services.delete_auto_slip(s, r.slip_seq, origin_kind="TSTORG", origin_seq=1, notify_origin=True)
        assert res.ok and res.slip_no == r.slip_no and s.get(AcSlip, r.slip_seq) is None
        assert ("deleted", 1, r.slip_seq) in origin_calls
        with pytest.raises(NotFound):
            services.delete_auto_slip(s, r.slip_seq)
        s.rollback()


def test_delete_notify_failure_raises(db):  # 4.4 2번: 통지가 실패하면 전표 삭제도 되돌린다(Conflict)
    services.register_slip_origin("TSTORG", on_deleted=lambda s, o, sl: False)
    try:
        with system_ctx(), db() as s:
            r = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, cust_seq=cust(s).cust_seq, recv_kind=code("3005", "현금"))]))
            services.cancel_slip_approval(s, r.slip_seq, user_seq=None)
            _allow_delete_on_05(s, s.get(AcSlip, r.slip_seq))
            with pytest.raises(Conflict, match="비우지 못해"):
                services.delete_auto_slip(s, r.slip_seq, notify_origin=True)
            s.rollback()
    finally:
        services.SLIP_ORIGINS.pop("TSTORG", None)


def test_delete_blocked_when_cleared_by_receipt(db):  # [자체] 반제된 행이 있는 전표는 반제한 전표보다 먼저 지울 수 없다
    with system_ctx(), db() as s:
        c1 = cust(s).cust_seq
        p, (u1, _), _ = project(s, "HRS-T013")
        bill = services.create_auto_slip(s, req(s, "세금계산서매출", [L({"SUPPLY": 100, "VAT": 10}, cust_seq=c1, pjt_seq=p.pjt_seq,
                                                                     unit_seq=u1.unit_seq, item_seq=u1.item_seq)], origin=("SLTAXBILL", 1)))
        services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 50}, cust_seq=c1, recv_kind=code("3005", "현금"),
                                                     clear_slip_seq=bill.slip_seq, clear_serl=1)], origin=("SLRECEIPT", 1)))
        services.cancel_slip_approval(s, bill.slip_seq, user_seq=None)
        res = services.delete_auto_slip(s, bill.slip_seq)
        assert not res.ok and "반제" in res.reason
        s.rollback()


def test_approve_rules_5_18_7_4(db):  # 회계일로 회계전표번호, 결재연동 유형은 결재로만, 번호 재사용 안 함
    with system_ctx(), db() as s:
        c1 = cust(s).cust_seq
        r = services.create_auto_slip(s, req(s, "입금", [L({"RECEIPT": 10}, cust_seq=c1, recv_kind=code("3005", "현금"))],
                                             d=date(2026, 11, 20)))
        first = r.acct_slip_no
        assert first.startswith("20261120-")
        with pytest.raises(Conflict, match="이미 승인"):
            services.approve_slip(s, r.slip_seq, user_seq=None)
        services.cancel_slip_approval(s, r.slip_seq, user_seq=None)
        with pytest.raises(Conflict, match="승인되지 않았습니다"):
            services.cancel_slip_approval(s, r.slip_seq, user_seq=None)
        again = services.approve_slip(s, r.slip_seq, user_seq=None, approve_date=date(2026, 12, 3))
        assert again.acct_slip_no.startswith("20261120-") and again.acct_slip_no != first  # 회계일 기준, 번호를 다시 쓰지 않는다
        assert again.approved_at.date() == date(2026, 12, 3)  # 승인일
        # 결재연동 유형(일반전표)은 승인처리로 승인되지 않는다
        from .slipkit import make_slip

        gen = make_slip(s, "20261120-9001", date(2026, 11, 20), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)],
                        approved=False)
        with pytest.raises(Conflict, match="결재"):
            services.approve_slip(s, gen.slip_seq, user_seq=None)
        s.rollback()


def test_approve_by_appr_checks_7_4(db):  # 7.4 승인 검사: 계정과목 사용중지·거래처 거래중지면 결재 완료 승인도 거절
    from .slipkit import make_slip
    from erp.modules.da.models import DaCust

    with system_ctx(), db() as s:
        gen = make_slip(s, "20261120-9002", date(2026, 11, 20), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)],
                        approved=False)
        s.get(DaCust, cust(s, "C00003").cust_seq).trade_status = code("1104", "거래중지")
        s.flush()
        with pytest.raises(Invalid, match="행 002의 거래처 .*거래중지"):
            services.approve_slip(s, gen.slip_seq, user_seq=None, by_appr=True)
        s.get(DaCust, cust(s, "C00003").cust_seq).trade_status = code("1104", "거래중")
        acct(s, "10100").use_yn = False
        s.flush()
        with pytest.raises(Invalid, match="사용 중지"):
            services.approve_slip(s, gen.slip_seq, user_seq=None, by_appr=True)
        acct(s, "10100").use_yn = True
        s.flush()
        assert services.approve_slip(s, gen.slip_seq, user_seq=None, by_appr=True).acct_slip_no
        s.rollback()


def test_etc_out_7_2_no5_use_dept_cc(db):  # 7.2 #5 기타입출고전표_자재: 처리계정 / 원재료, CC = 사용부서의 코스트센터, 원가항목 = 프로젝트
    from erp.modules.co.models import CoCostCenter
    from erp.modules.da.models import DaDept

    with system_ctx(), db() as s:
        p, _, _ = project(s, "HRS-T014")
        dept = s.scalars(select(DaDept).order_by(DaDept.dept_seq)).first()
        dcc = CoCostCenter(cc_code="TCC-DEPT", cc_name="시험 부서센터", cc_class=code("8001", "판매간접"), cc_kind=code("8002", "부서"),
                           src_dept_seq=dept.dept_seq, acc_unit_seq=acc_unit(s).acc_unit_seq, use_yn=True)
        s.add(dcc)
        s.flush()
        r = services.create_auto_slip(s, req(s, "기타입출고전표_자재", [
            L({"COST": 1_500_000}, pjt_seq=p.pjt_seq, use_dept_seq=dept.dept_seq, acct_seq=acct(s, "82300").acct_seq,
              item_seq=item(s, "TB-SA210A1-508").item_seq, summary_vars={"입출고구분": "A/S무상출고"})], origin=("COCLOSE", 82)))
        assert journal(s, r.slip_seq) == [("82300", 1_500_000, 0, None), ("15300", 0, 1_500_000, None)]
        d, c = rows_of(s, r.slip_seq)
        # 원가항목이 프로젝트인 비용 행이라 CC는 7.3절에 따라 프로젝트 활동센터로 맞춰진다(사용부서 센터 → 활동센터, 알림)
        assert d.own_dept_seq == dept.dept_seq and d.pjt_seq == p.pjt_seq and d.cost_item_kind == code("3004", "프로젝트")
        assert "A/S무상출고" in d.summary and c.cc_seq is None
        assert d.cc_seq != dcc.cc_seq and any("활동센터" in n for n in r.draft.notices)
        s.rollback()
