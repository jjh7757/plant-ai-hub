"""05-02 호기 상세, 05-03 모듈 상세, 05-05 NCR 상세의 머리와 탭 시트 자료 (설계서 05 5.2·5.3·5.5절).

읽기만 한다(저장은 `module.save_info`, `ncr.link_task`가 한다). 02·03·04의 테이블은 읽기만 한다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from . import ncr as ncr_mod
from .common import TaskIndex, cd, projects_by_seq, strip_unit_head, task_label, today, user_names
from .models import MfDelivItem, MfInsp, MfMat, MfMatLink, MfModule, MfNcr, MfNcrLog, MfShipment, MfUnit, MfUnitHist
from .tree_view import _unit_forecasts


def _date_text(d: date | None) -> str | None:
    return d.isoformat() if d else None


# ---------------------------------------------------------------- 05-02 호기 상세


def unit_head(s: Session, u: MfUnit) -> dict:
    p = projects_by_seq(s, [u.pjt_seq]).get(u.pjt_seq)
    fc = _unit_forecasts(s, u.pjt_seq).get(u.unit_seq) or {}
    ms_task = None
    if fc.get("task_key"):
        idx = TaskIndex(s, [u.pjt_seq])
        ms_task = idx.get(fc["task_key"])
    shift = (u.deliv_plan_date - u.orig_deliv_date).days if u.deliv_plan_date and u.orig_deliv_date else None
    return {"unit_seq": u.unit_seq, "pjt_seq": u.pjt_seq, "pjt_no": p.erp_pjt_no if p else None, "erp_unit_no": u.erp_unit_no, "unit_name": u.unit_name,
            "unit_order": u.unit_order, "spec": u.spec, "orig_deliv_date": u.orig_deliv_date, "deliv_plan_date": u.deliv_plan_date, "shift_days": shift,
            "ship_status": "납품" if u.ship_status == "Y" else "미납품", "ship_ms_label": task_label(ms_task), "ship_ms_plan_to": ms_task.plan_to if ms_task else None,
            "fc_ship_date": fc.get("fc_to"), "float_days": fc.get("due_float"), "forecast_at": fc.get("forecast_at"),
            "due_judge": code_name(u.due_judge_cd, session=s) if u.due_judge_cd else None, "judged_at": u.judged_at, "deliv_date": u.deliv_date,
            "deliv_inv_no": u.deliv_inv_no, "last_rev": u.last_rev, "sec_grade": u.sec_grade, "updated_at": u.updated_at}


def unit_deliv_rows(s: Session, unit_seq: int) -> list[dict]:
    rows = s.scalars(select(MfDelivItem).where(MfDelivItem.unit_seq == unit_seq, MfDelivItem.is_gone.is_(False)).order_by(MfDelivItem.erp_serl))
    return [{"deliv_seq": r.deliv_seq, "deliv_kind_name": r.deliv_kind_name, "item_no": r.item_no, "item_name": r.item_name, "spec": r.spec, "qty_unit": r.qty_unit,
             "qty": r.qty, "delivered_qty": r.delivered_qty, "remain_qty": (r.qty or 0) - (r.delivered_qty or 0), "deliv_plan_date": r.deliv_plan_date,
             "last_deliv_date": r.last_deliv_date, "non_sales_yn": bool(r.non_sales_yn)} for r in rows]


def module_rows_of_unit(s: Session, unit: MfUnit) -> list[dict]:
    """그 호기의 모듈 줄(05-01과 같은 열)."""
    from ..pj.models import WbTask

    idx = TaskIndex(s, [unit.pjt_seq])
    done_cd = cd(s, "3010", "완료")
    mods = list(s.scalars(select(MfModule).where(MfModule.unit_seq == unit.unit_seq, MfModule.is_deleted.is_(False)).order_by(MfModule.module_no)))
    ncr_by_mod = {k: v for k, v in s.execute(select(MfNcr.module_seq, func.count()).where(MfNcr.unit_seq == unit.unit_seq, MfNcr.is_open.is_(True),
                                                                                         MfNcr.module_seq.is_not(None)).group_by(MfNcr.module_seq)).all()}
    out = []
    for m in mods:
        t = idx.by_seq.get(m.task_seq)
        if t is None:
            continue
        subs = idx.leaves_under(t)
        out.append({"module_seq": m.module_seq, "module_no": m.module_no, "module_name": strip_unit_head(t.task_name), "module_kind_cd": m.module_kind_cd,
                    "status": code_name(t.status_cd, session=s) if t.status_cd else None, "module_text": f"{sum(1 for x in subs if x.status_cd == done_cd)}/{len(subs)}" if subs else "—",
                    "done_rate": float(t.done_rate) if t.done_rate is not None else None, "plan_from": t.plan_from, "plan_to": t.plan_to, "act_to": t.act_to,
                    "ncr_cnt": ncr_by_mod.get(m.module_seq, 0)})
    return out


def unit_ship_rows(s: Session, unit_seq: int) -> list[dict]:
    rows = s.scalars(select(MfShipment).where(MfShipment.unit_seq == unit_seq).order_by(MfShipment.recv_at, MfShipment.ship_seq))
    return [{"ship_seq": r.ship_seq, "inv_no": r.inv_no, "inv_serl": r.inv_serl, "ship_kind": code_name(r.ship_kind_cd, session=s), "deliv_date": r.deliv_date,
             "item_name": r.item_name, "qty": r.qty, "recv_at": r.recv_at} for r in rows]


def unit_hist_rows(s: Session, unit_seq: int) -> list[dict]:
    label = {"CREATE": "호기 추가", "DELIV_DATE": "납품예정일", "NAME": "호기품명", "SPEC": "규격", "SHIP": "납품", "SHIP_CANCEL": "납품 취소"}
    rows = s.scalars(select(MfUnitHist).where(MfUnitHist.unit_seq == unit_seq).order_by(MfUnitHist.unit_hist_seq.desc()))
    return [{"unit_hist_seq": r.unit_hist_seq, "pjt_rev": r.pjt_rev, "change_name": label.get(r.change_kind, r.change_kind), "before_val": r.before_val,
             "after_val": r.after_val, "if_no": r.if_no, "recv_at": r.recv_at} for r in rows]


# ---------------------------------------------------------------- 05-03 모듈 상세


def module_head(s: Session, m: MfModule) -> dict:
    idx = TaskIndex(s, [m.pjt_seq])
    t = idx.by_seq.get(m.task_seq)
    u = s.get(MfUnit, m.unit_seq)
    p = projects_by_seq(s, [m.pjt_seq]).get(m.pjt_seq)
    done_cd = cd(s, "3010", "완료")
    subs = idx.leaves_under(t) if t is not None else []
    main = None
    if t is not None:
        from ..pj.models import WbTaskAssign

        a = s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq == t.task_seq).order_by(WbTaskAssign.is_main.desc(), WbTaskAssign.user_seq)).first()
        main = user_names(s, [a.user_seq]).get(a.user_seq) if a else None
    return {"module_seq": m.module_seq, "pjt_seq": m.pjt_seq, "pjt_no": p.erp_pjt_no if p else None, "task_seq": m.task_seq, "module_no": m.module_no,
            "module_name": strip_unit_head(t.task_name) if t else None, "unit_seq": m.unit_seq, "erp_unit_no": u.erp_unit_no if u else None,
            "unit_name": u.unit_name if u else None, "module_kind_cd": m.module_kind_cd, "erp_item_no": m.erp_item_no, "erp_item_name": m.erp_item_name,
            "route_memo": m.route_memo, "main_assignee_name": main, "memo": m.memo,
            "status": code_name(t.status_cd, session=s) if t is not None and t.status_cd else None,
            "module_text": f"{sum(1 for x in subs if x.status_cd == done_cd)}/{len(subs)}" if subs else "—", "updated_at": m.updated_at}


def module_subtask_rows(s: Session, m: MfModule) -> list[dict]:
    from ..pj.models import WbTaskAssign

    idx = TaskIndex(s, [m.pjt_seq])
    t = idx.by_seq.get(m.task_seq)
    if t is None:
        return []
    subs = idx.descendants(t)
    main = {a.task_seq: a.user_seq for a in s.scalars(select(WbTaskAssign).where(WbTaskAssign.task_seq.in_([x.task_seq for x in subs] or [-1]),
                                                                                  WbTaskAssign.is_main.is_(True)))}
    names = user_names(s, main.values())
    return [{"task_seq": x.task_seq, "task_key": x.task_key, "task_label": task_label(x), "proc_name": code_name(x.proc_cd, session=s) if x.proc_cd else None,
             "status": code_name(x.status_cd, session=s) if x.status_cd else None, "plan_from": x.plan_from, "plan_to": x.plan_to, "act_to": x.act_to,
             "done_rate": float(x.done_rate) if x.done_rate is not None else None, "assignee_name": names.get(main.get(x.task_seq))} for x in subs]


def module_ncr_rows(s: Session, m: MfModule) -> list[dict]:
    """그 모듈 아래 작업에 연결된 NCR(종결 포함)."""
    return [r for r in ncr_mod.list_ncr(s, pjt_seq=m.pjt_seq, status="all") if r["module_seq"] == m.module_seq]


def module_mat_rows(s: Session, m: MfModule) -> list[dict]:
    """소요 작업이 그 모듈 아래에 있는 자재(05-07의 기본 열만: 조달 수신·목록은 다음 묶음이 확장한다)."""
    idx = TaskIndex(s, [m.pjt_seq])
    t = idx.by_seq.get(m.task_seq)
    if t is None:
        return []
    keys = idx.subtree_keys(t)
    rows = s.execute(select(MfMat, MfMatLink).join(MfMatLink, MfMatLink.mat_seq == MfMat.mat_seq)
                     .where(MfMatLink.use_task_key.in_(keys), MfMat.is_gone.is_(False)).order_by(MfMat.mat_seq)).all()
    return [{"mat_seq": x.mat_seq, "item_no": x.item_no, "item_name": x.item_name, "stage": code_name(x.stage_cd, session=s) if x.stage_cd else None,
             "cur_due_date": x.cur_due_date, "erp_delay_days": x.erp_delay_days, "alert_level": x.alert_level} for x, _ in rows]


# ---------------------------------------------------------------- 05-05 NCR 상세


def ncr_head(s: Session, n: MfNcr) -> dict:
    row = ncr_mod.build_rows(s, [n])[0]
    idx = TaskIndex(s, [n.pjt_seq])
    t = idx.get(n.task_key)
    return {**{k: row.get(k) for k in ("ncr_seq", "pjt_seq", "pjt_no", "ncr_no", "status", "disp_kind", "erp_unit_no", "unit_name", "module_no", "module_name",
                                       "task_label", "issue_date", "proc_name", "target_desc", "content", "defect_type", "defect_cause", "repair_rev", "qty",
                                       "rework_wo_no", "closed_date", "sec_grade", "recv_at", "gr_blocker", "issue_label", "gate_text", "age_days", "found_insp_no")},
            "data_origin": n.data_origin, "recv_task_key": n.recv_task_key, "task_key": n.task_key,
            "link_src_name": {"A": "자동", "M": "수동", "N": "미연결"}.get(n.link_src, n.link_src), "link_src": n.link_src,
            "task_seq": t.task_seq if t is not None else None, "updated_at": n.updated_at}


def ncr_insp_rows(s: Session, n: MfNcr) -> list[dict]:
    """이 NCR의 발견 검사와 같은 작업의 다른 검사. 보수 뒤 재검사가 합격이면 그 줄이 맨 위(초록)."""
    q = select(MfInsp).where(MfInsp.pjt_seq == n.pjt_seq, MfInsp.is_gone.is_(False))
    cond = [MfInsp.insp_no == n.found_insp_no]
    if n.task_key:
        cond.append(MfInsp.task_key == n.task_key)
    rows = list(s.scalars(q.where(MfInsp.insp_no.is_not(None)).where(cond[0] if len(cond) == 1 else (cond[0] | cond[1])).order_by(MfInsp.insp_date.desc(), MfInsp.insp_seq.desc())))
    ok = cd(s, "5002", "합격")
    out = [{"insp_seq": i.insp_seq, "insp_no": i.insp_no, "insp_date": i.insp_date, "proc_name": i.proc_name,
            "judge": code_name(i.judge_cd, session=s) if i.judge_cd else i.judge_raw, "insp_party": i.insp_party, "report_no": i.report_no, "repair_rev": i.repair_rev,
            "retest_ok": bool(i.judge_cd == ok and i.insp_no != n.found_insp_no and i.insp_date and n.issue_date and i.insp_date >= n.issue_date)} for i in rows]
    out.sort(key=lambda r: not r["retest_ok"])
    return out


def ncr_log_rows(s: Session, n: MfNcr) -> list[dict]:
    logs = list(s.scalars(select(MfNcrLog).where(MfNcrLog.ncr_seq == n.ncr_seq).order_by(MfNcrLog.ncr_log_seq)))
    out, prev = [], n.issue_date
    for g in logs:
        at = g.recv_at.date() if g.recv_at else None
        out.append({"ncr_log_seq": g.ncr_log_seq, "status": code_name(g.status_cd, session=s) if g.status_cd else None,
                    "disp_kind": code_name(g.disp_kind_cd, session=s) if g.disp_kind_cd else None, "recv_at": g.recv_at,
                    "days_since_prev": (at - prev).days if at and prev else None})
        prev = at or prev
    return out


def ncr_impact_rows(s: Session, n: MfNcr) -> list[dict]:
    """`일정 영향` 탭: ① 연결 작업의 상태·지연, ② 후속 작업(FS 한 단계, 같은 모듈 안의 남은 작업), ③ 이 NCR 근거 Over-run, ④ 호기 납기."""
    out: list[dict] = []
    idx = TaskIndex(s, [n.pjt_seq])
    t = idx.get(n.task_key)
    if t is not None:
        delay = None
        try:
            from ..wk.models import WkTaskState

            st = s.get(WkTaskState, t.task_seq)
            delay = st.delay_days if st is not None else None
        except ImportError:
            pass
        out.append({"kind": "① 연결 작업", "label": task_label(t), "plan_text": _date_text(t.plan_to), "fc_text": _date_text(t.fc_to), "float_days": t.total_float,
                    "state": f"{code_name(t.status_cd, session=s) if t.status_cd else '—'}" + (f", 지연 {delay}일" if delay else "")})
        try:
            from ..pj.models import WbDep

            succ = [idx.by_seq[d.succ_task_seq] for d in s.scalars(select(WbDep).where(WbDep.pred_task_seq == t.task_seq)) if d.succ_task_seq in idx.by_seq]
        except ImportError:
            succ = []
        mod = idx.module_of(t)
        for x in succ:
            if mod is not None and idx.module_of(x) is not mod:
                continue
            if x.act_to is not None:
                continue
            out.append({"kind": "② 후속 작업", "label": task_label(x), "plan_text": _date_text(x.plan_from), "fc_text": _date_text(x.fc_from), "float_days": x.total_float,
                        "state": code_name(x.status_cd, session=s) if x.status_cd else "—"})
    over = ncr_mod._overrun_info(s, [n.ncr_seq]).get(n.ncr_seq)
    if over:
        out.append({"kind": "③ Over-run", "label": f"추가 필요 {over['overrun_days']}일 ({over['overrun_by_name'] or '—'})", "plan_text": None, "fc_text": None,
                    "float_days": over["overrun_days"], "state": over["overrun_status"]})
    if n.unit_seq:
        u = s.get(MfUnit, n.unit_seq)
        fc = _unit_forecasts(s, n.pjt_seq).get(n.unit_seq) or {}
        if u is not None:
            out.append({"kind": "④ 호기 납기", "label": u.erp_unit_no, "plan_text": _date_text(u.deliv_plan_date), "fc_text": _date_text(fc.get("fc_to")),
                        "float_days": fc.get("due_float"), "state": code_name(u.due_judge_cd, session=s) if u.due_judge_cd else "—"})
    return out


def ncr_issue_rows(s: Session, n: MfNcr) -> list[dict]:
    if not n.issue_seq:
        return []
    from ..gr.models import DvComment, IsIssue
    from ..gr.qutil import issue_label

    i = s.get(IsIssue, n.issue_seq)
    if i is None:
        return []
    cnt = s.scalar(select(func.count()).select_from(DvComment).where(DvComment.owner_kind == "ISSUE", DvComment.owner_key == str(i.issue_seq))) or 0
    return [{"issue_seq": i.issue_seq, "issue_label": issue_label(i.issue_no), "title": i.title, "status": code_name(i.status_cd, session=s),
             "action_name": user_names(s, [i.action_user_seq]).get(i.action_user_seq), "want_date": i.want_date, "comment_cnt": cnt}]
