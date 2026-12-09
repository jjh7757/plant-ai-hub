"""원가 기준 seed: 환경설정(3.1·3.2절), 배부기준(3.6절), 재무제표 양식(5.25절), 예약 작업(7.9절).

- 환경설정 키(`env_key`)는 설계서가 예 네 개(`MFG_USE` 등)만 들었고 나머지는 여기서 정했다. 값의 모양은 `value_type`(체크·숫자·콤보·계정)이다.
  콤보 값은 이름 그대로 저장한다("프로젝트 공수", "전월재고단가" …). 평가법은 01 `1027` 재고평가법의 이름과 같다.
- `COST_RESTART_YM`(원가 재시작월 "시스템 시작월")은 설계서가 값을 정하지 않아 회기 시작월(`SY_FISCAL_START_MONTH` 1월) 기준으로
  `202601`로 두었다. 연동 시연의 첫 결산이 2026년 12월(7절 예)이라는 것과 맞다.
- 배부기준의 `basis_source`는 설계서가 "자동 집계 함수 코드"라 했으나 값은 정하지 않아 영문 코드로 정했다.
- 재무제표 양식(제조원가명세서·손익계산서)은 계정을 매달기 전의 항목 뼈대다. 계정 행과 원가계정범위는 05의 `ac_account`가 있어야
  채울 수 있어 `s698_co_accounts.py`가 한다.
"""

from __future__ import annotations

from datetime import time

from sqlalchemy import select

from plant_common.codes import code

from ...sy.models import SyCompany
from ...sy.seed.s180_jobs import add_job
from ..models import CoAllocBasis, CoEnv, CoProfitStruct, CoProfitStructRow

ORDER = 630

# (키, 그룹, 이름, 값, 값 형태, 설명)
ENV = [
    ("ALLOC_DECIMAL", "환경설정", "[배부] 원가 배부비율 소수 자리 설정", "5", "숫자", "제품 견본 그대로 (환경설정 5번)"),
    ("MFG_USE", "환경설정", "[제조원가] 제조원가 사용여부", "1", "체크", "원가 결산을 한다 (7번)"),
    ("CC_WC_ONE_TO_N", "환경설정", "[제조원가] 코스트센터와 워크센터를 1:N 으로 사용", "0", "체크", "워크센터마다 코스트센터 하나 (8번)"),
    ("AUTO_BASIS", "환경설정", "[제조원가] 배부기준자동생성사용", "프로젝트 공수", "콤보", "배부방법이 없는 간접 코스트센터의 기본 기준 (9번)"),
    ("ETC_OUT_PRICE", "환경설정", "[제조원가] 제품기타출고시적용단가", "전월재고단가", "콤보", "제품 견본 그대로 (11번)"),
    ("ETC_SLIP_GROUP", "환경설정", "[제조원가] 기타입출고전표처리시 집계구분", "부서", "콤보", "제품 견본 그대로 (12번)"),
    ("COGS_SLIP_BY_DEPT", "환경설정", "[제조원가] 매출원가전표 부서별로 집계 여부", "0", "체크", "프로젝트 매출원가는 호기별로 행을 만든다 (13번)"),
    ("SGA_USE", "환경설정", "[총원가] 총원가 사용여부", "0", "체크", "2차에 켠다 (19번)"),
    ("PJT_COST_ELEM_SPLIT", "환경설정", "[프로젝트제조] 원가명세서 비용구분 사용", "0", "체크", "집합계정 하나로 처리 (25번)"),
    ("COST_RESTART_YM", "환경설정", "[원가사용] 원가 재시작월", "202601", "숫자", "시스템 시작월 (27번)"),
    ("CC_NAME_BASIS", "환경설정", "[프로젝트제조] 활동센터명 생성기준", "프로젝트번호", "콤보", "프로젝트명은 바뀔 수 있다 (자체 1)"),
    ("UNIT_ALLOC_DEFAULT", "환경설정", "[프로젝트제조] 호기배부 기본기준", "계약금액비율", "콤보",
     "프로젝트별호기배부기준등록이 없는 프로젝트에 쓴다 (자체 2)"),
    ("DAILY_PROVISIONAL", "환경설정", "[프로젝트제조] 일일 잠정 원가 집계 사용", "1", "체크", "IF-PMS-07의 매일 송신 (자체 3)"),
    ("WIP_TRANSFER_ACCT", "환경설정", "[프로젝트제조] 중단 프로젝트 재공 대체계정", "잡손실", "계정", "계정과목 이름 (자체 4)"),
    ("MAT_UNIT", "원가계산체계", "자재단가계산단위", "회계단위", "콤보", "회계단위·사업부문 (3.2절)"),
    ("GOODS_UNIT", "원가계산체계", "상품단가계산단위", "회계단위", "콤보", "회계단위·사업부문"),
    ("PROD_UNIT", "원가계산체계", "제품단가계산단위", "회계단위", "콤보", "회계단위·생산사업장"),
    ("PJT_COST_UNIT", "원가계산체계", "프로젝트원가계산단위", "회계단위", "콤보", "회계단위만"),
    ("SGA_COST_UNIT", "원가계산체계", "총원가계산단위", "", "콤보", "총원가(2차)에서 정한다"),
    ("MAT_EVAL_METHOD", "원가계산체계", "자재재고자산평가법", "프로젝트개별법", "콤보",
     "월총평균법·이동평균법·선입선출법·개별법(Lot)·프로젝트개별법"),
    ("GOODS_EVAL_METHOD", "원가계산체계", "상품재고자산평가법", "월총평균법", "콤보", "같음"),
    ("PROD_EVAL_METHOD", "원가계산체계", "제품재고자산평가법", "월총평균법", "콤보", "월총평균법 고정"),
]

