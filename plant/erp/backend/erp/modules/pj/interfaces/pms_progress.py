"""IF-PMS-05 진척 통지 수신 (ERP 02 5.3절 S26, 7.5절, 9절, 연동 계약 4.2절, PMS 03 7.13절).

PMS가 작업을 승인할 때(즉시)와 매주 보고차수를 마감할 때 보낸다. 주소는 `POST /if/v1/erp/pms-progress`(PMS 01 9.3절의 견본 주소).
보고차수(`YYYY-nW`)가 `pj_report_period`에 없으면 422 `no_report_period`로 실패를 돌려준다. 연동 키는 프로젝트번호|보고차수(작업 키는 본문 줄마다).
"""

from __future__ import annotations

from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from .. import wbs_services as ws


def _key(p) -> str | None:
    return f"{p.get('erp_pjt_no')}|{p.get('period_no')}" if isinstance(p, dict) else None


@if_endpoint("IF-PMS-05", "/erp/pms-progress", key_of=_key)
def receive_progress(req: InboundRequest) -> InboundResult:
    res = ws.receive_progress(req.session, req.payload)
    return InboundResult(processed=res.rows, warnings=res.warnings, extra={"report_seq": res.report_seq})
