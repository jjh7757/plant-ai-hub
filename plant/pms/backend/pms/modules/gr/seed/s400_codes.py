"""04 게이트와 품질의 코드 대분류·소분류 (PMS 04 3.1절 표 전부).

"고칠 수 있나" 열을 01의 고정·시스템 표시로 옮겼다: `아니오` = 고정+시스템, `이름만` = 고정(이름은 고칠 수 있다),
`추가 가능` = 둘 다 아님. 괄호 안 약어(4013 `H`·`M`·`L`, 4014 `MANUAL` 등)는 `sy_code.ext_cd`, 단계 값(4022)은 `num_val`이다.
4003 점검 결과의 `(O)`·`(△)`·`(X)`·`(—)`는 화면 기호라 `ext_cd`에 두고 이름은 `Pass`·`Partial`·`Fail`·`미점검`이다.
4031의 화면 표시 `파일없음`은 코드가 아니다(파일이 없을 때 화면이 보이는 글).
"""

from __future__ import annotations

from pms.modules.sy.seed.s100_codes import Major, Minor, add_majors

ORDER = 400

NO = dict(fixed=True, system=True)  # 아니오
NAME_ONLY = dict(fixed=True, system=False)  # 이름만
ADDABLE = dict(fixed=False, system=False)  # 추가 가능

MAJORS: list[Major] = [
    Major("4001", "게이트 상태", ["대기", "진행", "통과", "조건부통과", "반려", "스킵"], **NO),
    Major("4002", "심사 차수 상태", ["요청", "회수", "통과", "조건부통과", "반려"], **NO),
    Major("4003", "점검 결과", [Minor("Pass", ext_cd="O"), Minor("Partial", ext_cd="△"), Minor("Fail", ext_cd="X"),
                               Minor("미점검", ext_cd="—")], **NO),
    Major("4004", "평가 영역", ["일정", "품질", "원가", "산출물", "이슈·리스크"], **NAME_ONLY),
    Major("4005", "점검 항목 종류", ["점검 대상 작업", "체크리스트"], **NO),
    Major("4006", "조건 상태", ["미이행", "이행보고", "확인", "기한경과"], **NO),
    Major("4011", "이슈 상태", ["오픈", "진행", "조치완료", "종료", "취소", "홀드"], **NO),
    Major("4012", "이슈 구분", ["일정 지연", "품질 문제", "고객 변심", "기준 이견", "자료 지연", "기타 사유"], **ADDABLE),
    Major("4013", "심각도", [Minor("긴급", ext_cd="H"), Minor("중요", ext_cd="M"), Minor("일반", ext_cd="L")], **NO),
    Major("4014", "이슈 원천", [Minor("직접 등록", ext_cd="MANUAL"), Minor("작업 지연", ext_cd="WK_DELAY"),
                               Minor("게이트 지연", ext_cd="GR_DELAY"), Minor("조건 기한경과", ext_cd="GR_COND"),
                               Minor("NCR", ext_cd="NCR"), Minor("리스크 전환", ext_cd="RISK")], **NO),
    Major("4021", "리스크 분류", ["품질", "일정", "원가", "기술"], **ADDABLE),
    Major("4022", "발생·영향 단계", [Minor("상", num_val=3), Minor("중", num_val=2), Minor("하", num_val=1)], **NO),
    Major("4023", "대처", ["완화", "회피", "전가", "수용"], **ADDABLE),
    Major("4024", "리스크 상태", ["관리", "이슈", "해결"], **NO),
    Major("4031", "산출물 평가", ["미평가", "적합", "보완필요", "부적합"], **NAME_ONLY),
    Major("4032", "첨부 주인 종류", ["산출물", "이슈", "이슈 조치", "게이트 점검", "게이트 조건", "리스크", "프로젝트", "가이드 문서",
                                 "승인 요청", "NCR"], remark="프로젝트·가이드 문서는 02, 승인 요청은 03, NCR은 05가 올린다", **NO),
]


def run(s):
    add_majors(s, MAJORS)
