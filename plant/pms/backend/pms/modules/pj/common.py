"""02 처리들이 같이 쓰는 작은 도구 (코드 찾기, 작업 트리, 날짜 계산, 상대 모듈 부르기).

- 날짜는 달력일이다(개요 5.5절). 오늘은 `clock.today()`만 쓴다.
- 완료율은 말단 정수, 요약 소수 첫째 자리(`Decimal`, 반올림은 0.5 올림).
- 상대 모듈(03·04·05·01)의 처리는 늘 함수 안에서 늦게 import한다. 상대가 아직 없거나 `@pending`이어도 02의 계산이 돌아야 한다.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import NotFound

from ..sy.services import config
from .models import PjProject, WbDep, WbStage, WbTask

ONE = Decimal("0.1")
TWO = Decimal("0.01")


def cd(s: Session, major: str, name: str) -> str:
    return code(major, name, session=s)


def to_cd(s: Session, major: str, value: str | None) -> str | None:
    """이름 또는 코드값(7자리 숫자)을 코드값으로. 비었으면 None."""
    if value is None or value == "":
        return None
    if len(value) == 7 and value.isdigit():
        return value
    return code(major, value, session=s)


def name_of(s: Session, c: str | None) -> str | None:
    return code_name(c, session=s) if c else None


def rate1(x: Decimal | int | float) -> Decimal:
    """소수 첫째 자리 반올림(0.5 올림). 완료율 `dec(5,1)`."""
    return Decimal(str(x)).quantize(ONE, rounding=ROUND_HALF_UP)


def project_of(s: Session, pjt_seq: int) -> PjProject:
    p = s.get(PjProject, pjt_seq)
    if p is None:
        raise NotFound("프로젝트를 찾을 수 없습니다.")
    return p


def load_tasks(s: Session, pjt_seq: int) -> list[WbTask]:
    return list(s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq).order_by(WbTask.task_seq)))


def load_deps(s: Session, pjt_seq: int) -> list[WbDep]:
    return list(s.scalars(select(WbDep).where(WbDep.pjt_seq == pjt_seq)))


def children_map(tasks: list[WbTask]) -> dict[int | None, list[WbTask]]:
    """`parent_seq` → 아이들(형제 순서 `sort_no`, 같으면 `task_seq`)."""
    m: dict[int | None, list[WbTask]] = defaultdict(list)
    for t in tasks:
        m[t.parent_seq].append(t)
    for v in m.values():
        v.sort(key=lambda t: (t.sort_no or 0, t.task_seq))
    return m


def root_of(tasks: list[WbTask]) -> WbTask | None:
    return next((t for t in tasks if t.parent_seq is None), None)


def ordered(tasks: list[WbTask], ch: dict[int | None, list[WbTask]] | None = None) -> list[WbTask]:
    """깊이 우선(표의 위에서 아래) 순서."""
    ch = ch or children_map(tasks)
    out: list[WbTask] = []

    def walk(parent: int | None) -> None:
        for t in ch.get(parent, []):
            out.append(t)
            walk(t.task_seq)

    walk(None)
    return out


def type_cds(s: Session) -> dict[str, str]:
    """작업유형 이름 → 코드(2004)."""
    return {n: cd(s, "2004", n) for n in ("PROJECT", "STAGE", "모듈", "TASK")}


def is_work_leaf(t: WbTask, ch: dict[int | None, list[WbTask]], types: dict[str, str]) -> bool:
    """"말단 작업" = 하위가 없는 TASK. 하위가 없는 STAGE·모듈·PROJECT 행은 일정이 없는 빈 묶음이다."""
    return t.task_type_cd == types["TASK"] and not ch.get(t.task_seq)


def leaves_under(t: WbTask, ch: dict[int | None, list[WbTask]], types: dict[str, str]) -> list[WbTask]:
    out: list[WbTask] = []
    stack = [t]
    while stack:
        x = stack.pop()
        kids = ch.get(x.task_seq)
        if kids:
            stack.extend(kids)
        elif x.task_type_cd == types["TASK"]:
            out.append(x)
    return out


def is_done(t: WbTask) -> bool:
    """말단 작업이 끝났는가: 실적완료가 있거나 완료율 100."""
    return t.act_to is not None or (t.done_rate is not None and t.done_rate >= 100)


def add_days(d: date | None, n: int) -> date | None:
    return d + timedelta(days=n) if d is not None else None


def days_inclusive(a: date | None, b: date | None) -> int | None:
    """`b − a + 1`(7.2절)."""
    if a is None or b is None:
        return None
    return (b - a).days + 1


def weekdays_between(a: date | None, b: date | None) -> int:
    """a~b(양끝 포함) 안의 평일(월~금) 수. 공휴일은 빼지 않는다(7.17절, 1차)."""
    if a is None or b is None or b < a:
        return 0
    n = (b - a).days + 1
    weeks, rem = divmod(n, 7)
    cnt = weeks * 5
    start = a + timedelta(days=weeks * 7)
    for i in range(rem):
        if (start + timedelta(days=i)).weekday() < 5:
            cnt += 1
    return cnt


def stage_names(s: Session) -> dict[int, str]:
    return {st.stage_seq: st.stage_name for st in s.scalars(select(WbStage))}


def title_of(t: WbTask, stages: dict[int, str]) -> str | None:
    """화면에 보이는 작업 이름. STAGE 행은 표준 STAGE 이름(6.4절 `task_name`은 비운다)."""
    if t.task_name:
        return t.task_name
    if t.stage_seq is not None:
        return stages.get(t.stage_seq)
    return None


def label_of(t: WbTask, stages: dict[int, str]) -> str:
    """히스토리 `task_label`: 그때의 `ID 작업명`(6.2절)."""
    return f"{t.disp_id or ''} {title_of(t, stages) or ''}".strip()[:220]


def fmt(v: Any) -> str | None:
    """히스토리·스냅샷 글로 바꾼 값."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "예" if v else "아니오"
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v.normalize()) if v == v.to_integral_value() else str(v)
    return str(v)


