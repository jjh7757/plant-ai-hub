"""주간생산계획·작업지시 처리 (ERP 04 5.3.3·5.3.4절, 7.3·7.4·7.8절, 연동 계약 5.3절).

| 처리 | 부르는 곳 |
|---|---|
| `init_from_requests`·`importable_requests` | 생산의뢰입력의 Jump, 주간생산계획입력의 [생산계획가져오기] |
| `confirm_blockers`·`confirm_plan`·`unconfirm_plan` | 주간생산계획입력의 [일괄확정처리]·[일괄확정취소] (7.3절) |
| `create_workorders`·`cancel_workorders`·`remove_canceled_workorder` | [작업지시생성]·[작업지시취소] (7.4절). 취소는 MES가 받아들인 뒤에 지운다 |
| `set_plan_stopped`·`set_wo_stopped` | 계획의 생산중단 체크 저장, 작업지시조회의 [중단]·[중단취소] |
| `refresh_completion` | **다음 묶음(작업실적·생산입고)이 실적·입고를 저장하거나 취소한 뒤 부른다.** 작업지시 완료(7.8절)와 완료 되돌림 |
| `result_exists` | 작업실적 테이블(`pd_work_result`)을 읽어 실적 유무를 본다 |

모든 처리는 부르는 쪽의 트랜잭션 안에서 하고 커밋하지 않는다. IF-MES-02는 `interfaces/workorder.py`의 `enqueue_workorder`가 같은 트랜잭션에서 쌓는다.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import log_change
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common.web.principal import Principal

from ...lookups import fill_help
from ..da.models import DaItem
from ..pj import services as pj
from ..pj import wbs_services as pj_wbs
from ..pj.models import PjBom
from . import req_services
from .interfaces.workorder import STATUS_CANCEL, STATUS_CREATE, STATUS_DONE, enqueue_workorder
from .models import (
    PdItemProcWc, PdItemRouting, PdPlan, PdReq, PdReqRow, PdRoutingStep, PdSiteItem, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult,
)


# ---------------------------------------------------------------- 생산계획가져오기 (5.3.3절)

def site_defaults(s: Session, biz_unit_seq: int | None, item_seq: int) -> dict:
    """생산사업장별생산품목(5.1.7절)의 공정흐름유형·생산부서, 없으면 품목의 기본 공정흐름유형."""
    site = s.scalars(select(PdSiteItem).where(PdSiteItem.biz_unit_seq == biz_unit_seq, PdSiteItem.item_seq == item_seq)).first()
    routing = site.routing_seq if site and site.routing_seq else None
    if routing is None:
        ir = s.scalars(select(PdItemRouting).where(PdItemRouting.item_seq == item_seq)
                       .order_by(PdItemRouting.is_default.desc(), PdItemRouting.item_routing_seq)).first()
        routing = ir.routing_seq if ir else None
    return {"routing_seq": routing, "prod_dept_seq": site.prod_dept_seq if site else None}


def req_remaining(row: PdReqRow) -> Decimal:
    return max(Decimal(row.req_qty or 0) - Decimal(row.plan_qty or 0), Decimal(0))


def _plan_row(s: Session, req: PdReq, r: PdReqRow) -> dict:
    """의뢰 행 하나로 만든 새 계획 행. 계획수량 기본값은 의뢰의 미반영 잔량, 납기·계획완료일은 완료요청일이다."""
    d = site_defaults(s, req.biz_unit_seq, r.item_seq)
    due = r.due_date
    start = min(clock.today(), due) if due else clock.today()
    return {"_state": "A", "src_kind": code("6017", "생산의뢰", session=s), "req_seq": r.req_seq, "req_serl": r.serl,
            "biz_unit_seq": req.biz_unit_seq, "item_seq": r.item_seq, "routing_seq": d["routing_seq"],
            "prod_dept_seq": d["prod_dept_seq"], "plan_qty": req_remaining(r), "plan_start": start, "plan_end": due, "due_date": due,
            "pjt_seq": r.pjt_seq, "unit_seq": r.unit_seq, "wbs_key": r.wbs_key, "is_confirmed": False, "is_wo_created": False,
            "is_stopped": False, "is_semi_target": False}


STOPPED_REQ = "중단된 의뢰 행입니다."
ALL_PLANNED = "계획에 모두 반영된 의뢰 행입니다."


def _skip_reason(s: Session, user: Principal, req: PdReq, r: PdReqRow) -> str | None:
    """계획으로 가져올 수 없는 의뢰 행의 사유(없으면 `None`). 중단된 행·잔량이 없는 행·완료 중단 프로젝트(7.1·7.2절)."""
    if r.progress == code("6016", "중단", session=s):
        return STOPPED_REQ
    if req_remaining(r) <= 0:
        return ALL_PLANNED
    if r.pjt_seq:
        try:
            pj.validate_project_ref(s, r.pjt_seq, unit_seq=r.unit_seq, user=user, new_input=True)
        except (Conflict, Invalid, Forbidden, NotFound) as e:
            return str(e)
    return None


def importable_requests(s: Session, user: Principal, date_from: date | None, date_to: date | None) -> tuple[list[dict], list[str]]:
    """[생산계획가져오기]: 집계기간(완료요청일)의 생산의뢰 행을 새 계획 행으로. 가져올 수 없는 행은 사유와 함께 건너뛴다."""
    q = (select(PdReq, PdReqRow).join(PdReqRow, PdReqRow.req_seq == PdReq.req_seq)
         .order_by(PdReqRow.due_date, PdReq.req_no, PdReqRow.serl))
    if date_from:
        q = q.where(PdReqRow.due_date >= date_from)
    if date_to:
        q = q.where(PdReqRow.due_date <= date_to)
    if (vis := req_services.project_visible(s, user, PdReqRow.pjt_seq)) is not None:
        q = q.where(vis)
    rows, skipped = [], []
    for req, r in s.execute(q):
        reason = _skip_reason(s, user, req, r)
        if reason:
            if reason not in (STOPPED_REQ, ALL_PLANNED):  # 중단·완료 행은 말없이 빼고, 프로젝트 사유는 알린다
                skipped.append(f"{req.req_no}-{r.serl}: {reason}")
            continue
        rows.append(_plan_row(s, req, r))
    return rows, skipped


def init_from_requests(s: Session, user: Principal, keys: list[tuple[int, int]]) -> dict:
    """생산의뢰입력의 Jump가 주간생산계획입력을 여는 `init`(머리 없는 화면이라 `sheets.sheet1`에 새 행). 못 가져오는 행이 있으면 거절한다."""
    rows = []
    for req_seq, serl in keys:
        r = s.get(PdReqRow, (req_seq, serl))
        req = s.get(PdReq, req_seq)
        if r is None or req is None:
            raise NotFound("생산의뢰 행이 없습니다. 다시 조회하십시오.")
        reason = _skip_reason(s, user, req, r)
        if reason:
            raise Conflict(f"생산의뢰 {req.req_no}-{serl}: {reason}")
        rows.append(_plan_row(s, req, r))
    return {"head": None, "sheets": {"sheet1": fill_plan_rows(s, rows)}}


# ---------------------------------------------------------------- 표시 칸 채우기

def fill_plan_rows(s: Session, rows: list[dict]) -> list[dict]:
    fill_help(s, rows, "biz_unit_seq", "biz_unit")
    fill_help(s, rows, "item_seq", "item")
    fill_help(s, rows, "routing_seq", "routing")
    fill_help(s, rows, "prod_dept_seq", "dept")
    req_services.fill_project_cols(s, rows)
    reqs = {x.req_seq: x.req_no for x in s.scalars(select(PdReq).where(PdReq.req_seq.in_({r.get("req_seq") for r in rows} - {None})))}
    for r in rows:
        r["req_no"] = reqs.get(r.get("req_seq"))
    return rows


# ---------------------------------------------------------------- 확정 (7.3절)

def confirm_blockers(s: Session, user: Principal | None, p: PdPlan, *, recheck: bool = False) -> list[str]:
    """일괄확정처리가 못 하는 사유 목록(7.3절 1~5). 비어 있으면 확정할 수 있다. `recheck`는 이미 확정된 계획의 조건을 다시 보는 것(작업지시생성)이다."""
    out: list[str] = []
    if p.is_confirmed and not recheck:
        return ["이미 확정된 계획입니다."]
    if p.is_stopped:  # 5
        out.append("생산중단이 켜져 있습니다.")
    if Decimal(p.plan_qty or 0) <= 0:
        out.append("생산계획수량이 0입니다.")
    steps = []
    if not p.routing_seq or s.scalars(select(PdItemRouting.item_routing_seq).where(
            PdItemRouting.item_seq == p.item_seq, PdItemRouting.routing_seq == p.routing_seq)).first() is None:  # 1
        out.append("품목에 공정흐름유형·차수가 없습니다(품목별공정흐름유형등록).")
    else:
        steps = list(s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == p.routing_seq).order_by(PdRoutingStep.step_no)))
        if not steps:
            out.append("공정흐름유형·차수에 공정 순서가 없습니다.")
        for st in steps:  # 2
            if default_workcenter(s, p.item_seq, p.routing_seq, st.step_no) is None:
                out.append(f"순서 {st.step_no} 공정의 기본 워크센터가 없습니다(제품별공정별워크센터등록).")
    if s.scalars(select(PdSiteItem.site_item_seq).where(  # 3
            PdSiteItem.biz_unit_seq == p.biz_unit_seq, PdSiteItem.item_seq == p.item_seq)).first() is None:
        out.append("생산사업장별생산품목에 등록되지 않은 품목입니다.")
    if p.pjt_seq:  # 4
        try:
            pj.validate_project_ref(s, p.pjt_seq, unit_seq=p.unit_seq, user=user, new_input=True)
        except (Conflict, Invalid, Forbidden, NotFound) as e:
            out.append(str(e))
    return out


def default_workcenter(s: Session, item_seq: int, routing_seq: int, step_no: int) -> PdItemProcWc | None:
    """제품별공정별워크센터의 기본 워크센터(사용 중인 것). 없으면 `None`."""
    q = (select(PdItemProcWc).join(PdWorkcenter, PdWorkcenter.wc_seq == PdItemProcWc.wc_seq)
         .where(PdItemProcWc.item_seq == item_seq, PdItemProcWc.routing_seq == routing_seq, PdItemProcWc.step_no == step_no,
                PdItemProcWc.is_default == True, PdWorkcenter.use_yn == True))  # noqa: E712
    return s.scalars(q).first()


def pms_done_warning(s: Session, p: PdPlan) -> str | None:
    """그 계획의 작업(WBS)이 PMS에서 이미 완료(100%)면 경고 문구, 아니면 `None`(7.3·7.4절, 연동 계약 2.2절).

    막지 않는다: 재작업·추가 제작처럼 완료 뒤에도 만들 일이 있고, PMS 완료율로 ERP 생산을 막는 것은 원천 경계(작업 진척의 원천은 PMS, 생산의 원천은 ERP)를
    넘는다. 다만 PMS는 완료 작업의 실적을 `무시(완료 작업)`으로 받으므로 이 생산 실적은 PMS 진척에 반영되지 않는다. ERP가 마지막으로 받은 IF-PMS-05 값을 본다.
    """
    if not p.pjt_seq or not p.wbs_key:
        return None
    w = pj_wbs.wbs_done_by_pms(s, p.pjt_seq, p.wbs_key)
    if w is None:
        return None
    name = " ".join(x for x in (w.wbs_order, w.wbs_name) if x) or "작업"
    return f"PMS에서 이 작업({name})은 이미 완료(100%)입니다. 이 실적은 PMS 진척에 반영되지 않습니다."


def confirm_plan(s: Session, user: Principal, p: PdPlan) -> str | None:
    """확정(7.3절). 사유가 있으면 `Conflict`(문구는 사유를 `; `로 이은 것). PMS에서 이미 완료된 작업이면 경고 문구를 돌려준다(확정은 한다)."""
    reasons = confirm_blockers(s, user, p)
    if reasons:
        raise Conflict("; ".join(reasons))
    p.is_confirmed, p.confirmed_at, p.confirmed_by = True, clock.now().replace(microsecond=0), user.user_seq
    log_change("pd_plan", p.plan_seq, "확정", {"is_confirmed": [False, True]}, session=s)
    return pms_done_warning(s, p)


def unconfirm_plan(s: Session, user: Principal, p: PdPlan) -> None:
    """일괄확정취소: 작업지시생성이 꺼진 행만(7.3절)."""
    if not p.is_confirmed:
        raise Conflict("확정되지 않은 계획입니다.")
    if p.is_wo_created:
        raise Conflict("작업지시가 만들어진 계획은 확정을 취소할 수 없습니다. 작업지시취소를 먼저 하십시오.")
    p.is_confirmed, p.confirmed_at, p.confirmed_by = False, None, None
    log_change("pd_plan", p.plan_seq, "확정취소", {"is_confirmed": [True, False]}, session=s)


# ---------------------------------------------------------------- 작업지시생성 (7.4절)

def schedule_dates(start: date, end: date, std_mins: list[int | None]) -> list[date]:
    """공정 순서마다 작업예정일(7.4절): 첫 공정 = 시작일, 마지막 공정 = 완료일, 가운데는 표준작업시간 비율로 나눈 날짜.
    표준작업시간이 하나라도 없거나 합이 0이면 같은 간격. 공정이 하나면 시작일."""
    n = len(std_mins)
    if end < start:
        end = start
    if n <= 1:
        return [start] * n
    span = (end - start).days
    head = std_mins[:-1]  # 마지막 공정의 시간은 위치에 영향이 없다
    if all(v for v in head) and sum(head) > 0:
        cum, acc = [0.0], 0
        for v in head:
            acc += v
            cum.append(acc / sum(head))
        frac = cum  # n개: 0 … 1
    else:
        frac = [i / (n - 1) for i in range(n)]
    return [start + timedelta(days=round(f * span)) for f in frac]


def _grade_origin(s: Session, p: PdPlan) -> tuple[int, int]:
    """작업지시의 등급은 프로젝트와 품목의 등급 중 높은 쪽(7.1절). 출처는 그 등급을 준 쪽 값(같으면 더 큰 값)이다. 모두 비면 공개·자사."""
    cands = []
    it = s.get(DaItem, p.item_seq)
    if it and it.sec_grade:
        cands.append((int(it.sec_grade), int(it.data_origin or 1)))
    if p.pjt_seq:
        pr = pj.current_project(s, p.pjt_seq)
        if pr and pr.sec_grade:
            cands.append((int(pr.sec_grade), int(pr.data_origin or 1)))
    return max(cands) if cands else (1, 1)


def create_workorders(s: Session, user: Principal, p: PdPlan) -> list[PdWorkorder]:
    """작업지시생성(7.4절). 확정된 계획 한 행 → 그 공정차수의 공정 순서마다 작업지시 한 건. 지시수량 = 생산계획수량.
    생성과 동시에 작업지시마다 IF-MES-02(작성)를 쌓는다. 계획의 `is_wo_created`를 켠다. 사유가 있으면 `Conflict`."""
    if not p.is_confirmed:
        raise Conflict("확정되지 않은 계획입니다.")
    if p.is_wo_created:
        raise Conflict("이미 작업지시가 만들어진 계획입니다.")
    if p.is_stopped:
        raise Conflict("생산중단된 계획입니다.")
    reasons = confirm_blockers(s, user, p, recheck=True)  # 공정·워크센터·프로젝트 상태를 다시 본다(7.1·7.4절)
    if reasons:
        raise Conflict("; ".join(reasons))
    steps = list(s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == p.routing_seq).order_by(PdRoutingStep.step_no)))
    wcs = [default_workcenter(s, p.item_seq, p.routing_seq, st.step_no) for st in steps]
    today = clock.today()
    start = p.plan_start or p.plan_end or today
    end = p.plan_end or start
    dates = schedule_dates(start, end, [w.std_time_min for w in wcs])
    grade, origin = _grade_origin(s, p)
    out: list[PdWorkorder] = []
    for st, w, d in zip(steps, wcs, dates):
        no = next_no("PD_WO", today, session=s)
        if no is None:
            raise Conflict("작업지시번호 자동생성이 꺼져 있어 작업지시를 만들 수 없습니다.")
        wc = s.get(PdWorkcenter, w.wc_seq)
        wo = PdWorkorder(
            wo_no=no, wo_date=today, plan_seq=p.plan_seq, step_no=st.step_no, proc_seq=st.proc_seq, routing_seq=p.routing_seq,
            is_last_proc=bool(st.is_last), wc_seq=w.wc_seq, prod_dept_seq=p.prod_dept_seq or (wc.prod_dept_seq if wc else None),
            work_kind=code("6011", "생산계획", session=s), item_seq=p.item_seq, wo_qty=p.plan_qty, work_date=d, due_date=p.due_date,
            status=code("6012", "작성", session=s), is_stopped=False, good_qty_sum=Decimal(0), is_proc_done=False,
            pjt_seq=p.pjt_seq, unit_seq=p.unit_seq, wbs_key=p.wbs_key, sec_grade=grade, data_origin=origin,
            mes_status=code("6014", "미전송", session=s), mes_notice_seq=0, biz_unit_seq=p.biz_unit_seq)
        s.add(wo)
        s.flush()
        enqueue_workorder(s, wo, STATUS_CREATE)
        out.append(wo)
    p.is_wo_created = True
    log_change("pd_plan", p.plan_seq, "작업지시생성", {"is_wo_created": [False, True]}, session=s)
    return out


# ---------------------------------------------------------------- 작업지시취소 (7.4절)

def workorders_of(s: Session, plan_seq: int) -> list[PdWorkorder]:
    return list(s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq == plan_seq).order_by(PdWorkorder.step_no, PdWorkorder.wo_seq)))


def alive_workorders_of(s: Session, plan_seq: int) -> list[PdWorkorder]:
    """취소 상태(MES가 취소를 받아들였고 취소된 실적 때문에 남겨 둔 것)가 아닌 계획의 작업지시."""
    cancel = code("6012", "취소")
    return [w for w in workorders_of(s, plan_seq) if w.status != cancel]


def result_exists(s: Session, wo_seq: int) -> str | None:
    """그 작업지시에 취소되지 않은 작업실적이 있으면 그 실적번호(없으면 `None`). 실적 화면은 다음 묶음이 만든다."""
    return s.scalars(select(PdWorkResult.result_no).where(
        PdWorkResult.wo_seq == wo_seq, PdWorkResult.is_canceled == False).order_by(PdWorkResult.result_seq.desc()).limit(1)).first()  # noqa: E712


def cancel_workorders(s: Session, user: Principal, p: PdPlan) -> list[PdWorkorder]:
    """작업지시취소(7.4절). 그 계획의 작업지시에 실적이 하나도 없을 때만 된다. 취소 통지(IF-MES-02, `취소`)를 쌓을 뿐이고
    MES가 받아들이면(`remove_canceled_workorder`) 작업지시를 지우고 계획의 작업지시생성을 끈다. MES가 409 `result_exists`로 거부하면
    작업지시는 그대로 둔다(`mes_status`가 `오류`가 되고 사유는 연동 대기열에 남는다)."""
    wos = alive_workorders_of(s, p.plan_seq)
    if not p.is_wo_created or not wos:
        raise Conflict("작업지시가 없는 계획입니다.")
    for wo in wos:
        if (no := result_exists(s, wo.wo_seq)):
            raise Conflict(f"실적이 있어 작업지시를 취소할 수 없습니다(작업지시 {wo.wo_no}, 실적 {no}). 진행 중인 작업은 중단을 쓰십시오.")
    for wo in wos:
        enqueue_workorder(s, wo, STATUS_CANCEL)
    log_change("pd_plan", p.plan_seq, "작업지시취소요청", None, session=s)
    return wos


def remove_canceled_workorder(s: Session, wo: PdWorkorder) -> None:
    """MES가 취소를 받아들였다: 작업지시를 지우고, 그 계획에 작업지시가 더 없으면 `작업지시생성`을 끈다(7.4절).
    취소된 실적·공수가 붙은 작업지시는 지우면 고아 행이 남으므로 지우지 않고 진행상태를 `취소`로 둔다(살아 있는 작업지시로 세지 않는다)."""
    plan_seq = wo.plan_seq
    has_history = (s.scalars(select(PdWorkResult.result_seq).where(PdWorkResult.wo_seq == wo.wo_seq).limit(1)).first() is not None
                   or s.scalars(select(PdWorkLabor.result_seq).where(PdWorkLabor.wo_seq == wo.wo_seq).limit(1)).first() is not None)
    if has_history:
        wo.status = code("6012", "취소", session=s)
        log_change("pd_workorder", wo.wo_seq, "작업지시취소", {"status": [None, STATUS_CANCEL]}, session=s)
    else:
        from ..qc import services as qc

        qc.clear_rework_link(s, wo_seqs={wo.wo_seq})  # 재작업 작업지시가 지워지면 부적합의 연결도 비운다
        s.delete(wo)
    s.flush()
    p = s.get(PdPlan, plan_seq) if plan_seq else None
    if p is not None and not alive_workorders_of(s, plan_seq):
        p.is_wo_created = False
        log_change("pd_plan", p.plan_seq, "작업지시취소", {"is_wo_created": [True, False]}, session=s)


# ---------------------------------------------------------------- 중단·중단취소 (5.3.3·5.3.4절)

def wo_status_name(s: Session, wo: PdWorkorder) -> str:
    return STATUS_DONE if wo.status == code("6012", "완료", session=s) else STATUS_CREATE


def set_wo_stopped(s: Session, wo: PdWorkorder, stopped: bool) -> bool:
    """작업지시의 중단 여부를 바꾸고 IF-MES-02를 쌓는다. 이미 그 값이면 아무것도 하지 않고 `False`."""
    if bool(wo.is_stopped) == stopped:
        return False
    wo.is_stopped = stopped
    enqueue_workorder(s, wo, wo_status_name(s, wo))
    return True


def set_plan_stopped(s: Session, p: PdPlan, stopped: bool) -> int:
    """생산중단 체크(5.3.3절): 계획과 그 계획의 모든 작업지시에 중단을 켜고 끈다. 바뀐 작업지시 수를 돌려준다."""
    p.is_stopped = stopped
    n = sum(1 for wo in workorders_of(s, p.plan_seq) if set_wo_stopped(s, wo, stopped))
    log_change("pd_plan", p.plan_seq, "생산중단" if stopped else "생산중단취소", {"is_stopped": [not stopped, stopped]}, session=s)
    return n


# ---------------------------------------------------------------- 작업지시 완료와 되돌림 (7.8절)

def prod_in_qty(s: Session, wo_seq: int) -> Decimal:
    """그 작업지시 실적의 생산입고 누계(취소된 실적 제외)."""
    return Decimal(s.scalar(select(func.coalesce(func.sum(PdWorkResult.in_qty), 0)).where(
        PdWorkResult.wo_seq == wo_seq, PdWorkResult.is_canceled == False)) or 0)  # noqa: E712


def completion_met(s: Session, wo: PdWorkorder) -> bool:
    """7.8절 완료 조건. 재작업 작업지시는 공정 완료 표시만, 그 밖은 양품 누계 ≥ 지시수량이고 공정 완료 표시, 최종 공정이면 생산입고 누계 ≥ 지시수량."""
    if wo.work_kind == code("6011", "재작업", session=s):
        return bool(wo.is_proc_done)
    met = Decimal(wo.good_qty_sum or 0) >= Decimal(wo.wo_qty or 0) and bool(wo.is_proc_done)
    if met and wo.is_last_proc:
        met = prod_in_qty(s, wo.wo_seq) >= Decimal(wo.wo_qty or 0)
    return met


def refresh_completion(s: Session, wo: PdWorkorder) -> str | None:
    """실적·입고가 바뀐 뒤 부른다(7.8절). `작성`인데 조건을 채우면 `완료`로 바꾸고 IF-MES-02(완료)를, `완료`인데 조건이 깨졌으면
    `작성`으로 되돌리고 IF-MES-02(작성)를 쌓는다. 바꿨으면 새 진행상태 이름, 아니면 `None`.
    (WBS가 있는 작업지시의 IF-PMS-06 재송신은 실적 저장 쪽 몫이다 — 7.12절)"""
    if wo.status == code("6012", "취소", session=s):
        return None  # 취소 상태는 실적·입고가 바뀌어도 되살리지 않는다
    done = code("6012", "완료", session=s)
    met = completion_met(s, wo)
    if wo.status != done and met:
        wo.status = done
        enqueue_workorder(s, wo, STATUS_DONE)
        return STATUS_DONE
    if wo.status == done and not met:
        wo.status = code("6012", "작성", session=s)
        enqueue_workorder(s, wo, STATUS_CREATE)
        return STATUS_CREATE
    return None


# ---------------------------------------------------------------- 재료자원변경확인 (5.3.3절)

def source_changes(s: Session, p: PdPlan) -> list[str]:
    """원천 재료자원 행이 계획 뒤에 바뀐 내용(수량 변경·삭제 표시·등록구분 변경). 원천이 없으면 빈 목록."""
    if not p.req_seq or not p.req_serl:
        return []
    r = s.get(PdReqRow, (p.req_seq, p.req_serl))
    if r is None or r.from_kind != req_services.FROM_BOM:
        return []
    bom = s.get(PjBom, (r.from_seq, r.from_serl))
    if bom is None:
        return ["원천 재료자원 행이 지워졌습니다."]
    out = []
    if bom.del_yn:
        out.append(f"재료자원 행 {bom.bom_level}이(가) 삭제 표시되었습니다.")
    if bom.proc_cd != code("7010", "사내제작", session=s):
        out.append(f"재료자원 행 {bom.bom_level}의 조달구분이 사내제작이 아닙니다.")
    if bom.total_qty is not None and Decimal(r.req_qty or 0) > Decimal(bom.total_qty):
        out.append(f"재료자원 행 {bom.bom_level}의 총소요량({bom.total_qty.normalize():f})이 의뢰수량({Decimal(r.req_qty).normalize():f})보다 줄었습니다.")
    if bom.mod_yn:
        out.append(f"재료자원 행 {bom.bom_level}이(가) 변경 표시되었습니다.")
    return out
