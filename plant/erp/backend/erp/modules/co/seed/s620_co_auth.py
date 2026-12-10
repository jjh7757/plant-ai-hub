"""원가 사용자그룹과 권한 (ERP 06 8절).

- 06 8절의 그룹 `원가`·`경영진`은 01의 기본 사용자그룹(3.3절)에 없어 여기서 더한다. 이미 있으면(05가 `경영진`을 먼저 만들었으면) 쓴다.
  `프로젝트 PM`은 새 그룹이 아니라 01의 `프로젝트`(PM팀, 설계) 그룹으로 읽었다.
- 권한 값은 프로세스 메뉴 단위(읽고쓰기 `RW` = 읽고쓰기·읽기·엑셀·출력, 읽기 `R` = 읽기·엑셀)다.
- `프로젝트` 그룹은 `[PJT원가/수익성] 제조원가` 메뉴를 읽기로 받되 프로젝트별원가조회·프로젝트재공현황·프로젝트매출원가조회 밖의
  화면은 프로그램별 예외로 막는다("프로젝트 PM(… 읽기)").
- 원가 화면은 금액이 본문이라 권한을 준 그룹에는 세부권한 `금액`도 켠다(8절: 금액 열은 그룹별세부권한의 금액 권한이 있어야 보인다. 켤지는 설계서에 없어 정했다).
- Action권한(8절): ERP 01 seed가 `CO.CLOSE.RUN`·`CO.CLOSE.CANCEL`에 `회계` 그룹을 미리 줬다. 8절은 "원가 책임자에게만"이라
  적었으므로 01 seed 파일은 고치지 않고, 이 seed가 `원가` 그룹을 더한 뒤 `회계` 그룹의 두 권한을 거둔다.
- `[PJT] 실행예산/ISSUE`는 02 소유 메뉴다. 02가 이미 준 권한을 낮추지 않게 이 메뉴는 없는 행만 더한다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from ...sy.models import SyAction, SyActionAuth, SyGroupDetailAuth, SyGroupMenuAuth, SyProcMenu, SyUserGroup
from ...sy.seed.s130_groups import group, group_except, grant
from ...sy.seed.s160_actions import link_action_program
from .s610_co_menus import PROGRAMS, SHARED_BUDGET_MENU

ORDER = 620

NEW_GROUPS = [("원가", "원가 담당. 원가 설정·결산·마감"), ("경영진", "경영 현황 조회")]

# 프로세스 메뉴ID → [(그룹, 수준)]. 수준 RW = 읽고쓰기, R = 읽기
MATRIX = {
    "COS-001": [("원가", "RW"), ("회계", "R")],
    "COS-002": [("원가", "RW"), ("회계", "R"), ("프로젝트", "R")],
    "COS-003": [("원가", "RW")],
    "COS-004": [("원가", "RW")],
    "COS-005": [("경영진", "R"), ("원가", "R")],
}
SHARED_BUDGET_GRANTS = [("프로젝트", "R"), ("원가", "R")]

# `프로젝트` 그룹이 읽을 수 있는 [PJT원가/수익성] 제조원가의 화면
PM_READABLE = {"FrmWCOPjtCostList", "FrmWCOPjtWipList", "FrmWCOPjtCogsList"}

CLOSE_ONLY_COST = ("CO.CLOSE.RUN", "CO.CLOSE.CANCEL")

ACTION_PROGRAMS = {
    "CO.CLOSE.RUN": "FrmWCOPjtClose",
    "CO.CLOSE.CANCEL": "FrmWCOPjtClose",
    "CO.MONTHCLOSE": "FrmWCOCostClose",
}


def ensure_group(s, name: str, remark: str) -> SyUserGroup:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == name)).first()
    if g is None:
        order = int(s.scalar(select(func.max(SyUserGroup.sort_order))) or 0) + 1
        g = SyUserGroup(group_name=name, remark=remark, allow_ext=False, is_system=False, sort_order=order)
        s.add(g)
        s.flush()
    return g


def _amount_on(s, group_name: str, proc_menu_id: str) -> None:
    g = group(s, group_name)
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == proc_menu_id)).one()
    d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq))
    d.can_amount = True


def grant_if_absent(s, group_name: str, menu: SyProcMenu, level: str) -> None:
    """02가 먼저 준 권한 행이 있으면 그 수준은 그대로 두고(낮추지 않는다), 없으면 `level`로 준다. 금액 권한은 어느 쪽이든 켠다:
    이 메뉴의 프로젝트예산대비실적현황(5.26)은 금액이 본문이라 금액 권한이 없으면 PM·원가 담당에게도 모든 금액 열이 가려진다(8절)."""
    g = group(s, group_name)
    if s.get(SyGroupMenuAuth, (g.group_seq, menu.proc_menu_seq)) is None:
        grant(s, group_name, menu.proc_menu_id, level)
    s.flush()
    d = s.get(SyGroupDetailAuth, (g.group_seq, menu.proc_menu_seq))
    if d is not None:
        d.can_amount = True


def run(s):
    for name, remark in NEW_GROUPS:
        ensure_group(s, name, remark)
    for menu_id, rows in MATRIX.items():
        for gname, level in rows:
            grant(s, gname, menu_id, level)
            s.flush()
            _amount_on(s, gname, menu_id)
    # 프로젝트(PM)는 세 화면만 읽는다
    pjt_programs = [pid for key, _name, pid, *_ in PROGRAMS if key == "COS-002"]
    for pid in pjt_programs:
        if pid not in PM_READABLE:
            group_except(s, "프로젝트", pid, False, False, False, False)
    shared = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_name == SHARED_BUDGET_MENU)).one()
    for gname, level in SHARED_BUDGET_GRANTS:
        grant_if_absent(s, gname, shared, level)
    # Action: 화면을 잇고 원가 그룹을 더한다
    wonga = group(s, "원가")
    for action_cd, program_id in ACTION_PROGRAMS.items():
        link_action_program(s, action_cd, program_id)
        a = s.scalars(select(SyAction).where(SyAction.action_cd == action_cd)).one()
        if s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq,
                                                SyActionAuth.group_seq == wonga.group_seq)).first() is None:
            serl = int(s.scalar(select(func.max(SyActionAuth.auth_serl)).where(SyActionAuth.action_seq == a.action_seq)) or 0) + 1
            s.add(SyActionAuth(action_seq=a.action_seq, auth_serl=serl, group_seq=wonga.group_seq))
    # 결산처리·결산처리취소는 원가 책임자에게만(8절). 01 seed가 미리 준 회계 그룹의 권한을 거둔다
    acct = group(s, "회계")
    for action_cd in CLOSE_ONLY_COST:
        a = s.scalars(select(SyAction).where(SyAction.action_cd == action_cd)).one()
        for auth in s.scalars(select(SyActionAuth).where(SyActionAuth.action_seq == a.action_seq, SyActionAuth.group_seq == acct.group_seq)):
            s.delete(auth)
    s.flush()