# (이름, 자동, 제조, 판관, 프로젝트, 전사공통 판관, 조합, 원천 코드, 설명) — 3.6절 표
BASES = [
    ("프로젝트 공수", 1, 0, 0, 1, 0, 0, "PJT_LABOR", "04 pd_work_labor 작업공수(시간) + 02 pj_res_actual 승인공수(시간 환산). 프로젝트·호기별"),
    ("프로젝트 직접비", 1, 0, 0, 1, 0, 0, "PJT_DIRECT", "당월 프로젝트에 직접 부과된 원가(자재출고 + 직접 전표)"),
    ("프로젝트 매출액", 1, 0, 0, 1, 0, 0, "PJT_SALES", "당월 프로젝트 매출 전표 금액"),
    ("인원수", 1, 1, 1, 1, 0, 0, "HEADCOUNT", "코스트센터의 소속 인원"),
    ("작업공수", 1, 1, 0, 0, 0, 0, "WORK_LABOR", "작업실적의 작업공수(표준, 2차)"),
    ("직접재료비", 1, 1, 0, 0, 0, 0, "DIRECT_MAT", "표준 기준(2차)"),
    ("생산시간", 1, 1, 0, 0, 0, 0, "PROD_HOURS", "표준 기준(2차)"),
    ("양품수량", 1, 1, 0, 0, 0, 0, "GOOD_QTY", "표준 기준(2차)"),
    ("입고량", 1, 1, 0, 0, 0, 0, "IN_QTY", "표준 기준(2차)"),
    ("정률법", 0, 1, 0, 1, 0, 0, None, "사람이 비율을 넣는다(지정법·정율법이 쓴다)"),
]

