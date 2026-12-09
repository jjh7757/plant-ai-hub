"""ac/services.py: 지금 구현한 처리(분개 도우미·마감 상태·거래처 잔액·원천 등록)와 계약만 있는 처리(PENDING), 코드도움, 사용 검사."""

import inspect
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.errors import Conflict, NotFound

from erp.lookups import LOOKUPS, fill_help
from erp.modules.ac import services
from erp.modules.ac.models import AcBizClose, AcClose
from erp.modules.da.models import DaBizUnit
from erp.modules.da.services import in_use_reason

from .slipkit import acc_unit, acct, cust, make_slip, system_ctx


def test_pending_list_matches_stubs():  # PENDING의 함수는 모두 NotImplementedError, 나머지는 본문이 있다
    assert services.PENDING == ["create_auto_slip", "delete_auto_slip", "approve_slip", "cancel_slip_approval"]
    req = services.AutoSlipRequest("세금계산서매출", 1, date(2026, 12, 15), "SLTAXBILL", 1, [services.AutoSlipLine({"SUPPLY": 1})])
    calls = {
        "create_auto_slip": lambda: services.create_auto_slip(None, req),
        "delete_auto_slip": lambda: services.delete_auto_slip(None, 1),
        "approve_slip": lambda: services.approve_slip(None, 1, user_seq=1),
        "cancel_slip_approval": lambda: services.cancel_slip_approval(None, 1, user_seq=1),
    }
    for name in services.PENDING:
        with pytest.raises(NotImplementedError, match="다음 단계"):
            calls[name]()
        assert inspect.getdoc(getattr(services, name)), f"{name}에 docstring이 없다"
        assert "오류" in inspect.getdoc(getattr(services, name))  # 던지는 오류를 적었다


def test_auto_slip_contract_docs():  # 02·03·06이 기대는 자동전표 계약: 인자·반환·오류·같은 트랜잭션이 docstring에 있다
    doc = inspect.getdoc(services.create_auto_slip)
    for word in ("req", "draft", "preview", "user_seq", "slip_seq", "slip_no", "acct_slip_no", "Conflict", "Invalid", "NotFound",
                 "같은 트랜잭션", "마감"):
        assert word in doc, word
    line = inspect.getdoc(services.AutoSlipLine)
    for word in ("amounts", "cust_seq", "pjt_seq", "unit_seq", "cc_seq", "item_seq", "acct_seq", "recv_kind", "clear_slip_seq"):
        assert word in line, word
    assert "slip_seq" in inspect.getdoc(services.AutoSlipResult) and "acct_slip_no" in inspect.getdoc(services.AutoSlipResult)
    assert set(inspect.signature(services.create_auto_slip).parameters) == {"s", "req", "draft", "preview", "user_seq"}


def test_journal_method_of(db):  # 3.5절 분개방법
    with db() as s:
        assert services.journal_method_of(s, "일반전표") == "수기분개"
        assert services.journal_method_of(s, "세금계산서매출") == "자동분개"
        assert services.journal_method_of(s, "프로젝트원가전표") == "시스템분개"
        with pytest.raises(NotFound):
            services.journal_method_of(s, "없는유형")


def test_find_account_and_cfg_acct(db):  # 5.14 환경설정에서 계정 찾기
    with db() as s:
        assert services.find_account(s, "93000").acct_name == "잡손실" and services.find_account(s, "99999") is None
        unit = acc_unit(s).acc_unit_seq
        assert s.get(type(acct(s, "10800")), services.get_cfg_acct(s, unit, "RECV_ACCT")).acct_code == "10800"
        assert s.get(type(acct(s, "10800")), services.get_cfg_acct(s, unit, "DEFAULT_COUNTER")).acct_code == "10100"  # cfg_seq가 앞선 것
        assert services.get_cfg_acct(s, unit, "VAT_RATE") is None  # 계정이 없는 설정구분
        assert services.get_cfg_acct(s, 99999, "RECV_ACCT") is None


