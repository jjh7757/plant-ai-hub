"""영업의 채번 규칙과 환경설정 (ERP 05 3절·4.6절·5.3절).

- 채번: 견적번호·서비스접수번호는 기본 규칙(`YYYYMMDD` + 4자리). 견적 차수(`rev`)는 번호 규칙이 아니라 `00`부터 올린다.
- 환경설정: 서비스관리기준설정 화면(5.3절 시트 1 "관리 기준")의 행. 6절에 이 값을 담는 테이블이 없어 환경설정(`sy_env`)에 둔다. [자체]
  기본 처리부서는 부서코드(비움 = 정하지 않음), 유상 매출계정은 계정코드, 무상 부품 기타출고구분은 04 `6023`의 소분류 이름이다.
  화면 시트 2 "회사별 추가정보"(추가정보명·입력형태·필수여부)는 테이블이 없어 이번 단계에 두지 않았다(2차 화면에서 결정).
"""

from erp.modules.sy.seed.s140_numbering import add_rule
from erp.modules.sy.seed.s150_env import add_env

ORDER = 641

ENVS = [
    ("SL_WARRANTY_MONTHS", "기본 하자보증기간(개월)", "number", "24", "02 pj_project.warranty_months가 없을 때 쓴다(5.4절 규칙 ②)"),
    ("SL_FREE_RULE", "무상 판정 기준", "text", "보증기간 내 무상", "접수일이 하자보증종료일 이내면 무상(7.8절)"),
    ("SL_PROC_DEPT", "기본 처리부서", "text", None, "부서코드. 비우면 정하지 않는다"),
    ("SL_SALES_ACCT", "유상 매출계정", "text", "40400", "계정코드(용역매출). 서비스매출 전표의 대변"),
    ("SL_FREE_OUT_KIND", "무상 부품 기타출고구분", "text", "A/S무상출고", "04 6023 기타출고구분의 소분류 이름"),
]


def run(s):
    add_rule(s, "SL_ESTIMATE", "견적번호")
    add_rule(s, "SL_SERVICE", "서비스접수번호")
    for i, (key, name, vt, val, desc) in enumerate(ENVS, start=1):
        add_env(s, "영업/서비스관리기준", key, name, vt, val, description=desc, owner_doc="05", sort_order=200 + i)
