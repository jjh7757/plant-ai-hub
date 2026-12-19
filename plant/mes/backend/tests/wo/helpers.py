"""02·03 서비스 시험이 함께 쓰는 시험 자료 도우미. 시연 자료와 겹치지 않게 `T-…` 번호로 만든다."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdCrew, MdItem, MdPlant, MdProc, MdRouting, MdWorkcenter
from mes.modules.wo.models import WoAssign, WoPlan, WoWorkorder

NOW = datetime(2027, 1, 18, 9, 0, 0)


def base(s) -> dict:
    """seed의 공장·품목·공정흐름 한 줄씩."""
    return {"plant": s.scalars(select(MdPlant).order_by(MdPlant.plant_seq)).first(),
            "item": s.scalars(select(MdItem).order_by(MdItem.item_seq)).first(),
            "routing": s.scalars(select(MdRouting).order_by(MdRouting.routing_seq)).first()}


def proc(s, proc_cd: str) -> MdProc:
    return s.scalars(select(MdProc).where(MdProc.proc_cd == proc_cd)).one()


def make_plan(s, erp_plan_no: str = "T-PLAN-0001", **kw) -> WoPlan:
    b = base(s)
    values = dict(plant_seq=b["plant"].plant_seq, erp_plan_no=erp_plan_no, item_seq=b["item"].item_seq,
                  routing_seq=b["routing"].routing_seq, plan_qty=Decimal("2"), pjt_no="T-PJT", pjt_name="시험 프로젝트",
                  cust_name="시험 매출처", unit_no="T-U1", unit_name="시험 호기품", unit_due_date=date(2027, 3, 1),
                  wbs_no="T-W1", wbs_name="시험 WBS", drawing_no="T-DWG-1", sec_grade=code("1511", "사내", session=s),
                  data_origin=code("1512", "자사", session=s), first_recv_at=NOW, last_recv_at=NOW, if_request_id="TEST")
    values.update(kw)
    p = WoPlan(**values)
    s.add(p)
    s.flush()
    return p


def make_wo(s, plan: WoPlan, erp_wo_no: str, proc_cd: str = "P50", status: str = "접수", **kw) -> WoWorkorder:
    pr = proc(s, proc_cd)
    values = dict(plant_seq=plan.plant_seq, erp_wo_no=erp_wo_no, plan_seq=plan.plan_seq, step_no=10, rework_step=None,
                  is_last_proc=False, proc_seq=pr.proc_seq, routing_seq=plan.routing_seq, item_seq=plan.item_seq, erp_wc_seq=0,
                  prod_dept_cd="T900", work_kind=code("6011", "생산계획", session=s), wo_qty=Decimal("2"), unit_cd="EA",
                  wo_date=date(2027, 1, 10), erp_work_date=date(2027, 1, 18), erp_status=code("6012", "작성", session=s),
                  is_stopped=False, status=code("2501", status, session=s), status_at=NOW, pjt_no=plan.pjt_no,
                  unit_no=plan.unit_no, sec_grade=plan.sec_grade, data_origin=plan.data_origin, last_seq_no=1,
                  if_request_id="TEST", first_recv_at=NOW)
    values.update(kw)
    w = WoWorkorder(**values)
    s.add(w)
    s.flush()
    return w


def wc_and_crew(s) -> tuple[MdWorkcenter, MdCrew]:
    wc = s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == "WC150")).one()
    crew = s.scalars(select(MdCrew).where(MdCrew.crew_cd == "WC150-A")).one()
    return wc, crew


def make_assign(s, wo: WoWorkorder, worker_seq: int, role: str = "용접사", status: str = "배정", *, lead: bool = False,
                check: str | None = "허용") -> WoAssign:
    a = WoAssign(wo_seq=wo.wo_seq, worker_seq=worker_seq, role=code("2506", role, session=s), is_lead=lead,
                 from_other_crew=False, assign_status=code("2508", status, session=s),
                 check_result=code("2507", check, session=s) if check else None, assigned_by=1, assigned_at=NOW)
    s.add(a)
    s.flush()
    return a


# ---------------------------------------------------------------- 조회·출력 화면(02-04~02-08) 시험 자료 (2026-12-09 추가)


def p1(s) -> MdPlant:
    """시연 공장 P1(본사·1공장)."""
    return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()


def crew_of(s, crew_cd: str) -> MdCrew:
    return s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew_cd)).one()


def wc_of(s, wc_cd: str) -> MdWorkcenter:
    return s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == wc_cd)).one()


def dispatch(s, w: WoWorkorder, *, wc_cd: str = "WC150", crew_cd: str = "WC150-A", start: date = date(2027, 1, 18),
             end: date = date(2027, 1, 20), shift: str = "주간", sort_no: int | None = 10, status: str | None = "배분") -> WoWorkorder:
    """배분 칸을 직접 채운다(02 배분 처리는 뒤 에이전트 몫이라 시험 자료로만 만든다)."""
    w.disp_wc_seq, w.crew_seq = wc_of(s, wc_cd).wc_seq, crew_of(s, crew_cd).crew_seq
    w.plan_start, w.plan_end, w.plan_shift, w.sort_no = start, end, code("2505", shift, session=s), sort_no
    if status:
        w.status = code("2501", status, session=s)
    s.flush()
    return w


def add_hist(s, w: WoWorkorder, event: str, frm: str | None, to: str | None, at: datetime, *, src: str = "수신",
             stop_before: bool = False, stop_after: bool = False, user_seq: int | None = None, reason: str | None = None,
             result_no: str | None = None):
    from mes.modules.wo.models import WoStatusHist

    h = WoStatusHist(wo_seq=w.wo_seq, event_kind=code("2502", event, session=s),
                     from_status=code("2501", frm, session=s) if frm else None,
                     to_status=code("2501", to, session=s) if to else None, stop_before=stop_before, stop_after=stop_after,
                     src_kind=src, user_seq=user_seq, result_no=result_no, reason=reason, occurred_at=at)
    s.add(h)
    s.flush()
    return h


def add_dispatch_log(s, w: WoWorkorder, act: str, at: datetime, *, acted_by: int = 1, reason: str | None = None, **kw):
    from mes.modules.wo.models import WoDispatchLog

    d = WoDispatchLog(wo_seq=w.wo_seq, act=code("2509", act, session=s), reason=reason, acted_by=acted_by, acted_at=at, **kw)
    s.add(d)
    s.flush()
    return d


def add_recv_log(s, plant_seq: int | None, erp_wo_no: str, at: datetime, *, wo_seq: int | None = None, if_no: str = "IF-MES-02",
                 kinds: str = "작성", result: str = "반영", http_status: int = 200, message: str | None = None,
                 err_code: str | None = None, seq_no: int = 1, changed_cols: str | None = None):
    from mes.modules.wo.models import WoRecvLog

    r = WoRecvLog(if_no=if_no, request_id="T-REQ-" + erp_wo_no, plant_seq=plant_seq, erp_wo_no=erp_wo_no, wo_seq=wo_seq,
                  seq_no=seq_no, recv_kinds=kinds, result=code("2504", result, session=s), http_status=http_status,
                  err_code=err_code, message=message, changed_cols=changed_cols, received_at=at)
    s.add(r)
    s.flush()
    return r


def add_assign_check(s, w: WoWorkorder, worker_seq: int, at: datetime, *, result: str = "차단", trigger: str = "배정",
                     role: str = "용접사", message: str = "시험 메시지", job_run_seq: int | None = None):
    from mes.modules.wo.models import WoAssignCheck

    c = WoAssignCheck(try_key="T-TRY-" + w.erp_wo_no, wo_seq=w.wo_seq, worker_seq=worker_seq, role=code("2506", role, session=s),
                      trigger=code("2511", trigger, session=s), joint_count=3, weld_process="GTAW", wps_no="WPS-GT-012",
                      wps_rev="2", check_from=date(2027, 1, 18), check_to=date(2027, 1, 20), welder_result="유효",
                      welder_result_end="만료", qual_no="Q-1", expire_date=date(2027, 1, 19), result=code("2507", result, session=s),
                      message=message, checked_by=1, job_run_seq=job_run_seq, checked_at=at)
    s.add(c)
    s.flush()
    return c


# ---------------------------------------------------------------- IF-MES-02·08 본문 (02 처리 본문 에이전트 2026-12-09, 더하기만)
#
# 본문은 ERP가 실제로 보내는 모양(`plant-erp` `pd/interfaces/workorder.py` `build_payload`)이다. 기준정보는 시연 seed의 것을 쓴다
# (공장 P1, 2호기 품목, 공정흐름 CWELD 01, WC150). 작업지시·생산계획 번호는 시연과 겹치지 않게 `T…`로 짓는다.

import uuid as _uuid

from mes.modules.md.models import MdWorker

WO_PATH = "/if/v1/mes/work-orders"
RW_PATH = "/if/v1/mes/rework-orders"
ITEM_HPEV = "HRS-260202-001-02-HPEV"


def erp_body(wo_no: str = "T00000001", seq_no: int = 1, *, plan_no: str = "T-PLN-0001", proc_cd: str = "P50",
             step_no: int | None = 10, is_last_proc: bool = False, wc_cd: str = "WC150", status: str = "작성",
             is_stopped: bool = False, work_kind: str = "생산계획", work_date: str = "2027-01-20",
             due_date: str | None = "2027-01-25", wo_qty: str = "1", item_no: str = ITEM_HPEV, sec_grade: int = 3,
             **kw) -> dict:
    """ERP IF-MES-02 본문 한 건. `work_kind`는 이름으로 받아 6011 코드값으로 바꿔 싣는다(ERP는 코드값을 보낸다)."""
    body = {
        "wo_no": wo_no, "seq_no": seq_no, "biz_unit_cd": "P1", "prod_dept_cd": "D630", "item_no": item_no,
        "proc_cd": proc_cd, "routing_cd": "CWELD", "routing_rev": "01", "step_no": step_no, "is_last_proc": is_last_proc,
        "wc_cd": wc_cd, "wo_qty": wo_qty, "unit_cd": "EA", "wo_date": "2027-01-10", "work_date": work_date,
        "due_date": due_date, "work_kind": code("6011", work_kind), "status": status, "is_stopped": is_stopped,
        "plan_no": plan_no, "pjt_no": "HRS-260202-001", "pjt_name": "청솔복합 2단계 HRSG 제작", "cust_name": "청솔에너지(주)",
        "unit_no": "HRS-260202-001-02", "unit_name": "청솔복합 2단계 HRSG 제작 2호기", "unit_due_date": "2027-06-30",
        "wbs_key": "00000000-0000-0000-0000-00000000T453", "wbs_no": "4.5.3", "wbs_name": "[2호기] 고압 모듈 용접",
        "drawing_no": "D-HRS260202-HPEV-001", "sec_grade": sec_grade, "data_origin": 1,
    }
    body.update(kw)
    return body


def rework_body(wo_no: str = "T00000091", seq_no: int = 1, *, orig_wo_no: str = "T00000001",
                ncr_no: str | None = "NCR-T-0001", **kw) -> dict:
    """IF-MES-08 본문: IF-MES-02 키 + `orig_wo_no`, `ncr_no`(02 9.2절의 키로 정함). `step_no`는 재작업 화면의 순서."""
    kw.setdefault("step_no", 10)
    b = erp_body(wo_no, seq_no, work_kind="재작업", **kw)
    b.update(orig_wo_no=orig_wo_no, ncr_no=ncr_no)
    return b


def send_wo(erp_call, body: dict, *, rework: bool = False):
    """ERP가 MES에 IF-MES-02(또는 08)를 보낸다. 요청ID는 새로 만든다."""
    return erp_call(RW_PATH if rework else WO_PATH, body, request_id=str(_uuid.uuid4()), allow=("IF-MES-02", "IF-MES-08"))


def wo_by_no(s, wo_no: str) -> WoWorkorder | None:
    return s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == wo_no)).first()


def status_of(s, wo_no: str) -> str | None:
    from plant_common.codes import code_name

    w = wo_by_no(s, wo_no)
    return code_name(w.status) if w else None


def recv(erp_call, wo_no: str, seq_no: int = 1, *, rework: bool = False, status_code: int = 200, **kw):
    """IF-MES-02(또는 `rework=True`면 08)를 보내고 응답 상태를 확인한다. 본문 `kw`는 `erp_body`/`rework_body`의 인자."""
    body = rework_body(wo_no, seq_no, **kw) if rework else erp_body(wo_no, seq_no, **kw)
    r = send_wo(erp_call, body, rework=rework)
    assert r.status_code == status_code, r.text
    return r


def crew_of(s, crew_cd: str) -> MdCrew:
    return s.scalars(select(MdCrew).where(MdCrew.crew_cd == crew_cd)).one()


def wc_of(s, wc_cd: str) -> MdWorkcenter:
    return s.scalars(select(MdWorkcenter).where(MdWorkcenter.wc_cd == wc_cd)).one()


def set_dispatched(s, w: WoWorkorder, crew_cd: str = "WC150-A", start: date = date(2027, 1, 20), end: date = date(2027, 1, 22),
                   *, status: str = "배분", sort_no: int = 10, shift: str = "주간") -> WoWorkorder:
    """배분 칸을 직접 채운다(배분 처리를 거치지 않는 시험 준비)."""
    c = crew_of(s, crew_cd)
    w.disp_wc_seq, w.crew_seq, w.plan_start, w.plan_end, w.sort_no = c.wc_seq, c.crew_seq, start, end, sort_no
    w.plan_shift = code("2505", shift, session=s)
    w.status = code("2501", status, session=s)
    s.flush()
    return w


def nt_items(s, rule_cd: str) -> list:
    """그 규칙으로 들어간 알림(`nt_item`)."""
    from mes.modules.nt.models import NtItem, NtRule

    return list(s.scalars(select(NtItem).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(NtRule.rule_cd == rule_cd)
                          .order_by(NtItem.item_seq)))


def user_seq_of(s, emp_no: str) -> int:
    from mes.modules.sy.models import SyUser

    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).one()
    return s.scalars(select(SyUser.user_seq).where(SyUser.worker_seq == w.worker_seq)).one()


def worker_of(s, emp_no: str) -> int:
    return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp_no)).one()


def principal(s, emp_no: str | None = None):
    """처리에 넘길 로그인한 사람(`Principal`). `emp_no`가 없으면 설치 관리자(`mesadmin`)."""
    from plant_common.web.principal import Principal

    from mes.modules.sy.models import SyUser

    if emp_no is None:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "mesadmin")).one()
        return Principal(user_seq=u.user_seq, user_id=u.user_id, is_admin=True)
    w = s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).one()
    u = s.scalars(select(SyUser).where(SyUser.worker_seq == w.worker_seq)).one()
    return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=w.worker_seq, emp_no=emp_no)


def joints_fake(monkeypatch, joints: list[dict] | None = None):
    """04 `joint_list`를 가짜로: 기본은 WPS-GT-012 Rev.2 GTAW 이음 하나."""
    from mes.modules.wd import services as wd_s

    rows = joints if joints is not None else [{"joint_seq": 1, "joint_no": "HPEV-CW-017", "wps_no": "WPS-GT-012", "wps_rev": "2",
                                                "weld_processes": ["GTAW"], "status": None, "repair_rev": 1}]
    monkeypatch.setattr(wd_s, "joint_list", lambda wo_seq, *, session=None: rows)
    return rows


def welder_fake(monkeypatch, table: dict | None = None, default: str = "유효", *, calls: list | None = None):
    """04 `welder_check`를 가짜로. `table[(worker_seq, process)]` = 판정 또는 `(d → 판정)` 함수. 부른 인자는 `calls`에 쌓는다."""
    from mes.modules.wd import services as wd_s

    table = table or {}

    def fake(worker_seq, weld_process, wps_no=None, d=None, *, session=None):
        if calls is not None:
            calls.append((worker_seq, weld_process, wps_no, d))
        v = table.get((worker_seq, weld_process), default)
        res = v(d) if callable(v) else v
        return {"result": res, "qual_no": "WPQ-T-1", "expire_date": date(2027, 1, 8) if res == "만료" else date(2027, 7, 11),
                "last_used_date": date(2026, 7, 8), "message": f"{weld_process} {res}"}

    monkeypatch.setattr(wd_s, "welder_check", fake)
