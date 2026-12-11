"""IF-MES-04 노무실적 수신 (ERP 04 7.5절 "공수 수신"·9.1절, 연동 계약 4.3절, MES 03 9.4절).

주소는 `POST /if/v1/erp/mes/labor`. 한 건 = 한 실적의 한 사람이고 연동 키는 실적번호 + 사번이다. 본문 키(MES 03 9.4절 그대로):
`result_no, wo_no, emp_no, work_min, worker_cnt, labor_hr, result_seq_no`(그 실적의 IF-MES-03 통지 순번).

- `pd_work_labor`(실적번호 + 사번)에 덮어쓴다. `result_seq_no`가 그 행에 저장된 순번(`mes_seq_no`)보다 작으면 무시한다. 정정으로 빠진 사람은
  작업시간 0·공수 0으로 오므로 행을 그대로 덮어쓴다.
- 실적이 아직 없으면(실적보다 먼저 옴) `hold_inbound("실적 없음 …")`로 보류하고, 실적이 들어올 때 IF-MES-03 처리가 푼다.
- 작업일의 달이 `생산실적마감`이면 보류한다. 사번을 못 찾으면 422(`emp_not_found`).
- 작업공수는 `labor_hr`, 비면 작업시간(분) ÷ 60이다. 반영 뒤 실적의 작업공수를 작업자별 합으로 다시 구한다(7.5절 "작업공수").
- 본문이 `{"rows": [...]}`이거나 목록이어도 받는다(한 건씩 오는 것이 기본이다).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.integration.inbound import InboundRequest, InboundResult, hold_inbound, if_endpoint

from ...hr.models import HrEmp
from .. import result_services as rs
from ..models import PdWorkorder, PdWorkLabor, PdWorkResult
from . import mes_common as mc
from .workorder import mark_mes_received

IF_NO = "IF-MES-04"


def _key(p) -> str | None:
    if isinstance(p, dict) and p.get("result_no"):
        return f"{p.get('result_no')}|{p.get('emp_no')}"
    return None


@if_endpoint(IF_NO, "/erp/mes/labor", key_of=_key)
def receive_labor(req: InboundRequest):
    p = req.payload
    items = p.get("rows") if isinstance(p, dict) and isinstance(p.get("rows"), list) else (p if isinstance(p, list) else [p])
    out = InboundResult()
    for it in items:
        r = handle_one(req.session, it)
        if not isinstance(r, InboundResult):  # 보류: 한 건이라도 보류하면 본문 전체를 보류한다(같은 실적의 건들이 함께 온다)
            return r
        out.processed += r.processed
        out.skipped += r.skipped
        out.warnings += r.warnings
        out.if_key = out.if_key or r.if_key
    return out


def handle_one(s, payload):
    d = mc.body_dict(payload)
    result_no = mc.text(d, "result_no", required=True, maxlen=20)
    emp_no = mc.text(d, "emp_no", required=True, maxlen=20)
    seq_no = mc.integer(d, "result_seq_no", required=True)
    work_min = mc.integer(d, "work_min") or 0
    labor_hr = mc.decimal(d, "labor_hr")
    if work_min < 0 or (labor_hr is not None and labor_hr < 0):
        raise mc.bad("work_min", "0 이상이어야 합니다.")
    key = f"{result_no}|{emp_no}"
    res = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == result_no)).first()
    if res is None:
        return hold_inbound(rs.waiting_reason(result_no), key)
    if not rs.is_mes(s, res):
        raise Conflict(f"실적번호 {result_no}는 ERP에서 입력한 실적입니다.", code="result_no_conflict")
    wo_no = mc.text(d, "wo_no", maxlen=20)
    wo = s.get(PdWorkorder, res.wo_seq)
    if wo_no and wo and wo.wo_no != wo_no:
        raise Invalid("실적의 작업지시번호와 다릅니다.", code="key_changed")
    mark_mes_received(s, wo)
    if rs.production_closed(s, res.biz_unit_seq, res.work_date):
        return hold_inbound(rs.close_reason(res.work_date), key)
    emp = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first()
    if emp is None:
        raise NotFound(f"작업자(사번)를 찾을 수 없습니다: {emp_no}", code="emp_not_found")
    if res.is_canceled:
        return InboundResult(skipped=1, if_key=key)  # 취소된 실적의 공수는 받지 않는다(MES도 취소 때 따로 보내지 않는다)
    row = s.get(PdWorkLabor, (res.result_seq, emp.emp_seq))
    if row is not None and row.mes_seq_no is not None and seq_no < row.mes_seq_no:
        return InboundResult(skipped=1, if_key=key)
    if row is None:
        row = PdWorkLabor(result_seq=res.result_seq, emp_seq=emp.emp_seq)
        s.add(row)
    row.work_min = work_min
    row.labor_hr = labor_hr if labor_hr is not None else (Decimal(work_min) / Decimal(60)).quantize(rs.Q5, rounding=ROUND_HALF_UP)
    row.wo_seq, row.wc_seq, row.work_date, row.biz_unit_seq = res.wo_seq, res.wc_seq, res.work_date, res.biz_unit_seq
    row.pjt_seq, row.unit_seq, row.wbs_key = res.pjt_seq, res.unit_seq, res.wbs_key
    row.mes_seq_no = seq_no
    rs.recompute_labor(s, res)
    return InboundResult(processed=1, if_key=key, sec_grade=wo.sec_grade if wo else None)
