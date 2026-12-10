"""권한그룹(3.5절), 묶음 권한(8.1절), 화면 예외(8.1절), 기능 권한(8.2절).

권한 값: `RW` = 읽고쓰기·읽기·엑셀·출력, `R` = 읽기·엑셀, `r` = 읽기만, `-` = 모두 끔(8.1절 머리말).
02~04는 자기 seed에서 `grant`(묶음), `grant_except`(화면 예외, 그 문서 8.1절), `add_func`·`grant_func`(8.2절)를 부른다.
02~04의 화면·기능이 있어야 하는 8.1·8.2절 행은 `s900_cross_auth.py`가 02~04 seed 뒤에 보충한다(있는 화면만).
"""

from __future__ import annotations

from sqlalchemy import select

from ..models import SyFunc, SyGroupFuncAuth, SyGroupMenuAuth, SyProgExcept, SyUserGroup
from .s100_codes import _set, seed_helper
from .s110_menus import proc_menu, program

ORDER = 120

# (그룹코드, 그룹명, 2단계 인증 필수, 함께 들 수 없는 그룹, 자동 구성원, 하는 일) — 3.5절. 넷 모두 시스템 그룹
GROUPS = [
    ("GENERAL", "일반", False, None, True, "기안, 결재, 조직도, 자기 문서함, 대시보드, 내 정보"),
    ("APPRADMIN", "결재관리자", True, "AUDIT", False,
     "양식관리, 직인관리, 결재선 규칙, 전결 규정, 다른 사람의 부재 설정, 결재 문서의 진행 조회, 멈춘 문서의 결재선 바꾸기, ERP 연동 문서 매핑"),
    ("SYSADMIN", "시스템관리자", True, "AUDIT", False,
     "사용자·권한, 코드·환경설정, 바로가기, 알림 설정, 연동 관리, 예약 작업. 결재 문서의 본문과 제목을 보지 못한다"),
    ("AUDIT", "보안감사", True, "SYSADMIN,APPRADMIN", False,
     "감사 기록, 열람 이력, 연동 기록, 첨부 열람 기록 조회. 읽기만"),
]

COLS = ["GENERAL", "APPRADMIN", "SYSADMIN", "AUDIT"]
# 8.1절 표 (— 는 빈칸). 묶음 코드 → 그룹별 값
MATRIX = {
    "SY-USER": ["", "", "RW", "R"],
    "SY-ORGFORM": ["", "RW", "r", "R"],
    "SY-ERPMAP": ["", "RW", "r", "R"],
    "SY-SLIPFLD": ["", "RW", "r", "R"],
    "SY-NOTICE": ["", "r", "RW", "R"],
    "SY-AUDIT": ["", "", "r", "R"],
    "SY-IF": ["", "", "RW", "R"],
    "SY-SYS": ["", "", "RW", "r"],
}

# 8.1절 화면 예외 중 01의 화면: (화면, 그룹, 값). `-`는 그 화면만 끈다
EXCEPTIONS_01 = [
    ("01-12", "SYSADMIN", "RW"),
    ("01-12", "APPRADMIN", "-"),
    ("01-25", "SYSADMIN", "RW"),
    ("01-18", "SYSADMIN", "RW"),
    ("01-24", "SYSADMIN", "r"),
]

# 8.2절 기능 권한 중 01의 것: (기능코드, 기능명, 화면, [부여 그룹], 담당 문서)
FUNCS_01 = [
    ("SY.USER.RESET", "로그인정보 초기화, 임시 비밀번호 발급, 설정 링크 보내기, 세션 끊기", "01-07", ["SYSADMIN"]),
    ("SY.AUTH.GRANT", "권한그룹 구성원·화면 권한·기능 권한 바꾸기", "01-08", ["SYSADMIN"]),  # 01-08, 01-09
    ("SY.GRADE.GRANT", "등급 자격 부여·회수", "01-10", ["SYSADMIN"]),
    ("SY.POLICY.EDIT", "로그인 정책·보관 기간 바꾸기", "01-11", ["SYSADMIN"]),  # 01-11, 01-25
    ("SY.JOB.RUN", "예약 작업 지금실행", "01-23", ["SYSADMIN"]),
    ("SY.AUDIT.EXPORT", "감사 기록·첨부 열람 기록 엑셀", "01-24", ["AUDIT"]),
    ("IF.KEY.MANAGE", "인증키 발급·재발급·입력·폐기", "01-19", ["SYSADMIN"]),
    ("IF.RESEND", "연동 재발송·보류·취소, 첨부 가져오기 다시", "01-21", ["SYSADMIN"]),  # 01-21, 01-18
]

LEVELS = {  # (읽고쓰기, 읽기, 엑셀, 출력)
    "RW": (True, True, True, True),
    "R": (False, True, True, False),
    "r": (False, True, False, False),
    "-": (False, False, False, False),
}


def group(s, group_cd: str) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()
    if g is None:
        raise LookupError(f"권한그룹 '{group_cd}'이 없습니다.")
    return g


