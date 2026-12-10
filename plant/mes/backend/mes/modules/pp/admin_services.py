"""03 관리 화면(03-10 생산Lot조회)이 부르는 처리 — 이미 있는 처리 파일에 없는 것만 최소로 둔다.

- `prod_lot_split(prod_lot_seq, qty, reason, *, session)`: 7.17절 "나누기". 생산 중인 Lot에서 `qty`만큼 떼어 같은 계획의 `-02` 이후 Lot을 만든다.
- `prod_target_resend(prod_lot_seq, *, session)`: 5.22절 [입고대상 다시 보내기]. 그 Lot의 공정완료 실적이 쌓은 IF-MES-05 생산입고 대상 통지의
  마지막 건이 `실패`일 때만, 같은 키(실적번호)로 같은 종류(`대상`·`대상취소`)를 다시 쌓는다(01의 [재전송]과 같은 일을 Lot 화면에서).

모두 키워드 인자 `session=`(없으면 `current_session()`), 커밋하지 않는다. 거절은 `MtReject`(`mt/services.py`)의 코드로 낸다
(`not_found`, `need_reason`, `bad_qty`, `bad_status`).
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ..ifm.models import IfOutbox
from ..mt.models import MtProdLot
from ..mt.tag_services import MtBad, MtNotFound
from ..mt.services import MtReject
from ..sy import services as _sy
from ..wo.models import WoPlan
from . import outbound as ob
from .models import PpResult


def _s(session: Session | None) -> Session:
    return session if session is not None else current_session()


def last_target_outbox(s: Session, result_no: str | None) -> IfOutbox | None:
    """그 실적의 생산입고 대상 통지(IF-MES-05, 키 = 실적번호)의 마지막 건."""
    if not result_no:
        return None
    return s.scalars(select(IfOutbox).where(IfOutbox.if_no == ob.IF_IN, IfOutbox.if_key == result_no)
                     .order_by(IfOutbox.outbox_seq.desc())).first()


def _lot(s: Session, prod_lot_seq: int) -> MtProdLot:
    lot = s.get(MtProdLot, int(prod_lot_seq)) if prod_lot_seq else None
    if lot is None:
        raise MtNotFound("not_found", "없는 생산 Lot입니다. 다시 조회하십시오.")
    return lot


def prod_lot_split(prod_lot_seq: int, qty, reason: str | None, *, session: Session | None = None) -> dict:
    """생산 Lot 나누기(7.17절). 원 Lot은 `생산중`이어야 하고, 떼는 수량은 0보다 크고 원 Lot 수량보다 작다.
    출력 `{prod_lot_seq, lot_no, qty, from_lot_no}`. 원 Lot의 수량은 뗀 만큼 줄고 새 Lot은 기본 Lot이 아니며 사유를 남긴다."""
    s = _s(session)
    lot = _lot(s, prod_lot_seq)
    why = (reason or "").strip()
    if not why:
        raise MtBad("need_reason", "나누는 사유를 넣으십시오.")
    try:
        q = Decimal(str(qty))
    except (InvalidOperation, ValueError):
        raise MtBad("bad_qty", "수량을 숫자로 넣으십시오.") from None
    if _sy.code_name(lot.status, session=s) != "생산중":
        raise MtReject("bad_status", f"생산중인 Lot만 나눕니다(지금 {_sy.code_name(lot.status, session=s)}).")
    if q <= 0 or q >= lot.qty:
        raise MtBad("bad_qty", f"떼는 수량은 0보다 크고 Lot 수량({lot.qty.normalize():f})보다 작아야 합니다.")
    plan = s.get(WoPlan, lot.plan_seq)
    lot_no = _sy.next_no("MT_PROD_LOT", None, parent=plan.erp_plan_no, session=s)
    new = MtProdLot(lot_no=lot_no, plant_seq=lot.plant_seq, plan_seq=lot.plan_seq, item_seq=lot.item_seq, qty=q, is_default=False,
                    status=_sy.code("3517", "생산중", session=s), split_reason=why[:200], last_wo_seq=lot.last_wo_seq)
    lot.qty = lot.qty - q
    s.add(new)
    s.flush()
    return {"prod_lot_seq": new.prod_lot_seq, "lot_no": new.lot_no, "qty": new.qty, "from_lot_no": lot.lot_no}


def prod_target_resend(prod_lot_seq: int, *, session: Session | None = None) -> dict:
    """[입고대상 다시 보내기]. 공정완료 실적이 없거나 마지막 통지가 `실패`가 아니면 `bad_status`. 출력 `{result_no, seq_no, target_kind}`."""
    s = _s(session)
    lot = _lot(s, prod_lot_seq)
    r = s.get(PpResult, lot.done_result_seq) if lot.done_result_seq else None
    if r is None:
        raise MtReject("bad_status", f"{lot.lot_no}: 보낸 생산입고 대상 통지가 없습니다(공정완료 실적 없음).")
    last = last_target_outbox(s, r.result_no)
    if last is None:
        raise MtReject("bad_status", f"{lot.lot_no}: 보낸 생산입고 대상 통지가 없습니다.")
    if _sy.code_name(last.state, session=s) != "실패":
        raise MtReject("bad_status", f"{lot.lot_no}: 송신이 실패로 끝난 통지만 다시 보냅니다(지금 {_sy.code_name(last.state, session=s)}).")
    try:
        kind = json.loads(last.payload or "{}").get("target_kind") or "대상"
    except ValueError:
        kind = "대상"
    seq = ob.enqueue_prod_target(s, r, kind)
    lot.in_target_seq_no = seq
    s.flush()
    return {"result_no": r.result_no, "seq_no": seq, "target_kind": kind}
