"""IF-MES-05 입고등록 ① 자재 식별 확인 수신 (ERP 04 6.6절 `lg_lot`·7.5절 "입고등록 수신"·9.1절, 연동 계약 4.3절, MES 03 9.5절).

주소는 `POST /if/v1/erp/mes/material-ids`, 연동 키는 식별표 번호다. 본문 키는 MES 쪽 보내는 코드(`mes/modules/mt/tag_services.py`)가 정한 것을 따랐다
(MES 03 9.5절이 항목만 정하고 키는 정하지 않았다):
`tag_no, seq_no, item_no, qty(문자열), unit_cd, lot_no, heat_no(실물 각인 값), verify_result(일치·불일치), cert_heat_no, verified_emp_no, verified_at(초 단위 ISO), out_no, out_serl`.

수불을 만들지 않는다. 처리:
- (`item_no`, `lot_no`)의 Lot(`lg_lot`)을 찾아(없으면 404 `lot_not_found`, 업무 거절) 받은 용해번호(`heat_no`, 실물 각인)를 Lot의 용해번호와 대조해 `heat_checked`를 남기고,
  식별표 번호와 MES의 대조 항목(대조결과, 성적서 용해번호, 대조자, 대조일시, 출고번호·행)을 그 Lot의 마지막 값으로 저장한다(`mes_tag_no`, `mes_tag_seq_no`, `mes_verify_result`,
  `mes_cert_heat_no`, `mes_verified_emp_seq`, `mes_verified_at`, `mes_out_seq`, `mes_out_serl`).
- 같은 식별표 번호로 통지 순번이 작거나 같은 것이 오면 무시한다(`skipped`). 다른 식별표 번호는 그 순번과 상관없이 새 마지막 값이다.
- 다르면 "용해번호 불일치"를, Lot에 용해번호가 없어 대조할 수 없으면 그 사실을 수신 경고로 돌려준다(반영은 되돌리지 않는다, 7.5절 "수신 경고").
- 02 출고 행(`pj_mat_out_row`)에는 칸이 없어 쓰지 않는다. 출고번호·행은 Lot의 `mes_out_seq`·`mes_out_serl`에만 남는다(6.6절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import NotFound
from plant_common.integration.inbound import InboundRequest, InboundResult, accept_seq, if_endpoint

from ...da.models import DaItem
from ...hr.models import HrEmp
from ...pd.interfaces import mes_common as mc
from ...pj.models import PjMatOut
from ..models import LgLot

IF_NO = "IF-MES-05"
VERIFY = ("일치", "불일치")


def _key(p) -> str | None:
    return p.get("tag_no") if isinstance(p, dict) else None


@if_endpoint(IF_NO, "/erp/mes/material-ids", key_of=_key)
def receive_material_id(req: InboundRequest):
    s = req.session
    d = mc.body_dict(req.payload)
    tag_no = mc.text(d, "tag_no", required=True, maxlen=40)
    seq_no = mc.integer(d, "seq_no", required=True)
    item_no = mc.text(d, "item_no", required=True, maxlen=40)
    lot_no = mc.text(d, "lot_no", required=True, maxlen=40)
    heat_no = mc.text(d, "heat_no", maxlen=40)
    verify = mc.text(d, "verify_result", maxlen=10)
    if verify is not None and verify not in VERIFY:
        raise mc.bad("verify_result", f"{'·'.join(VERIFY)} 중 하나여야 합니다.")
    verified_at = mc.a_datetime(d, "verified_at")
    out_no = mc.text(d, "out_no", maxlen=30)
    out_serl = mc.integer(d, "out_serl")

    item = s.scalars(select(DaItem).where(DaItem.item_no == item_no)).first()
    lot = s.scalars(select(LgLot).where(LgLot.item_seq == item.item_seq, LgLot.lot_no == lot_no)).first() if item else None
    if lot is None:
        raise NotFound(f"Lot을 찾을 수 없습니다: 품번 {item_no}, LotNo {lot_no}", code="lot_not_found")
    if lot.mes_tag_no == tag_no and not accept_seq(lot.mes_tag_seq_no, seq_no):
        return InboundResult(skipped=1, if_key=tag_no)

    warnings: list[str] = []
    if not lot.heat_no:
        lot.heat_checked = False
        warnings.append(f"Lot {lot_no}에 용해번호가 없어 식별표 {tag_no}의 용해번호({heat_no or '없음'})를 대조할 수 없습니다.")
    elif (heat_no or "").strip().upper() != lot.heat_no.strip().upper():
        lot.heat_checked = False
        warnings.append(f"용해번호 불일치: 식별표 {tag_no}의 실물 용해번호 {heat_no or '없음'}, ERP Lot {lot_no}의 용해번호 {lot.heat_no}")
    else:
        lot.heat_checked = True
    lot.mes_tag_no, lot.mes_tag_seq_no = tag_no, seq_no
    lot.mes_verify_result = verify
    lot.mes_cert_heat_no = mc.text(d, "cert_heat_no", maxlen=40)
    emp_no = mc.text(d, "verified_emp_no", maxlen=20)
    lot.mes_verified_emp_seq = s.scalars(select(HrEmp.emp_seq).where(HrEmp.emp_no == emp_no)).first() if emp_no else None
    if emp_no and lot.mes_verified_emp_seq is None:
        warnings.append(f"대조자 사번 {emp_no}를 찾을 수 없어 비워 둡니다.")
    lot.mes_verified_at = verified_at
    out_seq = s.scalars(select(PjMatOut.out_seq).where(PjMatOut.out_no == out_no)).first() if out_no else None
    if out_no and out_seq is None:
        warnings.append(f"출고번호 {out_no}를 찾을 수 없어 비워 둡니다.")
    lot.mes_out_seq, lot.mes_out_serl = out_seq, out_serl if out_seq else None
    s.flush()
    return InboundResult(processed=1, warnings=warnings, if_key=tag_no)
