"""03 실적과 지연의 사용자정의코드 (PMS 03 3.1절 표 전부). 대분류 3010~3140, 소분류 번호는 표의 값(001…)이다.

설계서는 `고정`·`시스템` 표시와 `num_val`을 적지 않았다(03 12절). 정한 것:
- 판정·분기에 쓰이는 값 묶음(3010~3050, 3070, 3090~3120, 3140)은 고정·시스템. 소분류를 늘리거나 이름을 바꿀 수 없다.
- 사람이 원인·방안·종류를 더할 수 있는 `999 기타` 묶음(3060, 3080, 3130)은 고정이 아니다.
- `num_val`은 쓰지 않는다. Over-run 상태의 `유효`(001~003)·`열림`(001~004)은 서비스 코드의 상수(`services.py`의 `OVERRUN_EFFECTIVE`·`OVERRUN_OPEN`)로 본다.
- `3030`의 `작성`·`진행중`은 `models.py`의 부분 유일 색인이 코드값 `3030001`·`3030002`를 글자로 쓰므로 이 순서를 바꾸지 않는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import codes

from ...sy.models import SyCode
from ...sy.seed.s100_codes import Major, add_majors

ORDER = 300

# (대분류, 이름, 소분류 이름 목록(001부터), 고정·시스템)
MAJORS = [
    ("3010", "작업 상태", ["시작전", "진행중", "지연", "완료"], True),
    ("3020", "작업 진행", ["시작전", "정상진행", "지연진행", "완료"], True),
    ("3030", "승인 상태", ["작성", "진행중", "회수", "반려", "승인완료"], True),
    ("3040", "실적 출처", ["담당자", "ERP 제작 실적", "PM 입력", "게이트"], True),
    ("3050", "지연 구분", ["착수지연", "완료지연"], True),
    ("3070", "Over-run 상태", ["등록", "확인", "만회계획", "계획반영", "종료", "취소"], True),
    ("3090", "Catch-Up Plan 상태", ["작성중", "승인요청", "반려", "진행", "완료", "취소"], True),
    ("3100", "만회 조치 상태", ["예정", "진행", "완료", "취소"], True),
    ("3110", "만회 결과", ["달성", "미달성"], True),
    ("3120", "프로젝트 지연 판정", ["선행", "정상", "지연", "판정 불가"], True),
    ("3140", "일정 종류", ["개인", "부서", "프로젝트"], True),
]

# 마지막 값이 `999 기타`인 묶음: 001부터 순서대로 넣고 기타만 999로 둔다
WITH_ETC = [
    ("3060", "Over-run 원인", ["자재 입고 지연", "품질 불합격·재작업", "설계·도면 지연", "발주처 변경 요청", "인력·설비 부족", "선행 작업 지연"]),
    ("3080", "만회 방안", ["작업 병행(일정 압축)", "인력·교대 추가", "외주 전환·추가", "사내 제작 전환", "작업 순서 변경",
                         "발주처 일정 협의", "납품 조건 조정(분할 납품 등)"]),
    ("3130", "일반 작업 종류", ["회의", "외근", "출장", "교육", "휴가", "월차"]),
]


def add_etc(s, major_cd: str, name: str = "기타") -> None:
    """소분류 `999 기타`를 넣는다(멱등). `add_majors`는 다음 번호만 매기므로 직접 넣는다."""
    cd = f"{major_cd}999"
    if s.get(SyCode, cd) is not None:
        return
    count = s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd == major_cd))
    s.add(SyCode(code_cd=cd, major_cd=major_cd, code_name=name, sort_no=count + 1, use_yn=True))
    s.flush()


def run(s):
    majors = [Major(cd, name, minors, fixed=fixed, system=fixed) for cd, name, minors, fixed in MAJORS]
    majors += [Major(cd, name, minors, fixed=False, system=False) for cd, name, minors in WITH_ETC]
    add_majors(s, majors)
    for cd, _name, _minors in WITH_ETC:
        add_etc(s, cd)
    codes.invalidate()