# ---------------------------------------------------------------- 상대 모듈 부르기


def mf_units(s: Session, pjt_seq: int) -> list[dict]:
    """05 `list_units`. 05가 없으면 빈 목록."""
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return []
    return list(mf.list_units(s, pjt_seq=pjt_seq) or [])


def unit_due_dates(s: Session, pjt_seq: int) -> dict[int, date | None]:
    return {u["unit_seq"]: u.get("due_date") for u in mf_units(s, pjt_seq)}


def wk_overruns(s: Session, pjt_seq: int) -> dict[str, dict]:
    """03 `wk_open_overruns`(유효만) → `task_key` → 한 줄. 03이 없으면 빈 값."""
    try:
        from pms.modules.wk import services as wk
    except ImportError:
        return {}
    rows = wk.wk_open_overruns(s, pjt_seq=pjt_seq, effective_only=True) or []
    return {r["task_key"]: r for r in rows}


def project_delay(s: Session, pjt_seq: int, base_date: date | None = None) -> dict:
    """03 `wk_project_delay_get`. 03이 없으면 판정 불가."""
    try:
        from pms.modules.wk import services as wk
    except ImportError:
        return {"found": False, "judge": "판정 불가"}
    return wk.wk_project_delay_get(s, pjt_seq=pjt_seq, base_date=base_date) or {"found": False, "judge": "판정 불가"}


def gr_gate_sync(s: Session, pjt_seq: int) -> dict:
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return {"created": 0, "updated": 0, "voided": 0, "status_changed": [], "warnings": []}
    return gr.gate_sync(s, pjt_seq=pjt_seq) or {}


def wk_rejudge(s: Session, pjt_seq: int) -> dict:
    try:
        from pms.modules.wk import services as wk
    except ImportError:
        return {}
    return wk.wk_rejudge(s, pjt_seq=pjt_seq) or {}


def gate_map(s: Session, pjt_seq: int) -> dict[str, Any]:
    """04 `gate_of_task(pjt_seq=…)` → `{"by_stage_task": {stage_task_seq: 게이트}, "gate_task_seqs": {게이트 작업 task_seq}}`. 04가 없으면 빈 값."""
    try:
        from pms.modules.gr import services as gr
    except ImportError:
        return {"by_stage_task": {}, "gate_task_seqs": set()}
    res = gr.gate_of_task(s, pjt_seq=pjt_seq) or {}
    gates = res.get("gates") or []
    return {"by_stage_task": {g.get("stage_task_seq"): g for g in gates if g.get("stage_task_seq") is not None},
            "gate_task_seqs": {g.get("gate_task_seq") for g in gates if g.get("gate_task_seq") is not None}}


def user_name_map(s: Session, user_seqs) -> dict[int, str]:
    from ..sy.models import SyUser

    ids = {u for u in user_seqs if u}
    if not ids:
        return {}
    return {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_(ids)))}


def cfg_int(s: Session, key: str, default: int) -> int:
    v = config(key, default, session=s)
    return int(v) if v is not None else default


def today() -> date:
    return clock.today()
