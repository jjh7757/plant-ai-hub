"""Catch-Up Plan 작성·승인·계획 변경안 열기·반영 표시·완료·취소 (PMS 03 4.5·5.9·7.11절, 9.2절 `wk_catchup_applied`).

모두 **부른 쪽 트랜잭션 안**에서 돈다(커밋하지 않는다). 권한: 작성·승인요청·계획 변경안 열기·완료·취소는 그 프로젝트의 PM(`WK_CATCHUP`),
승인·반려는 기본정보의 PMO(`pj_project.pmo_user_seq`, 행 조건만. 8.2절), 조치 상태는 조치 담당자 또는 PM.

| 함수 | 하는 일 |
|---|---|
| `create` / `save` / `save_actions` | 작성중 행 만들기, 머리·대상 작업·조치 저장(반영 전에 대상·일정을 고치면 작성중으로 돌아가 다시 승인) |
| `request_approval` | `승인요청`(PMO가 없으면 PM `확정` → 진행) |
| `approve` / `reject` | PMO 승인(진행)·반려 |
| `open_draft` | `계획 변경안 열기`(02 `open_plan_draft`) |
| `applied` | 02 변경계획 저장 뒤 반영 표시(`wk_catchup_applied` 본문, 반영은 한 번만) |
| `complete` / `auto_complete` / `cancel` / `cancel_for_project` | 완료(PM·배치 점검)·취소·프로젝트 종료 취소 |
| `set_action_status` | 조치 항목 상태(담당자 또는 PM) |
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..pj.models import PjProject, WbTask
from ..sy.models import SyCode
from ..sy.services import system_user
from . import judge, overrun
from .common import (
    act_dept, cd, is_gate_task, is_leaf_alone, mgmt_name, nm, nt, project_of, pjt_params, task_by_key, task_by_seq, title_of, today, usable_member,
    user_names,
)
from .models import WkCatchup, WkCatchupAction, WkCatchupLog, WkCatchupTask, WkOverrun

LIVE = ("작성중", "승인요청", "진행")  # 다른 Catch-Up Plan에 들어 있으면 대상에 넣을 수 없는 상태(7.11절)
CLOSED = ("완료", "취소")


# ---------------------------------------------------------------- 도우미


def get(s: Session, catchup_seq: int) -> WkCatchup:
    c = s.get(WkCatchup, catchup_seq)
    if c is None:
        raise NotFound("Catch-Up Plan을 찾을 수 없습니다.")
    return c


def status_of(c: WkCatchup) -> str | None:
    return nm(c.status_cd)


def targets_of(s: Session, catchup_seq: int) -> list[WkCatchupTask]:
    return list(s.scalars(select(WkCatchupTask).where(WkCatchupTask.catchup_seq == catchup_seq).order_by(WkCatchupTask.task_seq)))


def actions_of(s: Session, catchup_seq: int) -> list[WkCatchupAction]:
    return list(s.scalars(select(WkCatchupAction).where(WkCatchupAction.catchup_seq == catchup_seq).order_by(WkCatchupAction.serl)))


def logs_of(s: Session, catchup_seq: int) -> list[WkCatchupLog]:
    return list(s.scalars(select(WkCatchupLog).where(WkCatchupLog.catchup_seq == catchup_seq).order_by(WkCatchupLog.log_seq)))


def is_applied(c: WkCatchup) -> bool:
    return c.applied_at is not None


def _need_pm(s: Session, p: PjProject, user_seq: int) -> None:
    from ..sy.access import can

    if not (user_seq == p.pm_user_seq and can(s, user_seq, p.pjt_seq, "WK_CATCHUP")):
        raise Forbidden("프로젝트의 PM만 할 수 있습니다.")


def _need_pmo(p: PjProject, user_seq: int) -> None:
    if not p.pmo_user_seq or user_seq != p.pmo_user_seq:
        raise Forbidden("프로젝트의 PMO만 승인·반려할 수 있습니다.")


def _open_project(s: Session, p: PjProject) -> None:
    if mgmt_name(s, p) in ("홀드", "종료"):
        raise Conflict("홀드·종료된 프로젝트에서는 Catch-Up Plan을 만들거나 고칠 수 없습니다.")


def _log(s: Session, c: WkCatchup, action: str, actor: int | None, comment: str | None = None, *, snapshot: bool = False) -> WkCatchupLog:
    row = WkCatchupLog(catchup_seq=c.catchup_seq, action=action, actor_seq=actor, act_dept_seq=act_dept(actor, s), acted_at=clock.now(),
                       comment=comment, snapshot_json=_snapshot(s, c) if snapshot else None)
    s.add(row)
    s.flush()
    return row


def _snapshot(s: Session, c: WkCatchup) -> str:
    rows = [{"task_seq": t.task_seq, "task_key": t.task_key, "overrun_seq": t.overrun_seq, "cur_from": t.cur_from, "cur_to": t.cur_to,
             "overrun_finish": t.overrun_finish, "fc_finish": t.fc_finish, "new_from": t.new_from, "new_to": t.new_to, "cut_days": t.cut_days,
             "applied_from": t.applied_from, "applied_to": t.applied_to} for t in targets_of(s, c.catchup_seq)]
    return json.dumps(rows, ensure_ascii=False, default=lambda v: v.isoformat() if hasattr(v, "isoformat") else str(v))


def _next_no(s: Session, pjt_seq: int) -> str:
    n = 0
    for no in s.scalars(select(WkCatchup.catchup_no).where(WkCatchup.pjt_seq == pjt_seq)):
        try:
            n = max(n, int(no.split("-")[1]))
        except (IndexError, ValueError):
            pass
    return f"CU-{n + 1:03d}"


def _notify(s: Session, c: WkCatchup, p: PjProject, event_text: str, recipients: list[int | None], log_seq: int) -> None:
    """`WK-CATCHUP-REQ`(즉시·단독): 승인 요청은 PMO, 결과는 PM. 같은 날 다시 보낸 건도 살도록 이력 번호를 중복 키에 넣는다."""
    nt(s, "WK-CATCHUP-REQ", [r for r in recipients if r],
       {"pjt_seq": p.pjt_seq, "ref_table": "wk_catchup", "ref_seq": c.catchup_seq},
       {**pjt_params(p), "catchup_no": c.catchup_no, "title": c.title, "event_text": event_text, "catchup_seq": c.catchup_seq},
       f"{c.catchup_seq}:{event_text}:{log_seq}")


def _d(v) -> date | None:
    if v in (None, ""):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


# ---------------------------------------------------------------- 머리·대상 작업·조치 저장


def _code_ok(s: Session, major: str, v: str | None, field: str, label: str, *, required: bool = False) -> str | None:
    if v in (None, ""):
        if required:
            raise Invalid(f"{label}을(를) 고르십시오.", [FieldError("head", None, field, f"{label}은(는) 필수입니다.")])
        return None
    v = str(v).strip()
    if len(v) == 7 and v.isdigit():
        row = s.get(SyCode, v)
        if row is not None and row.major_cd == major:
            return v
    else:
        try:
            return code(major, v, session=s)
        except LookupError:
            pass
    raise Invalid(f"{label}이(가) 올바르지 않습니다.", [FieldError("head", None, field, f"{label}이(가) 올바르지 않습니다.")])


def _apply_head(s: Session, c: WkCatchup, p: PjProject, head: dict) -> bool:
    """머리 값을 넣는다. 승인에 영향을 주는 값(만회 목표일)이 바뀌면 True."""
    changed_plan = False
    if "title" in head:
        t = (head.get("title") or "").strip()
        if not t:
            raise Invalid("제목을 적으십시오.", [FieldError("head", None, "title", "제목은 필수입니다.")])
        c.title = t[:200]
    if "owner_seq" in head and head["owner_seq"]:
        if not usable_member(s, p.pjt_seq, int(head["owner_seq"])):
            raise Invalid("책임자는 프로젝트 팀원이어야 합니다.", [FieldError("head", None, "owner_seq", "프로젝트 팀원을 고르십시오.")])
        c.owner_seq = int(head["owner_seq"])
    if "method_cd" in head:
        c.method_cd = _code_ok(s, "3080", head["method_cd"], "method_cd", "만회 방안")
    for k, n in (("method_text", 2000), ("cause_text", 2000)):
        if k in head:
            setattr(c, k, ((head[k] or "").strip() or None) and (head[k] or "").strip()[:n])
    if "target_finish" in head:
        v = _d(head["target_finish"])
        changed_plan = v != c.target_finish
        c.target_finish = v
    if "deliv_impact_yn" in head and head["deliv_impact_yn"] not in (None, ""):
        c.deliv_impact_yn = bool(head["deliv_impact_yn"]) and head["deliv_impact_yn"] not in ("0", 0, "false", "False")
    if "deliv_units" in head:
        c.deliv_units = (str(head["deliv_units"]).replace(" ", "")[:200] or None) if head["deliv_units"] else None
    if "deliv_nego_yn" in head and head["deliv_nego_yn"] not in (None, ""):
        c.deliv_nego_yn = bool(head["deliv_nego_yn"]) and head["deliv_nego_yn"] not in ("0", 0, "false", "False")
    if not c.deliv_impact_yn:  # 납기 영향이 없으면 영향 호기·협의는 의미가 없다
        c.deliv_units, c.deliv_nego_yn = None, False
    return changed_plan


def _other_live(s: Session, task_seq: int, exclude: int | None) -> WkCatchup | None:
    q = (select(WkCatchup).join(WkCatchupTask, WkCatchupTask.catchup_seq == WkCatchup.catchup_seq)
         .where(WkCatchupTask.task_seq == task_seq, WkCatchup.status_cd.in_([cd(s, "3090", n) for n in LIVE])))
    if exclude is not None:
        q = q.where(WkCatchup.catchup_seq != exclude)
    return s.scalars(q).first()


def _set_targets(s: Session, c: WkCatchup, p: PjProject, rows: list[dict]) -> bool:
    """대상 작업 표를 통째로 바꾼다. 작업이 늘거나 줄거나 만회 후 일정이 바뀌면 True."""
    existing = {t.task_seq: t for t in targets_of(s, c.catchup_seq)}
    before = {k: (t.new_from, t.new_to) for k, t in existing.items()}
    incoming: dict[int, dict] = {}
    for i, r in enumerate(rows):
        t = task_by_seq(s, int(r["task_seq"])) if r.get("task_seq") else task_by_key(s, str(r.get("task_key")))
        if t.pjt_seq != p.pjt_seq:
            raise Invalid("이 프로젝트의 작업이 아닙니다.", [FieldError("sheet1", i, "task_seq", "이 프로젝트의 작업이 아닙니다.")])
        if t.task_seq in incoming:
            raise Invalid("같은 작업이 두 번 들어 있습니다.", [FieldError("sheet1", i, "task_seq", "같은 작업이 두 번 들어 있습니다.")])
        incoming[t.task_seq] = {**r, "_task": t, "_row": i}
    for seq, t_row in list(existing.items()):  # 빠진 작업: Over-run을 놓아 준다
        if seq not in incoming:
            _release_one(s, c, t_row)
            s.delete(t_row)
    s.flush()
    for seq, r in incoming.items():
        t: WbTask = r["_task"]
        i = r["_row"]
        old = existing.get(seq)
        if old is None:
            if not is_leaf_alone(s, t):
                raise Invalid("말단 작업만 넣을 수 있습니다.", [FieldError("sheet1", i, "task_seq", "말단 작업만 넣을 수 있습니다.")])
            if is_gate_task(s, t.task_seq):
                raise Invalid("게이트 작업은 넣을 수 없습니다.", [FieldError("sheet1", i, "task_seq", "게이트 작업은 넣을 수 없습니다.")])
            if t.done_rate is not None and t.done_rate >= 100:
                raise Invalid("이미 완료된 작업입니다.", [FieldError("sheet1", i, "task_seq", "이미 완료된 작업입니다.")])
            other = _other_live(s, t.task_seq, c.catchup_seq)
            if other is not None:
                raise Invalid(f"다른 Catch-Up Plan({other.catchup_no})에 들어 있는 작업입니다.",
                              [FieldError("sheet1", i, "task_seq", f"{other.catchup_no}에 들어 있습니다.")])
        nf, nto = _d(r.get("new_from")), _d(r.get("new_to"))
        if nf is None or nto is None:
            raise Invalid("만회 후 계획 시작·완료를 넣으십시오.", [FieldError("sheet1", i, "new_to" if nf else "new_from", "만회 후 계획은 필수입니다.")])
        if nf > nto:
            raise Invalid("만회 후 계획 시작이 완료보다 늦습니다.", [FieldError("sheet1", i, "new_from", "시작이 완료보다 늦습니다.")])
        if old is None:
            old = WkCatchupTask(catchup_seq=c.catchup_seq, task_seq=t.task_seq, task_key=t.task_key, cur_from=t.plan_from, cur_to=t.plan_to,
                                fc_finish=t.fc_to)
            s.add(old)
        if "overrun_seq" in r:  # 키가 있으면 그 값(비면 연결 끊기), 없으면 그대로 둔다
            _link_overrun(s, c, old, t, r.get("overrun_seq"), i)
        old.new_from, old.new_to = nf, nto
        old.cut_days = (old.fc_finish - nto).days if old.fc_finish else None
    s.flush()
    after = {t.task_seq: (t.new_from, t.new_to) for t in targets_of(s, c.catchup_seq)}
    return before != after


def _link_overrun(s: Session, c: WkCatchup, row: WkCatchupTask, t: WbTask, overrun_seq, i: int) -> None:
    cur = s.get(WkOverrun, row.overrun_seq) if row.overrun_seq else None
    want = int(overrun_seq) if overrun_seq not in (None, "") else None
    if cur is not None and cur.overrun_seq != want and cur.catchup_seq == c.catchup_seq:
        overrun.release_from_catchup(s, cur)
    if want is None:
        row.overrun_seq, row.overrun_finish = None, None
        return
    o = s.get(WkOverrun, want)
    st = nm(o.status_cd) if o else None
    if o is None or o.task_seq != t.task_seq or st not in ("등록", "확인", "만회계획") or (st == "만회계획" and o.catchup_seq != c.catchup_seq):
        raise Invalid("그 작업의 열린 Over-run이 아닙니다.", [FieldError("sheet1", i, "overrun_seq", "그 작업의 열린 Over-run이 아닙니다.")])
    row.overrun_seq, row.overrun_finish = o.overrun_seq, o.expect_finish
    if c.status_cd != cd(s, "3090", "취소"):
        overrun.hold_for_catchup(s, o, c.catchup_seq)


def _release_one(s: Session, c: WkCatchup, row: WkCatchupTask) -> None:
    o = s.get(WkOverrun, row.overrun_seq) if row.overrun_seq else None
    if o is not None and o.catchup_seq == c.catchup_seq:
        overrun.release_from_catchup(s, o)


def _release_all(s: Session, c: WkCatchup) -> None:
    for t in targets_of(s, c.catchup_seq):
        _release_one(s, c, t)


def _hold_all(s: Session, c: WkCatchup) -> None:
    """승인요청 때 대상의 Over-run을 다시 쥔다. 반려 뒤 새로 등록해 옛 건이 대체되었으면 그 작업의 지금 유효 Over-run로 잇는다."""
    for row in targets_of(s, c.catchup_seq):
        o = s.get(WkOverrun, row.overrun_seq) if row.overrun_seq else None
        if o is not None and nm(o.status_cd) in ("종료", "취소"):
            cur = overrun.effective_of_task(s, row.task_seq)
            o = cur if (cur is not None and cur.catchup_seq in (None, c.catchup_seq)) else None
            row.overrun_seq, row.overrun_finish = (o.overrun_seq, o.expect_finish) if o else (None, None)
        if o is not None:
            overrun.hold_for_catchup(s, o, c.catchup_seq)
    s.flush()


def _fill_defaults(s: Session, c: WkCatchup) -> None:
    """만회 목표일(대상 중 가장 늦은 만회 후 완료)과 원인 요약(대상 Over-run의 원인)을 비어 있으면 채운다(5.9절)."""
    ts = targets_of(s, c.catchup_seq)
    if c.target_finish is None:
        c.target_finish = max((t.new_to for t in ts if t.new_to), default=None)
    if not (c.cause_text or "").strip():
        lines = []
        for t in ts:
            o = s.get(WkOverrun, t.overrun_seq) if t.overrun_seq else None
            if o is not None:
                from plant_common.codes import code_name

                lines.append(f"{code_name(o.cause_cd) or ''}: {o.cause_text or ''}".strip(": "))
        if lines:
            c.cause_text = "\n".join(lines)[:2000]


def create(s: Session, *, pjt_seq: int, user_seq: int, title: str, head: dict | None = None, tasks: list[dict] | None = None,
           actions: list[dict] | None = None) -> WkCatchup:
    """Catch-Up Plan 작성(PM). 상태 `작성중`, 번호 `CU-001`(프로젝트 안 순번). 책임자 기본은 PM."""
    p = project_of(s, pjt_seq)
    _need_pm(s, p, user_seq)
    _open_project(s, p)
    c = WkCatchup(pjt_seq=pjt_seq, catchup_no=_next_no(s, pjt_seq), title=(title or "").strip()[:200], status_cd=cd(s, "3090", "작성중"),
                  owner_seq=p.pm_user_seq, act_dept_seq=act_dept(user_seq, s), deliv_impact_yn=False, deliv_nego_yn=False)
    if not c.title:
        raise Invalid("제목을 적으십시오.", [FieldError("head", None, "title", "제목은 필수입니다.")])
    s.add(c)
    s.flush()
    _apply_head(s, c, p, {k: v for k, v in (head or {}).items() if k != "title"})
    if tasks:
        _set_targets(s, c, p, tasks)
    if actions:
        save_actions(s, catchup_seq=c.catchup_seq, user_seq=user_seq, upsert=actions)
    _fill_defaults(s, c)
    _log(s, c, "작성", user_seq)
    return c


def save(s: Session, *, catchup_seq: int, user_seq: int, head: dict | None = None, tasks: list[dict] | None = None) -> WkCatchup:
    """머리·대상 작업 저장(PM). `tasks`가 None이면 대상 표는 그대로. 반영 전에 대상 작업이나 만회 후 일정을 고치면 작성중으로 돌아가 다시 승인받는다(5.9절)."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pm(s, p, user_seq)
    _open_project(s, p)
    st = status_of(c)
    if st in CLOSED:
        raise Conflict("완료되었거나 취소된 Catch-Up Plan은 고칠 수 없습니다.")
    changed = False
    if tasks is not None:
        if is_applied(c):
            raise Conflict("계획에 반영된 뒤에는 대상 작업을 고칠 수 없습니다.")
        changed |= _set_targets(s, c, p, tasks)
    if head:
        before_target = c.target_finish
        changed_head = _apply_head(s, c, p, head)
        if changed_head and is_applied(c):
            c.target_finish = before_target
            raise Conflict("계획에 반영된 뒤에는 만회 목표일을 고칠 수 없습니다.")
        changed |= changed_head
    _fill_defaults(s, c)
    if changed and st in ("승인요청", "진행"):  # 다시 승인받는다
        c.status_cd = cd(s, "3090", "작성중")
        c.approver_seq = c.req_at = c.decided_at = c.decide_text = None
        _log(s, c, "재작성", user_seq)
    s.flush()
    return c


