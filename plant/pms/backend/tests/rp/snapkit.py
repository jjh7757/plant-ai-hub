"""06 뒤 절반(집계·경보·대시보드·리포트) 테스트 도우미. 다른 모듈의 처리를 4.7절 시연 사례(D = 2027-01-18)의 값으로 끼운다.

`p1_world(monkeypatch, db, ...)`는 프로젝트 P1(청솔복합 2단계 HRSG 제작)과 4.7절 견본(03 판정 58.0/47.5, 호기 4기, NCR 1, 조달 경고 1, 이슈 3, 비용 `p1_rows`)을 만든다.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from pms.modules.rp import services as rp

from tests.pj.pjkit import patch, task

from .rpkit import NOW, join, mkproj
from .test_cost_calc import p1_rows

D = date(2027, 1, 18)
RID = "44444444-4444-4444-4444-444444444444"
NO1 = "SNAP-HRS-001"
NCR_NO = "NCR-2026-0031"


def plan_at(d: date) -> float:
    """4.7절 BL00 계획선: 2026-12-07에 47.5%, 2027-01-18에 58.0%(조각별 직선)."""
    pts = [(date(2026, 3, 2), 0.0), (date(2026, 12, 7), 47.5), (date(2027, 1, 18), 58.0), (date(2027, 9, 30), 100.0)]
    if d <= pts[0][0]:
        return 0.0
    for (d0, v0), (d1, v1) in zip(pts, pts[1:]):
        if d <= d1:
            return round(v0 + (v1 - v0) * (d - d0).days / (d1 - d0).days, 1)
    return 100.0


def rate_series(s=None, *, pjt_seq, dates, baseline="BL00"):
    out = []
    for d in dates:
        plan = plan_at(d) if baseline in ("BL00", "초기") else (round(plan_at(d) * 50.7 / 58.0, 1) if baseline == "BL01" else None)
        if baseline == "예상":
            plan = round(47.5 + (100 - 47.5) * (d - D).days / (date(2027, 10, 15) - D).days, 1) if d >= D else None
        out.append({"date": d, "plan_rate": plan, "actual_rate": 47.5 if d == D else (round(plan_at(d) * 0.8, 1) if d < D else None)})
    return out


def units(p1_seq: int, ids: dict[str, int]) -> list[dict]:
    """4.7절 구역 G: 1호기 납품(준수), 2호기 주의(+9, NCR이 원인), 3호기 예정 +12, 4호기 예정 +7."""
    base = dict(pjt_seq=p1_seq, ship_status="N", deliv_date=None, causes=[])
    return [
        {**base, "unit_seq": ids["1"], "erp_unit_no": "01", "unit_name": "1호기", "due_date": date(2026, 12, 15), "fc_ship_date": None, "float_days": None,
         "judge_cd": None, "judge": "준수", "ship_status": "Y", "deliv_date": date(2026, 12, 15)},
        {**base, "unit_seq": ids["2"], "erp_unit_no": "02", "unit_name": "2호기", "due_date": date(2027, 3, 31), "fc_ship_date": date(2027, 3, 22), "float_days": 9,
         "judge": "주의", "causes": [{"kind": "NCR", "ref_key": 31, "task_key": None, "action_dept_seq": ids.get("weld_dept")}]},
        {**base, "unit_seq": ids["3"], "erp_unit_no": "03", "unit_name": "3호기", "due_date": date(2027, 6, 30), "fc_ship_date": date(2027, 6, 18), "float_days": 12, "judge": "예정"},
        {**base, "unit_seq": ids["4"], "erp_unit_no": "04", "unit_name": "4호기", "due_date": date(2027, 9, 30), "fc_ship_date": date(2027, 9, 23), "float_days": 7, "judge": "예정"},
    ]


def p1_world(monkeypatch, db, make_user, make_dept, *, with_cost: bool = True, grade: str = "사내") -> dict:
    """P1과 4.7절 견본을 끼운다. 반환 `{p1, pm, pmo, dept, ids, task_key, ...}`."""
    dept = make_dept("SNPBM", "사업관리본부 PM팀")
    purchase = make_dept("SNPPU", "구매팀")
    pm, pmo = make_user("snpm", ["PM"], dept_seq=dept), make_user("snpmo", ["PMO"])
    w: dict = {"dept": dept, "purchase_dept": purchase, "pm": pm, "pmo": pmo}
    from pms.modules.mf.models import MfUnit  # noqa: F401  (호기 테이블이 있으면 만들지 않고 가짜 호기 번호를 쓴다)

    with db() as s:
        p1 = mkproj(s, NO1, pm=pm, name="청솔복합 2단계 HRSG 제작", resp_dept_seq=dept, status="지연", grade=grade, plan=(date(2026, 3, 2), date(2027, 9, 30)),
                    pmo_user_seq=pmo, cust_cd="C1")
        from pms.modules.pj.models import WbTask
        from sqlalchemy import select as _sel

        top = s.scalars(_sel(WbTask).where(WbTask.pjt_seq == p1.pjt_seq, WbTask.parent_seq.is_(None))).one()
        t = task(s, p1.pjt_seq, "[2호기] 고압 모듈 조립 (헤더 취부)", parent=top, plan=(date(2027, 1, 4), date(2027, 2, 10)), disp_id=2)
        if with_cost:
            rp.ct_receive_cost(s, body={"erp_pjt_no": NO1, "rows": p1_rows(NO1)}, if_request_id=RID)
        w.update(p1=p1.pjt_seq, task_key=t.task_key, task_seq=t.task_seq)
    ids = {"1": 9101, "2": 9102, "3": 9103, "4": 9104, "weld_dept": dept}
    w["ids"] = ids
    p1s = w["p1"]
    patch(monkeypatch, "wk",
          wk_project_delay_get=lambda s, pjt_seq, base_date=None: {
              "found": True, "pjt_seq": pjt_seq, "judge_cd": _code(s, "3120", "지연"), "judge": "지연", "baseline_no": "BL00", "cur_bl_no": "BL01",
              "base_plan_rate": 58.0, "cur_plan_rate": 50.7, "rate": 47.5, "gap": 10.5, "open_overrun_cnt": 1, "overrun_2w_cnt": 1} if pjt_seq == p1s else {"found": False},
          wk_rate_series=rate_series,
          wk_task_counts=lambda s, *, pjt_seq=None, user_seq=None, base_date=None: ({"leaf_total": 40, "todo_cnt": 10, "doing_cnt": 24, "delay_cnt": 2, "done_cnt": 4,
                                                                                     "slow_cnt": 1} if pjt_seq == p1s else {}),
          wk_delay_tasks=lambda s, *, pjt_seq=None, user_seq=None, dept_seq=None, base_date=None: _delays(w) if pjt_seq == p1s else [])
    patch(monkeypatch, "gr",
          gate_summary=lambda s, *, as_of=None, pjt_seqs=None, period_from=None, period_to=None: {
              "status_counts": [], "delay_count": 0, "due_soon_or_delayed": [], "passed_count": 0, "rejected_count": 0, "check_counts": {},
              "current_gates": [{"pjt_seq": p1s, "gate_code": "GR3", "gate_name": "조달 점검", "status_cd": _code(s, "4001", "진행")}] if p1s in (pjt_seqs or []) else []},
          issue_summary=lambda s, *, pjt_seq=None, pjt_seqs=None, as_of=None: {"open_count": 3 if (pjt_seq == p1s or p1s in (pjt_seqs or [])) else 0,
                                                                              "urgent_open_count": 2 if (pjt_seq == p1s or p1s in (pjt_seqs or [])) else 0,
                                                                              "gr_blockers": [], "open_by_action_dept": [], "by_status": [], "by_type": []},
          risk_summary=lambda s, *, pjt_seqs=None, shared_only=False: {"attention_count": 1 if p1s in (pjt_seqs or []) else 0, "matrix": [], "attention_list": [],
                                                                      "managing_count": 0, "resolved_count": 0, "to_issue_count": 0})
    patch(monkeypatch, "mf",
          open_ncr_count=lambda s, *, pjt_seq=None, pjt_seqs=None, group_by="project": {"total": 1 if pjt_seq == p1s else 0, "counts": {}},
          module_counts=lambda s, *, pjt_seq=None, unit_seq=None, task_key=None: {"done_cnt": 12, "total_cnt": 15} if pjt_seq == p1s else {"done_cnt": 0, "total_cnt": 0},
          unit_due_status=lambda s, *, pjt_seqs, base_date=None: {"units": units(p1s, ids) if p1s in pjt_seqs else [], "projects": []},
          list_ncr=lambda s, *, pjt_seq=None, pjt_seqs=None, status="open", **kw: [{"ncr_seq": 31, "ncr_no": NCR_NO, "unit_seq": ids["2"], "task_key": None,
                                                                                   "action_dept_seq": dept}] if pjt_seq == p1s else [],
          list_mat=lambda s, *, pjt_seq=None, pjt_seqs=None, alert="alert", **kw: [{
              "mat_seq": 7, "item_name": "고압 헤더 가공품", "unit_seq": ids["2"], "cur_due_date": date(2027, 1, 22), "use_plan_from": date(2027, 1, 4),
              "impact_days": 18, "last_po_no": "PO-2026-1207", "use_task_key": w["task_key"], "action_dept_seq": purchase}] if pjt_seq == p1s else [])
    patch(monkeypatch, "rp", rs_pjt_mh=lambda s, *, pjt_seq, base_date=None, unit_seq=None: {"mh_total": 16076.0, "has_provisional": True})
    return w


def _code(s, major, name):
    from plant_common.codes import code

    return code(major, name, session=s)


def _delays(w: dict) -> list[dict]:
    """4.7절 06-13: 4.5.2·3.6 착수지연 + 4.5.3 진행중 지연진행(Over-run 21일 계획반영, CU-001)."""
    return [
        {"task_seq": w["task_seq"], "task_key": w["task_key"], "pjt_seq": w["p1"], "status": "지연", "status_cd": None, "work_status": "지연진행", "delay_type": "착수지연",
         "delay_days": 14, "overrun": None, "catchup": None, "issue_seq": None, "is_delayed": True, "is_gate": False, "overrun_effective_yn": False},
        {"task_seq": 9002, "task_key": "tk-3-6", "pjt_seq": w["p1"], "status": "지연", "work_status": "지연진행", "delay_type": "착수지연", "delay_days": 10,
         "overrun": None, "catchup": None, "issue_seq": None, "is_delayed": True, "is_gate": False, "overrun_effective_yn": False},
        {"task_seq": 9003, "task_key": "tk-4-5-3", "pjt_seq": w["p1"], "status": "진행중", "work_status": "지연진행", "delay_type": None, "delay_days": 0,
         "overrun": {"overrun_seq": 1, "days": 21, "expect_finish": date(2027, 2, 15), "status": "계획반영", "reg_at": datetime(2027, 1, 12, 14, 0),
                     "alerted_at": datetime(2027, 1, 12, 14, 0), "confirmed_at": None},
         "catchup": {"catchup_seq": 1, "catchup_no": "CU-001", "reg_at": datetime(2027, 1, 13, 10, 0), "status": "진행", "applied_at": datetime(2027, 1, 14, 10, 0)},
         "issue_seq": None, "is_delayed": True, "is_gate": False, "overrun_effective_yn": False},
    ]
