"""IF-MES-02 작업지시 송신 (ERP 04 9.1절, 연동 계약 4.3·5.3절, MES 02 9.2·9.3절).

작업지시생성(진행상태 `작성`), 작업지시취소(`취소`), 생산중단·중단취소와 작업지시조회의 중단·중단취소(중단 여부), 완료(`완료`)와
완료 되돌림(`작성`)이 모두 같은 모양으로 나간다. 한 통지는 작업지시 한 건의 **지금 값 전체**이고(MES 02 7.2절) 통지 순번
(`pd_workorder.mes_notice_seq`, IF-MES-08과 같은 열)을 보낼 때마다 1 올린다. 연동 키는 작업지시번호다. 같은 키의 아직 못 보낸 옛 통지는
대기열이 취소하므로(01 7.10절) 마지막 값만 나간다.

본문 키(MES 02 9.2절 그대로):
`wo_no, seq_no, biz_unit_cd, prod_dept_cd, item_no, proc_cd, routing_cd, routing_rev, step_no, is_last_proc, wc_cd, wo_qty, unit_cd,
wo_date, work_date, due_date, work_kind, status, is_stopped, plan_no, pjt_no, pjt_name, cust_name, unit_no, unit_name, unit_due_date,
wbs_key, wbs_no, wbs_name, drawing_no, sec_grade, data_origin`.
`work_kind`는 6011 코드값(char(7)), `sec_grade`·`data_origin`은 정수(구현 공통 지시 4절 7항), 수량은 소수 문자열, 날짜는 `YYYY-MM-DD`다.

MES의 응답이 오면(`_on_response`): 2xx → `mes_status = 수신확인`(MES가 기준정보 대기로 보류했으면 `전송`. 보류가 풀린 뒤에는 MES가 그 작업지시로
보낸 첫 수신이 `수신확인`으로 올린다: `mark_mes_received`), 취소 통지가 받아들여지면 작업지시를 지우고
그 계획의 작업지시생성을 끈다(7.4절). 409·422 같은 4xx → `mes_status = 오류`, 취소 통지의 409 `result_exists`면 작업지시는 그대로 둔다.
5xx·시간 초과는 대기열이 간격을 늘려 다시 보내므로 건드리지 않는다.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import enqueue, outbound

from ...da.models import DaBizUnit, DaCust, DaDept, DaItem, DaUnit
from ...pj import services as pj
from ...pj.models import PjUnit, PjWbs
from ..models import PdPlan, PdProc, PdRoutingType, PdWorkcenter, PdWorkorder

IF_NO = "IF-MES-02"
MES_PATH = "/if/v1/mes/work-orders"
STATUS_CREATE, STATUS_DONE, STATUS_CANCEL = "작성", "완료", "취소"


def _qty(v: Any) -> str:
    return format(Decimal(v or 0).normalize(), "f")


def _date(v: Any) -> str | None:
    return v.isoformat() if v else None


def build_payload(s: Session, wo: PdWorkorder, status: str, seq_no: int) -> dict:
    """작업지시 한 건의 지금 값 전체(MES 02 9.2절). 프로젝트명·매출처명·호기·WBS는 02 테이블을 읽는다(`NEEDS.md` 1절 7번)."""
    bu = s.get(DaBizUnit, wo.biz_unit_seq) if wo.biz_unit_seq else None
    dept = s.get(DaDept, wo.prod_dept_seq) if wo.prod_dept_seq else None
    item = s.get(DaItem, wo.item_seq)
    unit = s.get(DaUnit, item.base_unit_seq) if item and item.base_unit_seq else None
    proc = s.get(PdProc, wo.proc_seq) if wo.proc_seq else None
    routing = s.get(PdRoutingType, wo.routing_seq) if wo.routing_seq else None
    wc = s.get(PdWorkcenter, wo.wc_seq) if wo.wc_seq else None
    plan = s.get(PdPlan, wo.plan_seq) if wo.plan_seq else None
    p = pj.current_project(s, wo.pjt_seq) if wo.pjt_seq else None
    cust = s.get(DaCust, p.cust_seq) if p and p.cust_seq else None
    u = s.get(PjUnit, wo.unit_seq) if wo.unit_seq else None
    w = (s.scalars(select(PjWbs).where(PjWbs.pjt_seq == wo.pjt_seq, PjWbs.wbs_key == wo.wbs_key)).first()
         if wo.pjt_seq and wo.wbs_key else None)
    return {
        "wo_no": wo.wo_no, "seq_no": seq_no, "biz_unit_cd": bu.biz_unit_cd if bu else None,
        "prod_dept_cd": dept.dept_cd if dept else None, "item_no": item.item_no if item else None,
        "proc_cd": proc.proc_cd if proc else None, "routing_cd": routing.routing_cd if routing else None,
        "routing_rev": routing.routing_rev if routing else None, "step_no": wo.step_no, "is_last_proc": bool(wo.is_last_proc),
        "wc_cd": wc.wc_cd if wc else None, "wo_qty": _qty(wo.wo_qty), "unit_cd": unit.unit_cd if unit else None,
        "wo_date": _date(wo.wo_date), "work_date": _date(wo.work_date), "due_date": _date(wo.due_date), "work_kind": wo.work_kind,
        "status": status, "is_stopped": bool(wo.is_stopped), "plan_no": plan.plan_no if plan else None,
        "pjt_no": p.pjt_no if p else None, "pjt_name": p.pjt_name if p else None, "cust_name": cust.cust_name if cust else None,
        "unit_no": u.unit_no if u else None, "unit_name": u.unit_name if u else None,
        "unit_due_date": _date(u.deliv_plan_date) if u else None,
        "wbs_key": wo.wbs_key, "wbs_no": w.wbs_order if w else None, "wbs_name": w.wbs_name if w else None,
        "drawing_no": item.drawing_no if item else None, "sec_grade": wo.sec_grade, "data_origin": wo.data_origin,
    }


def enqueue_workorder(s: Session, wo: PdWorkorder, status: str = STATUS_CREATE) -> dict:
    """작업지시의 지금 값을 IF-MES-02로 대기열에 쌓는다(저장 처리와 같은 트랜잭션). 통지 순번을 1 올리고 `mes_status`를 `미전송`으로 둔다.

    `status`: `작성`(생성·중단·중단취소·완료 되돌림·값 변경), `완료`, `취소`. 등급은 작업지시의 `sec_grade`다(7.1절).
    """
    wo.mes_notice_seq = int(wo.mes_notice_seq or 0) + 1
    wo.mes_status = code("6014", "미전송", session=s)
    payload = build_payload(s, wo, status, wo.mes_notice_seq)
    enqueue(IF_NO, wo.wo_no, payload, src=("pd_workorder", wo.wo_seq), sec_grade=wo.sec_grade, session=s)
    s.flush()
    return payload


def _on_response(s: Session, row: Any, resp: Any) -> None:
    """MES의 응답을 작업지시에 반영한다(9.1절). 대기열 행의 원천(`src_table`·`src_seq`)이 작업지시다."""
    if row.src_table != "pd_workorder" or row.src_seq is None:
        return
    wo = s.get(PdWorkorder, row.src_seq)
    try:
        status = json.loads(row.payload or "{}").get("status")
    except ValueError:
        status = None
    if wo is None:
        return
    if resp.ok:
        if status == STATUS_CANCEL:
            from ..plan_services import remove_canceled_workorder

            remove_canceled_workorder(s, wo)
            return
        held = isinstance(resp.body, dict) and bool(resp.body.get("held"))
        wo.mes_status = code("6014", "전송" if held else "수신확인", session=s)
        wo.mes_sent_at = clock.now().replace(microsecond=0)
    elif not resp.retryable:
        wo.mes_status = code("6014", "오류", session=s)


def mark_mes_received(s: Session, wo: PdWorkorder | None) -> None:
    """MES가 그 작업지시를 가리키는 통지(IF-MES-03 실적·04 노무·05 입고대상·06 자재투입·07 검사·부적합)를 보냈으면 MES는 작업지시를 받은 것이다.

    MES가 IF-MES-02를 기준정보 대기로 보류하면(`held`) `mes_status`가 `전송`에 머무는데, MES는 보류를 풀 때 ERP에 알리지 않는다.
    그래서 그 작업지시로 온 MES 수신을 처음 반영할 때 `전송`이면 `수신확인`으로 올린다. `오류`·`미전송`은 건드리지 않는다
    (`미전송`은 ERP가 새 통지를 쌓은 상태라 그 응답이 정한다). 보류 재처리(`reprocessing`)로 반영될 때도 같은 처리기를 거치므로 같다.
    """
    if wo is None:
        return
    if wo.mes_status == code("6014", "전송", session=s):
        wo.mes_status = code("6014", "수신확인", session=s)


outbound(IF_NO, path=MES_PATH, on_response=_on_response)