def save_actions(s: Session, *, catchup_seq: int, user_seq: int, upsert: list[dict] | None = None, delete_serls: list[int] | None = None) -> list[WkCatchupAction]:
    """조치 항목 저장(PM). 승인 없이 언제나 고친다(완료·취소한 Catch-Up Plan 제외). 행 = `{serl?, action_text, owner_seq, due_date, cut_days, status, note}`."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pm(s, p, user_seq)
    if status_of(c) in CLOSED:
        raise Conflict("완료되었거나 취소된 Catch-Up Plan의 조치는 고칠 수 없습니다.")
    rows = {a.serl: a for a in actions_of(s, catchup_seq)}
    for serl in delete_serls or []:
        a = rows.pop(int(serl), None)
        if a is not None:
            s.delete(a)
    nxt = max(rows, default=0) + 1
    out = []
    for i, r in enumerate(upsert or []):
        text = (r.get("action_text") or "").strip()
        if not text:
            raise Invalid("조치 내용을 적으십시오.", [FieldError("sheet2", i, "action_text", "조치 내용은 필수입니다.")])
        owner = r.get("owner_seq")
        if not owner or not usable_member(s, p.pjt_seq, int(owner)):
            raise Invalid("담당자는 프로젝트 팀원이어야 합니다.", [FieldError("sheet2", i, "owner_seq", "프로젝트 팀원을 고르십시오.")])
        due = _d(r.get("due_date"))
        if due is None:
            raise Invalid("기한을 넣으십시오.", [FieldError("sheet2", i, "due_date", "기한은 필수입니다.")])
        status = _code_ok(s, "3100", r.get("status_cd") or r.get("status") or "예정", "status_cd", "상태") or cd(s, "3100", "예정")
        a = rows.get(int(r["serl"])) if r.get("serl") else None
        if a is None:
            a = WkCatchupAction(catchup_seq=catchup_seq, serl=nxt, action_text=text[:500], status_cd=status)
            s.add(a)
            rows[nxt] = a
            nxt += 1
        a.action_text, a.owner_seq, a.due_date = text[:500], int(owner), due
        a.cut_days = int(r["cut_days"]) if r.get("cut_days") not in (None, "") else None
        a.note = (r.get("note") or None) and str(r["note"])[:1000]
        _set_action_status(s, a, status)
        out.append(a)
    s.flush()
    return out


def _set_action_status(s: Session, a: WkCatchupAction, status_cd: str) -> None:
    a.status_cd = status_cd
    a.done_date = (a.done_date or today()) if nm(status_cd) == "완료" else None


def set_action_status(s: Session, *, catchup_seq: int, serl: int, user_seq: int, status: str, note: str | None = None) -> WkCatchupAction:
    """조치 상태 바꾸기: 조치 담당자 또는 PM. 상태를 완료로 바꾸면 완료일은 오늘."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    a = s.get(WkCatchupAction, (catchup_seq, serl))
    if a is None:
        raise NotFound("조치 항목을 찾을 수 없습니다.")
    if user_seq not in (a.owner_seq, p.pm_user_seq):
        raise Forbidden("조치 담당자 또는 PM만 상태를 바꿀 수 있습니다.")
    if status_of(c) in CLOSED:
        raise Conflict("완료되었거나 취소된 Catch-Up Plan의 조치는 고칠 수 없습니다.")
    _set_action_status(s, a, _code_ok(s, "3100", status, "status_cd", "상태", required=True))
    if note is not None:
        a.note = note[:1000] or None
    s.flush()
    return a


