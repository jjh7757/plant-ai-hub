"""기본 사용자그룹(3.3절)과 그룹별권한·세부권한·예외(8.1절).

RW = 읽고쓰기·읽기·엑셀·출력, R = 읽기·엑셀. 금액은 이 모듈 화면에 해당 없음.
권한 화면과 사용자그룹등록은 Administrator 외에 열 수 없게 그룹 `관리자`에 모두 거짓인 예외를 둔다(8.1절 끝).
다른 모듈은 자기 seed에서 `grant(s, 그룹명, 프로세스메뉴ID, "RW"|"R")`로 더한다.
"""

from __future__ import annotations

from sqlalchemy import select

from ..models import (
    SyGroupDetailAuth, SyGroupMenuAuth, SyGroupProgExcept, SyProcMenu, SyProgram, SyUserGroup,
)

ORDER = 130

# (그룹명, 비고, 외부사원허용, 시스템)
GROUPS = [
    ("Administrator", "삭제·이름 변경 불가. 모든 권한", False, True),
    ("관리자", "운영 담당. 사용자·코드·연동 조회와 일부 설정", False, False),
    ("인사", "업무 그룹", False, False),
    ("회계", "업무 그룹", False, False),
    ("영업/수출", "업무 그룹", False, False),
    ("구매/수입", "업무 그룹", False, False),
    ("생산", "업무 그룹", False, False),
    ("품질", "업무 그룹", False, False),
    ("프로젝트", "PM팀, 설계", False, False),
    ("협력사", "소속 외 근로자. 생산 현장 조회 위주", True, False),
]

COLS = ["관리자", "인사", "회계", "영업/수출", "구매/수입", "생산", "품질", "프로젝트", "협력사"]
MATRIX = {
    "OPR-001": ["R", "", "", "", "", "", "", "", ""],
    "OPR-002": ["RW", "", "R", "", "", "", "", "", ""],
    "OPR-003": ["", "", "", "", "", "", "", "", ""],
    "OPR-010": ["RW", "R", "R", "", "", "", "", "", ""],
    "IFM-001": ["RW", "", "R", "", "", "", "", "", ""],
    "HRM-001": ["R", "RW", "", "", "", "", "", "", ""],
    "HRM-002": ["", "RW", "", "", "", "", "", "", ""],
    "BAS-001": ["R", "", "R", "R", "RW", "RW", "R", "RW", ""],
    "BAS-002": ["R", "", "RW", "RW", "RW", "R", "R", "R", ""],
    "LGS-001": ["R", "", "R", "", "R", "RW", "", "R", ""],
}

ADMIN_ONLY = ["FrmWSYUserGroup", "FrmWSYGroupMenuAuth", "FrmWSYGroupDetailAuth", "FrmWSYGroupProgExcept",
              "FrmWSYUserProgExcept", "FrmWSYCodeAuth", "FrmWSYCodeAuthGrant", "FrmWSYConfirmAuth",
              "FrmWSYActionAuth", "FrmWSYSpecialAuth"]


def group(s, name: str) -> SyUserGroup:
    return s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == name)).one()


def grant(s, group_name: str, proc_menu_id: str, level: str) -> None:
    """level: "RW" 또는 "R". 이미 있으면 덮어쓴다."""
    g = group(s, group_name)
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == proc_menu_id)).one()
    if s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq)) is None:
        s.add(SyGroupMenuAuth(group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq))
        s.flush()
    d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq)) or SyGroupDetailAuth(
        group_seq=g.group_seq, proc_menu_seq=m.proc_menu_seq)
    rw = level == "RW"
    d.can_rw, d.can_read, d.can_excel, d.can_print, d.can_amount = rw, True, True, rw, False
    s.add(d)


def group_except(s, group_name: str, program_id: str, rw: bool, read: bool, excel: bool, prt: bool) -> None:
    g = group(s, group_name)
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).one()
    s.add(SyGroupProgExcept(group_seq=g.group_seq, program_seq=p.program_seq, can_rw=rw, can_read=read,
                            can_excel=excel, can_print=prt, can_amount=False))


def run(s):
    for i, (name, remark, ext, system) in enumerate(GROUPS, start=1):
        s.add(SyUserGroup(group_name=name, remark=remark, allow_ext=ext, is_system=system, sort_order=i))
    s.flush()
    for menu_id, levels in MATRIX.items():
        for gname, lv in zip(COLS, levels):
            if lv:
                grant(s, gname, menu_id, lv)
    group_except(s, "관리자", "FrmWSYUserPw", True, True, True, True)
    for pid in ADMIN_ONLY:
        group_except(s, "관리자", pid, False, False, False, False)
