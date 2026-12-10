"""04 이슈·리스크·댓글 테스트 도우미: 프로젝트·팀·작업·게이트를 직접 만들고, 알림을 읽는다."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.gr.models import GrGate
from pms.modules.pj.models import PjProject, PjTeam, PjTeamRole, WbStage, WbTask, WbTaskAssign
from pms.modules.sy.models import NtItem, NtRule

TODAY = date(2027, 1, 18)  # 시연 기준일 D (04 4.6절)
STAGES = {"착수": 1, "설계": 2, "조달": 3, "제작": 4, "검사·시험": 5, "출하·납품": 6}


def mkproj(s, no: str, *, pm: int | None = None, pmo: int | None = None, grade: str = "사내", name: str | None = None) -> PjProject:
    """프로젝트 한 줄. `pm`·`pmo`를 주면 팀 구성(역할 PM·PMO)에도 넣는다."""
    p = PjProject(pjt_guid=str(uuid.uuid4()), erp_pjt_no=no, pjt_name=name or f"시험 {no}", kind_cd=code("2003", "국내 수주", session=s),
                  mgmt_status_cd=code("2002", "진행", session=s), status_cd=code("2001", "시작전", session=s),
                  sec_grade_cd=code("1008", grade, session=s), data_origin_cd=code("1009", "자사", session=s), pm_user_seq=pm, pmo_user_seq=pmo)
    s.add(p)
    s.flush()
    if pm:
        join(s, p, pm, "PM")
    if pmo:
        join(s, p, pmo, "PMO")
    return p


def join(s, p: PjProject, user_seq: int, *roles: str) -> None:
    m = PjTeam(pjt_seq=p.pjt_seq, user_seq=user_seq, join_from=date(2026, 1, 1), source_cd="화면", is_active=True)
    s.add(m)
    s.flush()
    for r in roles:
        s.add(PjTeamRole(team_seq=m.team_seq, role_cd=code("1010", r, session=s)))
    s.flush()


def stage_seq(s, name: str) -> int:
    return s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == name))


def mktask(s, p: PjProject, name: str, *, stage: str | None = None, assignee: int | None = None, disp_id: int = 1, unit_seq: int | None = None) -> WbTask:
    t = WbTask(task_key=str(uuid.uuid4()), pjt_seq=p.pjt_seq, sort_no=disp_id, depth=2, disp_id=disp_id, task_name=name,
               task_type_cd=code("2004", "TASK", session=s), stage_seq=stage_seq(s, stage) if stage else None, unit_seq=unit_seq,
               plan_from=date(2027, 1, 4), plan_to=date(2027, 2, 4))
    s.add(t)
    s.flush()
    if assignee:
        s.add(WbTaskAssign(task_seq=t.task_seq, user_seq=assignee, unit_pct=100, is_main=True))
        s.flush()
    return t


def mkgates(s, p: PjProject, **status) -> dict[str, GrGate]:
    """GR1~GR6 게이트(이름 `착수`~`출하·납품` STAGE). `status`로 `GR1="통과"` 식으로 상태를 준다(기본 `대기`). 키는 `GR1`…"""
    out = {}
    for name, no in STAGES.items():
        g = GrGate(pjt_seq=p.pjt_seq, stage_seq=stage_seq(s, name), gate_no=no, gate_code=f"GR{no}", gate_name=f"{name} 점검",
                   status_cd=code("4001", status.get(f"GR{no}", "대기"), session=s), approver_user_seq=None)
        s.add(g)
        s.flush()
        out[g.gate_code] = g
    return out


def bump(db, model, pk, minutes: int = 5) -> None:
    """`updated_at`을 앞으로 민다(낙관적 잠금은 초 단위라 같은 초에 일어난 저장은 서로 다른 시각으로 보이지 않는다. 낡은 화면을 흉내 낼 때 쓴다).
    ORM으로 고치면 저장 훅이 `updated_at`을 지금으로 덮으므로 SQL로 직접 바꾼다."""
    from datetime import timedelta

    from sqlalchemy import inspect, update

    col = inspect(model).primary_key[0]
    with db() as s:
        cur = s.scalar(select(model.updated_at).where(col == pk)) or clock.now()
        s.execute(update(model).where(col == pk).values(updated_at=cur + timedelta(minutes=minutes)))


def items(s, rule_cd: str, pjt_seq: int | None = None) -> list[NtItem]:
    q = select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd).order_by(NtItem.item_seq)
    if pjt_seq is not None:
        q = q.where(NtItem.pjt_seq == pjt_seq)
    else:  # 시연 seed(HRS-260302-001)의 알림은 거른다
        from pms.modules.pj.models import PjProject

        q = q.where(NtItem.pjt_seq.not_in(select(PjProject.pjt_seq).where(PjProject.erp_pjt_no == "HRS-260302-001")) | NtItem.pjt_seq.is_(None))
    return list(s.scalars(q))


def recipients(s, rule_cd: str, pjt_seq: int | None = None) -> list[int]:
    return [i.recipient_seq for i in items(s, rule_cd, pjt_seq)]