# ---------------------------------------------------------------- 승인요청·승인·반려


def _check_ready(s: Session, c: WkCatchup) -> None:
    miss = []
    if not (c.title or "").strip():
        miss.append("제목")
    if not c.owner_seq:
        miss.append("책임자")
    if not c.method_cd:
        miss.append("만회 방안")
    if c.target_finish is None:
        miss.append("만회 목표일")
    if not targets_of(s, c.catchup_seq):
        miss.append("대상 작업(1개 이상)")
    if miss:
        raise Invalid(", ".join(miss) + "을(를) 채우십시오.", [FieldError("head", None, None, ", ".join(miss) + "을(를) 채우십시오.")])


def request_approval(s: Session, *, catchup_seq: int, user_seq: int) -> WkCatchup:
    """`승인요청`(PM): 작성중·반려 → 승인요청. 프로젝트에 PMO가 없으면 PM이 `확정`해 바로 진행(4.5절)."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pm(s, p, user_seq)
    _open_project(s, p)
    st = status_of(c)
    if st not in ("작성중", "반려"):
        raise Conflict("작성중이거나 반려된 Catch-Up Plan만 승인요청할 수 있습니다.")
    _fill_defaults(s, c)
    _check_ready(s, c)
    _hold_all(s, c)
    now = clock.now()
    if not p.pmo_user_seq:
        c.status_cd, c.approver_seq, c.req_at, c.decided_at = cd(s, "3090", "진행"), None, now, now
        _log(s, c, "확정", user_seq, snapshot=True)
        return c
    c.status_cd, c.approver_seq, c.req_at = cd(s, "3090", "승인요청"), p.pmo_user_seq, now
    c.decided_at = c.decide_text = None
    lg = _log(s, c, "승인요청", user_seq)
    _notify(s, c, p, "승인 요청", [p.pmo_user_seq], lg.log_seq)
    return c


def approve(s: Session, *, catchup_seq: int, user_seq: int, text: str | None = None) -> WkCatchup:
    """PMO 승인: 승인요청 → 진행. 대상 작업 표 사본을 이력에 남긴다."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pmo(p, user_seq)
    if status_of(c) != "승인요청":
        raise Conflict("승인요청 상태의 Catch-Up Plan만 승인할 수 있습니다.")
    c.status_cd, c.decided_at, c.decide_text = cd(s, "3090", "진행"), clock.now(), (text or None)
    lg = _log(s, c, "승인", user_seq, text, snapshot=True)
    _notify(s, c, p, "승인", [p.pm_user_seq], lg.log_seq)
    return c


