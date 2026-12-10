"""IF-PMS-02·03·04 받는 주소 (PMS 02 9.1절, 연동 계약 4.2절).

| 주소 | 인터페이스 | 처리 |
|---|---|---|
| `POST /if/v1/pms/projects` | IF-PMS-02 프로젝트 생성 | `erp_sync.receive_project` |
| `POST /if/v1/pms/projects/{프로젝트번호}/events` | IF-PMS-03 변경·종료 | `erp_sync.receive_event` |
| `GET /if/v1/pms/projects/{프로젝트번호}/wbs` | IF-PMS-04 WBS 가져오기(요청 응답) | `baseline.build_wbs_payload` |

서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 한다(`GET`도 같은 검사를 받는다. 본문이 없으면 서명 자리에 빈 문자열을 쓴다).
IF-PMS-03은 `process_held`가 보류 건을 다시 처리할 때 경로 변수를 주지 않으므로 프로젝트번호를 본문의 `pjt_no`에서 읽는다.
응답 모양과 거절은 `erp_sync.py` 머리 주석.
"""

from __future__ import annotations

from plant_common.errors import NotFound
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ..baseline import build_wbs_payload
from ..erp_sync import project_by_no, receive_event, receive_project


def _key02(payload) -> str | None:
    return payload.get("pjt_no") if isinstance(payload, dict) else None


def _key03(payload) -> str | None:
    """ERP 연동 키와 같은 모양: 프로젝트번호:차수:상태 변경 순번."""
    if not isinstance(payload, dict) or not payload.get("pjt_no"):
        return None
    return f"{payload['pjt_no']}:{payload.get('rev')}:{payload.get('state_seq')}"


def _result(out: dict, key: str | None) -> InboundResult:
    return InboundResult(processed=out["processed"], skipped=out["skipped"], errors=out["errors"], warnings=out["warnings"], if_key=key,
                         sec_grade=out.get("grade_cd"), extra={"pjt_seq": out.get("pjt_seq"), "action": out.get("action"),
                                                                "state": out.get("result")} if out.get("action") else {"pjt_seq": out.get("pjt_seq")})


@if_endpoint("IF-PMS-02", "/pms/projects", key_of=_key02)
def receive_project_endpoint(req: InboundRequest) -> InboundResult:
    return _result(receive_project(req.session, req.payload, req.request_id or None), _key02(req.payload))


@if_endpoint("IF-PMS-03", "/pms/projects/{pjt_no}/events", key_of=_key03)
def receive_event_endpoint(req: InboundRequest) -> InboundResult:
    return _result(receive_event(req.session, req.path_params.get("pjt_no"), req.payload, req.request_id or None), _key03(req.payload))


@if_endpoint("IF-PMS-04", "/pms/projects/{pjt_no}/wbs", method="GET")
def get_wbs_endpoint(req: InboundRequest) -> InboundResult:
    """가장 최근 기준선을 IF-PMS-04 본문 모양(`{erp_pjt_no, baseline_no, tasks[]}`)으로 준다. 기준선이 없으면 404 `no_baseline`."""
    no = req.path_params.get("pjt_no") or ""
    p = project_by_no(req.session, no)
    if p is None:
        raise NotFound(f"프로젝트 {no}가 PMS에 없습니다.", code="project_not_found")
    payload = build_wbs_payload(req.session, p.pjt_seq)
    if payload is None:
        raise NotFound(f"프로젝트 {no}에 저장된 기준 계획이 없습니다.", code="no_baseline")
    return InboundResult(processed=len(payload["tasks"]), if_key=no, extra=payload)
