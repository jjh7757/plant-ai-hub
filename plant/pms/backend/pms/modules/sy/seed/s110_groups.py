"""기본 권한그룹 7개 (PMS 01 3.3절). 시스템 그룹은 지우거나 그룹코드를 바꿀 수 없다(5.6절 규칙 1)."""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import SyRoleGroup

ORDER = 110

# (그룹코드, 그룹명, 조회범위, 대외비 엑셀, 협력업체 허용, 비고)
GROUPS = [
    ("SYSADMIN", "시스템 관리자", "참여 프로젝트", False, False, "설정 메뉴 전체. 업무 데이터는 참여한 프로젝트만 본다"),
    ("EXEC", "임원", "전사", True, False, "CEO·임원. 전체 현황"),
    ("PMO", "PMO", "전사", True, False, "전사 프로젝트 현황·이슈, 게이트 심사, 표준 STAGE·WBS 템플릿 관리"),
    ("PM", "PM", "참여 프로젝트", False, False, "PM·PL을 맡는 사람. 비용 관리·리포트 메뉴"),
    ("GENERAL", "일반", "참여 프로젝트", False, False, "모든 내부 사용자의 기본 그룹"),
    ("PARTNER", "협력업체", "참여 프로젝트", False, True, "소속 외 근로자(사내 협력사, 검사 용역 등)"),
    ("AUDIT", "보안감사", "참여 프로젝트", False, False, "감사 기록과 사용자별 권한 조회만. 시스템 관리자의 활동을 따로 본다"),
]


def add_group(s, group_cd: str, name: str, scope: str, *, secret_excel: bool = False, partner_allowed: bool = False,
              remark: str | None = None, is_system: bool = False, sort_no: int | None = None) -> SyRoleGroup:
    """권한그룹 하나를 넣는다(멱등: 같은 그룹코드가 있으면 그것을 돌려준다)."""
    row = s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == group_cd)).first()
    if row is not None:
        return row
    if sort_no is None:
        sort_no = len(s.scalars(select(SyRoleGroup.group_seq)).all()) + 1
    row = SyRoleGroup(group_cd=group_cd, group_name=name, scope_cd=code("1011", scope, session=s),
                      secret_excel_yn=secret_excel, partner_allowed_yn=partner_allowed, is_system=is_system, use_yn=True,
                      sort_no=sort_no, remark=remark)
    s.add(row)
    s.flush()
    return row


def group(s, group_cd: str) -> SyRoleGroup:
    return s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == group_cd)).one()


def run(s):
    for i, (cd, name, scope, xl, partner, remark) in enumerate(GROUPS, start=1):
        add_group(s, cd, name, scope, secret_excel=xl, partner_allowed=partner, remark=remark, is_system=True, sort_no=i)
