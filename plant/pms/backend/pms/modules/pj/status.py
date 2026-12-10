"""프로젝트 상태 판정과 현재 STAGE (7.10·7.11절), 03이 부르는 작업 실적·판정 값 반영 (9.2절).

판정 순서(7.10절):
```
관리 상태 종료 → 종료 / 홀드 → 홀드 / 03 wk_project_delay_get 판정 = 지연 → 지연 / 승인된 실적시작이 있는 말단 ≥ 1 → 진행중 / 그 밖 → 시작전
```
값이 바뀔 때만 `pj_status_hist`에 한 줄 남기고 앞 줄의 `ended_at`을 채운다. 진척이 100%여도 관리 상태가 종료가 아니면 종료가 아니다.
현재 STAGE(7.11절) = STAGE를 순서대로 볼 때 게이트 상태(04)가 `통과`·`조건부통과`·`스킵`이 아닌 첫 STAGE. 그 STAGE에 게이트가 없으면 STAGE 행 완료율이 100이
아닌 첫 STAGE. 모두 닫혔으면 마지막 STAGE. 조달과 제작처럼 기간이 겹쳐도 현재 STAGE는 하나다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, Invalid, NotFound

from ..sy.services import system_user
from .common import (
    cd, children_map, gate_map, is_work_leaf, load_tasks, name_of, project_delay, project_of, stage_names, type_cds,
)
from .history import History
from .models import PjHistory, PjProject, PjStatusHist, WbTask

GATE_CLOSED = ("통과", "조건부통과", "스킵")


# ---------------------------------------------------------------- 7.11 현재 STAGE


def compute_current_stage(s: Session, pjt_seq: int, *, tasks: list[WbTask] | None = None) -> WbTask | None:
    tasks = tasks if tasks is not None else load_tasks(s, pjt_seq)
    types = type_cds(s)
    stages = sorted((t for t in tasks if t.task_type_cd == types["STAGE"]), key=lambda t: (t.sort_no or 0, t.task_seq))
    if not stages:
        return None
    gates = gate_map(s, pjt_seq)["by_stage_task"]
    first_open = None
    for t in stages:
        g = gates.get(t.task_seq)
        closed = (g.get("status_name") in GATE_CLOSED) if g else (t.done_rate is not None and t.done_rate >= 100)
        if not closed:
            first_open = t
            break
    return first_open or stages[-1]


def current_stage_info(s: Session, t: WbTask | None) -> dict | None:
    if t is None:
        return None
    return {"task_seq": t.task_seq, "stage_seq": t.stage_seq, "stage_name": stage_names(s).get(t.stage_seq)}


# ---------------------------------------------------------------- 7.10 프로젝트 상태 판정


def _judge_one(s: Session, p: PjProject, *, reason: str, by_user_seq: int | None, base_date: date | None) -> dict:
    mgmt = name_of(s, p.mgmt_status_cd)
    tasks = load_tasks(s, p.pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    detail = None
    if mgmt == "종료":
        new = "종료"
    elif mgmt == "홀드":
        new = "홀드"
    else:
        delay = project_delay(s, p.pjt_seq, base_date)
        if delay.get("judge") == "지연":
            new = "지연"
            gap = delay.get("gap")
            base_no = delay.get("baseline_no")
            detail = f"03 판정: {base_no or '초기계획'} 대비 {gap}%p 뒤짐" if gap is not None else "03 판정: 지연"
        elif any(t.act_from is not None for t in tasks if is_work_leaf(t, ch, types)):
            new = "진행중"
        else:
            new = "시작전"
    old_cd = p.status_cd
    new_cd = cd(s, "2001", new)
    stage = compute_current_stage(s, p.pjt_seq, tasks=tasks)
    p.current_stage_task_seq = stage.task_seq if stage is not None else None
    p.status_judged_at = clock.now()
    has_hist = s.scalar(select(PjStatusHist.hist_seq).where(PjStatusHist.pjt_seq == p.pjt_seq).limit(1)) is not None
    changed = old_cd != new_cd
    if changed or not has_hist:
        by = by_user_seq if by_user_seq is not None else system_user("시스템(ERP)" if reason.startswith("ERP") else "시스템", session=s)
        at = clock.now()
        if new == "종료" and p.closed_at is not None:
            at = p.closed_at
        for h in s.scalars(select(PjStatusHist).where(PjStatusHist.pjt_seq == p.pjt_seq, PjStatusHist.ended_at.is_(None))):
            h.ended_at = at
        s.add(PjStatusHist(pjt_seq=p.pjt_seq, changed_at=at, ended_at=None, from_status_cd=old_cd if has_hist or changed else None,
                           to_status_cd=new_cd, mgmt_status_cd=p.mgmt_status_cd, reason_cd=cd(s, "2013", reason), detail=detail, by_user_seq=by))
        if changed:
            h = History(s, p.pjt_seq, by, "배치" if reason == "판정 배치" else "처리")
            h.add("상태", "프로젝트 상태", before=name_of(s, old_cd), after=new)
    p.status_cd = new_cd
    s.flush()
    return {"pjt_seq": p.pjt_seq, "from_status_cd": old_cd, "from_status": name_of(s, old_cd), "to_status_cd": new_cd, "to_status": new,
            "changed": changed, "current_stage_task_seq": p.current_stage_task_seq}


def judge_project_status(s: Session, *, pjt_seq: int | None = None, reason: str = "판정 배치", by_user_seq: int | None = None,
                         base_date: date | None = None) -> dict:
    if pjt_seq is not None:
        projects = [project_of(s, pjt_seq)]
    else:
        end = cd(s, "2002", "종료")
        projects = list(s.scalars(select(PjProject).where(PjProject.mgmt_status_cd != end).order_by(PjProject.pjt_seq)))
    results = [_judge_one(s, p, reason=reason, by_user_seq=by_user_seq, base_date=base_date) for p in projects]
    return {"results": results, "changed_count": sum(1 for r in results if r["changed"])}


# ---------------------------------------------------------------- 9.2 03이 부르는 처리


def apply_task_states(s: Session, *, pjt_seq: int, states: list[tuple[str, str | None, str | None]]) -> int:
    by_key = {t.task_key: t for t in load_tasks(s, pjt_seq)}
    n = 0
    for key, status_cd, prog_cd in states:
        t = by_key.get(key)
        if t is None:
            continue
        if (t.status_cd, t.prog_status_cd) != (status_cd, prog_cd):
            t.status_cd, t.prog_status_cd = status_cd, prog_cd
            n += 1
    s.flush()
    return n


def update_task_actual(s: Session, *, task_key: str, act_from: date | None, act_to: date | None, done_rate: int | None,
                       status_cd: str | None, prog_status_cd: str | None, source: str, src_key: int | str | None, by_user_seq: int) -> dict:
    from . import schedule, wbs

    t = s.scalars(select(WbTask).where(WbTask.task_key == task_key)).first()
    if t is None:
        raise NotFound("작업을 찾을 수 없습니다.")
    p = project_of(s, t.pjt_seq)
    tasks = load_tasks(s, t.pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    if not is_work_leaf(t, ch, types):
        raise Invalid("요약 행에는 실적을 넣을 수 없습니다. 말단 작업에만 넣습니다.")
    if name_of(s, p.mgmt_status_cd) == "종료":
        raise Conflict("종료된 프로젝트의 작업에는 실적을 넣을 수 없습니다.")
    if done_rate is not None and not (0 <= int(done_rate) <= 100):
        raise Invalid("완료율은 0~100 정수여야 합니다.")
    if source not in ("승인", "작업시작", "게이트"):
        raise Invalid("실적 출처는 승인·작업시작·게이트 중 하나입니다.")
    zero = {"updated_rows": 0}
    if src_key is not None and s.scalar(select(PjHistory.hist_seq).where(
            PjHistory.task_key == task_key, PjHistory.src_kind == source, PjHistory.src_key == str(src_key),
            PjHistory.kind_cd == cd(s, "2010", "실적 반영")).limit(1)) is not None:
        root = next((x for x in tasks if x.parent_seq is None), None)
        return {**zero, "project_done_rate": float(root.done_rate) if root and root.done_rate is not None else None,
                "current_stage": current_stage_info(s, next((x for x in tasks if x.task_seq == p.current_stage_task_seq), None)),
                "project_status_cd": p.status_cd, "project_status": name_of(s, p.status_cd)}

    h = History(s, t.pjt_seq, by_user_seq, "처리")
    label = f"{t.disp_id} {t.task_name or ''}".strip()
    changes = []
    if source == "작업시작":
        if act_from is not None and t.act_from != act_from:
            changes.append(("실적시작", t.act_from, act_from))
            t.act_from = act_from
    else:
        if t.act_from != act_from:
            changes.append(("실적시작", t.act_from, act_from))
            t.act_from = act_from
        if t.act_to != act_to:
            changes.append(("실적완료", t.act_to, act_to))
            t.act_to = act_to
        if done_rate is not None and t.done_rate != Decimal(int(done_rate)):
            changes.append(("완료율", t.done_rate, int(done_rate)))
            t.done_rate = Decimal(int(done_rate))
    if status_cd is not None:
        t.status_cd = status_cd
    if prog_status_cd is not None:
        t.prog_status_cd = prog_status_cd
    t.act_updated_at = clock.now()
    t.act_src_req_seq = int(src_key) if src_key is not None and str(src_key).isdigit() else t.act_src_req_seq
    if not changes:  # 같은 원천 키를 두 번 반영하지 않으려고 표시 한 줄은 남긴다
        changes.append(("완료율" if source != "작업시작" else "실적시작", t.done_rate if source != "작업시작" else t.act_from,
                        t.done_rate if source != "작업시작" else t.act_from))
    for item, before, after in changes:
        h.add("실적 반영", item, before, after, task=t, label=label, src_kind=source, src_key=src_key)
    s.flush()
    wbs.recalc_summary(s, pjt_seq=t.pjt_seq, task_keys=[task_key])
    schedule.recalc_forecast(s, pjt_seq=t.pjt_seq)
    judged = judge_project_status(s, pjt_seq=t.pjt_seq, reason="실적 반영", by_user_seq=by_user_seq)["results"][0]
    root = next((x for x in load_tasks(s, t.pjt_seq) if x.parent_seq is None), None)
    stage = s.get(WbTask, p.current_stage_task_seq) if p.current_stage_task_seq else None
    return {"updated_rows": 1, "project_done_rate": float(root.done_rate) if root and root.done_rate is not None else None,
            "current_stage": current_stage_info(s, stage), "project_status_cd": judged["to_status_cd"], "project_status": judged["to_status"]}
