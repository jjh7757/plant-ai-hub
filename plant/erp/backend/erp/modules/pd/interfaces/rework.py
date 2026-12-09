"""IF-MES-08 재작업지시 송신 (ERP 04 5.4.8절·9.1절, 연동 계약 4.3절, MES 02 7.4절·9.3절).

본문은 IF-MES-02의 키 전부(`workorder.build_payload`)에 `orig_wo_no`(원작업지시번호, 필수)와 `ncr_no`(원부적합번호, 불량 실적에서 만든 재작업지시면 `null`)를 더한다.
`work_kind`는 `재작업`(6011 코드값), `status`는 `작성`이고 `step_no`는 재작업지시 화면의 순서다(MES가 `rework_step`에 둔다). 통지 순번(`pd_workorder.mes_notice_seq`)은
IF-MES-02와 같은 열이라 이 송신도 1 올린다. 연동 키는 작업지시번호이고 주소는 `POST /if/v1/mes/rework-orders`다.

응답은 IF-MES-02와 같이 `workorder._on_response`가 `mes_status`에 반영한다(422 `ncr_not_found`·`ncr_state`와 409는 업무 거절이라 `오류`로 남고 다시 보내지 않는다).
재작업 작업지시의 그 뒤 변경(완료·중단·취소)은 IF-MES-02(`workorder.enqueue_workorder`)로 나간다(MES 02 4.4절).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from plant_common.codes import code
from plant_common.integration.outbox import enqueue, outbound

from ..models import PdWorkorder
from .workorder import STATUS_CREATE, _on_response, build_payload

IF_NO = "IF-MES-08"
MES_PATH = "/if/v1/mes/rework-orders"


def build_rework_payload(s: Session, wo: PdWorkorder, orig: PdWorkorder, ncr, seq_no: int) -> dict:
    """IF-MES-02 본문 + `orig_wo_no`·`ncr_no`."""
    return {**build_payload(s, wo, STATUS_CREATE, seq_no), "orig_wo_no": orig.wo_no, "ncr_no": ncr.ncr_no if ncr is not None else None}


def enqueue_rework(s: Session, wo: PdWorkorder, orig: PdWorkorder, ncr=None) -> dict:
    """재작업 작업지시를 IF-MES-08로 대기열에 쌓는다(저장 처리와 같은 트랜잭션). 통지 순번을 1 올리고 `mes_status`를 `미전송`으로 둔다."""
    wo.mes_notice_seq = int(wo.mes_notice_seq or 0) + 1
    wo.mes_status = code("6014", "미전송", session=s)
    payload = build_rework_payload(s, wo, orig, ncr, wo.mes_notice_seq)
    enqueue(IF_NO, wo.wo_no, payload, src=("pd_workorder", wo.wo_seq), sec_grade=wo.sec_grade, session=s)
    s.flush()
    return payload


outbound(IF_NO, path=MES_PATH, on_response=_on_response)
