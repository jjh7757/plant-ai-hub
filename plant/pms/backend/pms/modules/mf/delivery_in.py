"""IF-PMS-09 납품 실적 수신 (설계서 05 7.6절 "출하 수신 처리", 연동 계약 4.2절): 출하 실적 `mf_shipment`, 납품품목 기납품수량, 호기 납품·납기 판정.

본문은 두 모양을 모두 받는다.
- **ERP가 실제로 보내는 모양**(2026-12-09 `plant-erp`의 `pj/interfaces/pms_delivery.py`): 행마다 한 건, 봉투 없이
  `{inv_no, inv_serl, seq_no, ship_kind, erp_pjt_no, erp_unit_no, item_no, item_name, deliv_date, qty, sec_grade, data_origin}`.
- PMS가 먼저 정했던 모양(ERP 구현 전): `{erp_pjt_no, sec_grade, data_origin, rows: [{inv_no, inv_serl, seq_no, ship_kind, unit_no, …}]}`.
호기번호 키는 `erp_unit_no`(ERP)와 `unit_no` 둘 다 읽는다.
- `inv_no`·`inv_serl`·`seq_no`: 연동 키(거래명세서번호 + 행 + 구분 순번). `ship_kind`: `출고` / `출고취소`(5009 이름). 수량은 출고취소도 양수다.
- `unit_no`: 호기번호(비면 호기 없는 납품품목). `deliv_date`: `YYYY-MM-DD`. 수량은 문자열(소수 5자리까지).

처리(7.6절): 같은 키는 무시 → 호기·납품품목 찾기 → 기납품수량 ± → 호기 품목 행을 출고하면 호기를 납품으로, 출고취소가 그 거래명세서의 것이면 미납품으로.
행마다 세이브포인트라 한 줄이 틀려도(예: 모르는 호기번호) 나머지는 처리한다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name

from ..sy.models import SyCode
from ..sy.services import config
from .common import cd
from .models import MfDelivItem, MfShipment, MfUnit, MfUnitHist
from .services import _d, _dec

IF_NO = "IF-PMS-09"


def receive(s: Session, *, project, body: dict, if_request_id: str | None) -> dict:
    rows = [r for r in (body.get("rows") or []) if isinstance(r, dict)]
    if not rows and body.get("inv_no"):  # ERP는 봉투 없이 행 하나를 본문으로 보낸다
        rows = [body]
    now = clock.now()
    kinds = {c.code_name: c.code_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd == "5009"))}
    units = {u.erp_unit_no: u for u in s.scalars(select(MfUnit).where(MfUnit.pjt_seq == project.pjt_seq))}
    processed = skipped = 0
    errors: list[dict] = []
    warnings: list[str] = []
    for r in rows:
        key = f"{r.get('inv_no')}|{r.get('inv_serl')}|{r.get('seq_no')}"
        try:
            with s.begin_nested():
                done = _row(s, project.pjt_seq, r, kinds, units, if_request_id, now, warnings, key)
            if done:
                processed += 1
            else:
                skipped += 1
        except Exception as e:  # noqa: BLE001  행 하나의 실패가 나머지를 막지 않는다(9.3절)
            errors.append({"key": key, "message": str(e)})
    return {"result": "partial" if errors else "ok", "processed": processed, "skipped": skipped, "errors": errors, "warnings": warnings}


def _find_item(s: Session, pjt: int, unit: MfUnit | None, item_no: str | None, ship_kind: str, inv_no: str, inv_serl: int) -> MfDelivItem | None:
    """7.6절 2: 같은 호기에서 품번이 같은 행. 여럿이면 잔량이 남은 행 중 납품예정일이 가장 이른 행, 없으면 비운다.
    (12절) 출고취소는 같은 거래명세서 행의 출고가 가리킨 납품품목을 먼저 쓴다(이미 다 납품된 행은 잔량이 없어 규칙으로는 못 찾기 때문이다)."""
    if ship_kind == "출고취소":
        prev = s.scalars(select(MfShipment).where(MfShipment.inv_no == inv_no, MfShipment.inv_serl == inv_serl, MfShipment.deliv_seq.is_not(None),
                                                  MfShipment.ship_kind_cd == cd(s, "5009", "출고")).order_by(MfShipment.seq_no.desc())).first()
        if prev is not None:
            return s.get(MfDelivItem, prev.deliv_seq)
    if not item_no:
        return None
    q = select(MfDelivItem).where(MfDelivItem.pjt_seq == pjt, MfDelivItem.item_no == item_no, MfDelivItem.is_gone.is_(False))
    q = q.where(MfDelivItem.unit_seq == unit.unit_seq) if unit is not None else q.where(MfDelivItem.unit_seq.is_(None))
    cands = list(s.scalars(q.order_by(MfDelivItem.deliv_plan_date, MfDelivItem.erp_serl)))
    if len(cands) <= 1:
        return cands[0] if cands else None
    open_ = [c for c in cands if (c.qty or 0) - (c.delivered_qty or 0) > 0]
    return open_[0] if open_ else None


def _last_deliv_date(s: Session, deliv_seq: int) -> date | None:
    """그 납품품목의 취소되지 않은 출고의 가장 늦은 납품일(거래명세서 행별 순수량이 양수인 것)."""
    out_cd, in_cd = cd(s, "5009", "출고"), cd(s, "5009", "출고취소")
    net: dict[tuple, Decimal] = {}
    last: dict[tuple, date] = {}
    for x in s.scalars(select(MfShipment).where(MfShipment.deliv_seq == deliv_seq)):
        k = (x.inv_no, x.inv_serl)
        net[k] = net.get(k, Decimal(0)) + (x.qty or 0) * (1 if x.ship_kind_cd == out_cd else -1)
        if x.ship_kind_cd == out_cd and x.deliv_date and (k not in last or x.deliv_date > last[k]):
            last[k] = x.deliv_date
    days = [last[k] for k, v in net.items() if v > 0 and k in last]
    return max(days, default=None)


def _row(s: Session, pjt: int, r: dict, kinds: dict, units: dict, rid: str | None, now, warnings: list[str], key: str) -> bool:
    inv_no = str(r.get("inv_no") or "").strip()
    if not inv_no:
        raise ValueError("거래명세서번호(inv_no)가 없습니다")
    try:
        inv_serl, seq_no = int(r["inv_serl"]), int(r["seq_no"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("행(inv_serl)과 구분 순번(seq_no)이 숫자여야 합니다") from None
    kind = str(r.get("ship_kind") or "").strip()
    if kind not in kinds:
        raise ValueError(f"구분(ship_kind)은 출고 또는 출고취소여야 합니다: {kind!r}")
    qty = _dec(r.get("qty"))
    if qty is None or qty <= 0:
        raise ValueError("수량(qty)은 0보다 커야 합니다(출고취소도 양수)")
    unit_no = str(r.get("erp_unit_no") or r.get("unit_no") or "").strip()
    unit = units.get(unit_no) if unit_no else None
    if unit_no and unit is None:
        raise ValueError(f"호기번호 '{unit_no}'를 찾을 수 없습니다")
    # 7.6절 1: 같은 연동 키가 다시 오면 무시한다
    if s.scalars(select(MfShipment.ship_seq).where(MfShipment.inv_no == inv_no, MfShipment.inv_serl == inv_serl, MfShipment.seq_no == seq_no)).first() is not None:
        return False
    item = _find_item(s, pjt, unit, r.get("item_no"), kind, inv_no, inv_serl)
    ship = MfShipment(pjt_seq=pjt, inv_no=inv_no, inv_serl=inv_serl, seq_no=seq_no, ship_kind_cd=kinds[kind], unit_seq=unit.unit_seq if unit else None,
                      deliv_seq=item.deliv_seq if item else None, item_no=r.get("item_no"), item_name=r.get("item_name"), deliv_date=_d(r.get("deliv_date")),
                      qty=qty, if_request_id=rid, recv_at=now)
    s.add(ship)
    s.flush()
    sign = 1 if kind == "출고" else -1
    if item is not None:  # 7.6절 3
        item.delivered_qty = (item.delivered_qty or 0) + sign * qty
        if item.delivered_qty < 0:
            warnings.append(f"{key}: 납품품목 기납품수량이 0보다 작아져 0으로 두었습니다")
            item.delivered_qty = Decimal(0)
        item.last_deliv_date = _last_deliv_date(s, item.deliv_seq)
    if unit is None:
        return True
    if kind == "출고":
        _ship_unit(s, unit, item, ship, rid, now, warnings, key)
    else:
        _cancel_unit(s, unit, item, ship, rid, now)
    return True


def _hist(s: Session, u: MfUnit, kind: str, before: str | None, after: str | None, rid: str | None, now) -> None:
    s.add(MfUnitHist(unit_seq=u.unit_seq, pjt_rev=u.last_rev, change_kind=kind, before_val=before, after_val=after, if_no=IF_NO, if_request_id=rid, recv_at=now))


def _ship_unit(s: Session, u: MfUnit, item: MfDelivItem | None, ship: MfShipment, rid: str | None, now, warnings: list[str], key: str) -> None:
    """7.6절 4: 호기 품목 행(`is_unit_item`)을 출고하면 호기를 납품으로 바꾸고 기준 납기를 고정해 준수·지연납품을 정한다. 이력 `SHIP`."""
    if item is None or not item.is_unit_item:
        if item is None and ship.item_no and ship.item_no == u.erp_unit_no:
            warnings.append(f"{key}: 호기 품목 행이 납품품목에 없어 호기를 납품으로 바꾸지 않았습니다")
        return  # 예비품 등: 기납품수량만 바꾸고 호기 상태는 그대로
    if u.ship_status == "Y":
        return
    cfg = str(config("MF_OTD_BASE", "현재", session=s) or "현재")
    u.ship_status, u.deliv_date, u.deliv_inv_no = "Y", ship.deliv_date, ship.inv_no
    u.base_due_date = u.orig_deliv_date if cfg == "최초" else u.deliv_plan_date  # 납품 때 고정(7.7절)
    name = "준수" if (ship.deliv_date is not None and u.base_due_date is not None and ship.deliv_date <= u.base_due_date) else "지연납품"
    u.due_judge_cd, u.judged_at = cd(s, "5008", name), now
    u.if_request_id = rid
    _hist(s, u, "SHIP", "미납품", ship.deliv_date.isoformat() if ship.deliv_date else None, rid, now)


def _cancel_unit(s: Session, u: MfUnit, item: MfDelivItem | None, ship: MfShipment, rid: str | None, now) -> None:
    """7.6절 5: 출고취소가 호기 납품을 만든 거래명세서의 것이면 미납품으로 되돌리고 납품일을 비우며 판정을 다시 계산한다. 이력 `SHIP_CANCEL`."""
    if u.ship_status != "Y" or u.deliv_inv_no != ship.inv_no or item is None or not item.is_unit_item:
        return
    before = u.deliv_date.isoformat() if u.deliv_date else None
    u.ship_status, u.deliv_date, u.deliv_inv_no, u.base_due_date = "N", None, None, None
    u.if_request_id = rid
    _hist(s, u, "SHIP_CANCEL", before, "미납품", rid, now)
    from . import due

    warn, window = due.due_params(s)
    s.flush()
    due.judge_unit(s, u, due.forecasts(s, u.pjt_seq).get(u.unit_seq), clock.today(), warn, window)


def dispatch(s: Session, *, body: dict, if_request_id: str | None = None):
    """프로젝트 찾기(7.1절): `erp_pjt_no`(없으면 `pjt_no`)로 02 프로젝트를 찾는다. 없으면 `hold_inbound("프로젝트 없음 번호")`(02가 만든 직후 `release_hold`)."""
    from plant_common.errors import Invalid

    from ..pj.models import PjProject
    from ..sy.services import hold_inbound

    if not isinstance(body, dict):
        raise Invalid("본문이 올바르지 않습니다.")
    no = str(body.get("erp_pjt_no") or body.get("pjt_no") or "").strip()
    if not no:
        raise Invalid("프로젝트번호(erp_pjt_no)가 없습니다.")
    project = s.scalars(select(PjProject).where(PjProject.erp_pjt_no == no)).first()
    if project is None:
        return hold_inbound(f"프로젝트 없음 {no}")
    return receive(s, project=project, body=body, if_request_id=if_request_id)
