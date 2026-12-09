"""발령 반영 (예약 작업 `HR.ORDER.APPLY`, 매일 00:05, ERP 01 4.2절).

발령일이 된(오늘 이전인) 반영 안 된 행을 발령일·발령번호·순번 순서로 반영한다. 한 행이 어긋나도(`Conflict`) 다른 행은 계속하고,
어긋난 행은 오류 건수와 상세에 남겨 사람이 발령을 고치게 한다(그 행은 반영 안 된 채 남아 다음 실행에서 다시 시도된다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.errors import AppError
from plant_common.jobs import JobContext, JobResult, job

from ..models import HrOrder, HrOrderItem
from ..services import apply_order_item


@job("HR.ORDER.APPLY")
def apply_orders(ctx: JobContext) -> JobResult:
    s = ctx.session
    q = (select(HrOrderItem, HrOrder).join(HrOrder, HrOrder.order_seq == HrOrderItem.order_seq)
         .where(HrOrderItem.is_applied == False, HrOrder.order_date <= clock.today())  # noqa: E712
         .order_by(HrOrder.order_date, HrOrder.order_seq, HrOrderItem.serl))
    done, errors = 0, []
    for item, order in s.execute(q).all():
        try:
            apply_order_item(s, order, item)
            done += 1
        except AppError as e:
            errors.append(f"{order.order_no}-{item.serl}: {e.message}")
    return JobResult(processed=done, errors=len(errors), detail="; ".join(errors)[:1900] or None)
