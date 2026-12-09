"""IF-PMS-02·03 송신 경로 (ERP 02 9절, 연동 계약 4.2·5.2절, PMS 02 9.1절).

| 인터페이스 | PMS 받는 주소 | 계기 |
|---|---|---|
| IF-PMS-02 프로젝트 생성 | `POST /if/v1/pms/projects` | S18 확정 (`project_services.pms_create`가 대기열에 쌓는다) |
| IF-PMS-03 프로젝트 변경·종료 | `POST /if/v1/pms/projects/{프로젝트번호}/events` | S15 확정 상태의 차수등록, S19 중단·완료취소·중단취소(대기열). 완료는 `pms_event_sync`가 바로 부른다 |

- IF-PMS-02에서 PMS가 PM 사번을 모르면 `422 user_not_found`로 거부한다. ERP는 PM·책임자의 사원 행을 IF-PMS-01 대기열에 쌓고
  이 건을 몇 분 뒤 다시 대기로 돌린다(연동 계약 4.2절 "사용자 동기화 뒤 다시 보낸다"). 세 번까지만 되돌리고 그 뒤에는 실패로 둔다.
- 4xx 나머지는 업무 거절이라 대기열이 실패로 남긴다. 5xx·시간 초과는 대기열이 간격을 늘려 다시 보낸다.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import quote

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import outbound

from ...hr import org_sync
from ...hr.models import HrEmp
from ..models import PjProject

RESYNC_MAX = 3
RESYNC_WAIT_MIN = 5


def _on_create_response(s, row, resp) -> None:
    if resp.ok or resp.status != 422 or not isinstance(resp.body, dict):
        return
    codes = {str(e.get("code")) for e in (resp.body.get("errors") or []) if isinstance(e, dict)}
    if "user_not_found" not in codes and resp.body.get("code") != "user_not_found":
        return
    if int(row.try_count or 0) > RESYNC_MAX:
        return
    p = s.scalars(select(PjProject).where(PjProject.pjt_seq == row.src_seq, PjProject.is_current == True)).first()  # noqa: E712
    if p is None:
        return
    for emp_seq in {p.resp_emp_seq, p.pm_emp_seq} - {None}:
        e = s.get(HrEmp, emp_seq)
        if e is not None:
            org_sync.push_emp(s, e, targets=(org_sync.PMS,), batch="즉시")
    row.state = code("1010", "대기", session=s)
    row.next_try_at = clock.now() + timedelta(minutes=RESYNC_WAIT_MIN)
    row.last_error = "PMS에 PM 사번이 없어 사용자 동기화 뒤 다시 보냅니다."


outbound("IF-PMS-02", path="/if/v1/pms/projects", on_response=_on_create_response)
outbound("IF-PMS-03", path=lambda p: f"/if/v1/pms/projects/{quote(str(p['pjt_no']), safe='')}/events")