def test_close_status_and_assert_open(db):  # 7.5 마감 통제, 9 마감 상태 조회
    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        st = services.get_close_status(s, on_date=date(2026, 11, 20), acc_unit_seq=unit)
        assert st.yyyymm == "202611" and not (st.input_closed or st.approve_closed or st.super_closed)
        assert st.biz == {"PURCHASE": False, "SALES": False, "PRODUCTION": False, "LOGISTICS": False, "ACCEXP": False}
        s.add(AcClose(acc_unit_seq=unit, yyyymm="202611", input_closed=True))
        s.add(AcBizClose(acc_unit_seq=unit, yyyymm="202611", biz_kind="SALES", is_closed=True))
        s.add(AcBizClose(acc_unit_seq=unit, yyyymm="202610", biz_kind="PURCHASE", is_closed=False))
        s.flush()
        st = services.get_close_status(s, on_date=date(2026, 11, 30), acc_unit_seq=unit)
        assert st.input_closed and not st.approve_closed and st.biz["SALES"] is True and st.biz["PURCHASE"] is False
        with pytest.raises(Conflict, match="전표입력 월마감"):
            services.assert_open(s, date(2026, 11, 2), "SLIP_INPUT", acc_unit_seq=unit)
        with pytest.raises(Conflict, match="영업매출마감"):
            services.assert_open(s, date(2026, 11, 2), "SALES", acc_unit_seq=unit)
        services.assert_open(s, date(2026, 12, 2), "SLIP_INPUT", acc_unit_seq=unit)  # 다른 달은 열려 있다
        services.assert_open(s, date(2026, 11, 2), "SLIP_APPROVE", acc_unit_seq=unit)
        with pytest.raises(ValueError):
            services.assert_open(s, date(2026, 11, 2), "LOGISTICS", acc_unit_seq=unit)  # 물류(수불)는 04가 검사한다
        # 사업단위로도 묻는다(사업단위 → 회계단위)
        bu = s.scalars(select(DaBizUnit).where(DaBizUnit.acc_unit_seq == unit)).first()
        assert bu is not None
        assert services.get_close_status(s, on_date=date(2026, 11, 2), biz_unit_seq=bu.biz_unit_seq).input_closed
        with pytest.raises(NotFound):
            services.get_close_status(s, on_date=date(2026, 11, 2))


def test_close_status_logistics_reads_lg_close(db):  # 05 5.19 ②·7.5: 물류(수불)마감 = 회계단위의 모든 사업단위 × 자재·제상품이 마감
    from plant_common.codes import code
    from erp.modules.lg.models import LgClose

    with system_ctx(), db() as s:
        unit = acc_unit(s).acc_unit_seq
        bus = list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == unit, DaBizUnit.use_yn == True)))  # noqa: E712
        assert bus
        mat, goods = code("6040", "자재", session=s), code("6040", "제상품", session=s)

        def logistics() -> bool | None:
            return services.get_close_status(s, on_date=date(2026, 11, 20), acc_unit_seq=unit).biz["LOGISTICS"]

        assert logistics() is False  # lg_close 행이 없다
        for b in bus:  # 자재만 마감 → 아직 아니다
            s.add(LgClose(biz_unit_seq=b, close_ym="202611", close_kind=mat, is_closed=True))
        s.flush()
        assert logistics() is False
        for b in bus[:-1]:  # 제상품은 마지막 사업단위만 빠졌다 → 아직 아니다(사업단위가 하나뿐이면 아무도 마감하지 않은 상태)
            s.add(LgClose(biz_unit_seq=b, close_ym="202611", close_kind=goods, is_closed=True))
        s.flush()
        assert logistics() is False
        s.add(LgClose(biz_unit_seq=bus[-1], close_ym="202611", close_kind=goods, is_closed=True))
        s.flush()
        assert logistics() is True  # 전부 마감
        # 다른 달은 영향이 없고, 마감취소(is_closed = 0)하면 다시 열린다
        assert services.get_close_status(s, on_date=date(2026, 10, 20), acc_unit_seq=unit).biz["LOGISTICS"] is False
        s.get(LgClose, (bus[0], "202611", goods)).is_closed = False
        s.flush()
        assert logistics() is False
        s.rollback()


def test_cust_balance_7_6(db):  # 7.6절 예: 12/20 세금계산서 1,320,000,000, 12/28 입금 500,000,000 → 12/31 잔액 820,000,000
    with system_ctx(), db() as s:
        make_slip(s, "20261220-0003", date(2026, 12, 20),
                  [("10800", 1_320_000_000, 0, "C00001", 7), ("40100", 0, 1_200_000_000, "C00001", 7), ("25500", 0, 120_000_000, "C00001", 7)],
                  type_name="세금계산서매출", origin=("SLTAXBILL", 1))
        make_slip(s, "20261228-0001", date(2026, 12, 28), [("10300", 500_000_000, 0, None, None), ("10800", 0, 500_000_000, "C00001", 7)],
                  type_name="입금")
        make_slip(s, "20261229-0001", date(2026, 12, 29), [("10800", 99, 0, "C00001", 7), ("40100", 0, 99, "C00001", 7)], approved=False)  # 미승인은 뺀다
        rows = services.get_cust_balance(s, cust_seq=cust(s).cust_seq, as_of=date(2026, 12, 31))
        assert [(r.acct_code, r.dr_sum, r.cr_sum, r.balance) for r in rows] == [("10800", 1_320_000_000, 500_000_000, 820_000_000)]
        assert rows[0].bal_side == "D" and rows[0].acct_name == "외상매출금"
        before = services.get_cust_balance(s, cust_seq=cust(s).cust_seq, as_of=date(2026, 12, 27))
        assert before[0].balance == 1_320_000_000  # 기준일 이전만
        assert services.get_cust_balance(s, cust_seq=cust(s).cust_seq, as_of=date(2026, 12, 31), pjt_seq=7)[0].balance == 820_000_000
        assert services.get_cust_balance(s, cust_seq=cust(s).cust_seq, as_of=date(2026, 12, 31), pjt_seq=8) == []
        assert services.get_cust_balance(s, cust_seq=cust(s, "C00002").cust_seq, as_of=date(2026, 12, 31)) == []
        # 채무(잔액방향 대)는 대변 − 차변
        make_slip(s, "20261215-0001", date(2026, 12, 15), [("15300", 34_320_000, 0, None, None), ("25100", 0, 34_320_000, "C00002", None)],
                  type_name="구매매입정산처리")
        ap = services.get_cust_balance(s, cust_seq=cust(s, "C00002").cust_seq, as_of=date(2026, 12, 31))
        assert [(r.acct_code, r.bal_side, r.balance) for r in ap] == [("25100", "C", 34_320_000)]


