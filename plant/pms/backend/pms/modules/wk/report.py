"""보고차수와 IF-PMS-05 진척 통지 송신 (PMS 03 7.13·7.14절).

- 보고차수 `YYYY-nW`: 보고주기 시작일(`wk.report_week_start`, 월요일)부터 7일씩 끊고, YYYY는 차수의 목요일이 속한 해, n은 그 해의 몇 번째 차수인가(= ISO 주차).
- 즉시 통지(작업승인·게이트 반영): 그 차수에 지금까지 바뀐 작업 행 전부 + 프로젝트 값. **같은 연동 키(`프로젝트번호|보고차수`)의 아직 안 보낸 옛 건은 01 대기열이
  취소하므로** 새 건이 옛 건의 줄을 잃지 않게 차수의 모든 줄을 담는다(ERP는 같은 작업 키를 덮어쓰므로 같은 값이 다시 가도 안전하다).
- 마감 통지(`WK.PERIOD.CLOSE`): 지난 차수의 모든 작업 행(말단·요약), 마감 여부 true. 마감한 차수는 다시 열지 않는다.
- 본문 키는 ERP 구현(`pms_progress.py`) 그대로: `erp_pjt_no, period_no, report_date, reporter_emp_no, close_yn, pjt_rate, current_stage, rows[{task_key, plan_rate, rate, done_yn, act_from, act_to}]`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..pj.models import PjProject, WbTask
from ..sy.models import SyUser
from ..sy.services import config, enqueue
from .common import (
    children_map, f, is_self_invest, load_tasks, mgmt_name, project_of, rate1, stage_name_of, today, type_cds,
)
from .models import WkProgressReport, WkProgressReportRow
from .progress import aggregate, current_plan_nodes, project_plan_rates


def week_start(s: Session) -> date:
    return date.fromisoformat(str(config("wk.report_week_start", "2025-12-29", session=s)))


def period_of(s: Session, d: date) -> dict[str, Any]:
    """`d`가 속한 보고차수: `{period_no, period_from, period_to}`(7.14절)."""
    start = week_start(s)
    k = (d - start).days // 7
    frm = start + timedelta(days=7 * k)
    pivot = frm + timedelta(days=3)  # 월요일 시작이면 목요일
    n = (pivot.timetuple().tm_yday - 1) // 7 + 1
    return {"period_no": f"{pivot.year}-{n:02d}W", "period_from": frm, "period_to": frm + timedelta(days=6)}


def _report(s: Session, pjt_seq: int, d: date) -> WkProgressReport:
    per = period_of(s, d)
    r = s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == pjt_seq, WkProgressReport.period_no == per["period_no"])).first()
    if r is None:
        r = WkProgressReport(pjt_seq=pjt_seq, period_no=per["period_no"], period_from=per["period_from"], period_to=per["period_to"], status="열림")
        s.add(r)
        s.flush()
    return r


def _row_values(s: Session, tasks: list[WbTask], d: date) -> dict[int, dict]:
    plan = aggregate(current_plan_nodes(s, tasks, d))
    out = {}
    for t in tasks:
        p = plan.get(t.task_seq)
        out[t.task_seq] = {"plan_rate": rate1(p) if p is not None else None, "rate": t.done_rate, "act_from": t.act_from, "act_to": t.act_to}
    return out


def record_progress(s: Session, *, pjt_seq: int, leaf_task_seqs: list[int], actor_seq: int | None, d: date | None = None, queue: bool = True) -> WkProgressReport:
    """승인·게이트 반영 뒤: 바뀐 말단과 그 위 요약 행(PROJECT 제외)을 이번 차수에 적고 IF-PMS-05 즉시 통지를 대기열에 넣는다(7.3절 7)."""
    d = d or today()
    p = project_of(s, pjt_seq)
    tasks = load_tasks(s, pjt_seq)
    by = {t.task_seq: t for t in tasks}
    touched: list[int] = []
    for seq in leaf_task_seqs:
        x = by.get(seq)
        while x is not None and x.parent_seq is not None:  # PROJECT 행은 작업 행으로 보내지 않는다
            touched.append(x.task_seq)
            x = by.get(x.parent_seq)
    rep = _report(s, pjt_seq, d)
    vals = _row_values(s, tasks, d)
    now = clock.now()
    for seq in dict.fromkeys(touched):
        t = by[seq]
        row = s.get(WkProgressReportRow, (rep.report_seq, seq))
        if row is None:
            row = WkProgressReportRow(report_seq=rep.report_seq, task_seq=seq, task_key=t.task_key)
            s.add(row)
        v = vals[seq]
        row.plan_rate, row.rate = v["plan_rate"], v["rate"]
        row.done_yn = bool(v["rate"] is not None and v["rate"] >= 100)
        row.act_from, row.act_to = v["act_from"], v["act_to"]
        row.changed_at, row.sent_yn = now, False
    root = next((t for t in tasks if t.parent_seq is None), None)
    rep.report_date, rep.reporter_seq = d, actor_seq
    rep.plan_rate = project_plan_rates(s, pjt_seq, d, tasks=tasks)["cur"]
    rep.rate = root.done_rate if root else None
    rep.current_stage = stage_name_of(s, p)
    s.flush()
    if queue:
        queue_report(s, p, rep, close=False)
    return rep


def build_payload(s: Session, p: PjProject, rep: WkProgressReport, *, close: bool, only_unsent: bool = False) -> dict[str, Any]:
    rows = s.scalars(select(WkProgressReportRow).where(WkProgressReportRow.report_seq == rep.report_seq)
                     .order_by(WkProgressReportRow.task_seq)).all()
    if only_unsent:
        rows = [r for r in rows if not r.sent_yn]
    emp = s.get(SyUser, rep.reporter_seq).emp_no if rep.reporter_seq and s.get(SyUser, rep.reporter_seq) else None
    return {"erp_pjt_no": p.erp_pjt_no, "period_no": rep.period_no, "report_date": rep.report_date.isoformat() if rep.report_date else None,
            "reporter_emp_no": emp, "close_yn": close, "pjt_rate": f(rep.rate), "current_stage": rep.current_stage,
            "rows": [{"task_key": r.task_key, "plan_rate": f(r.plan_rate), "rate": f(r.rate), "done_yn": bool(r.done_yn),
                      "act_from": r.act_from.isoformat() if r.act_from else None, "act_to": r.act_to.isoformat() if r.act_to else None}
                     for r in rows]}


def queue_report(s: Session, p: PjProject, rep: WkProgressReport, *, close: bool) -> int | None:
    """01 송신 대기열에 넣는다. PMS 자체 프로젝트(2차)는 보내지 않는다. 반환: `outbox_seq` 또는 None."""
    if is_self_invest(s, p):
        return None
    row = enqueue("IF-PMS-05", f"{p.erp_pjt_no}|{rep.period_no}", build_payload(s, p, rep, close=close),
                  src=("wk_progress_report", rep.report_seq), sec_grade=p.sec_grade_cd, session=s)
    rep.last_queued_at = clock.now()
    for r in s.scalars(select(WkProgressReportRow).where(WkProgressReportRow.report_seq == rep.report_seq)):
        r.sent_yn = True
    s.flush()
    return row.outbox_seq


def close_period(s: Session, pjt_seq: int, period_no: str, *, reporter_seq: int | None = None) -> dict[str, Any]:
    """차수 마감 통지(7.13절): 그 차수의 모든 작업 행(말단·요약)을 현재 값으로 다시 쓰고 머리를 `마감`으로, 마감 통지를 넣는다. 이미 마감이면 아무것도 안 한다."""
    p = project_of(s, pjt_seq)
    rep = s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == pjt_seq, WkProgressReport.period_no == period_no)).first()
    if rep is None or rep.status == "마감":
        return {"closed": False, "outbox_seq": None}
    tasks = load_tasks(s, pjt_seq)
    ch = children_map(tasks)
    types = type_cds(s)
    vals = _row_values(s, [t for t in tasks], rep.period_to)
    now = clock.now()
    for t in tasks:
        if t.parent_seq is None:
            continue  # PROJECT 행
        row = s.get(WkProgressReportRow, (rep.report_seq, t.task_seq))
        if row is None:
            row = WkProgressReportRow(report_seq=rep.report_seq, task_seq=t.task_seq, task_key=t.task_key)
            s.add(row)
        v = vals[t.task_seq]
        row.plan_rate, row.rate = v["plan_rate"], v["rate"]
        row.done_yn = bool(v["rate"] is not None and v["rate"] >= 100)
        row.act_from, row.act_to, row.changed_at = v["act_from"], v["act_to"], now
    root = next((t for t in tasks if t.parent_seq is None), None)
    rep.status, rep.closed_at, rep.report_date = "마감", now, rep.period_to
    rep.reporter_seq = reporter_seq or p.pm_user_seq
    rep.plan_rate = project_plan_rates(s, pjt_seq, rep.period_to, tasks=tasks)["cur"]
    rep.rate = root.done_rate if root else rep.rate
    rep.current_stage = stage_name_of(s, p) or rep.current_stage
    s.flush()
    return {"closed": True, "outbox_seq": queue_report(s, p, rep, close=True)}


def open_reports_before(s: Session, d: date) -> list[WkProgressReport]:
    """`d`보다 앞에 끝난(period_to < d) 열린 차수."""
    return list(s.scalars(select(WkProgressReport).where(WkProgressReport.status == "열림", WkProgressReport.period_to < d)
                          .order_by(WkProgressReport.report_seq)))
