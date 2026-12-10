"""회계(ac) 모듈의 문자열 키와 화면에 보이는 이름 (ERP 05 5.13·5.14·6.10~6.14절).

설계서 6절은 `amt_source`·`acct_rule`·`cfg_kind`처럼 값이 한글 낱말인 칸을 `varchar(10)`·`varchar(20)`으로 적었다.
한글 낱말(예: `회계비용전표`)은 SQL Server `varchar` 기준으로 글자 수의 두 배 바이트라 칸에 들어가지 않으므로,
**저장 값은 영문 키로 정하고 화면의 이름은 아래 표에서 찾는다**(01의 `attr*_type`이 `check`·`text`로 저장되는 것과 같은 방식). [자체]
다른 모듈은 이 키를 그대로 `services.py`의 처리에 넘긴다.
"""

from __future__ import annotations

# ---------------------------------------------------------------- 6.12 자동전표계정설정의 칸

# 금액원천 `amt_source`. 부르는 쪽이 행마다 `AutoSlipLine.amounts`에 이 키로 금액을 준다. TOTAL을 비우면 SUPPLY + VAT.
AMT_SOURCES = {
    "SUPPLY": "공급가액",
    "VAT": "부가세",
    "TOTAL": "합계",
    "COST": "원가금액",
    "RECEIPT": "입금액",
    "PAID": "지급금액",
    "DIFF": "차액",
}

# 계정결정방식 `acct_rule`.
#  FIXED     고정계정: `acct_seq`
#  ITEMASSET 품목자산분류 처리계정: 행의 `item_seq` → 품목자산분류 → `cfg_kind`가 가리키는 계정(아래 ITEM_ASSET_ACCTS)
#  RECVKIND  입금구분 계정: 행의 `recv_kind`(3005 소분류)의 추가 열 `계정과목`
#  COSTITEM  비용항목 계정: 부르는 쪽이 행의 `acct_seq`로 준 계정(02 비용항목의 계정, 04·06의 기타출고구분 처리계정,
#            03 외주계약유형별 외주가공비·외주용역비, 06 집합계정·대체계정). 없으면 오류
#  CONFIG    환경설정 계정: 자동전표환경설정에서 `cfg_kind`로 찾은 계정(아래 CFG_KINDS)
ACCT_RULES = {
    "FIXED": "고정계정",
    "ITEMASSET": "품목자산분류 처리계정",
    "RECVKIND": "입금구분 계정",
    "COSTITEM": "비용항목 계정",
    "CONFIG": "환경설정 계정",
}

# `acct_rule = ITEMASSET`일 때 `cfg_kind`에 두는 값. 01 `da_item_asset`의 처리계정 칸 이름에서 `_seq`를 뗀 것. [자체]
ITEM_ASSET_ACCTS = {
    "inv_acc": "재고자산계정",
    "sales_acc": "매출계정",
    "cogs_acc": "매출원가계정",
    "material_acc": "재료비계정",
}

# 거래처원천 `cust_source`
CUST_SOURCES = {"ORIGIN": "원천 문서의 거래처", "NONE": "없음"}
# 코스트센터원천 `cc_source`: PJTCC 프로젝트 활동센터(06 코스트센터 찾기), USEDEPT 사용부서(행의 `use_dept_seq`의 코스트센터),
#                         ORIGIN 원천지정(행의 `cc_seq`), NONE 없음
CC_SOURCES = {"PJTCC": "프로젝트활동센터", "USEDEPT": "사용부서", "ORIGIN": "원천지정", "NONE": "없음"}
# 원가항목원천 `cost_item_source`: UNIT 호기(호기가 없으면 프로젝트), PROJECT 프로젝트, NONE 없음
COST_ITEM_SOURCES = {"UNIT": "호기", "PROJECT": "프로젝트", "NONE": "없음"}
# 증빙원천 `evidence_source`: ORIGIN 행의 `evidence_cd`, NONE 없음 (설계서가 값을 정하지 않아 정했다)
EVIDENCE_SOURCES = {"ORIGIN": "원천 문서의 증빙", "NONE": "없음"}
# 집계단위 `group_rule`: CASE 건별(전표 한 장에서 같은 계정·거래처·원가항목끼리 한 행), CUST 거래처별, ROW 행별(원천 행마다 한 행)
GROUP_RULES = {"CASE": "건별", "CUST": "거래처별", "ROW": "행별"}

