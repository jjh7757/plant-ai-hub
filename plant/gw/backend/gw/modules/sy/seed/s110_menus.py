"""메뉴 묶음(`sy_proc_menu`)과 01의 화면(`sy_program`) (그룹웨어 01 2절·2.1절·6.3절).

- 묶음: `TOP`(상단 탭) + `설정` 탭의 여덟 묶음(2.1절). 묶음 코드는 6.3절 seed 문장 그대로다.
- 그룹웨어에는 그림 요소(`sy_proc_menu_item`)가 없다(6.3절). 그래서 MES의 `add_menu_item`에 해당하는 도우미는 없다.
- `sy_program.api_prefix`는 `/api/v1/gw` 뒤에 붙는 주소 앞부분(`sy/01-07`, `og/01-12`, `if/01-19`, 백엔드-약속.md 2절),
  `route`는 화면 앱의 경로(`/settings/01-07`).
- 02~04는 자기 seed에서 `add_program(s, "02-03", "결재선규칙", "SY-ORGFORM", "입력", module="al")`로 더한다(9.1절 마지막 줄).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyProcMenu, SyProgram
from .s100_codes import _set, seed_helper

ORDER = 110

# (묶음 코드, 이름, 담당 문서) — 6.3절. `설정` 탭의 왼쪽 메뉴 순서는 2.1절
PROC_MENUS = [
    ("TOP", "상단 탭", "01"),
    ("SY-USER", "사용자·권한", "01"),
    ("SY-ORGFORM", "조직도 / 결재양식 설정", "01"),
    ("SY-ERPMAP", "ERP 연동 매핑 설정", "04"),
    ("SY-SLIPFLD", "전표필드 연동정의", "04"),
    ("SY-NOTICE", "알림 규칙 / 알림 연동", "01"),
    ("SY-AUDIT", "감사 로그 / 보관 정책", "01"),
    ("SY-IF", "연동 관리", "01"),
    ("SY-SYS", "시스템", "01"),
]
TOP_MENU = "TOP"

# 2.1절 묶음 안의 화면 순서(메뉴 API가 이 순서로 보인다). 목록에 없는 화면은 뒤에 화면 ID 순
MENU_SEQUENCE = [
    "01-07", "01-08", "01-09", "01-10", "01-11", "01-26",
    "01-12", "02-03", "02-04", "02-05", "02-08", "03-11", "03-13", "02-01", "02-02",
    "04-01", "04-04", "04-05",
    "04-02",
    "01-17",
    "01-24", "01-25", "01-18",
    "01-19", "01-20", "01-21", "01-22",
    "01-13", "01-14", "01-15", "01-16", "01-23",
]

# 2절 표(1차 25개 중 01-01~01-25): (화면 ID, 화면 이름, 묶음, 종류(1510), all_staff, 주소 약칭 또는 전체 주소 앞부분, 화면 앱 경로)
PROGRAMS = [
    ("01-01", "로그인", None, "처리", True, "auth", "/login"),
    ("01-02", "비밀번호 설정", None, "처리", True, "auth", "/setup"),
    ("01-03", "대시보드", TOP_MENU, "조회", True, "dashboard", "/dashboard"),
    ("01-04", "조직도", TOP_MENU, "조회", True, "org", "/org"),
    ("01-05", "알림함", None, "조회", True, "nt/inbox", "/me/inbox"),
    ("01-06", "내 정보", None, "설정", True, "me", "/me"),
    ("01-07", "사용자관리", "SY-USER", "입력", False, "sy", None),
    ("01-08", "권한그룹관리", "SY-USER", "입력", False, "sy", None),
    ("01-09", "화면권한등록", "SY-USER", "입력", False, "sy", None),
    ("01-10", "등급자격등록", "SY-USER", "입력", False, "sy", None),
    ("01-11", "사용자로그인정책", "SY-USER", "설정", False, "sy", None),
    ("01-12", "조직수신현황", "SY-ORGFORM", "조회", False, "og", None),
    ("01-13", "코드관리", "SY-SYS", "입력", False, "sy", None),
    ("01-14", "업무별외부키생성정의등록", "SY-SYS", "입력", False, "sy", None),
    ("01-15", "환경설정", "SY-SYS", "설정", False, "sy", None),
    ("01-16", "바로가기관리", "SY-SYS", "입력", False, "sy", None),
    ("01-17", "알림설정", "SY-NOTICE", "설정", False, "nt", None),
    ("01-18", "첨부파일조회", "SY-AUDIT", "조회", False, "sy", None),
    ("01-19", "연동계정등록", "SY-IF", "입력", False, "if", None),
    ("01-20", "작업처리결과모니터링", "SY-IF", "조회", False, "if", None),
    ("01-21", "연동대기열조회", "SY-IF", "처리", False, "if", None),  # 2절의 "조회·처리"는 종류 넷 중 `처리`
    ("01-22", "연동내역조회", "SY-IF", "조회", False, "if", None),
    ("01-23", "예약작업등록", "SY-SYS", "설정", False, "sy", None),
    ("01-24", "감사기록조회", "SY-AUDIT", "조회", False, "sy", None),
    ("01-25", "보관정책설정", "SY-AUDIT", "설정", False, "sy", None),
]


def program(s, program_id: str) -> SyProgram:
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()
    if p is None:
        raise LookupError(f"화면 '{program_id}'이 sy_program에 없습니다.")
    return p


def proc_menu(s, ref: str | None) -> SyProcMenu | None:
    """묶음을 코드(`SY-USER`)나 이름(`사용자·권한`)으로 찾는다. None이면 None(메뉴 밖). 없으면 LookupError."""
    if ref is None:
        return None
    m = s.scalars(select(SyProcMenu).where((SyProcMenu.proc_menu_cd == ref) | (SyProcMenu.proc_menu_name == ref))).first()
    if m is None:
        raise LookupError(f"메뉴 묶음 '{ref}'이 없습니다.")
    return m


@seed_helper
def add_proc_menu(s, proc_menu_cd: str, name: str, owner_doc: str, *, sort_order: int | None = None) -> SyProcMenu:
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_cd == proc_menu_cd)).first()
    if m is None:
        m = SyProcMenu(proc_menu_cd=proc_menu_cd, use_yn=True)
        s.add(m)
    _set(m, proc_menu_name=name, owner_doc=owner_doc, sort_order=sort_order or 0)
    s.flush()
    return m


@seed_helper
def add_program(s, program_id: str, name: str, proc_menu_ref: str | None, kind: str, phase: int = 1, *,
                module: str | None = None, all_staff: bool = False, owner_doc: str | None = None,
                route: str | None = None, api_prefix: str | None = None) -> SyProgram:
    """화면 한 줄. `kind`는 1510 이름(입력·조회·처리·설정). 이미 있으면 고친다.

    - `proc_menu_ref`: 묶음 코드나 이름. 메뉴 밖 화면(01-01·01-05 …)은 None. 상단 탭 화면은 `TOP`.
    - `module`: 화면 API의 주소 약칭(`sy`·`og`·`nt`·`if`·`fm`·`al`·`ap`·`ex`). `api_prefix` = `{module}/{program_id}`(백엔드-약속.md 2절).
      사원 화면처럼 주소가 다르면 `api_prefix`를 직접 준다.
    - `route`: 화면 앱 경로. 기본은 `/settings/{program_id}`.
    - `all_staff`: 참이면 계정이 있는 재직 내부사원 모두가 연다(7.1절 2번). 화면 권한 행이 없다.
    - `owner_doc` 기본값은 화면 ID의 문서 번호.
    """
    if api_prefix is None:
        if module is None:
            raise ValueError(f"{program_id}: module(주소 약칭)이나 api_prefix를 적어야 합니다.")
        api_prefix = f"{module}/{program_id}"
    menu = proc_menu(s, proc_menu_ref)
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()
    if p is None:
        p = SyProgram(program_id=program_id, use_yn=True)
        s.add(p)
    _set(p, program_name=name, proc_menu_seq=menu.proc_menu_seq if menu else None,
         screen_kind=code("1510", kind, session=s), owner_doc=owner_doc or program_id[:2],
         route=route or f"/settings/{program_id}", api_prefix=api_prefix, all_staff=all_staff, phase=phase)
    s.flush()
    return p


def run(s):
    for i, (cd, name, doc) in enumerate(PROC_MENUS, start=1):
        add_proc_menu(s, cd, name, doc, sort_order=i)
    for pid, name, menu, kind, all_staff, module, route in PROGRAMS:
        # 사원 화면(all_staff)의 여섯째 칸은 주소 앞부분 전체(`dashboard`, `nt/inbox` …), 관리 화면은 주소 약칭이다
        add_program(s, pid, name, menu, kind, 1, all_staff=all_staff, owner_doc="01", route=route,
                    module=None if all_staff else module, api_prefix=module if all_staff else None)
