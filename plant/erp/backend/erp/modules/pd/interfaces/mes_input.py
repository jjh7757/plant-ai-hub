"""IF-MES-06 자재투입 수신 (ERP 04 7.5절 "투입 수신"·9.1절, 연동 계약 4.3절, MES 03 9.6절).

주소는 `POST /if/v1/erp/mes/material-inputs`. 연동 키는 실적번호 + 자재 + Lot이다. 본문 키(MES 03 9.6절 그대로):
`result_no, wo_no, seq_no, item_no, lot_no, input_qty, unit_cd, heat_no, ref_text`.

- `pd_mat_input`(실적 + 자재 + Lot)에 덮어쓴다. 통지 순번이 저장된 것(`mes_seq_no`)보다 작으면 무시한다. **수불은 만들지 않는다**(`ledger_yn` 0).
- `input_qty`가 0이면 그 키의 투입이 없다는 뜻이라 그 행을 지운다.
- 단위·용해번호·식별표·피스 번호는 참고 값이다: 단위는 품목의 단위로 읽고(없으면 기준단위), 용해번호는 Lot의 `lg_lot.heat_no`를 보이므로 저장하지 않으며,
  `ref_text`는 `mes_ref_text`에 둔다(키 아님).
- 프로젝트 작업지시면 같은 자재·Lot의 프로젝트자재출고 행을 찾아 `out_seq`·`out_serl`로 잇는다. 못 찾으면 투입은 저장하고
  경고 "출고 없는 투입"을 돌려준다(실자재투입현황에서도 표시된다). 표준품 작업지시는 출고 연결을 찾지 않는다.
- Lot이 본문에 있는데 ERP에 없으면 422(`lot_not_found`), 자재 품목을 못 찾으면 404(`item_not_found`).
- 실적이 아직 없으면 보류하고(실적이 들어올 때 풀린다), 작업일의 달이 `생산실적마감`이어도 보류한다. 취소된 실적에는 받지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.integration.inbound import InboundRequest, InboundResult, accept_seq, hold_inbound, if_endpoint

from ...da.models import DaItem, DaUnit
from .. import result_services as rs
from ..models import PdMatInput, PdWorkorder, PdWorkResult
from . import mes_common as mc
from .workorder import mark_mes_received

IF_NO = "IF-MES-06"


def _key(p) -> str | None:
    if isinstance(p, dict) and p.get("result_no"):
        return f"{p.get('result_no')}|{p.get('item_no')}|{p.get('lot_no') or ''}"
    return None


@if_endpoint(IF_NO, "/erp/mes/material-inputs", key_of=_key)
def receive_material_input(req: InboundRequest):
    return handle(req.session, req.payload)


def handle(s, payload):
    d = mc.body_dict(payload)
    result_no = mc.text(d, "result_no", required=True, maxlen=20)
    item_no = mc.text(d, "item_no", required=True, maxlen=50)
    lot_no = mc.text(d, "lot_no", maxlen=40)
    seq_no = mc.integer(d, "seq_no", required=True)
    qty = mc.decimal(d, "input_qty", required=True)
    if qty < 0:
        raise mc.bad("input_qty", "0 이상이어야 합니다.")
    key = f"{result_no}|{item_no}|{lot_no or ''}"
    res = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == result_no)).first()
    if res is None:
        return hold_inbound(rs.waiting_reason(result_no), key)
    if not rs.is_mes(s, res):
        raise Conflict(f"실적번호 {result_no}는 ERP에서 입력한 실적입니다.", code="result_no_conflict")
    wo = s.get(PdWorkorder, res.wo_seq)
    wo_no = mc.text(d, "wo_no", maxlen=20)
    if wo_no and wo and wo.wo_no != wo_no:
        raise Invalid("실적의 작업지시번호와 다릅니다.", code="key_changed")
    mark_mes_received(s, wo)
    if rs.production_closed(s, res.biz_unit_seq, res.work_date):
        return hold_inbound(rs.close_reason(res.work_date), key)
    item = s.scalars(select(DaItem).where(DaItem.item_no == item_no)).first()
    if item is None:
        raise NotFound(f"자재 품목을 찾을 수 없습니다: {item_no}", code="item_not_found")
    lot_seq = None
    if lot_no:
        lot_seq = rs.lot_seq_of(s, item.item_seq, lot_no)
        if lot_seq is None:
            raise Invalid(f"자재의 Lot을 찾을 수 없습니다: {item_no} / {lot_no}", code="lot_not_found")
    if res.is_canceled:
        return InboundResult(skipped=1, if_key=key)
    q = select(PdMatInput).where(PdMatInput.result_seq == res.result_seq, PdMatInput.mat_item_seq == item.item_seq)
    q = q.where(PdMatInput.lot_seq.is_(None) if lot_seq is None else PdMatInput.lot_seq == lot_seq)
    row = s.scalars(q).first()
    mark = mc.seq_mark(s, "INPUT", key)  # 0으로 지운 뒤에도 순번이 남아 있다(`pd_mes_seq`)
    if row is not None and row.mes_seq_no is not None and seq_no < row.mes_seq_no:
        return InboundResult(skipped=1, if_key=key)
    if row is None and mark is not None and not accept_seq(mark.mes_seq_no, seq_no):  # 지운 키: 지운 순번 이하의 통지는 무시한다
        return InboundResult(skipped=1, if_key=key)
    if qty == 0:  # 그 키의 투입이 없다
        if row is not None:
            rs.delete_input(s, res, row)
        mc.remember_seq(s, "INPUT", key, seq_no, canceled=True)
        return InboundResult(processed=1, if_key=key, sec_grade=wo.sec_grade if wo else None)
    warnings: list[str] = []
    if row is None:
        row = PdMatInput(result_seq=res.result_seq, serl=rs.next_input_serl(s, res.result_seq), mat_item_seq=item.item_seq,
                         lot_seq=lot_seq, ledger_yn=False)
        s.add(row)
    unit_cd = mc.text(d, "unit_cd", maxlen=10)
    unit = s.scalars(select(DaUnit).where(DaUnit.unit_cd == unit_cd)).first() if unit_cd else None
    row.unit_cd = unit.unit_seq if unit else item.base_unit_seq
    row.input_qty = qty
    row.source = code("6013", "MES", session=s)
    row.mes_seq_no = seq_no
    row.mes_ref_text = mc.text(d, "ref_text", maxlen=200)
    row.biz_unit_seq = res.biz_unit_seq
    row.out_kind = row.out_seq = row.out_serl = None
    if wo is not None and wo.pjt_seq:
        found = rs.find_out_row(s, wo, item.item_seq, lot_seq)
        if found:
            row.out_kind, row.out_seq, row.out_serl = "PJOUT", found[0], found[1]
        else:
            warnings.append(f"출고 없는 투입: {item_no}{' / ' + lot_no if lot_no else ''}(실적 {result_no})")
    s.flush()
    return InboundResult(processed=1, warnings=warnings, if_key=key, sec_grade=wo.sec_grade if wo else None)
