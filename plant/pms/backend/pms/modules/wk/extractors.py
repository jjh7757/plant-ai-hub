"""03의 일일·주간 알림 대상 추출 처리 (PMS 03 7.15절, 메일 양식 M1·M2는 5.10절). 01 `NT.DAILY`(09:00)가 규칙의 `extractor` 칸 이름으로 찾아 부른다.

| 추출 처리 | 규칙 | 대상 |
|---|---|---|
| `wk_delay_targets` | `WK-DELAY-DAILY` | 상태 지연인 말단(게이트 작업 제외)의 담당자. 합치기 키 `TASK:{task_key}` |
| `wk_plan_targets` | `WK-PLAN-WEEK` | **월요일만**. 금주·차주에 계획 시작 또는 완료가 있는 미완료 말단의 담당자 |
| `wk_pjt_delay_targets` | `WK-PJT-DELAY` | 기준일에 `to_delay_yn`인 프로젝트: PM(메일·화면), PMO(화면만) |
| `wk_overrun_unconf_targets` | `WK-OVERRUN-UNCONF` | 2주 알림 뒤 `wk.overrun_unconfirmed_days`일이 지나도 확인하지 않은 Over-run의 PM(한 번만) |
| `wk_catchup_action_targets` | `WK-CATCHUP-ACTION` | 기한이 지났는데 완료·취소가 아닌 조치의 담당자와 PM(매일) |

- 출력은 `[(recipients, target, params, dedup_key, importance, merge_key)]`. 같은 기준일에 다시 돌려도 같은 `dedup_key`가 나와 알림이 겹치지 않는다.
- 관리 상태가 진행이 아닌(홀드·종료) 프로젝트는 대상에서 뺀다(7.16절).
- 2차 규칙(`WK-WEEKLY-REPORT`, `WK-MILESTONE`)의 추출 처리는 만들지 않는다.
- `params`의 표 열 이름은 `seed/s320_rules.py`의 블록 틀(`block_tpl`)이 읽는다: M1은 `params` 자체가 한 행, M2는 `this_week[]`·`next_week[]`.
- `jobs/delay_judge.py`가 이 파일을 불러와 등록한다(autodiscover가 `jobs/`·`screens/`만 훑기 때문이다).
"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select, update

from plant_common.codes import code
from plant_common.db.engine import current_session

from ..pj.models import PjProject, WbTask
from ..sy.models import NtItem
from ..sy.notify import nt_extractor
from .common import approver_of, assignees, cd, cfg_int, nm, nt, pjt_params, title_of, user_names
from .models import WkCatchup, WkCatchupAction, WkOverrun, WkProjectDelay, WkTaskState


def _active_projects(s) -> dict[int, PjProject]:
    return {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.mgmt_status_cd == cd(s, "2002", "진행")))}


def _target(p: PjProject, ref_table: str | None = None, ref_seq: int | None = None, task_key: str | None = None) -> dict:
    return {"pjt_seq": p.pjt_seq, "ref_table": ref_table, "ref_seq": ref_seq, "task_key": task_key}


def _delay_text(delay_type: str | None, days: int) -> str:
    return f"착수 {days}일 지연" if delay_type == "착수지연" else f"완료 {days}일 지연"


def _pct(v) -> str:
    return f"{int(v or 0)}%"


# ---------------------------------------------------------------- WK-DELAY-DAILY (M1)


@nt_extractor("wk_delay_targets")
def delay_targets(base_date: date) -> list[tuple]:
    s = current_session()
    projects = _active_projects(s)
    if not projects:
        return []
    rows = s.execute(select(WkTaskState, WbTask).join(WbTask, WbTask.task_seq == WkTaskState.task_seq).where(
        WkTaskState.pjt_seq.in_(projects), WkTaskState.leaf_total.is_(None), WkTaskState.status_cd == cd(s, "3010", "지연"),
        WkTaskState.is_gate.is_(False)).order_by(WkTaskState.pjt_seq, WkTaskState.task_seq)).all()
    out = []
    for st, t in rows:
        p = projects[st.pjt_seq]
        who = assignees(s, t.task_seq)
        if not who:
            continue
        dtype = nm(st.delay_type_cd)
        ov = (f"+{st.overrun_days}일 ({st.overrun_finish:%m-%d})" if st.overrun_effective_yn and st.overrun_finish else
              ("계획반영" if st.overrun_seq else ""))
        params = {**pjt_params(p), "task_name": title_of(s, t), "delay_text": _delay_text(dtype, st.delay_days or 0),
                  "plan_from": t.plan_from.isoformat() if t.plan_from else "", "plan_to": t.plan_to.isoformat() if t.plan_to else "",
                  "rate": _pct(t.done_rate), "delay_type": dtype or "", "delay_days": st.delay_days or 0, "overrun_text": ov}
        out.append((who, _target(p, task_key=t.task_key), params, t.task_key, None, f"TASK:{t.task_key}"))
    return out


# ---------------------------------------------------------------- WK-PLAN-WEEK (M2, 월요일만)


def _in(d: date | None, a: date, b: date) -> bool:
    return d is not None and a <= d <= b


@nt_extractor("wk_plan_targets")
def plan_targets(base_date: date) -> list[tuple]:
    if base_date.weekday() != 0:  # 월요일만 대상이 나온다(7.15절)
        return []
    s = current_session()
    projects = _active_projects(s)
    if not projects:
        return []
    tw = (base_date, base_date + timedelta(days=6))
    nw = (base_date + timedelta(days=7), base_date + timedelta(days=13))
    rows = s.execute(select(WkTaskState, WbTask).join(WbTask, WbTask.task_seq == WkTaskState.task_seq).where(
        WkTaskState.pjt_seq.in_(projects), WkTaskState.leaf_total.is_(None), WkTaskState.status_cd != cd(s, "3010", "완료"),
        WkTaskState.is_gate.is_(False)).order_by(WkTaskState.pjt_seq, WkTaskState.task_seq)).all()
    out = []
    for st, t in rows:
        this_hit = _in(t.plan_from, *tw) or _in(t.plan_to, *tw)
        next_hit = _in(t.plan_from, *nw) or _in(t.plan_to, *nw)
        who = assignees(s, t.task_seq)
        if not (this_hit or next_hit) or not who:
            continue
        p = projects[st.pjt_seq]
        appr = approver_of(s, t, p)
        row = {"pjt_name": p.pjt_name, "task_name": title_of(s, t), "plan_from": t.plan_from.isoformat() if t.plan_from else "",
               "plan_to": t.plan_to.isoformat() if t.plan_to else "", "rate": _pct(t.done_rate), "approver_name": user_names(s, [appr]).get(appr, "")}
        params = {**pjt_params(p), "week_text": "금주·차주" if (this_hit and next_hit) else ("금주" if this_hit else "차주"), "task_name": row["task_name"],
                  "plan_from": row["plan_from"], "plan_to": row["plan_to"]}
        if this_hit:
            params["this_week"] = [row]
        if next_hit:
            params["next_week"] = [row]
        out.append((who, _target(p, task_key=t.task_key), params, t.task_key, None, None))
    return out


# ---------------------------------------------------------------- WK-PJT-DELAY


@nt_extractor("wk_pjt_delay_targets")
def pjt_delay_targets(base_date: date) -> list[tuple]:
    """기준일에 정상·선행 → 지연으로 바뀐 프로젝트. PM은 메일·화면, PMO는 화면만(PMO 몫은 여기서 넣고 메일을 만들지 않는다)."""
    s = current_session()
    projects = _active_projects(s)
    if not projects:
        return []
    rows = s.scalars(select(WkProjectDelay).where(WkProjectDelay.pjt_seq.in_(projects), WkProjectDelay.base_date == base_date,
                                                  WkProjectDelay.to_delay_yn.is_(True)).order_by(WkProjectDelay.pjt_seq)).all()
    out = []
    for r in rows:
        p = projects[r.pjt_seq]
        params = {**pjt_params(p), "gap": float(r.gap) if r.gap is not None else "", "base_plan_rate": float(r.base_plan_rate) if r.base_plan_rate is not None else "",
                  "rate": float(r.rate) if r.rate is not None else ""}
        target = _target(p, "wk_project_delay", r.pjt_seq)
        dedup = str(p.pjt_seq)
        if p.pmo_user_seq and p.pmo_user_seq != p.pm_user_seq:
            # PMO는 화면 알림만(7.15절)
            nt(s, "WK-PJT-DELAY", [p.pmo_user_seq], target, params, dedup, base_date=base_date, src="예약:WK-PJT-DELAY",
               screen_only=True)
        if p.pm_user_seq:
            out.append(([p.pm_user_seq], target, params, dedup, None, None))
    return out


# ---------------------------------------------------------------- WK-OVERRUN-UNCONF


@nt_extractor("wk_overrun_unconf_targets")
def overrun_unconf_targets(base_date: date) -> list[tuple]:
    """2주 이상 알림을 받은 Over-run을 확인하지 않고 `wk.overrun_unconfirmed_days`일이 지나면 PM에게 한 번만(`realert_on`)."""
    s = current_session()
    projects = _active_projects(s)
    if not projects:
        return []
    wait = cfg_int(s, "wk.overrun_unconfirmed_days", 3)
    rows = s.scalars(select(WkOverrun).where(
        WkOverrun.pjt_seq.in_(projects), WkOverrun.status_cd == cd(s, "3070", "등록"), WkOverrun.alerted_at.is_not(None),
        (WkOverrun.realert_on.is_(None)) | (WkOverrun.realert_on == base_date)).order_by(WkOverrun.overrun_seq)).all()
    out = []
    for o in rows:
        days = (base_date - o.alerted_at.date()).days
        p = projects[o.pjt_seq]
        if days < wait or not p.pm_user_seq:
            continue
        t = s.get(WbTask, o.task_seq)
        o.realert_on = base_date
        params = {**pjt_params(p), "task_name": title_of(s, t) if t else "", "days": o.overrun_days, "unconf_days": days, "overrun_seq": o.overrun_seq}
        out.append(([p.pm_user_seq], _target(p, "wk_overrun", o.overrun_seq, o.task_key), params, str(o.overrun_seq), None, None))
    s.flush()
    return out


# ---------------------------------------------------------------- WK-CATCHUP-ACTION


@nt_extractor("wk_catchup_action_targets")
def catchup_action_targets(base_date: date) -> list[tuple]:
    """기한이 지났는데 완료·취소가 아닌 조치: 담당자와 PM에게 매일. `overdue_alerted_on`에 오늘을 남긴다."""
    s = current_session()
    projects = _active_projects(s)
    if not projects:
        return []
    live = [cd(s, "3090", n) for n in ("작성중", "승인요청", "반려", "진행")]
    skip = [cd(s, "3100", n) for n in ("완료", "취소")]
    rows = s.execute(select(WkCatchupAction, WkCatchup).join(WkCatchup, WkCatchup.catchup_seq == WkCatchupAction.catchup_seq).where(
        WkCatchup.pjt_seq.in_(projects), WkCatchup.status_cd.in_(live), WkCatchupAction.due_date.is_not(None),
        WkCatchupAction.due_date < base_date, WkCatchupAction.status_cd.not_in(skip)).order_by(WkCatchup.catchup_seq, WkCatchupAction.serl)).all()
    out = []
    for a, c in rows:
        p = projects[c.pjt_seq]
        who = [u for u in dict.fromkeys([a.owner_seq, p.pm_user_seq]) if u]
        a.overdue_alerted_on = base_date
        params = {**pjt_params(p), "catchup_no": c.catchup_no, "action_text": a.action_text, "due_date": a.due_date.isoformat(),
                  "overdue_days": (base_date - a.due_date).days, "catchup_seq": c.catchup_seq}
        out.append((who, _target(p, "wk_catchup", c.catchup_seq), params, f"{c.catchup_seq}:{a.serl}", None, None))
    s.flush()
    return out