# 양식 항목: (row_seq, 부모, 항목구분, 이름, 산식계산유형, 산식, 변환산식, 변수, 부호)
FS_COST = [  # 제조원가명세서 (5.25절)
    (1, None, "재무제표항목", "Ⅰ.재료비", "트리하위합계", None, None, None, 1),
    (2, None, "재무제표항목", "Ⅱ.노무비", "트리하위합계", None, None, None, 1),
    (3, None, "재무제표항목", "Ⅲ.경비", "트리하위합계", None, None, None, 1),
    (4, None, "재무제표항목", "Ⅳ.당기총제조비용", "산식", "A+B+C", "Ⅰ.재료비+Ⅱ.노무비+Ⅲ.경비", "A=1;B=2;C=3", 1),
    (5, None, "재무제표항목", "Ⅴ.기초재공품", None, None, None, None, 1),
    (6, None, "재무제표항목", "Ⅵ.합계", "산식", "A+B", "Ⅳ.당기총제조비용+Ⅴ.기초재공품", "A=4;B=5", 1),
    (7, None, "재무제표항목", "Ⅶ.기말재공품", None, None, None, None, -1),
    (8, None, "재무제표항목", "Ⅷ.타계정대체", None, None, None, None, -1),
    (9, None, "재무제표항목", "Ⅸ.당기제품제조원가", "산식", "A-B-C", "Ⅵ.합계-Ⅶ.기말재공품-Ⅷ.타계정대체", "A=6;B=7;C=8", 1),
]
FS_PL = [  # 손익계산서 (5.25절)
    (1, None, "재무제표항목", "매출액", "트리하위합계", None, None, None, 1),
    (2, None, "재무제표항목", "매출원가", "트리하위합계", None, None, None, -1),
    (3, None, "재무제표항목", "매출총이익", "산식", "A-B", "매출액-매출원가", "A=1;B=2", 1),
    (4, None, "재무제표항목", "판매비와 관리비", "트리하위합계", None, None, None, -1),
    (5, None, "재무제표항목", "영업이익", "산식", "A-B", "매출총이익-판매비와 관리비", "A=3;B=4", 1),
]


def add_form(s, fs_kind: str, form_name: str, rows) -> CoProfitStruct:
    st = CoProfitStruct(fs_kind=fs_kind, form_name=form_name, is_default=True, is_system=True, is_template=False,
                        is_default_template=False, country="KR", apply_from="200001", apply_to="209912")
    s.add(st)
    s.flush()
    for i, (seq, parent, kind, name, calc, formula, text, vars_, sign) in enumerate(rows, start=1):
        s.add(CoProfitStructRow(struct_seq=st.struct_seq, row_seq=seq, parent_row_seq=parent, item_kind=kind, item_name=name,
                                calc_type=calc, formula=formula, formula_text=text, formula_vars=vars_, sign=sign, sort_no=i))
    s.flush()
    return st


def run(s):
    company = s.scalars(select(SyCompany)).one().company_seq
    for key, group, name, value, vtype, remark in ENV:
        s.add(CoEnv(company_seq=company, env_key=key, env_group=group, env_name=name, env_value=value, value_type=vtype,
                    remark=remark))
    erp_src = code("8010", "ERP", session=s)
    for i, (name, auto, mfg, sga, pjt, corp, combo, src, desc) in enumerate(BASES, start=1):
        s.add(CoAllocBasis(basis_name=name, is_auto=bool(auto), use_mfg=bool(mfg), use_sga=bool(sga), use_pjt=bool(pjt),
                           use_corp_sga=bool(corp), is_combo=bool(combo), basis_source=src, source_kind=erp_src, sort_no=i,
                           basis_desc=desc, is_system=True))
    s.flush()
    add_form(s, "제조원가명세서", "제조원가명세서(기본)", FS_COST)
    add_form(s, "손익계산서", "손익계산서(기본)", FS_PL)
    # 7.9절: 매일 밤 IF-PMS-07 송신. 처리(`@job`)는 다음 단계에서 `jobs/`에 등록한다
    add_job(s, "프로젝트 비용 현황 송신(PMS)", "IF-PMS-07.DAILY", "매일", time(23, 30), None, owner_doc="06")
