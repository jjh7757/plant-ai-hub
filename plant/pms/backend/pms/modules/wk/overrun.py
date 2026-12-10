"""Over-run 등록·확인·취소·종료 (PMS 03 4.4·5.3·7.10절).

모두 **부른 쪽 트랜잭션 안**에서 돈다(커밋하지 않는다). 권한은 01 `can`(8.3절 동작 코드) + 행 조건(담당자·PM)을 여기서 다시 지킨다(화면에 기대지 않는다).
WBS 계획은 바꾸지 않는다. 등록·대체·취소·계획반영 때마다 02 `recalc_forecast`를 부르고 03 `rejudge_project`로 작업 판정을 갱신한다(7.10절).

| 함수 | 하는 일 |
|---|---|
| `register` | 등록(담당자). 앞선 열린 건은 `대체`, 만회계획 상태면 막는다. 14일 이상이면 `WK-OVERRUN-2W` |
| `confirm` | `확인`(PM) |
| `cancel` | `등록 취소`(등록자, 상태 `등록`일 때만) |
| `close_open` | 프로젝트 종료 때 열린 Over-run 종료(7.16절) |
| `hold_for_catchup` / `release_from_catchup` / `mark_applied` | Catch-Up Plan이 부르는 상태 전이(4.4절) |
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, FieldError, Forbidden, Invalid, NotFound

from ..pj.models import PjProject, WbTask
from ..sy.models import NtItem, SyCode
from . import judge
from .common import (
    OVERRUN_EFFECTIVE, OVERRUN_OPEN, act_dept, cd, cfg_int, is_assignee, is_gate_task, is_leaf_alone, mgmt_name, nm, nt, project_of, pjt_params,
    site_name, task_by_seq, title_of, today, user_names,
)
from .models import WkCatchup, WkOverrun, WkOverrunRef

REF_TYPES = ("NCR", "조달", "이슈")

STATE_MSG = {
    "확인": "이미 확인한 Over-run입니다.",
    "만회계획": "Catch-Up Plan에서 검토 중인 Over-run입니다.",
    "계획반영": "변경계획에 반영된 Over-run입니다.",
    "종료": "이미 종료된 Over-run입니다.",
    "취소": "취소된 Over-run입니다.",
}


def get(s: Session, overrun_seq: int) -> WkOverrun:
    o = s.get(WkOverrun, overrun_seq)
    if o is None:
        raise NotFound("Over-run을 찾을 수 없습니다.")
    return o


def status_of(o: WkOverrun) -> str | None:
    return nm(o.status_cd)


def open_codes(s: Session, names: tuple[str, ...] = OVERRUN_OPEN) -> list[str]:
    return [cd(s, "3070", n) for n in names]


def open_of_task(s: Session, task_seq: int, names: tuple[str, ...] = OVERRUN_OPEN) -> list[WkOverrun]:
    return list(s.scalars(select(WkOverrun).where(WkOverrun.task_seq == task_seq, WkOverrun.status_cd.in_(open_codes(s, names)))
                          .order_by(WkOverrun.overrun_seq)))


def refs_of(s: Session, overrun_seq: int) -> list[WkOverrunRef]:
    return list(s.scalars(select(WkOverrunRef).where(WkOverrunRef.overrun_seq == overrun_seq).order_by(WkOverrunRef.serl)))


def ref_text(s: Session, overrun_seq: int) -> str:
    return ", ".join(r.ref_label or f"{r.ref_type} {r.ref_seq}" for r in refs_of(s, overrun_seq))


def _recalc(s: Session, pjt_seq: int) -> None:
    """등록·대체·취소·계획반영 뒤: 02 예상 일정 다시 계산 → 03 작업 판정 갱신(7.10절)."""
    from ..pj import services as pj

    pj.recalc_forecast(s, pjt_seq=pjt_seq)
    judge.rejudge_project(s, pjt_seq)


# ---------------------------------------------------------------- 입력 검사


def _cause(s: Session, v: str | None) -> str:
    if not v:
        raise Invalid("원인 구분을 고르십시오.", [FieldError("params", None, "cause_cd", "원인 구분은 필수입니다.")])
    v = str(v).strip()
    if len(v) == 7 and v.isdigit():
        row = s.get(SyCode, v)
        if row is not None and row.major_cd == "3060":
            return v
    else:
        try:
            return code("3060", v, session=s)
        except LookupError:
            pass
    raise Invalid("원인 구분이 올바르지 않습니다.", [FieldError("params", None, "cause_cd", "원인 구분이 올바르지 않습니다.")])


def _days(plan_to: date, days, expect) -> tuple[int, date]:
    """추가 필요 기간과 예상 완료일은 서로 계산한다(5.3절). 둘 다 오면 기간이 기준이고 예상 완료일은 다시 계산한다."""
    if days in (None, "") and expect in (None, ""):
        raise Invalid("추가 필요 기간 또는 예상 완료일을 넣으십시오.", [FieldError("params", None, "overrun_days", "추가 필요 기간은 필수입니다.")])
    if days in (None, ""):
        e = expect if isinstance(expect, date) else date.fromisoformat(str(expect)[:10])
        days = (e - plan_to).days
    try:
        n = int(days)
    except (TypeError, ValueError):
        raise Invalid("추가 필요 기간은 숫자여야 합니다.", [FieldError("params", None, "overrun_days", "추가 필요 기간은 숫자여야 합니다.")]) from None
    if not 1 <= n <= 365:
        raise Invalid("추가 필요 기간은 1일부터 365일까지입니다.", [FieldError("params", None, "overrun_days", "1~365일로 넣으십시오.")])
    return n, plan_to + timedelta(days=n)


def _label(s: Session, pjt_seq: int, ref_type: str, ref_seq: int) -> str:
    """관련 근거의 표시 문구 사본(6.5절). 05가 없거나 못 찾으면 `구분 번호`."""
    try:
        if ref_type == "NCR":
            from pms.modules.mf import services as mf

            for r in mf.list_ncr(s, pjt_seq=pjt_seq, status="all") or []:
                if r.get("ncr_seq") == ref_seq:
                    return f"{r.get('ncr_no')} {r.get('content') or ''}".strip()[:200]
        elif ref_type == "조달":
            from pms.modules.mf import services as mf

            for r in mf.list_mat(s, pjt_seq=pjt_seq, alert="all") or []:
                if r.get("mat_seq") == ref_seq:
                    return str(r.get("item_name") or r.get("item_no") or "")[:200]
        else:
            from pms.modules.gr.models import IsIssue

            i = s.get(IsIssue, ref_seq)
            if i is not None and i.pjt_seq == pjt_seq:
                return f"I-{i.issue_no:03d} {i.title}"[:200]
    except ImportError:
        pass
    return f"{ref_type} {ref_seq}"


def _ref_exists(s: Session, pjt_seq: int, ref_type: str, n: int) -> bool:
    """NCR·조달 근거가 이 프로젝트의 것인가(05 `list_ncr`·`list_mat`, 05가 없으면 확인하지 않는다)."""
    try:
        from pms.modules.mf import services as mf
    except ImportError:
        return True
    if ref_type == "NCR":
        return any(r.get("ncr_seq") == n for r in mf.list_ncr(s, pjt_seq=pjt_seq, status="all") or [])
    return any(r.get("mat_seq") == n for r in mf.list_mat(s, pjt_seq=pjt_seq, alert="all") or [])


def _check_refs(s: Session, pjt_seq: int, refs: list[dict] | None) -> list[tuple[str, int, str]]:
    """관련 근거 검사(권한 점검 9): 세 종류 모두 **이 프로젝트의 것**이어야 한다(다른 프로젝트 것이면 `Invalid`)."""
    out: list[tuple[str, int, str]] = []
    seen: set[tuple[str, int]] = set()
    for r in refs or []:
        t, n = str(r.get("ref_type") or ""), r.get("ref_seq")
        if t not in REF_TYPES or n in (None, ""):
            raise Invalid("관련 근거의 구분은 NCR·조달·이슈 중 하나여야 합니다.", [FieldError("params", None, "refs", "관련 근거가 올바르지 않습니다.")])
        n = int(n)
        if t == "이슈":
            try:
                from pms.modules.gr.models import IsIssue

                i = s.get(IsIssue, n)
                if i is None or i.pjt_seq != pjt_seq:
                    raise Invalid("이 프로젝트의 이슈가 아닙니다.", [FieldError("params", None, "refs", "이 프로젝트의 이슈가 아닙니다.")])
            except ImportError:
                pass
        if t in ("NCR", "조달") and not _ref_exists(s, pjt_seq, t, n):
            raise Invalid(f"이 프로젝트의 {t} 근거가 아닙니다.", [FieldError("params", None, "refs", f"이 프로젝트의 {t} 근거가 아닙니다.")])
        if (t, n) in seen:
            continue
        seen.add((t, n))
        out.append((t, n, str(r.get("ref_label") or "") or _label(s, pjt_seq, t, n)))
    return out


# ---------------------------------------------------------------- 등록


def register(s: Session, *, task_seq: int, user_seq: int, days: int | None = None, expect_finish: date | None = None, cause: str | None = None,
             cause_text: str | None = None, refs: list[dict] | None = None) -> WkOverrun:
    """Over-run 등록(4.4절, 7.10절). 담당자만(`WK_OVERRUN` + 담당). 앞선 열린 건은 `새 등록으로 대체`한다.

    `refs` = `[{ref_type: NCR|조달|이슈, ref_seq, ref_label?}]`. 하는 일: 검사 → 대체 → 새 행 → 관련 근거 → 02 `recalc_forecast` → 재판정 →
    14일 이상이면 PM에게 `WK-OVERRUN-2W`(메일·화면), PMO에게 화면만.
    """
    from ..sy.access import can

    t = task_by_seq(s, task_seq)
    p = project_of(s, t.pjt_seq)
    if not can(s, user_seq, p.pjt_seq, "WK_OVERRUN"):
        raise Forbidden("Over-run을 등록할 권한이 없습니다.")
    if not is_leaf_alone(s, t):
        raise Conflict("요약 행에는 Over-run을 등록할 수 없습니다.")
    if not is_assignee(s, t.task_seq, user_seq):
        raise Forbidden("작업 담당자만 Over-run을 등록할 수 있습니다.")
    if mgmt_name(s, p) in ("홀드", "종료"):
        raise Conflict("홀드·종료된 프로젝트의 작업에는 Over-run을 등록할 수 없습니다.")
    if t.done_rate is not None and t.done_rate >= 100:
        raise Conflict("완료된 작업에는 Over-run을 등록할 수 없습니다.")
    if is_gate_task(s, t.task_seq):
        raise Conflict("게이트 작업에는 Over-run을 등록할 수 없습니다. 게이트 일정은 04의 심사 일정으로 관리합니다.")
    if t.plan_to is None:
        raise Conflict("계획완료일이 없는 작업에는 Over-run을 등록할 수 없습니다.")
    held = open_of_task(s, t.task_seq, ("만회계획",))
    if held:
        cu = s.get(WkCatchup, held[0].catchup_seq) if held[0].catchup_seq else None
        raise Conflict(f"Catch-Up Plan ({cu.catchup_no if cu else ''}) 검토 중입니다. PM에게 알려 주세요.")
    n, expect = _days(t.plan_to, days, expect_finish)
    cause_cd = _cause(s, cause)
    if not (cause_text or "").strip():
        raise Invalid("원인 내용을 적으십시오.", [FieldError("params", None, "cause_text", "원인 내용은 필수입니다.")])
    refrows = _check_refs(s, p.pjt_seq, refs)
    now = clock.now()
    prev = open_of_task(s, t.task_seq)
    alert_days = cfg_int(s, "wk.overrun_alert_days", 14)
    o = WkOverrun(pjt_seq=p.pjt_seq, task_seq=t.task_seq, task_key=t.task_key, reg_by=user_seq, act_dept_seq=act_dept(user_seq, s), reg_at=now,
                  plan_finish=t.plan_to, overrun_days=n, expect_finish=expect, cause_cd=cause_cd, cause_text=cause_text.strip(),
                  status_cd=cd(s, "3070", "등록"), alert_yn=n >= alert_days)
    s.add(o)
    s.flush()
    for x in prev:  # 4.4절: 같은 작업의 열린 건(등록·확인·계획반영)은 종료(`새 등록으로 대체`)
        x.status_cd, x.closed_at, x.close_reason, x.replaced_by = cd(s, "3070", "종료"), now, "새 등록으로 대체", o.overrun_seq
    for i, (rt, rs, lb) in enumerate(refrows, start=1):
        s.add(WkOverrunRef(overrun_seq=o.overrun_seq, serl=i, ref_type=rt, ref_seq=rs, ref_label=lb))
    s.flush()
    _recalc(s, p.pjt_seq)
    if o.alert_yn:
        _alert_2w(s, o, t, p)
    return o


def _alert_2w(s: Session, o: WkOverrun, t: WbTask, p: PjProject) -> None:
    """`WK-OVERRUN-2W`(즉시·단독·필수, 메일 양식 M4): PM은 메일·화면, PMO는 화면만(7.10·7.15절)."""
    names = user_names(s, [o.reg_by])
    cause = code_name(o.cause_cd) or ""
    params = {**pjt_params(p), "site_name": site_name(s), "task_name": title_of(s, t), "owner_name": names.get(o.reg_by, ""),
              "plan_finish": o.plan_finish.isoformat(), "expect_finish": o.expect_finish.isoformat(), "days": o.overrun_days,
              "cause_text": f"{cause}: {o.cause_text}" if o.cause_text else cause, "ref_text": ref_text(s, o.overrun_seq) or "없음",
              "overrun_seq": o.overrun_seq}
    target = {"pjt_seq": p.pjt_seq, "ref_table": "wk_overrun", "ref_seq": o.overrun_seq, "task_key": t.task_key}
    dedup = str(o.overrun_seq)
    nt(s, "WK-OVERRUN-2W", [p.pm_user_seq], target, params, dedup)
    if p.pmo_user_seq and p.pmo_user_seq != p.pm_user_seq:
        # PMO는 화면 알림만(7.15절): 01 `nt_put`의 `screen_only`로 메일을 만들지 않는다
        nt(s, "WK-OVERRUN-2W", [p.pmo_user_seq], target, params, dedup, screen_only=True)
    o.alerted_at = clock.now()
    s.flush()


# ---------------------------------------------------------------- 확인·취소


def confirm(s: Session, *, overrun_seq: int, user_seq: int, text: str | None = None) -> WkOverrun:
    """`Over-run 확인`: PM이 읽었다는 표시. 상태 `등록` → `확인`. 의견은 선택."""
    from ..sy.access import can

    o = get(s, overrun_seq)
    p = project_of(s, o.pjt_seq)
    if not (user_seq == p.pm_user_seq and can(s, user_seq, p.pjt_seq, "WK_OVERRUN_OK")):
        raise Forbidden("프로젝트의 PM만 Over-run을 확인할 수 있습니다.")
    st = status_of(o)
    if st != "등록":
        raise Conflict(STATE_MSG.get(st or "", "확인할 수 없는 상태입니다."))
    o.status_cd, o.confirmed_by, o.confirmed_at, o.confirm_text = cd(s, "3070", "확인"), user_seq, clock.now(), (text or None)
    s.flush()
    return o


def cancel(s: Session, *, overrun_seq: int, user_seq: int) -> WkOverrun:
    """`등록 취소`: 등록자가 상태 `등록`일 때만. 예상 일정을 다시 계산한다."""
    o = get(s, overrun_seq)
    if o.reg_by != user_seq:
        raise Forbidden("등록한 사람만 취소할 수 있습니다.")
    st = status_of(o)
    if st != "등록":
        raise Conflict("확인되었거나 Catch-Up Plan에 들어간 Over-run은 취소할 수 없습니다." if st in ("확인", "만회계획", "계획반영") else STATE_MSG.get(st or "", "취소할 수 없는 상태입니다."))
    o.status_cd, o.closed_at, o.close_reason = cd(s, "3070", "취소"), clock.now(), "등록 취소"
    s.flush()
    _recalc(s, o.pjt_seq)
    return o


def close_open(s: Session, pjt_seq: int, reason: str) -> int:
    """열린 Over-run(등록·확인·만회계획·계획반영)을 모두 종료한다(7.16절 `프로젝트 종료`). 종료한 수."""
    now, n = clock.now(), 0
    for o in s.scalars(select(WkOverrun).where(WkOverrun.pjt_seq == pjt_seq, WkOverrun.status_cd.in_(open_codes(s)))):
        o.status_cd, o.closed_at, o.close_reason = cd(s, "3070", "종료"), now, reason
        n += 1
    s.flush()
    return n


# ---------------------------------------------------------------- Catch-Up Plan이 부르는 상태 전이 (4.4절)


def hold_for_catchup(s: Session, o: WkOverrun, catchup_seq: int) -> None:
    """대상으로 넣음: 등록·확인 → 만회계획."""
    if status_of(o) in ("등록", "확인"):
        o.status_cd, o.catchup_seq = cd(s, "3070", "만회계획"), catchup_seq
        s.flush()


def release_from_catchup(s: Session, o: WkOverrun) -> None:
    """Catch-Up Plan이 반려·취소되거나 대상에서 뺌: 만회계획 → 확인(확인한 적이 있으면) 또는 등록."""
    if status_of(o) == "만회계획":
        o.status_cd = cd(s, "3070", "확인" if o.confirmed_at else "등록")
        o.catchup_seq = None
        s.flush()


def mark_applied(s: Session, o: WkOverrun, bl_no: str) -> None:
    """Catch-Up 반영 표시(02 변경계획 저장): 만회계획 → 계획반영. 02의 예상 일정과 작업상태 판정에는 더 쓰이지 않는다."""
    o.status_cd, o.applied_bl_no, o.applied_at = cd(s, "3070", "계획반영"), bl_no, clock.now()
    s.flush()


def effective_of_task(s: Session, task_seq: int) -> WkOverrun | None:
    """그 작업의 유효 Over-run(등록·확인·만회계획) 한 줄."""
    rows = open_of_task(s, task_seq, OVERRUN_EFFECTIVE)
    return rows[-1] if rows else None
