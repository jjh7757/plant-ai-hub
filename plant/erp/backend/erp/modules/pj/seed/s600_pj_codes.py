"""프로젝트 사용자정의코드 대분류 7001~7013 (ERP 02 3.3절 표 전부).

소분류코드 = 대분류 4자리 + 순번 3자리(표의 순서대로 001부터). "고정"은 시스템 동작이 값에 묶여 있어 사용자가 소분류를 더하지 못하는
코드라 콤보고정·시스템 대분류로 둔다. `7010`(프로젝트자재조달구분)은 소분류를 사용자가 더할 수 있고 추가 열 넷
(구매여부·외주여부·phantom Item·생산의뢰여부, 체크)을 가진다(3.3절, 01 6.5절).
코드값등록화면(`reg_program_variant`)은 01 5.26절 목록에 프로젝트가 따로 없어 `PMS`로 둔다(프로젝트 관리 쪽 코드).
"""

from __future__ import annotations

from erp.modules.sy.models import SyMajorCode, SyMinorCode
from erp.modules.sy.seed.s100_codes import add_majors

ORDER = 600

# (대분류, 대분류명, [소분류], 콤보고정, 시스템)
MAJORS: list[tuple[str, str, list[str], bool, bool]] = [
    ("7001", "매출인식기준", ["납품기준", "예산투입진행률", "예산투입진행률+납품기준", "기간반복", "매출인식대상제외"], True, True),
    ("7002", "청구기준", ["매출과연계", "계약기준", "청구대상아님"], True, True),
    ("7003", "프로젝트진행구분", ["작성", "확정", "완료", "중단"], True, True),
    ("7004", "프로젝트청구구분", ["계약금", "중도금", "잔금"], False, False),
    ("7005", "납품구분", ["예정일", "매월"], True, True),
    ("7006", "거래명세서매출시점", ["출고매출", "세금계산서매출"], True, True),
    ("7007", "매출원가계상시점", ["매출액 발생시", "매월"], True, True),
    ("7008", "품목생성구분", ["프로젝트유형별생성", "프로젝트별생성", "품목생성안함"], True, True),
    ("7009", "프로젝트BOM등록구분", ["최초", "변경"], True, True),
    ("7010", "프로젝트자재조달구분", ["전용자재", "공용자재", "BOM 조회", "사내제작", "외주제작"], False, False),
    ("7011", "프로젝트출고구분", ["프로젝트출고", "매출대상외출고", "프로젝트반품", "사급출고"], True, True),
    ("7012", "프로젝트자원종류", ["내부자원", "외부자원"], True, True),
    ("7013", "진척보고주기구분", ["월차", "주차", "순차"], True, True),
]

# 7010의 추가 열. 소분류 이름 → (구매여부, 외주여부, phantom Item, 생산의뢰여부)
PROC_ATTRS = ("구매여부", "외주여부", "phantom Item", "생산의뢰여부")
PROC_FLAGS = {
    "전용자재": (1, 0, 0, 0),
    "공용자재": (1, 0, 0, 0),
    "BOM 조회": (0, 0, 1, 0),
    "사내제작": (0, 0, 0, 1),
    "외주제작": (0, 1, 0, 0),
}


def run(s) -> None:
    add_majors(s, MAJORS, variant_of=lambda major: "PMS")
    mj = s.get(SyMajorCode, "7010")
    for i, name in enumerate(PROC_ATTRS, start=1):
        setattr(mj, f"attr{i}_name", name)
        setattr(mj, f"attr{i}_type", "check")
    for mn in s.query(SyMinorCode).filter(SyMinorCode.major_cd == "7010"):
        for i, v in enumerate(PROC_FLAGS[mn.minor_name], start=1):
            setattr(mn, f"attr{i}", str(v))
    s.flush()