def test_register_slip_origin_and_notify(db):  # 4.4절 2번: 전표 삭제 통지 받기
    seen = []
    services.register_slip_origin("TSTORG", on_posted=lambda s, o, sl, no: seen.append(("posted", o, sl, no)),
                                  on_deleted=lambda s, o, sl: seen.append(("deleted", o, sl)) or True)
    try:
        with db() as s:
            assert services.notify_origin_deleted(s, "TSTORG", 5, 9) is True and seen == [("deleted", 5, 9)]
            assert services.notify_origin_deleted(s, "NOREG", 5, 9) is True  # 알릴 곳이 없으면 통과
            assert services.notify_origin_deleted(s, None, None, 9) is True
        services.register_slip_origin("TSTORG", on_deleted=lambda s, o, sl: False)
        with db() as s:
            assert services.notify_origin_deleted(s, "TSTORG", 5, 9) is False  # 원천이 못 비웠다 → 부른 쪽이 전표 삭제를 되돌린다
    finally:
        services.SLIP_ORIGINS.pop("TSTORG", None)


def test_codehelp_account_and_lookup(admin, db):  # 5.8 코드도움 `account`, 01 품목자산분류가 쓰는 처리계정 열
    h = admin.get("/api/v1/sy/codehelp/account", params={"q": "외상"}).json()
    assert h["value"] == "account_seq"
    assert [c["name"] for c in h["columns"]] == ["account_cd", "account_nm", "acct_class_nm", "cost_type_nm"]
    assert sorted(r["account_cd"] for r in h["rows"]) == ["10800", "25100"]
    assert all(r["account_seq"] and r["acct_class_nm"] for r in h["rows"])
    names = lambda ctx: sorted(r["account_cd"] for r in admin.get("/api/v1/sy/codehelp/account", params={"ctx": __import__("json").dumps(ctx)}).json()["rows"])  # noqa: E731
    assert "59100" not in names({}) and "59100" in names({"include_unused": True})  # 집합계정은 기표불가라 새 입력에 안 나온다
    assert names({"cost_type": "판관"}) == ["80100", "81100", "82300"]
    assert names({"acct_class": "수익"}) == ["40100", "40400"]
    unit = None
    with db() as s:
        unit = acc_unit(s).acc_unit_seq
    vat = names({"cfg_range": "VAT_ACCT_RANGE", "acc_unit_seq": unit})
    assert vat == ["13500", "25500"]
    # fill_help
    assert "account" in LOOKUPS
    with db() as s:
        rows = [{"inv_acc_seq": acct(s, "15300").acct_seq}]
        fill_help(s, rows, "inv_acc_seq", "account")
        assert rows[0]["inv_acc_cd"] == "15300" and rows[0]["inv_acc_nm"] == "원재료"
    # ERP 01 품목자산분류 화면이 이 코드도움으로 처리계정 이름을 채운다
    q = admin.post("/api/v1/da/FrmWDAItemAsset/query", json={"cond": {}}).json()
    mat = {r["asset_name"]: r for r in q["sheets"]["acct"]["rows"]}["원자재"]
    assert mat["inv_acc_cd"] == "15300" and mat["inv_acc_nm"] == "원재료" and mat["material_acc_cd"] == "50100"


def test_in_use_checks_registered(db):  # 등록형 확장점: 전표가 쓴 회계단위·전표관리단위·거래처·사원은 지울 수 없다
    with system_ctx(), db() as s:
        unit = acc_unit(s)
        assert "자동전표환경설정" in in_use_reason(s, "da_acc_unit", unit.acc_unit_seq)  # seed의 설정 행이 외래 키로 쓴다
        slip = make_slip(s, "20261201-0009", date(2026, 12, 1), [("10100", 10, 0, None, None), ("25300", 0, 10, "C00003", None)])
        assert "전표가 있는" in in_use_reason(s, "da_acc_unit", unit.acc_unit_seq)
        assert "전표" in in_use_reason(s, "da_slip_unit", slip.slip_unit_seq)
        assert "거래처" in in_use_reason(s, "da_cust", cust(s, "C00003").cust_seq)
        assert in_use_reason(s, "da_cust", cust(s, "C00004").cust_seq) is None
        assert in_use_reason(s, "hr_emp", 999999) is None