def reject(s: Session, *, catchup_seq: int, user_seq: int, text: str) -> WkCatchup:
    """PMO 반려(사유 필수): 승인요청 → 반려. 대상 Over-run은 확인(확인한 적이 있으면) 또는 등록으로 돌아간다."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pmo(p, user_seq)
    if status_of(c) != "승인요청":
        raise Conflict("승인요청 상태의 Catch-Up Plan만 반려할 수 있습니다.")
    if not (text or "").strip():
        raise Invalid("반려 사유를 적으십시오.", [FieldError("params", None, "text", "반려 사유는 필수입니다.")])
    c.status_cd, c.decided_at, c.decide_text = cd(s, "3090", "반려"), clock.now(), text.strip()[:2000]
    _release_all(s, c)
    lg = _log(s, c, "반려", user_seq, text.strip())
    _notify(s, c, p, "반려", [p.pm_user_seq], lg.log_seq)
    return c


# ---------------------------------------------------------------- 계획 변경안 열기 · 반영 표시


def open_draft(s: Session, *, catchup_seq: int, user_seq: int) -> dict[str, Any]:
    """`계획 변경안 열기`(PM, 진행·반영 전): 02 `open_plan_draft`에 대상 작업별 만회 후 계획을 넘긴다. 02가 `locked`를 주면 409."""
    from ..pj import services as pj
    from ..sy.access import can

    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pm(s, p, user_seq)
    if not can(s, user_seq, p.pjt_seq, "WB_EDIT"):
        raise Forbidden("WBS 편집 권한이 있어야 계획 변경안을 열 수 있습니다.")
    if status_of(c) != "진행":
        raise Conflict("승인된(진행) Catch-Up Plan만 계획 변경안을 열 수 있습니다.")
    if is_applied(c):
        raise Conflict("이미 계획에 반영된 Catch-Up Plan입니다.")
    rows = [{"task_key": t.task_key, "plan_from": t.new_from, "plan_to": t.new_to} for t in targets_of(s, catchup_seq)]
    res = pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=catchup_seq, rows=rows, requester_user_seq=user_seq)
    if not res.get("ok"):
        err = res.get("error")
        if err == "locked":
            who = user_names(s, [res.get("locked_by")]).get(res.get("locked_by"), "다른 사용자")
            since = res.get("locked_since")
            raise Conflict(f"{who}님이 {since:%Y-%m-%d %H:%M}부터 WBS를 편집 중입니다." if since else f"{who}님이 WBS를 편집 중입니다.", code="locked")
        if err == "forbidden":
            raise Forbidden("WBS를 편집할 수 없는 상태이거나 권한이 없습니다.")
        if err == "pending_other":
            raise Conflict("다른 Catch-Up Plan의 계획 변경안이 열려 있습니다. 먼저 저장하거나 닫아 주세요.")
        raise Conflict("계획 변경안을 열 수 없습니다.")
    c.draft_opened_at = clock.now()
    _log(s, c, "계획 변경안 열기", user_seq)
    return res


def applied(s: Session, *, catchup_seq: int, bl_no: str) -> dict[str, Any]:
    """`wk_catchup_applied`의 본문(7.11절): 반영 일시·변경계획 번호, 대상별 반영된 계획(02 작업 행), 대상 Over-run `계획반영`, 02 `recalc_forecast`. 한 번만."""
    from ..pj import services as pj

    def no(reason: str) -> dict:
        return {"ok": False, "reason": reason, "target_cnt": 0, "overrun_applied_cnt": 0}

    c = s.get(WkCatchup, catchup_seq)
    if c is None:
        return no("Catch-Up Plan을 찾을 수 없습니다.")
    if is_applied(c):
        return no(f"Catch-Up Plan {c.catchup_no}은(는) 이미 {c.applied_bl_no}로 반영되었습니다.")
    if status_of(c) != "진행":
        return no(f"Catch-Up Plan {c.catchup_no}이(가) {status_of(c)} 상태라 반영 표시를 하지 못했습니다.")
    now = clock.now()
    c.applied_at, c.applied_bl_no = now, bl_no
    n = on = 0
    for row in targets_of(s, catchup_seq):
        t = s.get(WbTask, row.task_seq)
        if t is not None:
            row.applied_from, row.applied_to = t.plan_from, t.plan_to
            if t.done_rate is not None and t.done_rate >= 100:
                row.act_to = t.act_to
                row.achieved_yn = bool(t.act_to and t.plan_to and t.act_to <= t.plan_to)
        n += 1
        o = s.get(WkOverrun, row.overrun_seq) if row.overrun_seq else None
        if o is not None and nm(o.status_cd) == "만회계획" and o.catchup_seq == catchup_seq:
            overrun.mark_applied(s, o, bl_no)
            on += 1
    s.flush()
    _log(s, c, "계획 반영", None, bl_no, snapshot=True)
    pj.recalc_forecast(s, pjt_seq=c.pjt_seq)
    return {"ok": True, "reason": None, "target_cnt": n, "overrun_applied_cnt": on}


# ---------------------------------------------------------------- 완료·취소


def _track(s: Session, c: WkCatchup) -> None:
    """대상 작업의 실적 완료·달성을 02 작업 행에서 다시 읽는다(100%가 된 것만). 기준 = 반영된 계획, 없으면 만회 후 계획."""
    for row in targets_of(s, c.catchup_seq):
        t = s.get(WbTask, row.task_seq)
        if t is not None and t.done_rate is not None and t.done_rate >= 100:
            row.act_to = t.act_to
            ref = row.applied_to or row.new_to or row.cur_to
            row.achieved_yn = bool(t.act_to and ref and t.act_to <= ref)
    s.flush()


def _result(s: Session, c: WkCatchup) -> str:
    ts = targets_of(s, c.catchup_seq)
    return "달성" if ts and all(t.achieved_yn for t in ts) else "미달성"


def complete(s: Session, *, catchup_seq: int, user_seq: int) -> WkCatchup:
    """`완료`(PM): 진행 → 완료. 결과(달성·미달성)를 정한다. 반영 전이면 만회계획 Over-run은 놓아 준다."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pm(s, p, user_seq)
    if status_of(c) != "진행":
        raise Conflict("진행 중인 Catch-Up Plan만 완료할 수 있습니다.")
    _finish(s, c, user_seq)
    return c


