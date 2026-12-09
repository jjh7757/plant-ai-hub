"""다른 모듈 seed 뒤에 넣는 02 기준 seed: 프로젝트유형 4개·탭, 예산구조, 비용항목 (02 3.1·3.5·3.6절), 02 몫 전표유형 원천 화면 (05 3.5절)."""

import pytest
from sqlalchemy import select

from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.numbering import next_no
from datetime import date

from erp.modules.ac.models import AcAccount, AcSlipType
from erp.modules.co.models import CoCostAcct
from erp.modules.pj.models import PjBudgetAcct, PjBudgetStruct, PjCostItem, PjItemDefault, PjType, PjTypeTab
from erp.modules.pj.seed import s700_pj_link_master as seed
from erp.modules.sy.models import SyCodeInitial


def _types(s):
    return {t.type_name: t for t in s.scalars(select(PjType))}


def test_four_types_follow_3_1(db):  # 02 3.1 견본 유형 표
    with db() as s:
        t = _types(s)
        assert sorted(t) == sorted(r[0] for r in seed.TYPES) and len(t) == 4
        a = t["HRSG 제작(납품기준)"]
        assert [code_name(c, session=s) for c in (a.sales_basis_cd, a.bill_basis_cd, a.inv_sales_point_cd, a.cogs_point_cd, a.item_gen_cd)] == [
            "납품기준", "매출과연계", "세금계산서매출", "매출액 발생시", "프로젝트별생성"]
        b = t["HRSG 제작(계약금 청구)"]
        assert [code_name(c, session=s) for c in (b.bill_basis_cd, b.inv_sales_point_cd)] == ["계약기준", "출고매출"]
        c = t["보조기기 제작(진행률)"]
        assert code_name(c.sales_basis_cd, session=s) == "예산투입진행률" and c.inv_sales_point_cd is None
        assert code_name(c.cogs_point_cd, session=s) == "매월"
        d = t["성능개선 연구(매출제외)"]
        assert code_name(d.bill_basis_cd, session=s) == "청구대상아님" and d.cogs_point_cd is None and d.class_s_seq is None
        assert code_name(d.item_gen_cd, session=s) == "품목생성안함"
        for x in t.values():  # 06의 코스트센터분류(8001)·05의 비용구분(3001), 호기관리는 모두 켠다, 활동센터는 모두 쓴다
            assert x.cc_class_cd == code("8001", "프로젝트직접", session=s) and x.cc_cost_kind_cd == code("3001", "제조", session=s)
            assert x.unit_mgmt_yn and not x.cc_unused_yn and x.mh_unit_seq


def test_type_tabs_follow_s01_rules(db):  # 02 5.1 S01 시트 "탭 구성"
    with db() as s:
        t = _types(s)
        tabs = {n: {r.tab_cd: (bool(r.use_yn), bool(r.is_locked)) for r in s.scalars(select(PjTypeTab).where(PjTypeTab.type_seq == x.type_seq))}
                for n, x in t.items()}
        assert all(len(v) == 8 for v in tabs.values())
        a, b, c, d = (tabs[n] for n in ("HRSG 제작(납품기준)", "HRSG 제작(계약금 청구)", "보조기기 제작(진행률)", "성능개선 연구(매출제외)"))
        assert a["CONTRACT"] == (True, True) and a["DELIVERY"] == (True, True) and a["BILLING"] == (False, True)  # 매과연계: 청구조건 해제·잠금
        assert b["BILLING"] == (True, True)  # 계약기준: 청구조건 체크·잠금
        assert c["CONTRACT"] == (True, True) and c["DELIVERY"][0] is False and c["BILLING"] == (True, True)  # 진행률은 계약기준 고정
        assert d["CONTRACT"] == (False, False) and d["DELIVERY"][0] is False and d["BILLING"] == (False, True)  # 매출인식대상제외
        assert all(v["UNIT"][0] for v in tabs.values()) and all(v["MGMT"] == (False, True) for v in tabs.values())  # 2차 관리항목은 해제·잠금