# ---------------------------------------------------------------- 6.11 자동전표환경설정의 설정구분 (5.14절)
CFG_KINDS = {
    "EXP_ACCT_RANGE": "비용계정 코드도움 범위",   # 여러 행. `acct_seq`가 범위에 든 계정
    "VAT_ACCT_RANGE": "부가세계정 코드도움 범위",  # 여러 행
    "VAT_RATE": "부가세율",                       # `cfg_value` = "10"
    "DEFAULT_COUNTER": "기본 상대계정",            # 여러 행(현금·미지급금). 앞 순서(`cfg_seq`)가 기본
    "RECV_ACCT": "채권계정",                       # 외상매출금
    "PAY_ACCT": "채무계정",                        # 외상매입금
    "ADVANCE_ACCT": "선수금계정",
    "PROG_RECV_ACCT": "진행매출 채권계정",          # 미수금
    "SLIP_NO_GEN": "세금계산서 전표번호 생성 여부",  # `cfg_value` = "예" | "아니오"
}

# ---------------------------------------------------------------- 6.13 원천 종류 `origin_kind` (varchar(10))
# 설계서가 예로 든 것은 PJCOST·PUSETTLE·COCLOSE뿐이다. 7.2절의 원천 문서마다 하나씩 정했다. 02·03·04·06이 다르게 쓰고 싶으면
# 그 값을 `register_slip_origin`에 등록하면 된다(05는 값을 검사하지 않고 길이만 본다). [자체]
ORIGIN_KINDS = {
    "PJCOST": "프로젝트비용입력 (02 pj_cost)",
    "SLINV": "프로젝트거래명세서 (02 sl_pjt_invoice)",
    "SLTAXBILL": "프로젝트세금계산서 (02 sl_pjt_tax_bill)",
    "SLRECEIPT": "프로젝트입금 (02 sl_pjt_receipt)",
    "SLPROGSAL": "프로젝트예산진행률매출 (02 sl_pjt_progress_sales)",
    "PUSETTLE": "구매입고정산 (03 pu_settle)",
    "OSSETTLE": "외주정산 (03 os_settle)",
    "PDOSWORK": "사내외주 용역비 (04 워크센터 실적)",
    "SLSERVICE": "서비스처리 (05 sl_service)",
    "COCLOSE": "원가 결산 (06 co_close_run, 원천 키 = 결산실행 × 10 + 전표처리구분 1·2·3)",
    "COETC": "기타입출고 전표 (04 lg_etc_inout, 06 결산)",
}

# ---------------------------------------------------------------- 6.16 업무마감 `biz_kind` (varchar(10))
# 물류(수불)마감은 04 `lg_close`가 가지므로 이 테이블에는 없다.
BIZ_KINDS = {
    "PURCHASE": "구매/외주마감",
    "SALES": "영업매출마감",
    "PRODUCTION": "생산실적마감",
    "ACCEXP": "회계비용전표마감",
}
LOGISTICS = "LOGISTICS"  # 서비스 반환 값에서만 쓰는 물류(수불)마감 키(저장하지 않는다)
BIZ_ORDER = ["PURCHASE", "SALES", "PRODUCTION", LOGISTICS, "ACCEXP"]  # 5.19절 행 순서
BIZ_LABELS = {**BIZ_KINDS, LOGISTICS: "물류(수불)마감"}

# ---------------------------------------------------------------- 6.8·6.9 보조 값 (대분류는 seed가 만든다)
VALUE_SOURCES = {  # ac_mgmt_item.value_source
    "DIRECT": "직접값", "CUST": "거래처", "BANKBR": "금융기관지점", "BANKACCT": "계좌", "EMP": "사원",
    "DEPT": "부서", "ITEM": "품목", "TEXT": "텍스트", "DATE": "날짜",
}
