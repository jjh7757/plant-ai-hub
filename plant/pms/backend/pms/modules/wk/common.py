"""03 처리들이 같이 쓰는 작은 도구 (코드 찾기, 작업 트리, 다른 모듈 처리 부르기).

- 상대 모듈(02·04·05·01)의 처리는 함수 안에서 늦게 import해 키워드 인자로 부른다. 상대가 아직 없거나 `@pending`이어도 03의 계산이 돈다.
- 02의 테이블(`wb_task`·`wb_task_assign`·`pj_project` …)은 **읽기만** 한다. 실적·상태 칸은 02의 `update_task_actual`·`apply_task_states`로만 쓴다(개요 6.1절).
- 진척률은 `Decimal`로 계산하고 마지막에 소수 첫째 자리로 반올림한다(0.5 올림, 개요 4.4절). 완료율은 말단 정수.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import NotFound

from ..pj.models import PjProject, PjTeam, WbStage, WbTask, WbTaskAssign
from ..sy.models import SyUser
from ..sy.services import config, dept_of

ONE = Decimal("0.1")
HUNDRED = Decimal(100)

# 실적 출처(3040), 승인 상태(3030), 작업 상태(3010), 작업상태(3020), 지연 구분(3050), Over-run 상태(3070) 이름
OVERRUN_EFFECTIVE = ("등록", "확인", "만회계획")
OVERRUN_OPEN = OVERRUN_EFFECTIVE + ("계획반영",)


def cd(s: Session, major: str, name: str) -> str:
    return code(major, name, session=s)


def nm(c: str | None) -> str | None:
    return code_name(c) if c else None


def rate1(x: Decimal | int | float) -> Decimal:
    """소수 첫째 자리 반올림(0.5 올림). 진척률 `dec(5,1)`."""
    return Decimal(str(x)).quantize(ONE, rounding=ROUND_HALF_UP)


def f(v) -> float | None:
    return None if v is None else float(v)


def today() -> date:
    return clock.today()


# ---------------------------------------------------------------- 프로젝트·작업 읽기


def project_of(s: Session, pjt_seq: int) -> PjProject:
    p = s.get(PjProject, pjt_seq)
    if p is None:
        raise NotFound("프로젝트를 찾을 수 없습니다.")
    return p


def mgmt_name(s: Session, p: PjProject) -> str | None:
    return nm(p.mgmt_status_cd)


def task_by_key(s: Session, task_key: str) -> WbTask:
    t = s.scalars(select(WbTask).where(WbTask.task_key == task_key)).first()
    if t is None:
        raise NotFound("작업을 찾을 수 없습니다.")
    return t


def task_by_seq(s: Session, task_seq: int) -> WbTask:
    t = s.get(WbTask, task_seq)
    if t is None:
        raise NotFound("작업을 찾을 수 없습니다.")
    return t


def load_tasks(s: Session, pjt_seq: int) -> list[WbTask]:
    return list(s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq).order_by(WbTask.task_seq)))


def children_map(tasks: list[WbTask]) -> dict[int | None, list[WbTask]]:
    m: dict[int | None, list[WbTask]] = defaultdict(list)
    for t in tasks:
        m[t.parent_seq].append(t)
    for v in m.values():
        v.sort(key=lambda t: (t.sort_no or 0, t.task_seq))
    return m


def type_cds(s: Session) -> dict[str, str]:
    return {n: cd(s, "2004", n) for n in ("PROJECT", "STAGE", "모듈", "TASK")}


def is_leaf(t: WbTask, ch: dict, types: dict[str, str]) -> bool:
    """"말단 작업" = 하위가 없는 TASK(02 `is_work_leaf`와 같은 뜻). 하위가 없는 STAGE·모듈·PROJECT 행은 빈 묶음이다."""
    return t.task_type_cd == types["TASK"] and not ch.get(t.task_seq)


def is_leaf_alone(s: Session, t: WbTask) -> bool:
    """작업 한 줄만 보고 말단인가(하위 행이 없는 TASK)."""
    if t.task_type_cd != cd(s, "2004", "TASK"):
        return False
    return s.scalar(select(WbTask.task_seq).where(WbTask.parent_seq == t.task_seq).limit(1)) is None


def title_of(s: Session, t: WbTask) -> str:
    if t.task_name:
        return t.task_name
    if t.stage_seq is not None:
        st = s.get(WbStage, t.stage_seq)
        return st.stage_name if st else ""
    return ""


def task_label(s: Session, t: WbTask) -> str:
    return f"{t.disp_id or ''} {title_of(s, t)}".strip()


def stage_name_of(s: Session, p: PjProject) -> str | None:
    """02가 정한 현재 STAGE 이름(`pj_project.current_stage_task_seq` → STAGE 행 → `wb_stage`)."""
    if not p.current_stage_task_seq:
        return None
    t = s.get(WbTask, p.current_stage_task_seq)
    return title_of(s, t) if t else None


def assignees(s: Session, task_seq: int) -> list[int]:
    """작업 담당자 `user_seq`(대표 먼저)."""
    rows = s.execute(select(WbTaskAssign.user_seq).where(WbTaskAssign.task_seq == task_seq)
                     .order_by(WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq)).all()
    return [r[0] for r in rows]


def is_assignee(s: Session, task_seq: int, user_seq: int) -> bool:
    return user_seq in assignees(s, task_seq)


def main_assignee(s: Session, task_seq: int) -> int | None:
    a = assignees(s, task_seq)
    return a[0] if a else None


def user_names(s: Session, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids)))}


def act_dept(user_seq: int | None, s: Session, d: date | None = None) -> int | None:
    """사람이 만든 행의 `act_dept_seq`(개요 5.3절). 시스템 계정이면 소속 이력이 없어 None."""
    return dept_of(user_seq, d, session=s) if user_seq else None


def is_self_invest(s: Session, p: PjProject) -> bool:
    """PMS 자체 프로젝트(2차)는 ERP로 보내지 않는다(7.13절)."""
    return nm(p.kind_cd) == "자체 투자"


def cfg_int(s: Session, key: str, default: int) -> int:
    v = config(key, default, session=s)
    return int(v) if v is not None else default


def site_name(s: Session) -> str:
    return str(config("01.site.name", "PMS", session=s) or "PMS")


# ---------------------------------------------------------------- 다른 모듈의 처리 부르기


def gate_task_seqs(s: Session, pjt_seq: int) -> set[int]:
    """04 `gate_of_task(pjt_seq=…)` → 게이트 작업의 `task_seq` 집합. 04가 없으면 빈 집합."""
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return set()
    res = gr.gate_of_task(s, pjt_seq=pjt_seq) or {}
    return {g.get("gate_task_seq") for g in (res.get("gates") or []) if g.get("gate_task_seq") is not None}


def is_gate_task(s: Session, task_seq: int) -> bool:
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return False
    res = gr.gate_of_task(s, task_seq=task_seq)
    return bool(res.get("is_gate_task")) if isinstance(res, dict) else bool(res)


def deliv_check(s: Session, task_seqs: list[int]) -> dict[int, dict]:
    """04 `deliv_required_check`. 결과에 없는 작업은 필수 대상이 아니다."""
    if not task_seqs:
        return {}
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return {}
    return dict(gr.deliv_required_check(s, task_seqs=list(task_seqs)) or {})


def blockers(s: Session, task_keys: list[str]) -> dict[str, dict]:
    """05 `task_blockers`(그 작업만). 결과에 없는 작업은 막힘이 없다."""
    if not task_keys:
        return {}
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return {}
    res = mf.task_blockers(s, task_keys=list(task_keys), include_children=False)
    return dict(res) if isinstance(res, dict) else {}


def resolve_approver(s: Session, task_key: str) -> dict:
    from ..pj import services as pj

    return pj.resolve_approver(s, task_key=task_key)


def usable_member(s: Session, pjt_seq: int, user_seq: int | None, d: date | None = None) -> bool:
    """계정이 `사용`이고 프로젝트 팀에 남아 있는가(7.2절 5)."""
    if not user_seq:
        return False
    u = s.get(SyUser, user_seq)
    if u is None or u.acct_status_cd != cd(s, "1006", "사용"):
        return False
    day = d or today()
    m = s.scalars(select(PjTeam).where(PjTeam.pjt_seq == pjt_seq, PjTeam.user_seq == user_seq, PjTeam.is_active == True)).first()  # noqa: E712
    if m is None:
        return False
    return m.join_to is None or m.join_to >= day


def approver_of(s: Session, t: WbTask, p: PjProject) -> int | None:
    """승인자(7.2절 5): 02 `resolve_approver`(지정 승인자, 없으면 PM). 계정이 `사용`이 아니거나 팀에서 빠졌으면 PM."""
    res = resolve_approver(s, t.task_key)
    uid = res.get("user_seq")
    if uid and usable_member(s, p.pjt_seq, uid):
        return uid
    return p.pm_user_seq


def project_pm(p: PjProject) -> int | None:
    return p.pm_user_seq


def nt(s: Session, rule_cd: str, recipients: list[int], target: dict, params: dict, dedup_key: str | None, **kw) -> list[int]:
    """01 `nt_put`을 부른다(부르는 쪽 트랜잭션 안). 수신자가 비면 하지 않는다."""
    from ..sy.services import nt_put

    rec = [r for r in dict.fromkeys(recipients) if r]
    if not rec:
        return []
    return nt_put(rule_cd, rec, target, params, dedup_key, session=s, **kw)


def pjt_params(p: PjProject) -> dict[str, Any]:
    return {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "pjt_seq": p.pjt_seq}