def test_first_type_initial_and_auto_number(db):  # 02 4.5·6.2: 자동부여 유형은 이니셜이 01 코드별이니셜에 함께 들어간다
    with ctxmod.use(user_seq=None, actor_kind="system", actor_label="test"), db() as s:
        a = _types(s)["HRSG 제작(납품기준)"]
        assert a.auto_no_yn and a.no_initial == "HRS"
        row = s.get(SyCodeInitial, (code("1016", "프로젝트유형", session=s), a.type_seq))
        assert row is not None and row.initial == "HRS"
        no = next_no("PJT_NO", date(2026, 12, 9), d=a.type_seq)
        assert no is not None and no.startswith("HRS-261209-")
        others = [x for n, x in _types(s).items() if n != a.type_name]
        assert all(not x.auto_no_yn and x.no_initial is None for x in others)  # 설계서에 이니셜 값이 없어 자유 입력
        s.rollback()


def test_type_item_class_from_project_product(db):  # 02 3.2: 품목소분류는 자산분류 프로젝트제품의 소분류
    from erp.modules.da.models import DaItemClass

    with db() as s:
        t = _types(s)
        names = {n: s.get(DaItemClass, x.class_s_seq).class_name if x.class_s_seq else None for n, x in t.items()}
        assert names == {"HRSG 제작(납품기준)": "배열회수보일러", "HRSG 제작(계약금 청구)": "배열회수보일러",
                         "보조기기 제작(진행률)": "보조기기", "성능개선 연구(매출제외)": None}


def test_budget_struct_maps_to_05_account_names(db):  # 02 3.5: 10개 예산과목 ← 05의 실제 계정 이름(설계서 이름과 글자가 다르다)
    with db() as s:
        accts = {a.acct_seq: a.acct_name for a in s.scalars(select(AcAccount))}
        subs = {a.budget_acct_seq: a.acct_name for a in s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 2))}
        got: dict[str, list[str]] = {}
        for r in s.scalars(select(PjBudgetStruct).order_by(PjBudgetStruct.sort_no)):
            got.setdefault(subs[r.budget_acct_seq], []).append(accts[r.account_seq])
        assert got == {name: [actual for _d, actual in rows] for name, rows in seed.BUDGET_STRUCT}
        assert len(got) == 10
        assert got["직접노무비"] == ["(제)급여", "(제)상여금", "(제)잡급"] and got["직접재료비"] == ["원재료비", "부재료비"]
        # 05의 원가계정(재료비·노무비·경비) 15개가 한 번씩 모두 예산구조에 있고 06의 원가계정이기도 하다(원가계정은 회사 안에서 한 과목 아래에만)
        cost_accts = {c.acct_seq for c in s.scalars(select(CoCostAcct))}
        in_struct = [r.account_seq for r in s.scalars(select(PjBudgetStruct))]
        assert len(in_struct) == len(set(in_struct)) == 15 and set(in_struct) == cost_accts


def test_cost_items_3_6(db):  # 02 3.6 견본 비용항목 4개(공통 = 유형 비움)
    with db() as s:
        accts = {a.acct_seq: a.acct_name for a in s.scalars(select(AcAccount))}
        rows = {r.cost_item_name: (accts[r.account_seq], r.mgmt_item_cd, r.type_seq) for r in s.scalars(select(PjCostItem))}
        assert rows == {"여비교통비(현장 출장)": ("(제)여비교통비", None, None), "운반비(대형 운송)": ("(제)운반비", None, None),
                        "비파괴검사 용역": ("(제)지급수수료", "거래처", None), "시운전 소모품": ("(제)소모품비", None, None)}


def test_item_default_routing_left_blank_because_design_has_no_value(db):  # 설계서가 값을 정하지 않은 칸은 비워 둔다(보고)
    with db() as s:
        assert s.scalars(select(PjItemDefault).where(PjItemDefault.routing_seq.is_not(None))).first() is None


def test_02_slip_type_origin_programs(db):  # 05 3.5 표 / ac NEEDS 5: 02 몫 여섯 칸
    with db() as s:
        got = {t.slip_type_name: t.origin_program for t in s.scalars(select(AcSlipType))}
        assert {k: got[k] for k in ("프로젝트비용입력", "출고매출", "세금계산서청구", "세금계산서매출", "진행률매출", "입금")} == {
            "프로젝트비용입력": "FrmWPJCost", "출고매출": "FrmWPJInvoice", "세금계산서청구": "FrmWPJTaxBillBill",
            "세금계산서매출": "FrmWPJTaxBillSales", "진행률매출": "FrmWPJProgSales", "입금": "FrmWPJReceipt"}


def test_missing_dependency_raises_clear_error(db):  # seed 순서가 틀어지면 조용히 비지 않고 멈춘다
    with db() as s:
        with pytest.raises(RuntimeError, match="05의 계정과목 '없는계정'"):
            seed._account(s, "없는계정")
