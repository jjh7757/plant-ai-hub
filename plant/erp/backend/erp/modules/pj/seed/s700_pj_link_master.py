"""다른 모듈의 seed가 먼저 있어야 해서 `s619_pj_master.py`가 미룬 기준 seed (ERP 02 3.1·3.5·3.6절).

넣는 것: 프로젝트유형 4개와 탭 구성(8개씩), 유형 이니셜, 예산구조 10행(예산과목 ← 원가계정), 비용항목 4개.

필요한 seed(없으면 `RuntimeError`로 멈춘다. 조용히 빈 채로 두지 않는다):
- 06의 코드 `8001`(코스트센터분류)·05의 `3001`(비용구분): 코스트센터분류·비용구분 칸의 값
- 05의 계정과목(`ac_account`)과 06의 원가계정(`co_cost_acct`, `s698_co_accounts.py`): 예산구조·비용항목이 가리키는 계정
- 01의 품목소분류·02의 공수단위·예산과목(`s619_pj_master.py`)

설계서가 값을 정하지 않은 것(비워 두거나 가장 보수적인 값으로 둔 것)은 아래에 적었다.
- 코스트센터분류·비용구분: 4개 유형 모두 `프로젝트직접`·`제조`. 06 3.3절이 프로젝트 활동센터를 그 분류로 정했다. 06은 "우리 seed 유형은 모두
  활동센터를 쓴다"고 적었으므로 코스트센터 미사용 여부는 모두 끈다.
- 프로젝트번호 자동부여·이니셜: 설계서 견본이 `HRS`(HRSG)뿐이라 첫 유형에만 켜고 이니셜을 둔다. 나머지 유형은 자유 입력(자동부여 끔).
- 탭 구성: 설계서가 자동 체크·잠금을 정한 탭(계약품목·납품품목·청구조건·호기·관리항목)은 그 규칙대로 둔다. "사용자 선택"인 탭
  (첨부파일관리·비고·진행구분)은 설계서에 값이 없어 모두 켠다.
- 품목생성기본값의 기본 공정흐름유형(`pj_item_default.routing_seq`): 04 3.4절 공정흐름유형 6개 가운데 어느 기본값 행에 어느 유형을 붙일지
  설계서가 정하지 않아 비워 둔다(비어 있으면 02 S33은 04의 붙이기 처리를 부르지 않는다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...ac.models import AcAccount
from ...co.models import CoCostAcct
from ...da.models import DaItemAsset, DaItemClass
from ...sy.services import set_code_initial
from ..models import PjBudgetAcct, PjBudgetStruct, PjCostItem, PjMhUnit, PjType, PjTypeTab

ORDER = 700

# (유형명, 매출인식기준, 청구기준, 거래명세서매출시점, 매출원가계상시점, 품목생성, 품목소분류, 번호 이니셜)
TYPES = [
    ("HRSG 제작(납품기준)", "납품기준", "매출과연계", "세금계산서매출", "매출액 발생시", "프로젝트별생성", "배열회수보일러", "HRS"),
    ("HRSG 제작(계약금 청구)", "납품기준", "계약기준", "출고매출", "매출액 발생시", "프로젝트별생성", "배열회수보일러", None),
    ("보조기기 제작(진행률)", "예산투입진행률", "계약기준", None, "매월", "프로젝트별생성", "보조기기", None),
    ("성능개선 연구(매출제외)", "매출인식대상제외", "청구대상아님", None, None, "품목생성안함", None, None),
]

# 탭 구성(`tab_cd` → 탭 설명). 순서는 02 S01 시트와 같다
TABS = [("CONTRACT", "프로젝트 계약품목 정보"), ("DELIVERY", "프로젝트 납품품목정보(매출)"), ("BILLING", "프로젝트 청구조건 정보"),
        ("UNIT", "프로젝트 호기 품목"), ("ATTACH", "첨부파일 관리"), ("NOTE", "비고"), ("MGMT", "프로젝트유형별 관리항목 관리(선행작업필요)"),
        ("PROGRESS", "프로젝트 진행 구분")]

# 3.5절 예산구조: 2레벨 예산과목 → 설계서의 원가계정 이름 → 실제 `ac_account.acct_name`
# 05의 제조 비용 계정은 `(제)급여`처럼 앞말이 붙어 있다(원재료비·부재료비만 앞말이 없다). 06의 원가계정은 이 이름에 `(제조)`를 붙인 `(제)급여(제조)`다.
# "기타 제조경비 계정"은 설계서가 계정을 적지 않았다. 05 3.1절의 원가관리계정유형이 경비인 계정 가운데 다른 예산과목에 매달리지 않은
# 두 계정(전력비·감가상각비)으로 두었다. 이렇게 하면 05의 원가계정 15개가 모두 예산구조에 한 번씩 들어간다.
BUDGET_STRUCT = [
    ("직접재료비", [("원재료비(제조)", "원재료비"), ("부재료비(제조)", "부재료비")]),
    ("간접재료비", [("소모품비(제조)", "(제)소모품비")]),
    ("직접노무비", [("급여(제조)", "(제)급여"), ("상여금(제조)", "(제)상여금"), ("잡급(제조)", "(제)잡급")]),
    ("간접노무비", [("퇴직급여(제조)", "(제)퇴직급여"), ("복리후생비(제조)", "(제)복리후생비")]),
    ("여비교통비", [("여비교통비(제조)", "(제)여비교통비")]),
    ("운반비", [("운반비(제조)", "(제)운반비")]),
    ("검사비", [("지급수수료(제조)", "(제)지급수수료")]),
    ("기타경비", [("기타 제조경비(전력비)", "(제)전력비"), ("기타 제조경비(감가상각비)", "(제)감가상각비")]),
    ("외주가공비", [("외주가공비(제조)", "(제)외주가공비")]),
    ("외주용역비", [("외주용역비(제조)", "(제)외주용역비")]),
]

# 3.6절 견본 비용항목: (비용항목, 계정, 관리항목). 유형은 비워 공통으로 둔다
COST_ITEMS = [
    ("여비교통비(현장 출장)", "(제)여비교통비", None),
    ("운반비(대형 운송)", "(제)운반비", None),
    ("비파괴검사 용역", "(제)지급수수료", "거래처"),
    ("시운전 소모품", "(제)소모품비", None),
]


def _account(s, name: str) -> AcAccount:
    a = s.scalars(select(AcAccount).where(AcAccount.acct_name == name)).first()
    if a is None:
        raise RuntimeError(f"02 seed: 05의 계정과목 '{name}'이 없습니다. 05의 계정 seed(ac/seed/s610…)가 먼저 돌아야 하고, 이름이 바뀌었으면 "
                           f"pj/seed/s700_pj_link_master.py의 대응표를 맞추십시오.")
    return a


def _tab_use(sales: str, bill: str, tab: str) -> tuple[bool, bool]:
    """(사용, 잠금). 02 S01 시트 "탭 구성"의 규칙."""
    if tab == "CONTRACT":
        on = sales != "매출인식대상제외"
        return on, on
    if tab == "DELIVERY":
        on = sales in ("납품기준", "예산투입진행률+납품기준")
        return on, on
    if tab == "BILLING":
        return bill == "계약기준", True  # 계약기준이면 체크·잠금, 그 밖이면 해제·잠금
    if tab == "UNIT":
        return True, False  # 호기관리 여부를 따라간다(우리 유형은 모두 켠다)
    if tab == "MGMT":
        return False, True  # 2차. 1차에서는 해제·잠금
    return True, False  # 첨부파일관리·비고·진행구분: 사용자 선택 — 설계서에 값이 없어 켠다


def run(s) -> None:
    cc_class = code("8001", "프로젝트직접", session=s)
    cc_cost = code("3001", "제조", session=s)
    mh = s.scalars(select(PjMhUnit).where(PjMhUnit.is_base == True)).first()  # noqa: E712
    if mh is None:
        raise RuntimeError("02 seed: 기준 공수단위가 없습니다. pj/seed/s619_pj_master.py가 먼저 돌아야 합니다.")

    for name, sales, bill, inv_point, cogs, item_gen, class_name, initial in TYPES:
        cls_seq = None
        if class_name:
            cls = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == class_name)).first()
            asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "프로젝트제품")).first()
            if cls is None or asset is None:
                raise RuntimeError(f"02 seed: 품목소분류 '{class_name}'(자산분류 프로젝트제품)이 없습니다. 01의 품목분류 seed가 먼저 돌아야 합니다.")
            cls_seq = cls.class_seq
        t = PjType(type_name=name, sales_basis_cd=code("7001", sales, session=s), bill_basis_cd=code("7002", bill, session=s),
                   inv_sales_point_cd=code("7006", inv_point, session=s) if inv_point else None,
                   cogs_point_cd=code("7007", cogs, session=s) if cogs else None,
                   cc_class_cd=cc_class, cc_cost_kind_cd=cc_cost, item_gen_cd=code("7008", item_gen, session=s),
                   class_s_seq=cls_seq, mh_unit_seq=mh.mh_unit_seq, auto_no_yn=initial is not None, no_initial=initial,
                   inspect_sales_yn=False, cc_unused_yn=False, unit_mgmt_yn=True, is_unused=False)
        s.add(t)
        s.flush()
        for tab, desc in TABS:
            use, locked = _tab_use(sales, bill, tab)
            s.add(PjTypeTab(type_seq=t.type_seq, tab_cd=tab, tab_desc=desc, use_yn=use, is_locked=locked))
        if initial:  # 01의 코드별이니셜(1016 이니셜관리단위 = 프로젝트유형)에 함께 저장한다(02 6.2절). 채번이 이 값을 읽는다
            set_code_initial(s, "프로젝트유형", t.type_seq, initial)
    s.flush()

    sort = 0
    for budget_name, accounts in BUDGET_STRUCT:
        ba = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 2, PjBudgetAcct.acct_name == budget_name)).first()
        if ba is None:
            raise RuntimeError(f"02 seed: 예산과목 '{budget_name}'이 없습니다. pj/seed/s619_pj_master.py가 먼저 돌아야 합니다.")
        for _design_name, actual in accounts:
            a = _account(s, actual)
            if s.scalars(select(CoCostAcct.cost_acct_seq).where(CoCostAcct.acct_seq == a.acct_seq)).first() is None:
                raise RuntimeError(f"02 seed: 계정 '{actual}'이 06의 원가계정이 아닙니다. 06의 co/seed/s698_co_accounts.py가 먼저 돌아야 합니다.")
            sort += 1
            s.add(PjBudgetStruct(budget_acct_seq=ba.budget_acct_seq, account_seq=a.acct_seq, sort_no=sort))

    for n, (name, actual, mgmt) in enumerate(COST_ITEMS, start=1):
        s.add(PjCostItem(type_seq=None, cost_item_name=name, account_seq=_account(s, actual).acct_seq, mgmt_item_cd=mgmt,
                         use_yn=True, sort_no=n))
    s.flush()
