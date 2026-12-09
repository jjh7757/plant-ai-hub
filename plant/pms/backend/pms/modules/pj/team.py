"""팀 구성 도우미 (PMS 02 02-05 규칙, 6.2절 `pj_team`·`pj_team_role`·`pj_pl_scope`).

ERP 수신(`erp_sync.py`)과 화면 02-04(PMO 지정)·02-05(팀 구성)가 같이 쓴다. 모두 부른 쪽 트랜잭션 안에서 돌고 커밋하지 않는다.

- 역할은 01의 코드 1010(PM, PL, 팀원, PMO, 조회, 협력업체)이고, 여기서는 **이름**으로 다룬다.
- PM 역할은 `pj_project.pm_user_seq`, PMO 역할은 `pmo_user_seq`와 늘 맞춘다(6.2절 `pj_team_role`).
- 한 사람은 한 프로젝트에 팀 행 하나(`pj_team`)이고 역할은 여러 개를 가질 수 있다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from .models import PjPlScope, PjTeam, PjTeamRole, WbTask, WbTaskAssign

ROLE_ORDER = ["PM", "PL", "팀원", "PMO", "조회", "협력업체"]


def role_cd(s: Session, name: str) -> str:
    return code("1010", name, session=s)


def member_of(s: Session, pjt_seq: int, user_seq: int) -> PjTeam | None:
    return s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.user_seq == user_seq)).first()


def roles_of(s: Session, team_seq: int) -> list[str]:
    """역할 이름 목록(코드 1010의 순서)."""
    names = [code_name(r, session=s) for r in s.scalars(select(PjTeamRole.role_cd).where(PjTeamRole.team_seq == team_seq))]
    return sorted(names, key=lambda n: ROLE_ORDER.index(n) if n in ROLE_ORDER else len(ROLE_ORDER))


def ensure_member(s: Session, pjt_seq: int, user_seq: int, source: str) -> PjTeam:
    """팀 행을 찾고 없으면 만든다. 참여가 끝났거나 비활성인 행은 다시 연다(참여 종료일을 비운다)."""
    m = member_of(s, pjt_seq, user_seq)
    if m is None:
        m = PjTeam(pjt_seq=pjt_seq, user_seq=user_seq, join_from=clock.today(), source_cd=source, is_active=True)
        s.add(m)
        s.flush()
        return m
    if m.join_to is not None and m.join_to < clock.today():
        m.join_to = None
    m.is_active = True
    return m


def add_role(s: Session, team: PjTeam, name: str) -> bool:
    """역할을 더한다. 이미 있으면 False."""
    cd = role_cd(s, name)
    if s.get(PjTeamRole, (team.team_seq, cd)) is not None:
        return False
    s.add(PjTeamRole(team_seq=team.team_seq, role_cd=cd))
    s.flush()
    return True


def drop_role(s: Session, team: PjTeam, name: str) -> bool:
    """역할을 뺀다. 없으면 False. 역할 PL이 빠지면 그 사람의 맡긴 범위도 지운다(6.2절 `pj_pl_scope`)."""
    cd = role_cd(s, name)
    row = s.get(PjTeamRole, (team.team_seq, cd))
    if row is None:
        return False
    s.delete(row)
    if name == "PL":
        for sc in s.scalars(select(PjPlScope).where(PjPlScope.team_seq == team.team_seq)):
            s.delete(sc)
    s.flush()
    return True


def unfinished_assignments(s: Session, pjt_seq: int, user_seq: int) -> int:
    """그 사람이 배정된, 끝나지 않은 말단 작업 수(02-05 규칙 4). 완료 = 실적완료가 있거나 완료율 100."""
    n = 0
    for t in s.scalars(select(WbTask).join(WbTaskAssign, WbTaskAssign.task_seq == WbTask.task_seq)
                       .where(WbTask.pjt_seq == pjt_seq, WbTaskAssign.user_seq == user_seq)):
        if t.act_to is None and not (t.done_rate is not None and t.done_rate >= 100):
            n += 1
    return n


def drop_member_if_empty(s: Session, team: PjTeam) -> bool:
    """역할이 하나도 남지 않은 팀 행을 지운다. 배정된 작업이 있으면 지우지 않고 `팀원`을 붙인다. 지웠으면 True."""
    if roles_of(s, team.team_seq):
        return False
    if s.scalars(select(WbTaskAssign.task_seq).join(WbTask, WbTask.task_seq == WbTaskAssign.task_seq)
                 .where(WbTask.pjt_seq == team.pjt_seq, WbTaskAssign.user_seq == team.user_seq)).first() is not None:
        add_role(s, team, "팀원")
        return False
    s.delete(team)
    s.flush()
    return True


def is_active_on(join_to: date | None, today: date | None = None) -> bool:
    return join_to is None or join_to >= (today or clock.today())
