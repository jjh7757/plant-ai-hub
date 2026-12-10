"""02~04의 8.1절 화면 예외와 8.2절 기능 권한 보충 (그룹웨어 01 8.1·8.2절 표).

01 8.1·8.2절 표는 02~04의 화면·기능 행까지 적고 있다. 그 화면은 02~04 seed(ORDER 400대~)가 `sy_program`에 넣으므로,
이 파일이 그 뒤(ORDER 900)에 돌며 **있는 화면에 대해서만** 표의 행을 넣는다(없는 화면은 건너뜀). 이미 있는 기능은 고치지 않는다.
02~04가 자기 seed에서 같은 행을 이미 넣었으면 값이 같아 그대로다.
"""

from __future__ import annotations

from sqlalchemy import select

from ..models import SyProgram
from .s120_groups import add_func, grant_except, grant_func

ORDER = 900

# 8.1절 화면 예외: (화면, 그룹, 값, 이유)
EXCEPTIONS = [
    ("02-02", "SYSADMIN", "-", "직인은 시스템 운영과 관계없다"),
    ("02-05", "SYSADMIN", "-", "휴가·병가 같은 개인 사정이 보인다"),
    ("03-11", "SYSADMIN", "-", "시스템관리자는 결재 문서 제목도 보지 않는다"),
    ("03-11", "AUDIT", "r", "읽기만, 엑셀 없음"),
    ("04-04", "SYSADMIN", "r", "제목 열 없음"),
    ("04-05", "SYSADMIN", "r", "접속 IP 열 없음"),
]

# 8.2절 기능: (기능코드, 이름, 화면, [부여 그룹])
FUNCS = [
    ("FM.FORM.NOHEAD", "번호 머리 바꾸기", "02-01", ["APPRADMIN"]),
    ("FM.SEAL.MANAGE", "직인 이미지 바꾸기, 허용 대상 바꾸기, 사용 중지", "02-02", ["APPRADMIN"]),
    ("FM.SEAL.EXPORT", "직인 사용 기록 엑셀", "02-02", ["AUDIT"]),
    ("AL.REG.CONFIRM", "전결 규정 확정·확정 취소", "02-04", ["APPRADMIN"]),
    ("AL.ABSENCE.OTHERS", "다른 사람의 부재 설정·바꿈·취소", "02-05", ["APPRADMIN"]),
    ("AL.CHECK.CLOSE", "점검 항목 처리됨·무시", "02-08", ["APPRADMIN"]),
    ("AP.LINE.CHANGE", "진행 문서의 결재선 사람 바꾸기", "03-12", ["APPRADMIN"]),
    ("AP.PROGRESS.EXPORT", "결재진행조회 엑셀", "03-11", ["APPRADMIN"]),
    ("EX.MAP.EDIT", "연동 문서 매핑·필드 정의 저장, 사용 켜기·끄기", "04-01", ["APPRADMIN"]),
    ("EX.DRAFT.CANCEL", "연동 작성 건 취소", "04-05", ["APPRADMIN"]),
    ("EX.EXPORT", "연동문서이력조회·연동작성건조회 엑셀", "04-04", ["APPRADMIN", "AUDIT"]),
]


def _exists(s, program_id: str) -> bool:
    return s.scalars(select(SyProgram.program_seq).where(SyProgram.program_id == program_id)).first() is not None


def run(s):
    for pid, g, lv, _why in EXCEPTIONS:
        if _exists(s, pid):
            grant_except(s, pid, lv, group_cd=g)
    for cd, name, pid, groups in FUNCS:
        # 화면이 아직 없어도 기능과 그룹 부여는 넣는다(화면 연결만 비운다. 있으면 연결한다)
        add_func(s, cd, name, pid[:2], program_id=pid if _exists(s, pid) else None, only_if_missing=True)
        for g in groups:
            grant_func(s, g, cd)
