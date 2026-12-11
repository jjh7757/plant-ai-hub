"""코드 대분류·소분류 (그룹웨어 01 3.1·3.2절).

- 그룹웨어 대분류(1501~1530): 소분류코드 = 대분류 4자리 + 표의 순서 3자리(001부터). 모두 `고정`(3.2절 ✔).
- ERP에서 받아 그대로 쓰는 대분류(2001~2006, 3.2절 아래 표): 운영에서는 IF-GW-01 사원 행의 (코드, 이름)으로 들어와 7.5절이 만든다.
  시연·테스트가 돌도록 ERP seed와 같은 이름·순서의 견본을 넣는다(`code_owner` = `ERP`, 코드값도 ERP와 같다).

다른 문서의 seed도 `add_majors(s, [...])`로 자기 대분류(2501~, 3501~, 4501~)를 넣는다(구현 안내 3·4절).
"""

from __future__ import annotations

import functools
from collections.abc import Sequence

from ..models import SyCode, SyCodeMajor

ORDER = 100

# (대분류, 이름, [소분류]). 모두 고정(3.2절 ✔)
GW_MAJORS: list[tuple[str, str, list[str]]] = [
    ("1501", "사용자상태", ["영구사용", "기간사용", "잠김", "휴면", "영구중지"]),
    ("1502", "비밀번호유형", ["미설정", "임시", "인증"]),
    ("1503", "로그인결과", ["성공", "비밀번호오류", "없는사용자", "사용불가상태", "잠김", "비밀번호미설정", "2단계인증실패"]),
    ("1504", "로그아웃구분", ["사용자", "세션만료", "강제", "퇴직·휴직", "계정변경"]),
    ("1505", "2단계인증수단", ["E-mail"]),
    ("1506", "계정변경유형", ["생성", "수정", "삭제", "초기화", "로그인실패", "상태변경", "비밀번호변경", "설정링크발송", "2단계인증등록",
                         "권한검토완료"]),
    ("1507", "권한설정유형", ["그룹", "그룹예외", "사용자예외", "그룹구성원", "기능권한", "등급자격"]),
    ("1508", "등급", ["공개", "사내", "대외비", "통제기술"]),
    ("1509", "출처", ["자사", "발주처 제공", "라이선서 제공"]),
    ("1510", "화면종류", ["입력", "조회", "처리", "설정"]),
    ("1511", "프로그램동작", ["열기", "조회", "저장", "삭제", "엑셀", "출력", "처리"]),
    ("1512", "첨부출처", ["업로드", "ERP사본", "시스템생성"]),
    ("1513", "첨부열람결과", ["내려받기", "화면보기", "거부", "출력합성"]),
    ("1514", "연동상태", ["대기", "처리중", "성공", "실패", "보류", "취소"]),
    ("1515", "연동방향", ["보냄", "받음"]),
    ("1516", "상대시스템", ["ERP", "허브"]),  # 허브: AI 허브(AI 02 1절)
    ("1517", "업무처리결과", ["성공", "경고", "실패"]),
    ("1518", "호출방식", ["대기열", "동기"]),
    ("1519", "예약유형", ["매일", "매주", "매월", "간격", "즉시", "수신"]),
    ("1520", "실행구분", ["예약", "수동"]),
    ("1521", "알림시점", ["즉시", "일일"]),
    ("1522", "알림중요도", ["긴급", "높음", "보통"]),
    ("1523", "메일묶음", ["단독", "일일 알림 메일"]),
    ("1524", "메일상태", ["대기", "발송", "기록만", "실패", "건너뜀", "메일없음"]),
    ("1525", "알림수신역할", ["본인", "기안자", "결재자", "협조자", "수신자", "열람자", "원결재자", "대결자", "결재관리자", "시스템관리자",
                         "보안감사"]),
    ("1526", "조직묶음", ["사업단위", "부서", "사원"]),
    ("1527", "바로가기구분", ["시스템", "선택"]),
    ("1528", "보관대상", ["로그인 기록", "프로그램 사용 기록", "계정 변경 기록", "권한 변경 기록", "데이터 변경 기록", "첨부 열람 기록",
                      "연동 기록", "연동 대기열 본문", "알림·메일 기록", "결재 처리 이력", "문서 열람 이력", "첨부 파일", "직인 사용 기록",
                      "작성 화면 열기 기록"]),
    ("1529", "정리방식", ["행 삭제", "본문 비움", "파일 삭제", "정리 안 함"]),
    ("1530", "연동키조작", ["발급", "재발급", "입력", "폐기", "만료"]),
]