def _finish(s: Session, c: WkCatchup, actor: int | None) -> None:
    _track(s, c)
    c.status_cd, c.closed_at = cd(s, "3090", "완료"), clock.now()
    c.result_cd = cd(s, "3110", _result(s, c))
    _release_all(s, c)
    _log(s, c, "완료", actor, c.result_cd and nm(c.result_cd))


def auto_complete(s: Session, pjt_seq: int) -> int:
    """매일 배치 6번(7.9·7.11절): 진행 Catch-Up Plan의 대상이 모두 100% 승인되었으면 완료로 바꾸고 결과를 정한다. 바꾼 수."""
    n = 0
    sysu = system_user("시스템", session=s)
    for c in s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == pjt_seq, WkCatchup.status_cd == cd(s, "3090", "진행"))):
        ts = targets_of(s, c.catchup_seq)
        if not ts:
            continue
        tasks = [s.get(WbTask, t.task_seq) for t in ts]
        if all(t is not None and t.done_rate is not None and t.done_rate >= 100 for t in tasks):
            _finish(s, c, sysu)
            n += 1
    return n


def cancel(s: Session, *, catchup_seq: int, user_seq: int, text: str) -> WkCatchup:
    """`취소`(PM, 사유 필수): 작성중·반려·진행 → 취소. 만회계획 Over-run은 놓아 준다(계획반영은 그대로)."""
    c = get(s, catchup_seq)
    p = project_of(s, c.pjt_seq)
    _need_pm(s, p, user_seq)
    if status_of(c) not in ("작성중", "반려", "진행"):
        raise Conflict("작성중·반려·진행 상태의 Catch-Up Plan만 취소할 수 있습니다." if status_of(c) not in CLOSED else "이미 끝난 Catch-Up Plan입니다.")
    if not (text or "").strip():
        raise Invalid("취소 사유를 적으십시오.", [FieldError("params", None, "text", "취소 사유는 필수입니다.")])
    _do_cancel(s, c, user_seq, text.strip())
    return c


def _do_cancel(s: Session, c: WkCatchup, actor: int | None, text: str) -> None:
    c.status_cd, c.closed_at, c.cancel_text = cd(s, "3090", "취소"), clock.now(), text[:1000]
    _release_all(s, c)
    _log(s, c, "취소", actor, text)


def cancel_for_project(s: Session, pjt_seq: int, reason: str) -> int:
    """프로젝트 종료(7.16절): 작성중·승인요청·진행 Catch-Up Plan을 취소(사유 `프로젝트 종료`). 취소한 수."""
    sysu = system_user("시스템", session=s)
    n = 0
    for c in s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == pjt_seq, WkCatchup.status_cd.in_([cd(s, "3090", x) for x in LIVE]))):
        _do_cancel(s, c, sysu, reason)
        n += 1
    return n
