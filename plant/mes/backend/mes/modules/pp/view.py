"""03 실적의 화면 행(POP P03-01 ④·P03-06 카드·P03-08·P03-11, 관리 화면 03-01·03-03이 같이 쓴다). 읽기만.

키는 6절 컬럼 이름 + `…_name`(코드 이름) + 화면 칸(정함). `백엔드-약속.md` 4절이 POP 응답의 키를 적는다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.models import MdDefectType, MdProc, MdWorker, MdWorkcenter
from ..mt.models import MtInput
from ..sy import services as _sy
from ..wo.models import WoWorkorder
from . import outbound as ob
from . import result_services as rs
from .models import PpEvent, PpResult, PpResultHist


def _n(cd, s):
    return _sy.code_name(cd, session=s) if cd else None


def worker_rows(s: Session, r: PpResult, now: datetime | None = None) -> list[dict]:
    """실적 작업자 행(P03-03 시트·03-01 [작업자] 탭). 열린 실적의 작업시간은 지금까지로 센다."""
    live = r.status == _sy.code("3501", "작업중", session=s)
    calc = rs.compute(s, r, now or clock.now(), save=False) if live else None
    out = []
    for w in rs.rows_of(s, r.result_seq):
        m = s.get(MdWorker, w.worker_seq)
        out.append({"serl": w.serl, "worker_seq": w.worker_seq, "emp_no": m.emp_no if m else None, "worker_name": m.worker_name if m else None,
                    "role": w.role, "role_name": _n(w.role, s), "is_rep": bool(w.is_rep), "other_crew": bool(w.other_crew),
                    "from_at": w.from_at, "to_at": w.to_at, "break_min": w.break_min, "stop_min": w.stop_min,
                    "work_min": w.work_min if not live else None, "labor_hr": w.labor_hr if not live else None,
                    "leave_reason": w.leave_reason, "added_by": w.added_by, "added_by_name": rs.worker_name(s, w.added_by)})
    if calc:
        for row in out:
            if row["to_at"] is None:
                row["work_min"] = None  # 사람별 지금까지는 실적의 합만 보인다
    return out


def stop_rows(s: Session, r: PpResult) -> list[dict]:
    return [{"stop_seq": p.stop_seq, "stop_reason": p.stop_reason, "stop_reason_name": _n(p.stop_reason, s), "memo": p.memo, "from_at": p.from_at,
             "to_at": p.to_at, "stop_min": p.stop_min if p.to_at else int((clock.now() - p.from_at).total_seconds() // 60),
             "end_kind": p.end_kind, "started_by_name": rs.worker_name(s, p.started_by), "ended_by_name": rs.worker_name(s, p.ended_by)}
            for p in rs.stops_of(s, r.result_seq)]


def card(s: Session, r: PpResult, *, worker_seq: int | None = None, now: datetime | None = None) -> dict:
    """열린 작업 카드(④ 열린 작업, P03-06 위)."""
    now = now or clock.now()
    wo = s.get(WoWorkorder, r.wo_seq)
    rows = [w for w in rs.rows_of(s, r.result_seq) if w.to_at is None]
    st = rs.open_stop(s, r.result_seq)
    rep = next((w for w in rows if w.is_rep), rows[0] if rows else None)
    return {"result_seq": r.result_seq, "result_no": r.result_no, "wo_seq": r.wo_seq, "erp_wo_no": wo.erp_wo_no if wo else None,
            "wo_tail": (wo.erp_wo_no or "")[-4:] if wo else None, "start_at": r.start_at,
            "elapsed_min": int((now - r.start_at).total_seconds() // 60), "worker_cnt": len({w.worker_seq for w in rows}),
            "rep_worker_seq": rep.worker_seq if rep else None, "rep_name": rs.worker_name(s, rep.worker_seq) if rep else None,
            "others": max(0, len({w.worker_seq for w in rows}) - 1), "term_seq": r.term_seq, "term_no": rs.term_no(s, r.term_seq),
            "paused": st is not None, "stop_seq": st.stop_seq if st else None, "stop_reason_name": _n(st.stop_reason, s) if st else None,
            "paused_min": int((now - st.from_at).total_seconds() // 60) if st else None,
            "mine": worker_seq is not None and any(w.worker_seq == worker_seq for w in rows),
            "shift_kind_name": _n(r.shift_kind, s) or ("조업외" if r.is_overtime else None), "is_overtime": bool(r.is_overtime),
            "workers": [{"worker_seq": w.worker_seq, "name": rs.worker_name(s, w.worker_seq), "role_name": _n(w.role, s), "is_rep": bool(w.is_rep),
                         "from_at": w.from_at} for w in rows]}


def result_row(s: Session, r: PpResult) -> dict:
    """실적 한 줄(03-01 시트, P03-08 실적 행). 6절 컬럼 + 이름."""
    wo = s.get(WoWorkorder, r.wo_seq)
    proc, wc = s.get(MdProc, r.proc_seq), s.get(MdWorkcenter, r.wc_seq)
    rep = s.get(MdWorker, r.rep_worker_seq) if r.rep_worker_seq else None
    dt = s.get(MdDefectType, r.defect_type_seq) if r.defect_type_seq else None
    return {"result_seq": r.result_seq, "result_no": r.result_no, "work_date": r.work_date, "wo_seq": r.wo_seq, "erp_wo_no": wo.erp_wo_no if wo else None,
            "status": r.status, "status_name": _n(r.status, s), "close_kind": r.close_kind, "close_kind_name": _n(r.close_kind, s),
            "proc_cd": proc.proc_cd if proc else None, "proc_name": proc.proc_name if proc else None, "wc_cd": wc.wc_cd if wc else None,
            "crew_seq": r.crew_seq, "shift_kind_name": _n(r.shift_kind, s) or ("조업외" if r.is_overtime else None),
            "start_at": r.start_at, "end_at": r.end_at, "work_min": r.work_min, "break_min": r.break_min, "stop_min": r.stop_min,
            "worked_break": bool(r.worked_break), "worker_cnt": r.worker_cnt, "labor_hr": r.labor_hr, "rep_worker_seq": r.rep_worker_seq,
            "rep_emp_no": rep.emp_no if rep else None, "rep_name": rep.worker_name if rep else None, "prod_qty": r.prod_qty, "good_qty": r.good_qty,
            "bad_qty": r.bad_qty, "defect_type_cd": dt.defect_type_cd if dt else None, "defect_type_name": dt.defect_type_name if dt else None,
            "is_proc_done": bool(r.is_proc_done), "lot_no": r.lot_no, "confirmed_by": r.confirmed_by,
            "confirmed_by_name": rs.worker_name(s, r.confirmed_by), "confirmed_at": r.confirmed_at, "seq_no": r.seq_no,
            "send_state_name": ob.send_state(s, r), "term_no": rs.term_no(s, r.term_seq), "src_kind": r.src_kind, "remark": r.remark,
            "cancel_reason": r.cancel_reason, "auto_or_force": _n(r.close_kind, s) in ("자동종료", "강제종료")}


def result_detail(s: Session, r: PpResult) -> dict:
    """P03-11 위·P03-08 [자세히]: 실적 + 작업자·정지·묶인 기록 수·투입 수·송신·정정 이력."""
    n, details, warns = rs.linked_total(s, r)
    inputs = s.scalars(select(MtInput).where(MtInput.result_seq == r.result_seq, MtInput.status == _sy.code("3516", "투입", session=s))).all()
    hist = [{"hist_seq": h.hist_seq, "seq_no": h.seq_no, "act_name": _n(h.act, s), "before_json": h.before_json, "after_json": h.after_json,
             "reason": h.reason, "src_kind": h.src_kind, "worker_name": rs.worker_name(s, h.worker_seq),
             "confirm_worker_name": rs.worker_name(s, h.confirm_worker_seq), "occurred_at": h.occurred_at}
            for h in s.scalars(select(PpResultHist).where(PpResultHist.result_seq == r.result_seq).order_by(PpResultHist.hist_seq))]
    live = r.status == _sy.code("3501", "작업중", session=s)
    calc = rs.compute(s, r, clock.now(), save=False) if live else None
    out = result_row(s, r)
    if calc:
        out.update(work_min=calc["work_min"], break_min=calc["break_min"], stop_min=calc["stop_min"], labor_hr=calc["labor_hr"])
    out.update(workers=worker_rows(s, r), stops=stop_rows(s, r), linked_count=n, linked=details, linked_warnings=warns,
               input_count=len(inputs), outbox=ob.outbox_rows(s, r), hist=hist)
    return out


def event_row(s: Session, e: PpEvent) -> dict:
    r = s.get(PpResult, e.result_seq) if e.result_seq else None
    wo = s.get(WoWorkorder, e.wo_seq) if e.wo_seq else None
    return {"row_kind": "사건", "event_seq": e.event_seq, "occurred_at": e.occurred_at, "event_kind_name": _n(e.event_kind, s),
            "wo_seq": e.wo_seq, "erp_wo_no": wo.erp_wo_no if wo else None, "result_seq": e.result_seq, "result_no": r.result_no if r else None,
            "good_qty": e.good_qty, "bad_qty": e.bad_qty, "detail": e.detail, "worker_name": rs.worker_name(s, e.worker_seq),
            "term_no": rs.term_no(s, e.term_seq), "src_kind": e.src_kind}


def day_bounds(d: date) -> tuple[datetime, datetime]:
    from datetime import timedelta

    start = datetime.combine(d, datetime.min.time())
    return start, start + timedelta(days=1, hours=6)  # 야간 조의 새벽까지 그 근무일로 본다