# 1508 등급의 추가 열 `수준` 1~4(3.2절, 7.9절 grade_level)
EXTRA_COLS = {"1508": [("수준", "number", None, ["1", "2", "3", "4"])]}

# ERP에서 받는 코드(3.2절 아래 표). ERP seed(`plant/erp/.../sy/seed/s100_codes.py`)와 같은 이름·순서
ERP_MAJORS: list[tuple[str, str, list[str], bool, str]] = [
    ("2001", "내/외부사원유형", ["내부사원", "외부사원"], True, "01"),
    ("2002", "고용형태", ["정규직", "기간제", "소속외근로자"], True, "01"),
    ("2003", "재직구분", ["재직", "휴직", "퇴직"], True, "01"),
    ("2004", "직급", ["사원", "주임", "대리", "과장", "차장", "부장", "이사", "상무", "전무", "대표이사"], False, "01"),
    ("2005", "직책", ["팀원", "파트장", "팀장", "공장장", "본부장", "대표"], False, "01"),
    ("2006", "직무", ["영업", "PM", "기계설계", "전기설계", "구매", "생산관리", "제관", "용접", "조립", "품질검사", "NDE", "회계", "인사",
                    "정보보안"], False, "01"),
]


def seed_helper(fn):
    """seed 도우미: 새 행을 세션에 넣은 뒤 코드를 찾는 조회가 반쯤 찬 행을 먼저 쓰지 않게 자동 flush를 끈다."""

    @functools.wraps(fn)
    def wrapper(s, *args, **kwargs):
        with s.no_autoflush:
            out = fn(s, *args, **kwargs)
        s.flush()
        return out

    return wrapper


def _set(obj, **values) -> None:
    for k, v in values.items():
        if getattr(obj, k) != v:
            setattr(obj, k, v)


@seed_helper
def add_majors(s, majors: Sequence[tuple], *, owner_doc: str = "01", code_owner: str = "GW", fixed: bool = True,
               extra_cols: dict[str, list[tuple]] | None = None) -> None:
    """대분류와 소분류를 넣는다. 다른 문서의 seed도 이 함수를 쓴다.

    - `majors`: `[(대분류, 이름, [소분류 이름…])]`. `(대분류, 이름, [소분류], 고정, 담당 문서)` 다섯 칸 모양도 받는다.
    - 소분류코드 = 대분류 + 순서 3자리. 순서·이름은 표 그대로.
    - `extra_cols`: `{대분류: [(추가열 이름, 형식 check·text·number·code, 참조 대분류|None, [소분류별 값])]}`(최대 5개).
    - 이미 있으면 같은 값은 그대로 두고 다른 값은 이 호출의 값으로 고친다(뒤 ORDER가 이긴다). 오류를 내지 않는다.
    """
    extra_cols = extra_cols or {}
    for i, m in enumerate(majors, start=1):
        major, name, minors = m[0], m[1], m[2]
        is_fixed = m[3] if len(m) > 3 else fixed
        doc = m[4] if len(m) > 4 else owner_doc
        row = s.get(SyCodeMajor, major)
        if row is None:
            row = SyCodeMajor(major_cd=major)
            s.add(row)
        _set(row, major_name=name, code_owner=code_owner, owner_doc=doc, is_fixed=is_fixed,
             sort_order=int(major) if major.isdigit() else i)
        cols = extra_cols.get(major, [])
        for k, (cname, ctype, cref, _vals) in enumerate(cols, start=1):
            _set(row, **{f"attr{k}_name": cname, f"attr{k}_type": ctype, f"attr{k}_ref": cref})
        for j, mn in enumerate(minors, start=1):
            cd = f"{major}{j:03d}"
            c = s.get(SyCode, cd)
            if c is None:
                c = SyCode(code_cd=cd, major_cd=major, use_yn=True)
                s.add(c)
            _set(c, code_name=mn, sort_order=j)
            for k, (_cname, _ctype, _cref, vals) in enumerate(cols, start=1):
                if j <= len(vals):
                    _set(c, **{f"attr{k}": vals[j - 1]})
    s.flush()


def run(s):
    add_majors(s, GW_MAJORS, extra_cols=EXTRA_COLS)
    add_majors(s, ERP_MAJORS, code_owner="ERP")
