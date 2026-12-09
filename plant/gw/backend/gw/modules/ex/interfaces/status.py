"""IF-GW-05 결재상태 조회 응답: `GET /if/v1/gw/approval-status?doc_kind_cd=&erp_doc_no=[&appr_round=][&req_emp_no=]` (그룹웨어 04 7.8절, 9.2절).

동기 호출이다. 서명의 본문 자리는 빈 문자열이다. `req_emp_no`(ERP에서 [결재상태]를 누른 사용자)는 판정에 쓰지 않고 연동 기록의 연동 키
(`{문서 종류} {ERP 문서 번호} by {사번}`)에만 남긴다. 사람의 문서 열람이 아니므로 03 `ap_view_log`에는 남기지 않는다.
"""

from __future__ import annotations

from gw.core import InboundRequest, SyncResult, if_endpoint

from ..status import answer_status


@if_endpoint("IF-GW-05", "/gw/approval-status", method="GET", sync=True)
def ex_answer_status(req: InboundRequest) -> SyncResult:
    return answer_status(req.session, req.query or {})
