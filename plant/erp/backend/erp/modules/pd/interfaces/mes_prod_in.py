"""IF-MES-05 입고등록 ② 생산입고 대상 수신 (ERP 04 7.5절 "입고등록 수신"·9.1절, 연동 계약 4.3절, MES 03 9.5절).

주소는 `POST /if/v1/erp/mes/prod-in-targets`. 연동 키는 실적번호다. 본문 키(MES 03 9.5절 그대로):
`result_no, seq_no, target_kind, wo_no, item_no, good_qty, lot_no, pjt_no, unit_no, proc_done_at`. 구분 `target_kind`는 `대상`·`대상취소`.

- 통지 순번(`pd_work_result.mes_in_seq_no`)이 작거나 같으면 무시한다.
- `대상`: 그 실적을 생산입고대기(`in_status` = 입고대기)에 올리는 표시만 한다. 이미 입고(자동입고 포함)된 수량이 있으면 무시한다. 최종 공정이 아니거나
  재작업 작업지시의 실적이면 표시하지 않고 경고를 돌려준다. 생산입고는 ERP가 만든다.
- `대상취소`: 아직 입고되지 않은 실적의 대기 표시를 지운다. 이미 생산입고됐으면 지우지 않고 경고 "생산입고 뒤 대상취소"를 돌려준다.
- 실적이 아직 없으면 보류한다(IF-MES-03이 들어올 때 풀린다).

① 자재 식별 확인(`material-ids`)은 `lg_lot`의 용해번호 대조를 남기는 일이라 04의 물류(`lg/`) 몫이다(이 파일은 만들지 않는다).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.integration.inbound import InboundRequest, InboundResult, accept_seq, hold_inbound, if_endpoint

from .. import result_services as rs
from ..models import PdWorkorder, PdWorkResult
from . import mes_common as mc

IF_NO = "IF-MES-05"
KINDS = ("대상", "대상취소")


def _key(p) -> str | None:
    return p.get("result_no") if isinstance(p, dict) else None


@if_endpoint(IF_NO, "/erp/mes/prod-in-targets", key_of=_key)
def receive_prod_in_target(req: InboundRequest):
    s = req.session
    d = mc.body_dict(req.payload)
    result_no = mc.text(d, "result_no", required=True, maxlen=20)
    seq_no = mc.integer(d, "seq_no", required=True)
    kind = mc.text(d, "target_kind", required=True, maxlen=10)
    if kind not in KINDS:
        raise mc.bad("target_kind", f"{'·'.join(KINDS)} 중 하나여야 합니다.")
    res = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == result_no)).first()
    if res is None:
        return hold_inbound(rs.waiting_reason(result_no), result_no)
    wo = s.get(PdWorkorder, res.wo_seq)
    if not accept_seq(res.mes_in_seq_no, seq_no):
        return InboundResult(skipped=1, if_key=result_no, sec_grade=wo.sec_grade if wo else None)
    res.mes_in_seq_no = seq_no
    warnings: list[str] = []
    in_qty = Decimal(str(res.in_qty or 0))
    if kind == "대상":
        if in_qty > 0:
            return InboundResult(skipped=1, if_key=result_no, sec_grade=wo.sec_grade if wo else None)  # 이미 입고됐으면 무시
        if wo is None or not rs.is_in_target(s, res, wo):
            warnings.append(f"생산입고 대상이 아닌 실적입니다(최종 공정이 아니거나 재작업·취소·양품 없음): {result_no}")
        else:
            res.in_status = code("6015", "입고대기", session=s)
    else:
        if in_qty > 0:
            warnings.append(f"생산입고 뒤 대상취소: 실적 {result_no}는 이미 {rs.qstr(in_qty)}이(가) 입고됐습니다. 생산입고를 정리하십시오.")
        else:
            res.in_status = None
    return InboundResult(processed=1, warnings=warnings, if_key=result_no, sec_grade=wo.sec_grade if wo else None)
