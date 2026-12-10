"""실적 입력·승인 요청·승인 처리 (PMS 03 7.1·7.2·7.3·7.16·7.17절, 4.2절 상태 전이).

모두 **부른 쪽 트랜잭션 안**에서 돈다(커밋하지 않는다). 권한은 01 `can`(8.3절 동작 코드) + 행 조건(담당자·지정 승인자·PM)을 여기서 다시 지킨다(화면에 기대지 않는다).
`wb_task`의 실적·상태 칸은 02 `update_task_actual`·`apply_task_states`로만 쓴다(개요 6.1절).

| 함수 | 하는 일 |
|---|---|
| `save_draft` | 작성 행 저장(7.1절 검사) |
| `start_task` | `작업시작`: 실적시작일만 바로 반영(출처 `작업시작`) |
| `request_approval` | 승인요청(7.2절 검사·승인자·자기 승인·`WK-APPROVE-REQ`) |
| `withdraw` | 회수(요청자, 진행중, ERP 출처 제외) |
| `approve` / `reject` | 승인 처리(7.3절) / 작업반려 |
| `pm_input` | 실적 탭의 PM·지정 승인자 입력(요청을 만들어 바로 승인) |
| `apply_gate_actual` | 04 게이트 판정이 부르는 반영(7.17절) |
| `on_project_status` | 프로젝트 관리 상태 변경(7.16절) |
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..pj.models import PjProject, WbTask
from ..sy.services import config, system_user
from . import judge, report
from .common import (
    HUNDRED, act_dept, assignees, blockers, cd, deliv_check, is_assignee, is_gate_task, is_leaf_alone, load_tasks, main_assignee,
    mgmt_name, nm, nt, project_of, pjt_params, rate1, site_name, task_by_key, task_by_seq, task_label, title_of, today, user_names,
    approver_of,
)
from .models import WkActualLog, WkActualReq, WkCatchup, WkCatchupTask, WkOverrun
from .progress import plan_rate_leaf

NOT_INPUT = "실적을 입력할 수 없는 작업입니다."
GATE_MSG = "게이트 심사로 완료됩니다."
PENDING_MSG = "승인 대기 중인 요청이 있습니다. 회수한 뒤 고쳐 주세요."


def _st(s: Session, name: str) -> str:
    return cd(s, "3030", name)


def _src(s: Session, name: str) -> str:
    return cd(s, "3040", name)


def _rate_int(v) -> int:
    try:
        n = Decimal(str(v))
    except Exception:  # noqa: BLE001
        raise Invalid("완료율은 0~100 정수여야 합니다.", [FieldError("params", None, "rate", "완료율은 0~100 정수여야 합니다.")]) from None
    if n != n.to_integral_value() or not (0 <= n <= 100):
        raise Invalid("완료율은 0~100 정수여야 합니다.", [FieldError("params", None, "rate", "완료율은 0~100 정수여야 합니다.")])
    return int(n)


# ---------------------------------------------------------------- 검사 (7.1·7.2절)


def check_target(s: Session, t: WbTask, p: PjProject, *, check_pending: bool = True) -> None:
    """7.1절 앞 세 검사: 대상·게이트 작업·진행중 요청. 막으면 `Conflict`(409)."""
    if not is_leaf_alone(s, t) or mgmt_name(s, p) in ("종료", "홀드") or (t.done_rate is not None and t.done_rate >= 100):
        raise Conflict(NOT_INPUT)
    if is_gate_task(s, t.task_seq):
        raise Conflict(GATE_MSG)
    if check_pending and s.scalar(select(WkActualReq.req_seq).where(
            WkActualReq.task_seq == t.task_seq, WkActualReq.req_status_cd == _st(s, "진행중")).limit(1)) is not None:
        raise Conflict(PENDING_MSG)


def check_values(t: WbTask, act_from: date | None, act_to: date | None, rate: int, *, block: str = "params", d: date | None = None) -> None:
    """7.1절 값 검사. 어기면 `Invalid`(422, 칸 오류 포함)."""
    d = d or today()
    errs: list[FieldError] = []

    def bad(field: str, msg: str):
        errs.append(FieldError(block, None, field, msg))

    if act_to is not None and act_from is not None and act_to < act_from:
        bad("act_to", "실적 완료일은 실적 시작일보다 빠를 수 없습니다.")
    if (act_from is not None and act_from > d) or (act_to is not None and act_to > d):
        bad("act_to" if act_to is not None and act_to > d else "act_from", "실적 날짜는 오늘 이후일 수 없습니다.")
    if act_to is not None and rate < 100:
        bad("rate", "실적 완료일이 있으면 완료율은 100이어야 합니다.")
    if rate >= 100 and act_to is None:
        bad("act_to", "완료율 100이면 실적 완료일이 필요합니다.")
    if rate > 0 and act_from is None:
        bad("act_from", "완료율이 0보다 크면 실적 시작일이 필요합니다.")
    if (t.is_milestone or t.plan_days == 0) and rate not in (0, 100):
        bad("rate", "마일스톤의 완료율은 0 또는 100입니다.")
    if errs:
        raise Invalid(errs[0].message, errs)


def check_request_rules(s: Session, t: WbTask, *, rate: int) -> str | None:
    """7.2절 3·4: 필수 산출물, 100%의 미결 NCR. 막는 사유 문장 또는 None."""
    info = deliv_check(s, [t.task_seq]).get(t.task_seq) or {}
    if info.get("is_required") and not info.get("registered"):
        return f"{title_of(s, t)}의 필수 산출물이 등록되지 않아 승인요청할 수 없습니다."
    if rate >= 100:
        b = blockers(s, [t.task_key]).get(t.task_key) or {}
        if b.get("block_100"):
            nos = ", ".join(str(n.get("ncr_no")) for n in (b.get("ncrs") or []) if n.get("ncr_no")) or "-"
            return f"미결 NCR {nos}가 있어 100%로 올릴 수 없습니다. NCR이 종결되면 승인할 수 있습니다."
    return None


def input_role(s: Session, user_seq: int, t: WbTask, p: PjProject | None = None) -> str | None:
    """실적을 넣을 수 있는 사람의 종류: `담당자`(`WK_ACTUAL` + 담당) / `승인자`(`WK_APPROVE` + PM 또는 지정 승인자, 5.7절 PM 입력) / None."""
    from ..sy.access import can

    p = p or project_of(s, t.pjt_seq)
    if is_assignee(s, t.task_seq, user_seq) and can(s, user_seq, p.pjt_seq, "WK_ACTUAL"):
        return "담당자"
    if can(s, user_seq, p.pjt_seq, "WK_APPROVE") and (user_seq == p.pm_user_seq or user_seq == approver_of(s, t, p)):
        return "승인자"
    return None


def _need_assignee(s: Session, t: WbTask, p: PjProject, user_seq: int) -> None:
    from ..sy.access import can

    if not (is_assignee(s, t.task_seq, user_seq) and can(s, user_seq, p.pjt_seq, "WK_ACTUAL")):
        raise Forbidden("담당자만 할 수 있습니다.")


# ---------------------------------------------------------------- 이력·요청 행 도우미


def _vals(act_from, act_to, rate) -> str:
    return json.dumps({"act_from": act_from.isoformat() if act_from else None, "act_to": act_to.isoformat() if act_to else None, "rate": rate},
                      ensure_ascii=False)


def _log(s: Session, req: WkActualReq | None, task_seq: int, action: str, actor: int | None, frm: str | None, to: str | None, *,
         comment: str | None = None, values: tuple | None = None) -> WkActualLog:
    row = WkActualLog(req_seq=req.req_seq if req else None, task_seq=task_seq, action=action, actor_seq=actor,
                      act_dept_seq=act_dept(actor, s), acted_at=clock.now(), from_status_cd=frm, to_status_cd=to,
                      values_json=_vals(*values) if values else None, comment=comment)
    s.add(row)
    s.flush()
    return row


def _approved_rate(t: WbTask) -> int:
    return int(t.done_rate or 0)


def _draft(s: Session, task_seq: int) -> WkActualReq | None:
    return s.scalars(select(WkActualReq).where(WkActualReq.task_seq == task_seq, WkActualReq.req_status_cd == _st(s, "작성"))).first()


def _doing(s: Session, task_seq: int) -> WkActualReq | None:
    return s.scalars(select(WkActualReq).where(WkActualReq.task_seq == task_seq, WkActualReq.req_status_cd == _st(s, "진행중"))).first()


def _req_text(req: WkActualReq) -> str:
    return f"{req.before_rate if req.before_rate is not None else 0}% → {req.rate}%"


def _values_text(af, at, rate) -> str:
    return f"실적 시작 {af.isoformat() if af else '-'} · 실적 완료 {at.isoformat() if at else '-'} · 완료율 {rate}%"


def _new_draft(s: Session, t: WbTask, *, user_seq: int, af, at, rate, memo=None, before_text=None, after_text=None,
               prev: int | None = None) -> WkActualReq:
    br = _approved_rate(t)
    r = WkActualReq(pjt_seq=t.pjt_seq, task_seq=t.task_seq, task_key=t.task_key, source_cd=_src(s, "담당자"), req_status_cd=_st(s, "작성"),
                    requester_seq=user_seq, act_dept_seq=act_dept(user_seq, s), before_from=t.act_from, before_to=t.act_to, before_rate=br,
                    act_from=af, act_to=at, rate=rate, rate_down_yn=rate < br, memo=memo, before_text=before_text, after_text=after_text,
                    last_saved_by=user_seq, prev_req_seq=prev)
    s.add(r)
    s.flush()
    return r


# ---------------------------------------------------------------- 7.1 저장·작업시작


def save_draft(s: Session, *, task_seq: int, user_seq: int, act_from: date | None, act_to: date | None, rate, memo: str | None = None) -> WkActualReq:
    """`Update`·실적 탭 `저장`: 작성 행에 저장한다(없으면 만든다). 바로 반영되지 않는다."""
    t = task_by_seq(s, task_seq)
    p = project_of(s, t.pjt_seq)
    _need_assignee(s, t, p, user_seq)
    check_target(s, t, p)
    rate = _rate_int(rate)
    check_values(t, act_from, act_to, rate, block="sheet1")
    r = _draft(s, t.task_seq)
    if r is None:
        r = _new_draft(s, t, user_seq=user_seq, af=act_from, at=act_to, rate=rate, memo=memo)
    else:
        br = _approved_rate(t)
        r.before_from, r.before_to, r.before_rate = t.act_from, t.act_to, br
        r.act_from, r.act_to, r.rate, r.rate_down_yn = act_from, act_to, rate, rate < br
        if memo is not None:
            r.memo = memo
        r.last_saved_by = user_seq
    s.flush()
    _log(s, r, t.task_seq, "작성", user_seq, None, r.req_status_cd, values=(act_from, act_to, rate))
    return r


def start_task(s: Session, *, task_seq: int, user_seq: int) -> dict:
    """`작업시작`: 실적시작일을 오늘로 바로 반영한다(승인 없음, 7.1절 끝). 대상·게이트·진행중 요청만 본다."""
    from ..pj import services as pj

    t = task_by_seq(s, task_seq)
    p = project_of(s, t.pjt_seq)
    _need_assignee(s, t, p, user_seq)
    if config("wk.task_start_button", True, session=s) is False:
        raise Conflict("`작업시작` 버튼을 쓰지 않도록 설정되어 있습니다.")
    check_target(s, t, p)
    if t.act_from is not None:
        raise Conflict("이미 실적 시작일이 있습니다.")
    d = today()
    log = _log(s, None, t.task_seq, "작업시작", user_seq, None, None, values=(d, t.act_to, _approved_rate(t)))
    dr = _draft(s, t.task_seq)
    if dr is not None:
        dr.act_from = d
        dr.before_from = d
    res = pj.update_task_actual(s, task_key=t.task_key, act_from=d, act_to=None, done_rate=None, status_cd=None, prog_status_cd=None,
                                source="작업시작", src_key=log.log_seq, by_user_seq=user_seq)
    rj = judge.rejudge_project(s, p.pjt_seq)
    return {"act_from": d, "updated_rows": res.get("updated_rows"), "judge": rj["judge"], "log_seq": log.log_seq}


# ---------------------------------------------------------------- 7.2 승인 요청


def request_approval(s: Session, *, task_seqs: list[int], user_seq: int, before_text: str | None = None, after_text: str | None = None,
                     files: list[tuple[str, bytes]] | None = None) -> dict[str, Any]:
    """고른 줄(작성 행)을 승인요청한다(03-02 `저장`). 막힌 줄은 건너뛰고 사유를 모아 돌려준다(5.2절).

    반환: `{"requested": [req_seq…](진행중이 된 것, 자기 승인 포함), "approved": [req_seq…](요청자가 승인자라 바로 승인한 것),
    "skipped": [{task_seq, task_name, reason}](작성 행이 없거나 이미 진행중), "blocked": [{task_seq, task_name, reason}](7.1·7.2절 검사에 걸림)}`.
    완료율이 낮아지는 줄이 있는데 `변경 후`가 비면 `Invalid`. `files`는 한 줄만 고른 때만 04 `file_put`(주인 종류 `승인 요청`)으로 올린다.
    """
    out: dict[str, Any] = {"requested": [], "approved": [], "skipped": [], "blocked": []}
    plan = []
    for seq in dict.fromkeys(task_seqs):
        t = task_by_seq(s, seq)
        p = project_of(s, t.pjt_seq)
        _need_assignee(s, t, p, user_seq)
        name = task_label(s, t)
        dr = _draft(s, seq)
        if dr is None or _doing(s, seq) is not None:
            out["skipped"].append({"task_seq": seq, "task_name": name,
                                   "reason": PENDING_MSG if _doing(s, seq) is not None else "작성한 실적이 없습니다(미요청 줄이 아닙니다)."})
            continue
        plan.append((t, p, dr, name))
    for t, p, dr, name in plan:
        if dr.rate < _approved_rate(t) and not (after_text or "").strip():
            raise Invalid(f"완료율이 낮아집니다({_approved_rate(t)} → {dr.rate}). 사유를 적어 주세요.",
                          [FieldError("params", None, "after_text", f"완료율이 낮아집니다({_approved_rate(t)} → {dr.rate}). 사유를 적어 주세요.")])
    for t, p, dr, name in plan:
        try:
            check_target(s, t, p, check_pending=False)
            check_values(t, dr.act_from, dr.act_to, dr.rate)
            why = check_request_rules(s, t, rate=dr.rate)
            if why:
                raise Conflict(why)
            approver = approver_of(s, t, p)
            if approver is None:
                raise Conflict("승인자를 찾을 수 없습니다. PM을 지정해 주세요.")
        except (Conflict, Invalid) as e:
            out["blocked"].append({"task_seq": t.task_seq, "task_name": name, "reason": e.message})
            continue
        br = _approved_rate(t)
        dr.before_from, dr.before_to, dr.before_rate, dr.rate_down_yn = t.act_from, t.act_to, br, dr.rate < br
        dr.before_text = (before_text or "").strip() or f"마지막 승인 값: {_values_text(t.act_from, t.act_to, br)}"
        dr.after_text = (after_text or "").strip() or f"요청 값: {_values_text(dr.act_from, dr.act_to, dr.rate)}"
        dr.approver_seq, dr.req_status_cd, dr.req_at = approver, _st(s, "진행중"), clock.now()
        s.flush()
        _log(s, dr, t.task_seq, "승인요청", user_seq, _st(s, "작성"), dr.req_status_cd, values=(dr.act_from, dr.act_to, dr.rate))
        out["requested"].append(dr.req_seq)
        if files and len(plan) == 1:
            from pms.modules.gr import services as gr

            for fname, data in files:
                gr.file_put(s, owner_kind="승인 요청", owner_key=dr.req_seq, file_name=fname, data=data, pjt_seq=p.pjt_seq, user_seq=user_seq)
        if approver == user_seq:  # 7.2절 6: 자기 승인
            _approve_core(s, dr, t, p, user_seq, text="본인 입력 승인", proxy=False, edit=None)
            out["approved"].append(dr.req_seq)
        else:
            _notify_request(s, dr, t, p, [approver], dedup=f"{t.task_key}:{dr.req_seq}")
    return out


def _notify_request(s: Session, req: WkActualReq, t: WbTask, p: PjProject, recipients: list[int], *, dedup: str) -> None:
    names = user_names(s, [req.requester_seq])
    nt(s, "WK-APPROVE-REQ", recipients, {"pjt_seq": p.pjt_seq, "ref_table": "wk_actual_req", "ref_seq": req.req_seq, "task_key": t.task_key},
       {**pjt_params(p), "task_name": title_of(s, t), "requester_name": names.get(req.requester_seq, ""), "req_text": _req_text(req),
        "req_seq": req.req_seq}, dedup)


def withdraw(s: Session, *, req_seq: int, user_seq: int) -> WkActualReq:
    """회수: 요청자만, 진행중일 때, ERP 출처 제외. 회수 상태로 바꾸고 같은 값의 새 작성 행을 만든다."""
    req = s.get(WkActualReq, req_seq)
    if req is None:
        raise NotFound("요청을 찾을 수 없습니다.")
    if req.requester_seq != user_seq:
        raise Forbidden("요청한 사람만 회수할 수 있습니다.")
    if req.req_status_cd != _st(s, "진행중"):
        raise Conflict("진행중인 요청만 회수할 수 있습니다.")
    if req.source_cd == _src(s, "ERP 제작 실적"):
        raise Conflict("ERP 제작 실적 요청은 회수할 수 없습니다. 승인자가 반려합니다.")
    t = task_by_seq(s, req.task_seq)
    frm = req.req_status_cd
    req.req_status_cd, req.withdrawn_at = _st(s, "회수"), clock.now()
    s.flush()
    _log(s, req, req.task_seq, "회수", user_seq, frm, req.req_status_cd, values=(req.act_from, req.act_to, req.rate))
    _redraft(s, req, t, user_seq)
    return req


def _redraft(s: Session, req: WkActualReq, t: WbTask, user_seq: int) -> None:
    """반려·회수 뒤 같은 값을 담은 새 작성 행(4.2절). ERP 출처는 담당자의 초안이 아니므로 만들지 않고, 이미 작성 행이 있으면 그대로 둔다."""
    if req.source_cd == _src(s, "ERP 제작 실적") or _draft(s, t.task_seq) is not None:
        return
    d = _new_draft(s, t, user_seq=req.requester_seq, af=req.act_from, at=req.act_to, rate=req.rate, memo=req.memo,
                   before_text=req.before_text, after_text=req.after_text, prev=req.req_seq)
    d.last_saved_by = user_seq
    s.flush()


# ---------------------------------------------------------------- 7.3 승인 처리


def _decider_check(s: Session, req: WkActualReq, p: PjProject, user_seq: int) -> bool:
    """처리자 검사(`WK_APPROVE` + 지정 승인자/PM). 반환: PM 대리 처리인가."""
    from ..sy.access import can

    if not can(s, user_seq, p.pjt_seq, "WK_APPROVE"):
        raise Forbidden("이 프로젝트에서 실적을 승인할 수 없습니다.")
    if user_seq == req.approver_seq:
        return False
    if user_seq == p.pm_user_seq and bool(config("wk.pm_can_approve_all", True, session=s)):
        return True
    raise Forbidden("지정된 승인자나 PM만 처리할 수 있습니다.")


def approve(s: Session, *, req_seq: int, user_seq: int, text: str | None = None, edit: dict | None = None) -> dict[str, Any]:
    """`작업승인` 한 건(7.3절). `edit` = `{act_from, act_to, rate}`: ERP 출처만 승인자가 값을 고쳐 승인(이력 `승인자 수정`)."""
    req = s.get(WkActualReq, req_seq)
    if req is None:
        raise NotFound("요청을 찾을 수 없습니다.")
    t = task_by_seq(s, req.task_seq)
    p = project_of(s, t.pjt_seq)
    proxy = _decider_check(s, req, p, user_seq)
    return _approve_core(s, req, t, p, user_seq, text=text, proxy=proxy, edit=edit)


def _approve_core(s: Session, req: WkActualReq, t: WbTask, p: PjProject, actor: int, *, text: str | None, proxy: bool, edit: dict | None) -> dict:
    if req.req_status_cd != _st(s, "진행중"):
        raise Conflict("진행중인 요청만 승인할 수 있습니다.")
    if mgmt_name(s, p) == "홀드":
        raise Conflict("홀드 프로젝트입니다.")
    if mgmt_name(s, p) == "종료":
        raise Conflict("종료된 프로젝트입니다.")
    is_erp = req.source_cd == _src(s, "ERP 제작 실적")
    if edit:
        new = (edit.get("act_from", req.act_from), edit.get("act_to", req.act_to), _rate_int(edit.get("rate", req.rate)))
        if new != (req.act_from, req.act_to, req.rate):
            if not is_erp:
                raise Conflict("담당자가 낸 요청은 고칠 수 없습니다. 반려해 주세요.")
            req.act_from, req.act_to, req.rate = new
            br = _approved_rate(t)
            req.rate_down_yn = req.rate < br
            req.edited_by_approver_yn = True
            s.flush()
            _log(s, req, t.task_seq, "승인자 수정", actor, req.req_status_cd, req.req_status_cd, comment=text, values=new)
    af, at, rate = req.act_from, req.act_to, int(req.rate)
    if is_erp and t.act_from is not None and (af is None or af > t.act_from):
        af = t.act_from  # 7.12절: 담당자의 `작업시작`이 실제 착수라 이른 날을 쓴다
    check_values(t, af, at, rate, block="params")
    why = check_request_rules(s, t, rate=rate) if rate >= 100 else None
    if why:
        raise Conflict(why)
    frm = req.req_status_cd
    req.act_from = af
    req.req_status_cd, req.decided_by, req.decided_dept_seq, req.decided_at = _st(s, "승인완료"), actor, act_dept(actor, s), clock.now()
    req.decide_text, req.proxy_yn = text, proxy
    req.period_no = report.period_of(s, today())["period_no"]
    s.flush()
    _log(s, req, t.task_seq, "승인", actor, frm, req.req_status_cd, comment=("PM 대리 처리" if proxy else None) if not text else (f"PM 대리 처리: {text}" if proxy else text),
         values=(af, at, rate))
    _post_approval(s, req, t, p, actor, source="승인", close_issue=True)
    if req.requester_seq != actor:
        _notify_result(s, req, t, p, actor, "승인완료")
    return {"req_seq": req.req_seq, "task_seq": t.task_seq, "rate": rate, "proxy": proxy}


def _post_approval(s: Session, req: WkActualReq, t: WbTask, p: PjProject, actor: int, *, source: str, close_issue: bool) -> None:
    """7.3절 3~7(`wk_apply_actual`도 같다): 판정 → 02 `update_task_actual` → 재판정 → 100%면 정리 → 진척 통지."""
    from ..pj import services as pj
    from .services import wk_project_delay_get

    d = today()
    rate, af, at = int(req.rate), req.act_from, req.act_to
    before = wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=d)["judge"]
    if rate >= 100:  # 완료한 작업의 Over-run은 먼저 종료해 예상 일정에 남지 않게 한다
        codes = [cd(s, "3070", n) for n in ("등록", "확인", "만회계획", "계획반영")]
        for o in s.scalars(select(WkOverrun).where(WkOverrun.task_seq == t.task_seq, WkOverrun.status_cd.in_(codes))):
            o.status_cd, o.closed_at, o.close_reason = cd(s, "3070", "종료"), clock.now(), "작업 완료"
        s.flush()
    ov = judge.open_overruns(s, p.pjt_seq).get(t.task_seq)
    pr = plan_rate_leaf(d, t.plan_from, t.plan_to, bool(t.is_milestone) or t.plan_days == 0)
    ls = judge.leaf_state(d, done_rate=rate, act_from=af, plan_from=t.plan_from, plan_to=t.plan_to, plan_rate=pr,
                          overrun_effective=bool(ov and nm(ov.status_cd) in ("등록", "확인", "만회계획")))
    pj.update_task_actual(s, task_key=t.task_key, act_from=af, act_to=at, done_rate=rate, status_cd=cd(s, "3010", ls["status"]),
                          prog_status_cd=cd(s, "3020", ls["work"]), source=source, src_key=req.req_seq, by_user_seq=actor)
    rj = judge.rejudge_project(s, p.pjt_seq)
    if rj["judge"] != before:
        pj.judge_project_status(s, pjt_seq=p.pjt_seq, reason="실적 반영", by_user_seq=actor)
    if rate >= 100:
        if close_issue:
            try:
                from pms.modules.gr import services as gr

                gr.issue_close(s, src_cd="작업 지연", src_key=str(t.task_seq), reason="작업 100% 완료 승인 — 자동 종료",
                               acted_by=system_user("시스템", session=s))
            except ImportError:
                pass
            st = rj["states"].get(t.task_seq)
            if st is not None:
                st.delay_issue_seq = None
        for ct in s.scalars(select(WkCatchupTask).join(WkCatchup, WkCatchup.catchup_seq == WkCatchupTask.catchup_seq)
                            .where(WkCatchupTask.task_seq == t.task_seq, WkCatchup.status_cd == cd(s, "3090", "진행"))):
            ct.act_to = at
            ref = ct.applied_to or ct.new_to or ct.cur_to
            ct.achieved_yn = (at <= ref) if (at and ref) else None
        s.flush()
    report.record_progress(s, pjt_seq=p.pjt_seq, leaf_task_seqs=[t.task_seq], actor_seq=actor, d=d)


def _notify_result(s: Session, req: WkActualReq, t: WbTask, p: PjProject, actor: int, result: str) -> None:
    recipients = [req.requester_seq]
    if req.source_cd == _src(s, "ERP 제작 실적"):
        recipients = [main_assignee(s, t.task_seq) or p.pm_user_seq or req.requester_seq]
    recipients = [r for r in recipients if r != actor]
    nt(s, "WK-APPROVE-RESULT", recipients, {"pjt_seq": p.pjt_seq, "ref_table": "wk_actual_req", "ref_seq": req.req_seq, "task_key": t.task_key},
       {**pjt_params(p), "site_name": site_name(s), "task_name": title_of(s, t), "result": result, "req_text": _req_text(req),
        "decider_name": user_names(s, [actor]).get(actor, ""), "decide_text": req.decide_text or "", "task_key": t.task_key},
       f"{req.req_seq}:{result}")


def reject(s: Session, *, req_seq: int, user_seq: int, text: str) -> dict[str, Any]:
    """`작업반려`: 처리자 검사 → 반려(내용 필수) → 같은 값의 새 작성 행 → 요청자 알림(7.3절 끝)."""
    req = s.get(WkActualReq, req_seq)
    if req is None:
        raise NotFound("요청을 찾을 수 없습니다.")
    t = task_by_seq(s, req.task_seq)
    p = project_of(s, t.pjt_seq)
    proxy = _decider_check(s, req, p, user_seq)
    if req.req_status_cd != _st(s, "진행중"):
        raise Conflict("진행중인 요청만 반려할 수 있습니다.")
    if not (text or "").strip():
        raise Invalid("작업반려 내용은 필수입니다.", [FieldError("params", None, "text", "작업반려 내용은 필수입니다.")])
    frm = req.req_status_cd
    req.req_status_cd, req.decided_by, req.decided_dept_seq, req.decided_at = _st(s, "반려"), user_seq, act_dept(user_seq, s), clock.now()
    req.decide_text, req.proxy_yn = text.strip(), proxy
    s.flush()
    _log(s, req, t.task_seq, "반려", user_seq, frm, req.req_status_cd, comment=text.strip(), values=(req.act_from, req.act_to, req.rate))
    _redraft(s, req, t, user_seq)
    _notify_result(s, req, t, p, user_seq, "반려")
    return {"req_seq": req.req_seq, "task_seq": t.task_seq, "proxy": proxy}


# ---------------------------------------------------------------- 5.7 PM·지정 승인자 입력

def pm_input(s: Session, *, task_seq: int, user_seq: int, act_from: date | None, act_to: date | None, rate, memo: str | None = None) -> dict:
    """실적 탭 `저장`(PM·지정 승인자): 출처 `PM 입력` 요청을 만들어 바로 승인한다(이력 `승인요청`·`승인`, 내용 `본인 입력 승인`)."""
    t = task_by_seq(s, task_seq)
    p = project_of(s, t.pjt_seq)
    if input_role(s, user_seq, t, p) != "승인자":
        raise Forbidden("PM 또는 지정 승인자만 할 수 있습니다.")
    check_target(s, t, p)
    rate = _rate_int(rate)
    check_values(t, act_from, act_to, rate, block="params")
    why = check_request_rules(s, t, rate=rate)
    if why:
        raise Conflict(why)
    br = _approved_rate(t)
    req = WkActualReq(pjt_seq=t.pjt_seq, task_seq=t.task_seq, task_key=t.task_key, source_cd=_src(s, "PM 입력"), req_status_cd=_st(s, "진행중"),
                      requester_seq=user_seq, act_dept_seq=act_dept(user_seq, s), approver_seq=user_seq, before_from=t.act_from,
                      before_to=t.act_to, before_rate=br, act_from=act_from, act_to=act_to, rate=rate, rate_down_yn=rate < br, memo=memo,
                      before_text=f"마지막 승인 값: {_values_text(t.act_from, t.act_to, br)}",
                      after_text=(memo or f"요청 값: {_values_text(act_from, act_to, rate)}"), last_saved_by=user_seq, req_at=clock.now())
    s.add(req)
    s.flush()
    _log(s, req, t.task_seq, "승인요청", user_seq, None, req.req_status_cd, values=(act_from, act_to, rate))
    return _approve_core(s, req, t, p, user_seq, text="본인 입력 승인", proxy=False, edit=None)


# ---------------------------------------------------------------- 7.17 게이트 작업 실적 반영


def apply_gate_actual(s: Session, *, task_key: str, act_from: date | None, act_to: date | None, rate: int, source: str, actor_seq: int,
                      gate_seq: int | None = None) -> dict[str, Any]:
    """`wk_apply_actual` 본문. 거부는 예외가 아니라 `{"ok": False, "req_seq": None, "reason": …}`로 돌려준다(04가 판정을 저장하지 않는다)."""
    def no(why: str) -> dict:
        return {"ok": False, "req_seq": None, "reason": why}

    t = s.scalars(select(WbTask).where(WbTask.task_key == task_key)).first()
    if t is None:
        return no("작업을 찾을 수 없습니다.")
    p = project_of(s, t.pjt_seq)
    if source != "게이트":
        return no("실적 출처는 게이트여야 합니다.")
    if not is_leaf_alone(s, t) or not is_gate_task(s, t.task_seq):
        return no("말단 게이트 작업이 아닙니다.")
    if mgmt_name(s, p) in ("종료", "홀드"):
        return no("종료되었거나 홀드된 프로젝트입니다.")
    if _doing(s, t.task_seq) is not None:
        return no(PENDING_MSG)
    br = _approved_rate(t)
    now = clock.now()
    req = WkActualReq(pjt_seq=t.pjt_seq, task_seq=t.task_seq, task_key=t.task_key, source_cd=_src(s, "게이트"), req_status_cd=_st(s, "승인완료"),
                      requester_seq=actor_seq, act_dept_seq=act_dept(actor_seq, s), approver_seq=actor_seq, before_from=t.act_from,
                      before_to=t.act_to, before_rate=br, act_from=act_from, act_to=act_to, rate=int(rate), rate_down_yn=int(rate) < br,
                      gate_seq=gate_seq, req_at=now, decided_by=actor_seq, decided_dept_seq=act_dept(actor_seq, s), decided_at=now,
                      period_no=report.period_of(s, today())["period_no"], last_saved_by=actor_seq)
    s.add(req)
    s.flush()
    _log(s, req, t.task_seq, "게이트 반영", actor_seq, None, req.req_status_cd, values=(act_from, act_to, int(rate)))
    _post_approval(s, req, t, p, actor_seq, source="게이트", close_issue=False)
    return {"ok": True, "req_seq": req.req_seq, "reason": None}


# ---------------------------------------------------------------- 7.16 프로젝트 관리 상태가 바뀔 때


def on_project_status(s: Session, *, pjt_seq: int, mgmt_status: str) -> dict[str, Any]:
    out = {"requests_withdrawn": 0, "drafts_deleted": 0, "overruns_closed": 0, "catchups_canceled": 0, "report_closed": False, "rejudged": False}
    if mgmt_status == "홀드":
        return out  # 판정·지연 이슈·알림 대상에서 빼는 것은 판정·배치가 관리 상태를 보고 한다. 진행중 요청은 그대로 두고 승인만 막는다.
    if mgmt_status == "종료":
        sysu = system_user("시스템", session=s)
        for r in s.scalars(select(WkActualReq).where(WkActualReq.pjt_seq == pjt_seq, WkActualReq.req_status_cd == _st(s, "진행중"))):
            frm = r.req_status_cd
            r.req_status_cd, r.withdrawn_at = _st(s, "회수"), clock.now()
            s.flush()
            _log(s, r, r.task_seq, "시스템 회수", sysu, frm, r.req_status_cd, comment="프로젝트 종료")
            out["requests_withdrawn"] += 1
        drafts = list(s.scalars(select(WkActualReq).where(WkActualReq.pjt_seq == pjt_seq, WkActualReq.req_status_cd == _st(s, "작성"))))
        for r in drafts:
            s.execute(delete(WkActualLog).where(WkActualLog.req_seq == r.req_seq))
            s.delete(r)
            out["drafts_deleted"] += 1
        s.flush()
        from . import catchup, overrun  # 7.16절: 열린 Over-run 종료와 작성중·승인요청·진행 Catch-Up 취소(사유 `프로젝트 종료`)

        out["overruns_closed"] = overrun.close_open(s, pjt_seq, "프로젝트 종료")
        out["catchups_canceled"] = catchup.cancel_for_project(s, pjt_seq, "프로젝트 종료")
        from .models import WkProgressReport

        for rep in s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == pjt_seq, WkProgressReport.status == "열림")):
            if report.close_period(s, pjt_seq, rep.period_no)["closed"]:
                out["report_closed"] = True
        return out
    judge.rejudge_project(s, pjt_seq)  # 다시 진행(홀드 해제·완료취소): 그날 바로 한 번 판정한다
    out["rejudged"] = True
    return out
