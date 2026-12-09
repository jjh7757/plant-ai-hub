"""프로젝트 접근 판정과 역할 × 기능 (01 7.1절 3, 7.2절, 7.3절, 8.2~8.5절). 프로젝트·팀 행은 02 모델로 직접 만든다."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code

from pms.modules.pj.models import PjProject, PjTeam, PjTeamRole
from pms.modules.sy.access import ROLE_ACTIONS, can, in_group, project_access, user_scope, visible_projects
from pms.modules.sy.models import SyDept

from ..pj.pjkit import project

ROLES = ["PM", "PL", "팀원", "PMO", "조회", "협력업체"]


def mk_project(s, no: str, grade: str = "사내", resp_dept: int | None = None) -> int:
    return project(s, no, sec_grade_cd=code("1008", grade, session=s), resp_dept_seq=resp_dept).pjt_seq


def mk_team(s, pjt: int, user: int, *roles: str, active: bool = True) -> None:
    t = PjTeam(pjt_seq=pjt, user_seq=user, is_active=active)
    s.add(t)
    s.flush()
    for r in roles:
        s.add(PjTeamRole(team_seq=t.team_seq, role_cd=code("1010", r, session=s)))
    s.flush()


def set_parent(s, child: int, parent: int) -> None:
    s.get(SyDept, child).up_dept_seq = parent
    s.flush()


# ---------------------------------------------------------------- 7.2절 표 한 줄씩


def test_row1_participant_sees_any_grade_with_roles(db, make_user):  # 01 7.2 표 1
    u = make_user("ax1", ["GENERAL"])
    with db() as s:
        a, b = mk_project(s, "AX-1"), mk_project(s, "AX-2", "통제기술")
        mk_team(s, a, u, "팀원", "PL")
        mk_team(s, b, u, "PM")
        ra, rb = project_access(s, u, a), project_access(s, u, b)
    assert ra["visible"] and ra["reason"] == "참여" and set(ra["roles"]) == {"팀원", "PL"}
    assert rb["visible"] and rb["roles"] == ["PM"]  # 통제기술도 팀 구성원이면 본다


def test_inactive_team_member_is_not_a_participant(db, make_user):  # 01 7.2 표 1 (is_active = 1만)
    u = make_user("ax2", ["GENERAL"])
    with db() as s:
        p = mk_project(s, "AX-3")
        mk_team(s, p, u, "팀원", active=False)
        assert project_access(s, u, p)["visible"] is False


def test_row2_controlled_grade_blocks_even_full_scope(db, make_user):  # 01 7.2 표 2
    boss = make_user("ax3", ["EXEC"])
    pmo = make_user("ax4", ["PMO"])
    with db() as s:
        secret = mk_project(s, "AX-4", "통제기술")
        normal = mk_project(s, "AX-5", "대외비")
        assert project_access(s, boss, secret)["visible"] is False
        assert project_access(s, pmo, secret)["visible"] is False
        assert project_access(s, boss, normal) == {"visible": True, "roles": [], "reason": "전사 범위"}


def test_row3_partner_sees_participation_only(db, make_user):  # 01 7.2 표 3, 8.4·8.5절
    partner = make_user("ax5", ["PARTNER", "EXEC"], kind="협력업체")  # 전사 범위 그룹이 붙어도 협력업체는 참여만
    with db() as s:
        a, b = mk_project(s, "AX-6"), mk_project(s, "AX-7")
        mk_team(s, a, partner, "협력업체")
        assert project_access(s, partner, a)["visible"] is True
        acc = project_access(s, partner, b)
        assert acc["visible"] is False and acc["roles"] == []


def test_row4_full_scope(db, make_user):  # 01 7.2 표 4
    u = make_user("ax6", ["PMO"])
    with db() as s:
        p = mk_project(s, "AX-8", "공개")
        assert project_access(s, u, p) == {"visible": True, "roles": [], "reason": "전사 범위"}


def test_row5_department_scope_by_resp_dept_or_member_dept(db, make_user, make_dept):  # 01 7.2 표 5, 7.3절
    top, child, other = make_dept("AXD1"), make_dept("AXD2"), make_dept("AXD3")
    with db() as s:
        set_parent(s, child, top)
    boss = make_user("ax7", ["GENERAL"], duty="팀장", dept_seq=top)  # 직책이 부서 범위를 준다
    member = make_user("ax8", ["GENERAL"], dept_seq=child)
    stranger = make_user("ax9", ["GENERAL"], dept_seq=other)
    with db() as s:
        by_resp = mk_project(s, "AX-9", resp_dept=child)  # 책임부서가 내 부서 트리 안
        by_member = mk_project(s, "AX-10", resp_dept=other)  # 팀원의 현재 부서가 내 부서 트리 안
        mk_team(s, by_member, member, "팀원")
        outside = mk_project(s, "AX-11", resp_dept=other)
        mk_team(s, outside, stranger, "팀원")
        assert project_access(s, boss, by_resp) == {"visible": True, "roles": [], "reason": "부서 범위"}
        assert project_access(s, boss, by_member)["reason"] == "부서 범위"
        assert project_access(s, boss, outside)["visible"] is False
        # 부서 범위는 통제기술을 열지 못한다
        secret = mk_project(s, "AX-12", "통제기술", resp_dept=child)
        assert project_access(s, boss, secret)["visible"] is False


def test_department_scope_includes_successor_closed_dept(db, make_user, make_dept):  # 01 7.3 후속 부서
    new, old = make_dept("AXD4"), make_dept("AXD5")
    with db() as s:
        d = s.get(SyDept, old)
        d.use_yn, d.succ_dept_seq = False, new
    boss = make_user("ax10", ["GENERAL"], duty="공장장", dept_seq=new)
    with db() as s:
        p = mk_project(s, "AX-13", resp_dept=old)  # 통합된 옛 부서의 프로젝트를 새 부서장이 본다
        assert project_access(s, boss, p)["reason"] == "부서 범위"


def test_row6_nothing_and_sysadmin_needs_scope(db, make_user):  # 01 7.2 표 6 + "시스템 관리자도 범위가 없으면 못 본다"
    admin = make_user("ax11", ["SYSADMIN"])
    plain = make_user("ax12", ["GENERAL"])
    with db() as s:
        p = mk_project(s, "AX-14")
        assert project_access(s, admin, p)["visible"] is False
        assert project_access(s, plain, p)["visible"] is False
        mk_team(s, p, admin, "조회")
        assert project_access(s, admin, p)["visible"] is True  # 참여한 프로젝트는 본다


def test_missing_project_or_user_is_denied(db, make_user):
    u = make_user("ax13", ["GENERAL"])
    with db() as s:
        assert project_access(s, u, 999999)["visible"] is False
        p = mk_project(s, "AX-15")
        assert project_access(s, 999999, p)["visible"] is False


# ---------------------------------------------------------------- 7.1절 3 조회범위


@pytest.mark.parametrize("uid,groups,duty,expect", [
    ("sc1", ["GENERAL"], None, "참여 프로젝트"),
    ("sc2", ["GENERAL", "PM"], None, "참여 프로젝트"),
    ("sc3", ["GENERAL", "PMO"], None, "전사"),  # 그룹들 중 가장 넓은 것
    ("sc4", ["GENERAL"], "팀장", "부서"),  # 직책에서 오는 부서
    ("sc5", ["GENERAL"], "본부장", "부서"),
    ("sc6", ["EXEC"], "팀장", "전사"),  # 직책의 부서보다 그룹의 전사가 넓다
    ("sc7", ["GENERAL"], "사원", "참여 프로젝트"),  # 목록에 없는 직책
    ("sc8", [], None, "참여 프로젝트"),
])
def test_user_scope_widest_of_groups_and_duty(db, make_user, uid, groups, duty, expect):  # 01 7.1 3
    u = make_user(uid, groups, duty=duty)
    from plant_common.codes import code_name

    with db() as s:
        assert code_name(user_scope(s, u)) == expect


def test_inactive_group_does_not_count(db, make_user):
    from pms.modules.sy.models import SyRoleGroup

    u = make_user("ax14", ["PMO"])
    with db() as s:
        s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == "PMO")).one().use_yn = False
    with db() as s:
        from plant_common.codes import code_name

        assert code_name(user_scope(s, u)) == "참여 프로젝트"
        assert in_group(s, u, "PMO") is False


# ---------------------------------------------------------------- 8.3절 표

MATRIX = """
PJ_VIEW ○ ○ ○ ○ ○ △ ○
PJ_EDIT ○ — — ○ — — —
PJ_TEAM ○ — — ○ — — —
WB_EDIT ○ △ — — — — —
WB_BASELINE ○ — — — — — —
WK_ACTUAL ○ △ △ △ — △ —
WK_APPROVE ○ △ △ △ — — —
WK_OVERRUN △ △ △ — — △ —
WK_OVERRUN_OK ○ — — — — — —
WK_CATCHUP ○ — — — — — —
WK_CATCHUP_OK — — — ○ — — —
WK_DELAY_VIEW ○ ○ ○ ○ ○ — ○
GR_REQUEST ○ — — — — — —
GR_CHECK ○ △ △ ○ — — —
GR_APPROVE — — — △ — — —
IS_CREATE ○ ○ ○ ○ — △ —
IS_ACT ○ △ △ △ — △ —
RK_EDIT ○ ○ ○ ○ — — —
DV_UPLOAD ○ ○ △ — — △ —
DV_OPEN ○ ○ ○ ○ ○ △ —
IS_VIEW ○ ○ ○ ○ ○ — ○
MF_VIEW ○ ○ ○ ○ ○ — ○
MF_EDIT ○ ○ — — — — —
MF_LINK ○ ○ △ — — — —
CT_VIEW ○ — — ○ — — △
XL_DOWN ○ ○ ○ ○ ○ △ ○
"""


def test_role_actions_constant_matches_design_table():  # 01 8.3 표 전체 (○·△ = 포함, — = 제외)
    lines = [ln.split() for ln in MATRIX.strip().splitlines()]
    assert {ln[0] for ln in lines} == set(ROLE_ACTIONS)
    for action, *cells in lines:
        for col, cell in zip(ROLES + ["범위조회"], cells):
            assert (col in ROLE_ACTIONS[action]) == (cell != "—"), (action, col)


def _roles_world(db, make_user):
    users = {r: make_user(f"r{i}x", ["GENERAL"], kind="협력업체" if r == "협력업체" else "내부") for i, r in enumerate(ROLES)}
    with db() as s:
        p = mk_project(s, "RB-1")
        for r, u in users.items():
            mk_team(s, p, u, r)
    return users, p


@pytest.mark.parametrize("role,action,expect", [
    ("PM", "PJ_EDIT", True), ("PM", "GR_APPROVE", False), ("PM", "WK_OVERRUN_OK", True),
    ("PL", "PJ_EDIT", False), ("PL", "WB_EDIT", True), ("PL", "GR_REQUEST", False),
    ("팀원", "WK_ACTUAL", True), ("팀원", "WB_BASELINE", False), ("팀원", "DV_OPEN", True),
    ("PMO", "GR_APPROVE", True), ("PMO", "WK_CATCHUP_OK", True), ("PMO", "WK_CATCHUP", False), ("PMO", "CT_VIEW", True),
    ("조회", "PJ_VIEW", True), ("조회", "WK_ACTUAL", False), ("조회", "DV_OPEN", True),
    ("협력업체", "WK_ACTUAL", True), ("협력업체", "IS_VIEW", False), ("협력업체", "CT_VIEW", False),
])
def test_can_representative_actions_per_role(db, make_user, role, action, expect):  # 01 8.3
    users, p = _roles_world(db, make_user)
    with db() as s:
        assert can(s, users[role], p, action) is expect


def test_can_multiple_roles_are_a_union(db, make_user):  # 01 8.2 "역할 합집합"
    u = make_user("ax15", ["GENERAL"])
    with db() as s:
        p = mk_project(s, "AX-16")
        mk_team(s, p, u, "팀원", "PL")
        assert can(s, u, p, "WB_EDIT") and can(s, u, p, "WK_ACTUAL") and not can(s, u, p, "PJ_EDIT")


def test_can_scope_reader_column(db, make_user, make_dept):  # 01 8.3 "범위 조회" 열
    boss = make_user("ax16", ["EXEC"])  # 전사 범위로 들어온 사람
    dept = make_dept("AXD6")
    head = make_user("ax17", ["GENERAL"], duty="팀장", dept_seq=dept)  # 부서 범위로 들어온 사람
    with db() as s:
        p = mk_project(s, "AX-17", resp_dept=dept)
        for who in (boss, head):
            assert can(s, who, p, "PJ_VIEW") and can(s, who, p, "IS_VIEW") and can(s, who, p, "MF_VIEW")
            assert can(s, who, p, "WK_DELAY_VIEW")
            assert not can(s, who, p, "DV_OPEN")  # 산출물 파일은 못 연다(7.2절)
            assert not can(s, who, p, "WK_ACTUAL") and not can(s, who, p, "PJ_EDIT")
        assert can(s, boss, p, "CT_VIEW") is True  # 비용 현황은 전사 범위만
        assert can(s, head, p, "CT_VIEW") is False


def test_can_is_false_when_project_not_visible_and_unknown_action_raises(db, make_user):
    u = make_user("ax18", ["GENERAL"])
    with db() as s:
        p = mk_project(s, "AX-18")
        assert can(s, u, p, "PJ_VIEW") is False
        with pytest.raises(ValueError):
            can(s, u, p, "NO_SUCH_ACTION")


# ---------------------------------------------------------------- visible_projects == project_access


def test_visible_projects_matches_project_access_for_everyone(db, make_user, make_dept):  # 01 7.2 "같은 답"
    top, child, other = make_dept("VPD1"), make_dept("VPD2"), make_dept("VPD3")
    with db() as s:
        set_parent(s, child, top)
    users = {
        "plain": make_user("vp1", ["GENERAL"], dept_seq=other),
        "exec": make_user("vp2", ["EXEC"], dept_seq=other),
        "pmo": make_user("vp3", ["PMO", "GENERAL"]),
        "boss": make_user("vp4", ["GENERAL"], duty="팀장", dept_seq=top),
        "boss_exec": make_user("vp5", ["EXEC"], duty="팀장", dept_seq=top),
        "sysadmin": make_user("vp6", ["SYSADMIN"]),
        "partner": make_user("vp7", ["PARTNER", "EXEC"], kind="협력업체"),
        "member": make_user("vp8", ["GENERAL"], dept_seq=child),
        "nodept_boss": make_user("vp9", ["GENERAL"], duty="대표"),
    }
    with db() as s:
        projects = []
        for i, grade in enumerate(["공개", "사내", "대외비", "통제기술"]):
            for dept in (None, child, other):
                projects.append(mk_project(s, f"VP-{i}-{dept}", grade, resp_dept=dept))
        mk_team(s, projects[0], users["plain"], "팀원")
        mk_team(s, projects[3], users["plain"], "PM")  # 통제기술 참여
        mk_team(s, projects[4], users["member"], "팀원")
        mk_team(s, projects[2], users["partner"], "협력업체")
        mk_team(s, projects[1], users["sysadmin"], "조회")
        mk_team(s, projects[9], users["member"], "PL")  # 통제기술(other) 참여
        mk_team(s, projects[6], users["pmo"], "PMO", active=False)  # 비활성 팀원
    with db() as s:
        everyone = {**users, "ghost": 99999999}
        for name, uid in everyone.items():
            expected = {p for p in projects if project_access(s, uid, p)["visible"]}
            got = set(s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_seq.in_(projects),
                                                                  PjProject.pjt_seq.in_(visible_projects(s, uid)))))
            assert got == expected, name
        # 조건식이 서브쿼리라 다른 테이블의 pjt_seq 칸에도 걸린다
        got_team = set(s.scalars(select(PjTeam.pjt_seq).where(PjTeam.pjt_seq.in_(visible_projects(s, users["plain"])))))
        assert projects[0] in got_team and projects[3] in got_team


def test_can_union_of_role_and_scope(db, make_user):
    """# 01 8.2·8.3: 판정은 합집합. 전사 범위인 사람이 `조회` 역할로 참여해도 범위 조회 열의 권한(CT_VIEW 전사 범위만)을 잃지 않는다."""
    from pms.modules.pj.models import PjTeam, PjTeamRole

    exec_seq = make_user("ACUNION1", ["EXEC", "GENERAL"])
    plain_seq = make_user("ACUNION2", ["GENERAL"])
    with db() as s:
        pjt = mk_project(s, "T-ACC-UNION")
        for uid in (exec_seq, plain_seq):
            t = PjTeam(pjt_seq=pjt, user_seq=uid, is_active=True, source_cd="화면")
            s.add(t)
            s.flush()
            s.add(PjTeamRole(team_seq=t.team_seq, role_cd=code("1010", "조회", session=s)))
        s.flush()
        assert can(s, exec_seq, pjt, "CT_VIEW") is True      # 전사 범위로는 볼 수 있다
        assert can(s, plain_seq, pjt, "CT_VIEW") is False    # 조회 역할만으로는 못 본다
        assert can(s, exec_seq, pjt, "WB_EDIT") is False     # 범위 조회 열에 없는 동작은 그대로 막힌다
        s.rollback()
