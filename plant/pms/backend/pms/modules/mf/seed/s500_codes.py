"""05 제조확장의 사용자정의코드 (PMS 05 3.1절 표 전부). 대분류 5001~5009, 소분류 번호는 표의 순서(001…)이고 5001의 `099 기타`만 099다.

설계서는 `고정`·`시스템` 표시를 적지 않고 "플래그" 열만 적었다(05 12절). 정한 것:
- 판정·분기에 쓰이는 묶음(5002~5005, 5007~5009)은 고정·시스템. 5001(모듈 구분)은 회사가 더할 수 있어 아니다.
  5006(조달구분)은 ERP 사용자정의코드 7010의 이름을 받는 묶음이라 01의 1003·1004처럼 둘 다 아니다.
- 플래그 열은 `num_val`에 둔다: 5002 불합격 1·그 밖 0, 5003 재작업 동반(재작업·보수) 1·그 밖 0, 5004 미결 1·종결 0, 5005 순서 1~6,
  5007 심한 정도(1 주의, 2 경고), 5008 끝난 판정(준수·지연납품) 1·그 밖 0, 5009 부호(+1, −1).
- 5008의 색은 `remark`에 글로 둔다(예정 회색, 주의 노랑, 위험·지연 빨강, 준수 초록, 지연납품 주황).
- 받은 값을 담는 묶음은 `ext_source`에 원천을 적었다(5006만 설계서가 `ERP 7010`이라 적었고 나머지는 5절 이후의 표현을 줄였다).
"""

from __future__ import annotations

from sqlalchemy import func, select

from ...sy.models import SyCode
from ...sy.seed.s100_codes import Major, Minor, add_majors

ORDER = 500


def _m(major_cd, name, minors, *, fixed=True, system=True, ext_source=None, remark=None):
    return Major(major_cd, name, minors, fixed=fixed, system=system, ext_source=ext_source, remark=remark, owner_doc="05")


MAJORS = [
    _m("5001", "모듈 구분", ["압력부 모듈(하프)", "헤더·연결관", "드럼", "덕트·케이싱", "연돌·댐퍼", "배관·밸브", "철구조물"],
       fixed=False, system=False, remark="회사가 더할 수 있다"),
    _m("5002", "검사 판정", [Minor("합격", 0), Minor("불합격", 1), Minor("보류", 0)], ext_source="ERP qc_proc_insp",
       remark="num_val = 불합격 여부"),
    _m("5003", "부적합 처리유형", [Minor("재작업", 1), Minor("보수", 1), Minor("특채", 0), Minor("폐기", 0)], ext_source="ERP qc_ncr",
       remark="num_val = 재작업 동반 여부"),
    _m("5004", "부적합 상태", [Minor("발행", 1), Minor("처리중", 1), Minor("재검사대기", 1), Minor("종결", 0)], ext_source="MES",
       remark="num_val = 미결 여부(종결만 0)"),
    _m("5005", "조달 진행 단계", [Minor(n, i) for i, n in enumerate(["요청 전", "요청", "품의", "발주", "납품", "입고"], 1)],
       ext_source="IF-PMS-08", remark="num_val = 순서"),
    _m("5006", "조달구분", ["전용자재", "공용자재", "외주제작", "사내제작"], fixed=False, system=False, ext_source="ERP 7010"),
    _m("5007", "조달 경고 종류", [Minor("납품 지연", 2), Minor("작업 계획 초과", 1), Minor("제작 영향", 2), Minor("미발주", 1)],
       remark="num_val = 심한 정도(1 주의, 2 경고)"),
    _m("5008", "납기 판정", [
        Minor("예정", 0, remark="회색"), Minor("주의", 0, remark="노랑"), Minor("위험", 0, remark="빨강"),
        Minor("지연", 0, remark="빨강"), Minor("준수", 1, remark="초록"), Minor("지연납품", 1, remark="주황")],
       remark="num_val = 끝난 판정 여부(준수·지연납품)"),
    _m("5009", "출하 구분", [Minor("출고", 1), Minor("출고취소", -1)], ext_source="IF-PMS-09", remark="num_val = 부호"),
]


def _add_etc(s) -> None:
    """5001의 소분류 `099 기타`(멱등). `add_majors`는 다음 번호만 매기므로 직접 넣는다."""
    cd = "5001099"
    if s.get(SyCode, cd) is not None:
        return
    count = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd == "5001"))
    s.add(SyCode(code_cd=cd, major_cd="5001", code_name="기타", sort_no=count + 1, use_yn=True))
    s.flush()


def run(s):
    add_majors(s, MAJORS)
    _add_etc(s)
