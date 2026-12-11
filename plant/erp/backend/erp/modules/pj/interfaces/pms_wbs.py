"""IF-PMS-04 WBS 수신 (ERP 02 5.3절 S25, 9절, 연동 계약 4.2절, PMS 02 9.1절).

PMS가 기준 계획(초기계획·변경계획)을 저장할 때 보내는 통지를 받는다. 주소는 `POST /if/v1/erp/pms-wbs`(PMS 01 9.3절이 "ERP 설계서가 정한다"고 비워 둔 자리).
받는 처리는 ERP가 [WBS가져오기]로 PMS를 불러 받은 응답과 같다(`wbs_services.receive_wbs`). 본문 키는 `wbs_services` 머리말.

연동 키는 프로젝트번호(연동 계약 4.2절 "프로젝트번호 + 작업 키" 중 묶음 단위). 같은 작업 키는 덮어쓰고, 묶음에 없는 작업은 ERP 문서가 가리키지 않으면 지우고
가리키면 삭제됨으로만 표시한다. 받은 기준 계획 번호(`BL00`·`BL01`…)가 ERP가 가진 것보다 옛 것이면(재시도로 늦게 온 통지)
반영하지 않고 200 `skipped`(받은 작업 수)와 경고로 답한다(연동 계약 6절 "순서"). 같은 번호는 덮어쓴다. 호기·부서를 못 찾은 것은 응답 `warnings`에 싣는다. 프로젝트가 ERP에 없으면 404, 본문이 틀리면 422(업무 거절이라 PMS가 재시도하지 않는다).
"""

from __future__ import annotations

from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from .. import wbs_services as ws


@if_endpoint("IF-PMS-04", "/erp/pms-wbs", key_of=lambda p: (p or {}).get("erp_pjt_no") if isinstance(p, dict) else None)
def receive_wbs(req: InboundRequest) -> InboundResult:
    res = ws.receive_wbs(req.session, req.payload, via="통지")
    if res.skipped:  # 옛 기준선의 늦은 통지(연동 계약 6절 "순서"): 반영하지 않고 건너뛴 것으로 답한다
        return InboundResult(skipped=res.received, warnings=res.warnings,
                             extra={"added": 0, "changed": 0, "marked": 0, "removed": 0, "baseline_no": res.baseline_no})
    return InboundResult(processed=res.received, warnings=res.warnings, extra={"added": res.added, "changed": res.changed,
                                                                              "marked": res.marked, "removed": res.removed,
                                                                              "baseline_no": res.baseline_no})
