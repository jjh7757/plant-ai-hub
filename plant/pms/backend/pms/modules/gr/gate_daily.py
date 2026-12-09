"""04 매일 배치(`gr.daily`, 설계서 7.14절)의 게이트 몫: 게이트 지연 판정과 이슈(7.4절), 조건 기한경과 판정과 이슈(7.3절).

심사 임박·알림 대상 추출은 `gate_extractors.py`가 날짜로 계산한다(저장하는 값이 없다). 커밋하지 않는다(부른 쪽이 프로젝트마다 트랜잭션을 연다).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Invalid

from ..sy.services import config, system_user
from . import gate as G
from . import issue as iss
from . import qutil as q
from .models import GrCondition, GrGate


def delay_info(s: Session, g: GrGate, today: date) -> tuple[date | None, int]:
    """`(계획일, 지연 일수)`. 지연 = 오늘 > 계획완료일이고 상태가 대기·진행·반려(7.4절). 지연이 아니면 일수 0."""
    plan = G.plan_to_of(s, g)
    if plan is None or g.is_void or g.status_cd not in G.live_cds(s):
        return plan, 0
    return plan, max(0, (today - plan).days)


def run_gate_delay(s: Session, today: date, pjt_seq: int) -> dict[str, int]:
    """게이트 지연 이슈 생성·갱신·종료. 처음 지연이 판정되면 만들고, 이후 매일 같은 원천으로 불러 지연일수·심각도만 갱신한다.
    지연이 풀리면(끝남·무효·계획일이 뒤로 밀림) 종료 처리한다."""
    out = {"delayed": 0, "closed": 0}
    p = q.project(s, pjt_seq)
    auto = config("gr.delay_issue_auto", True, session=s)
    sysu = system_user("시스템", session=s)
    for g in G.gates_of(s, pjt_seq, with_void=True):
        plan, days = delay_info(s, g, today)
        if days > 0:
            out["delayed"] += 1
            if not auto:
                continue
            label = q.gate_label(g)
            r = iss.create(s, pjt_seq=pjt_seq, title=f"{label} 심사 지연 (계획 {plan.isoformat()})", type_cd="일정 지연", severity_cd="중요",
                           content=f"{label}의 계획일 {plan.isoformat()}이(가) 지났습니다.", task_seq=g.gate_task_seq, raised_by=sysu,
                           action_user_seq=p.pm_user_seq, want_date=today + timedelta(days=7), src_cd="GR_DELAY", src_key=str(g.gate_seq),
                           delay_days=days, is_gr_blocker=False)
            if g.delay_issue_seq != r["issue_seq"]:
                g.delay_issue_seq = r["issue_seq"]
        elif g.delay_issue_seq is not None:
            if iss.close(s, src_cd="GR_DELAY", src_key=str(g.gate_seq), reason="게이트 지연이 풀렸습니다."):
                out["closed"] += 1
    s.flush()
    return out


def run_cond_overdue(s: Session, today: date, pjt_seq: int) -> int:
    """미이행·이행보고이고 기한이 지난 조건을 `기한경과`로 바꾸고 이슈를 만든다(GR 블로커, 대상 = 다음 게이트, 7.3절)."""
    n = 0
    sysu = system_user("시스템", session=s)
    live = (code("4006", "미이행", session=s), code("4006", "이행보고", session=s))
    gates = {g.gate_seq: g for g in G.gates_of(s, pjt_seq) if g.status_cd == G.st(s, "조건부통과")}
    if not gates:
        return 0
    for c in s.scalars(select(GrCondition).where(GrCondition.gate_seq.in_(list(gates)), GrCondition.status_cd.in_(live),
                                                 GrCondition.due_date < today).order_by(GrCondition.cond_seq)):
        g = gates[c.gate_seq]
        c.status_cd = code("4006", "기한경과", session=s)
        s.flush()
        G.hist(s, g, "COND_OVERDUE", g.status_cd, g.status_cd, f"조건 {c.sort_no}: {c.cond_text[:100]}", review_no=c.review_no)
        nxt = G.gates_of(s, pjt_seq)
        nxt = next((x for x in nxt if x.gate_no > g.gate_no and x.status_cd not in G.ended_cds(s)), None)
        try:
            r = iss.create(s, pjt_seq=pjt_seq, title=f"{g.gate_code} 조건 기한경과: {c.cond_text[:40]}", type_cd="일정 지연", severity_cd="중요",
                           content=f"{q.gate_label(g)} 조건 {c.sort_no}: {c.cond_text}\n기한 {c.due_date.isoformat()}", raised_by=sysu,
                           action_user_seq=c.owner_user_seq, src_cd="GR_COND", src_key=str(c.cond_seq), is_gr_blocker=nxt is not None,
                           blocker_gate_seq=nxt.gate_seq if nxt else None)
            c.overdue_issue_seq = r["issue_seq"]
        except Invalid:
            pass
        n += 1
    s.flush()
    return n


def run(s: Session, base_date: date | None = None, *, pjt_seq: int) -> dict[str, int]:
    today = base_date or clock.today()
    d = run_gate_delay(s, today, pjt_seq)
    return {**d, "cond_overdue": run_cond_overdue(s, today, pjt_seq)}
