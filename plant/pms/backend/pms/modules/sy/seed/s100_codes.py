"""사용자정의코드 대분류와 소분류 (PMS 01 3.2절 표 전부) + 다른 문서가 자기 seed에서 부를 `add_majors`.

소분류 코드 = 대분류 4자리 + 순번 3자리(표의 순서대로 001부터). 대분류 첫 자리가 담당 문서다(`owner_doc`).

```python
from pms.modules.sy.seed.s100_codes import Major, Minor, add_majors

add_majors(s, [
    Major("2001", "작업 종류", ["설계", "구매", Minor("용접", remark="…")], fixed=False, system=False),
    Major("4001", "게이트 상태", [Minor("대기", num_val=1), ("통과", 5)], fixed=True, system=True),
])
```
이미 있는 대분류·소분류는 건너뛴다(이름으로 찾는다). 새 소분류는 그 대분류의 다음 번호를 받는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import func, select

from plant_common import codes

from ..models import SyCode, SyCodeMajor

ORDER = 100


@dataclass
class Minor:
    name: str
    num_val: int | None = None
    ext_cd: str | None = None
    remark: str | None = None
    use_yn: bool = True


@dataclass
class Major:
    major_cd: str
    major_name: str
    minors: list = field(default_factory=list)  # str | Minor | (이름, 숫자값)
    fixed: bool = False  # 고정: 소분류를 사람이 늘리거나 지울 수 없다
    system: bool = False  # 시스템: 이름도 바꿀 수 없다(코드가 판정에 쓰이는 값)
    ext_source: str | None = None  # 외부 원천 예 `ERP 2004`
    remark: str | None = None
    owner_doc: str | None = None  # 비우면 대분류 첫 자리


def _minor(m) -> Minor:
    if isinstance(m, Minor):
        return m
    if isinstance(m, str):
        return Minor(m)
    name, num_val = m
    return Minor(name, num_val=num_val)


def add_majors(s, majors: list[Major]) -> None:
    """대분류와 소분류를 넣는다(멱등). 코드 캐시도 비운다."""
    for mj in majors:
        row = s.get(SyCodeMajor, mj.major_cd)
        if row is None:
            s.add(SyCodeMajor(major_cd=mj.major_cd, major_name=mj.major_name, owner_doc=mj.owner_doc or f"0{mj.major_cd[0]}",
                              fixed_yn=mj.fixed, system_yn=mj.system, ext_source=mj.ext_source, remark=mj.remark))
            s.flush()
        have = {c.code_name: c for c in s.scalars(select(SyCode).where(SyCode.major_cd == mj.major_cd))}
        last = s.scalar(select(func.max(SyCode.code_cd)).where(SyCode.major_cd == mj.major_cd))
        nxt = int(last[4:]) if last else 0
        sort_no = len(have)
        for raw in mj.minors:
            mn = _minor(raw)
            if mn.name in have:
                continue
            nxt += 1
            sort_no += 1
            s.add(SyCode(code_cd=f"{mj.major_cd}{nxt:03d}", major_cd=mj.major_cd, code_name=mn.name, sort_no=sort_no,
                         use_yn=mn.use_yn, ext_cd=mn.ext_cd, num_val=mn.num_val, remark=mn.remark))
        s.flush()
    codes.invalidate()


def _m(major, name, minors, fixed=True, system=True, **kw) -> Major:
    return Major(major, name, list(minors), fixed=fixed, system=system, **kw)


# 3.2절 표. 고정·시스템 열(✔ ✔)이 기본이고 1003·1004만 ERP에서 받는 값이라 둘 다 아니다.
MAJORS: list[Major] = [
    _m("1001", "재직구분", ["재직", "휴직", "퇴직"]),
    _m("1002", "고용형태", ["정규직", "기간제", "소속외근로자"]),
    _m("1003", "직급", [], fixed=False, system=False, ext_source="ERP 2004",
       remark="ERP에서 받는 값(사원 … 대표이사). 처음 보는 값은 동기화가 소분류를 더한다(7.6절)"),
    _m("1004", "직책", [], fixed=False, system=False, ext_source="ERP 2005",
       remark="ERP에서 받는 값(팀원, 파트장, 팀장, 공장장, 본부장, 대표)"),
    _m("1005", "사용자구분", ["내부", "협력업체", "시스템"]),
    _m("1006", "계정상태", ["사용", "잠김", "중지"]),
    _m("1007", "비밀번호유형", ["임시", "정상"]),
    _m("1008", "보안등급", [Minor("공개", 1), Minor("사내", 2), Minor("대외비", 3), Minor("통제기술", 4)],
       remark="숫자값 1~4. 대외비 이상 = 숫자값 3 이상"),
    _m("1009", "자료출처", ["자사", "발주처 제공", "라이선서 제공"]),
    _m("1010", "프로젝트 역할", ["PM", "PL", "팀원", "PMO", "조회", "협력업체"]),
    _m("1011", "조회범위", ["참여 프로젝트", "부서", "전사"]),
    _m("1012", "메뉴구분", ["좌측 메뉴", "프로젝트 안 메뉴", "빠른 실행", "설정"]),
    _m("1013", "로그인결과", ["성공", "비밀번호오류", "없는사용자", "사용불가상태", "잠김", "2단계인증실패"]),
    _m("1014", "감사 이벤트", [
        "계정생성", "계정상태변경", "비밀번호변경", "비밀번호초기화", "권한그룹변경", "권한그룹구성원변경", "메뉴권한변경",
        "프로젝트역할변경", "후속부서지정", "시스템설정변경", "알림규칙변경", "연동키발급", "연동키폐기", "연동재처리",
        "예약작업변경", "대외비다운로드", "감사기록조회"]),
    _m("1015", "다운로드 결과", ["허용", "일부허용", "거부"]),
    _m("1016", "계정중지사유", ["퇴직", "휴직", "관리자", "기간만료"]),
    _m("1101", "알림 발송 시점", ["즉시", "일일", "주간"]),
    _m("1102", "알림 중요도", ["긴급", "높음", "보통"]),
    _m("1103", "메일 묶음", ["일일 알림 메일", "주간 업무 보고 메일", "단독"]),
    _m("1104", "메일 상태", ["대기", "발송", "실패", "건너뜀", "메일없음"]),
    _m("1105", "수신자 종류", ["담당자", "승인자", "요청자", "조치자", "PM", "PMO", "PL", "권한그룹", "본인", "지정 사용자"]),
    _m("1201", "상대시스템", ["ERP", "허브"]),
    _m("1202", "연동방향", ["보냄", "받음"]),
    _m("1203", "연동상태", ["대기", "처리중", "성공", "실패", "보류", "취소"]),
    _m("1204", "예약유형", ["매일", "매주", "매월", "간격", "즉시", "수신"]),
    _m("1205", "업무처리결과", ["성공", "경고", "실패"]),
    _m("1206", "실행구분", ["예약", "수동"]),
]


def run(s):
    add_majors(s, MAJORS)
