"""IF-MES-03 생산실적 수신 (ERP 04 7.5절·9.1절, 연동 계약 4.3·6절, MES 03 9.3절).

주소는 `POST /if/v1/erp/mes/work-results`(MES 03 9.3·9.7절). 연동 키는 실적번호다. 본문 키(MES 03 9.3절 그대로):
`result_no, seq_no, is_canceled, wo_no, proc_cd, wc_cd, work_date, prod_qty, good_qty, bad_qty, defect_type_cd, lot_no, rep_emp_no,
start_at, end_at, work_min, worker_cnt, labor_hr, is_proc_done, close_kind`.

처리(7.5절):
- 같은 실적번호가 더 큰 통지 순번으로 오면 덮어쓰고, 작거나 같은 순번은 무시한다(`skipped`).
- 작업일의 달이 05 `생산실적마감`이면(고치기 전의 작업일이 닫힌 달이어도) 저장하지 않고 `hold_inbound("생산실적마감 YYYYMM")`를 돌려준다.
- 작업지시를 못 찾으면 404(`wo_not_found`), 생산수량이 양품 + 불량과 다르거나 중단 중인 작업지시로 `강제종료`·수량 0이 아닌 실적이 오면 422·409로 거부한다.
  워크센터·불량유형·대표작업자를 못 찾으면 반영하고 경고로 돌려준다(워크센터는 작업지시의 워크센터를 쓴다).
- `is_canceled`가 켜져 오면 실적에 취소 표시를 하고 공수·투입·자동입고를 되돌린다(입고된 품목이 이미 출고됐으면 409로 거부).
- 반영 뒤 `result_services.apply_result_effects`: 작업공수·입고상태·최종검사 의뢰·자동입고·작업지시 양품 누계와 완료·IF-PMS-06.
- 이 실적을 기다리던(먼저 와서 보류된) 공수·투입·입고대상 건은 `release_hold`로 푼다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.integration.inbound import InboundRequest, InboundResult, accept_seq, hold_inbound, if_endpoint
from plant_common.integration.outbox import release_hold

from ...hr.models import HrEmp
from ...qc.models import QcDefectType
from .. import result_services as rs
from ..models import PdProc, PdWorkcenter, PdWorkorder, PdWorkResult
from . import mes_common as mc
from .workorder import mark_mes_received

IF_NO = "IF-MES-03"
CLOSE_KINDS = ("정상", "자동종료", "강제종료")


def _key(p) -> str | None:
    return p.get("result_no") if isinstance(p, dict) else None


@if_endpoint(IF_NO, "/erp/mes/work-results", key_of=_key)
def receive_work_result(req: InboundRequest):
    return handle(req.session, req.payload)


def handle(s, payload):
    d = mc.body_dict(payload)
    result_no = mc.text(d, "result_no", required=True, maxlen=20)
    seq_no = mc.integer(d, "seq_no", required=True)
    wo_no = mc.text(d, "wo_no", required=True, maxlen=20)
    work_date = mc.a_date(d, "work_date", required=True)
    canceled = mc.flag(d, "is_canceled")
    prod, good, bad = (mc.decimal(d, k, default=Decimal(0)) for k in ("prod_qty", "good_qty", "bad_qty"))
    close_kind = mc.text(d, "close_kind", maxlen=10)
    if close_kind is not None and close_kind not in CLOSE_KINDS:
        raise mc.bad("close_kind", f"{'·'.join(CLOSE_KINDS)} 중 하나여야 합니다.")
    if min(prod, good, bad) < 0:
        raise mc.bad("prod_qty", "수량은 0 이상이어야 합니다.")

    wo = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == wo_no)).first()
    if wo is None:
        raise NotFound(f"작업지시를 찾을 수 없습니다: {wo_no}", code="wo_not_found")
    mark_mes_received(s, wo)  # MES가 이 작업지시로 일을 보냈다: 보류됐던 IF-MES-02는 받은 것이다
    res = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == result_no)).first()
    mark = mc.seq_mark(s, "RESULT", result_no)  # 받은 적 없는 실적의 취소도 순번이 남아 있다(`pd_mes_seq`)
    if res is None and mark is not None and not accept_seq(mark.mes_seq_no, seq_no):
        return InboundResult(skipped=1, if_key=result_no, sec_grade=wo.sec_grade)  # 취소보다 늦게 온 더 작은 순번의 원본 실적
    if res is not None:
        if not rs.is_mes(s, res):
            raise Conflict(f"실적번호 {result_no}는 ERP에서 입력한 실적입니다.", code="result_no_conflict")
        if res.wo_seq != wo.wo_seq:
            raise Invalid("실적의 작업지시번호는 바꿀 수 없습니다.", code="key_changed")
        if not accept_seq(res.mes_seq_no, seq_no):
            return InboundResult(skipped=1, if_key=result_no, sec_grade=wo.sec_grade)
    elif canceled:
        mc.remember_seq(s, "RESULT", result_no, seq_no, canceled=True)  # 받은 적 없는 실적의 취소: 되돌릴 것은 없고 순번만 남긴다
        return InboundResult(skipped=1, if_key=result_no, sec_grade=wo.sec_grade)

    for day in {work_date, res.work_date if res is not None else work_date}:  # 7.5절 마감월 실적
        if rs.production_closed(s, wo.biz_unit_seq, day):
            return hold_inbound(rs.close_reason(day), result_no)

    now = clock.now().replace(microsecond=0)
    warnings: list[str] = []
    if canceled:
        rs.revert_result(s, res, warnings, strict_insp=False)  # 검사가 시작된 의뢰는 남기고 경고(6.5절)
        res.is_canceled, res.mes_seq_no, res.mes_recv_at = True, seq_no, now
        mc.remember_seq(s, "RESULT", result_no, seq_no, canceled=True)
        res.in_status = None
        rs.refresh_workorder(s, wo)
        return InboundResult(processed=1, warnings=warnings, if_key=result_no, sec_grade=wo.sec_grade)

    if wo.is_stopped and not (close_kind == "강제종료" and prod == 0):  # 7.4절
        raise Conflict("중단 중인 작업지시로는 종료구분 강제종료이고 생산수량 0인 실적만 받습니다.", code="wo_stopped")
    if prod != good + bad:
        raise mc.bad("prod_qty", "생산수량은 양품수량 + 불량수량이어야 합니다.")
    proc_cd = mc.text(d, "proc_cd", maxlen=10)
    proc = s.get(PdProc, wo.proc_seq) if wo.proc_seq else None
    if proc_cd and proc and proc.proc_cd != proc_cd:
        raise mc.bad("proc_cd", f"작업지시의 공정({proc.proc_cd})과 다릅니다.")
    if res is not None and Decimal(str(res.in_qty or 0)) > good:
        raise Conflict(f"이미 생산입고한 수량({rs.qstr(res.in_qty)})이 양품수량({rs.qstr(good)})보다 큽니다. 생산입고를 먼저 정리하십시오.",
                       code="in_qty_over")

    wc_cd = mc.text(d, "wc_cd", maxlen=10)
    wc = s.scalars(select(PdWorkcenter).where(PdWorkcenter.wc_cd == wc_cd)).first() if wc_cd else None
    if wc_cd and wc is None:
        warnings.append(f"워크센터를 찾을 수 없어 작업지시의 워크센터를 씁니다: {wc_cd}")
    dt_cd = mc.text(d, "defect_type_cd", maxlen=10)
    dt = s.scalars(select(QcDefectType).where(QcDefectType.defect_type_cd == dt_cd)).first() if dt_cd else None
    if dt_cd and dt is None:
        warnings.append(f"불량유형을 찾을 수 없습니다: {dt_cd}")
    emp_no = mc.text(d, "rep_emp_no", maxlen=20)
    emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first() if emp_no else None
    if emp_no and emp is None:
        warnings.append(f"대표작업자를 찾을 수 없습니다: {emp_no}")

    is_new = res is None
    if is_new:
        res = PdWorkResult(result_no=result_no, source=code("6013", "MES", session=s), work_date=work_date, wo_seq=wo.wo_seq,
                           item_seq=wo.item_seq, in_qty=Decimal(0), final_insp_yn=False)
        s.add(res)
    final_wc = wc.wc_seq if wc else wo.wc_seq
    res.work_date, res.proc_seq, res.wc_seq = work_date, wo.proc_seq, final_wc
    res.biz_unit_seq = wo.biz_unit_seq
    if is_new:
        res.result_dept_seq = wo.prod_dept_seq or (wc.prod_dept_seq if wc else None)
    res.prod_qty, res.good_qty, res.bad_qty = prod, good, bad
    res.defect_type_seq = dt.defect_type_seq if dt else None
    res.start_at, res.end_at = mc.a_datetime(d, "start_at"), mc.a_datetime(d, "end_at")
    res.work_min, res.worker_cnt = mc.integer(d, "work_min"), mc.integer(d, "worker_cnt")
    res.labor_hr = mc.decimal(d, "labor_hr")
    res.rep_emp_seq = emp.emp_seq if emp else None
    res.lot_no = mc.text(d, "lot_no", maxlen=40)
    res.is_proc_done = mc.flag(d, "is_proc_done")
    res.close_kind = close_kind
    res.pjt_seq, res.unit_seq, res.wbs_key = wo.pjt_seq, wo.unit_seq, wo.wbs_key
    res.mes_seq_no, res.mes_recv_at, res.is_canceled = seq_no, now, False
    s.flush()
    wo.mes_wc_cd = wc.wc_cd if wc else (wc_cd or wo.mes_wc_cd)  # 7.5절 "작업지시 갱신": MES가 배분한 워크센터

    rs.apply_result_effects(s, res, wo, warnings)
    release_hold(rs.waiting_reason(result_no), session=s)  # 이 실적을 기다리던 공수·투입·입고대상 건
    return InboundResult(processed=1, warnings=warnings, if_key=result_no, sec_grade=wo.sec_grade)