@seed_helper
def add_group(s, group_cd: str, name: str, *, mfa_required: bool = False, exclusive_with: str | None = None,
              is_auto: bool = False, is_system: bool = False, sort_order: int | None = None,
              remark: str | None = None) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_cd == group_cd)).first()
    if g is None:
        g = SyUserGroup(group_cd=group_cd)
        s.add(g)
    _set(g, group_name=name, mfa_required=mfa_required, exclusive_with=exclusive_with, is_auto=is_auto,
         is_system=is_system, sort_order=sort_order or 0, remark=remark)
    s.flush()
    return g


def _bits(level: str) -> tuple[bool, bool, bool, bool]:
    try:
        return LEVELS[level]
    except KeyError:
        raise ValueError(f"권한 값은 RW·R·r·- 중 하나입니다: {level!r}") from None


@seed_helper
def grant(s, group_cd: str, proc_menu_ref: str, level: str) -> None:
    """그룹 × 묶음 권한. `level` `RW`·`R`·`r`, `-`나 빈 값이면 행을 지운다(부여 안 함)."""
    g = group(s, group_cd)
    m = proc_menu(s, proc_menu_ref)
    row = s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq))
    if not level or level == "-":
        if row is not None:
            s.delete(row)
            s.flush()
        return
    rw, rd, xl, pr = _bits(level)
    if row is None:
        row = SyGroupMenuAuth(group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq)
        s.add(row)
    _set(row, can_rw=rw, can_read=rd, can_excel=xl, can_print=pr)
    s.flush()


@seed_helper
def grant_except(s, program_id: str, level: str, *, group_cd: str | None = None, user_seq: int | None = None) -> None:
    """화면 예외(`sy_prog_except`). 그룹 예외는 `group_cd`, 사용자 예외는 `user_seq`(둘 중 하나).
    `level` `RW`·`R`·`r`·`-`(모두 끔). 빈 값이면 예외 행을 지운다(묶음 값으로 돌아감)."""
    if (group_cd is None) == (user_seq is None):
        raise ValueError("group_cd와 user_seq 중 하나만 줍니다.")
    p = program(s, program_id)
    gseq = group(s, group_cd).group_seq if group_cd else None
    q = select(SyProgExcept).where(SyProgExcept.program_seq == p.program_seq)
    q = q.where(SyProgExcept.group_seq == gseq) if gseq else q.where(SyProgExcept.user_seq == user_seq)
    row = s.scalars(q).first()
    if not level:
        if row is not None:
            s.delete(row)
            s.flush()
        return
    rw, rd, xl, pr = _bits(level)
    if row is None:
        row = SyProgExcept(program_seq=p.program_seq, group_seq=gseq, user_seq=user_seq)
        s.add(row)
    _set(row, can_rw=rw, can_read=rd, can_excel=xl, can_print=pr)
    s.flush()


@seed_helper
def add_func(s, func_cd: str, name: str, owner_doc: str, *, program_id: str | None = None, use_yn: bool = True,
             remark: str | None = None, only_if_missing: bool = False) -> SyFunc:
    """기능(8.2절). 버튼의 `Action(action_cd=기능코드)`가 이 행을 본다. `only_if_missing`이면 있는 행은 고치지 않는다."""
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    if f is None:
        f = SyFunc(func_cd=func_cd)
        s.add(f)
    elif only_if_missing:
        return f
    _set(f, func_name=name, owner_doc=owner_doc, program_seq=program(s, program_id).program_seq if program_id else None,
         use_yn=use_yn, remark=remark)
    s.flush()
    return f


@seed_helper
def grant_func(s, group_cd: str, func_cd: str) -> None:
    """그룹 × 기능 권한. 이미 있으면 그대로."""
    g = group(s, group_cd)
    f = s.scalars(select(SyFunc).where(SyFunc.func_cd == func_cd)).first()
    if f is None:
        raise LookupError(f"기능 '{func_cd}'이 없습니다(add_func 먼저).")
    if s.get(SyGroupFuncAuth, (g.group_seq, f.func_seq)) is None:
        s.add(SyGroupFuncAuth(group_seq=g.group_seq, func_seq=f.func_seq))
        s.flush()


def run(s):
    for i, (cd, name, mfa, excl, auto, remark) in enumerate(GROUPS, start=1):
        add_group(s, cd, name, mfa_required=mfa, exclusive_with=excl, is_auto=auto, is_system=True, sort_order=i,
                  remark=remark)
    for menu, levels in MATRIX.items():
        for g, lv in zip(COLS, levels):
            if lv:
                grant(s, g, menu, lv)
    for pid, g, lv in EXCEPTIONS_01:
        grant_except(s, pid, lv, group_cd=g)
    for cd, name, pid, groups in FUNCS_01:
        add_func(s, cd, name, "01", program_id=pid)
        for g in groups:
            grant_func(s, g, cd)
