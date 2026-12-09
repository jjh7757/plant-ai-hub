"""IF-PMS-01 송신 경로 (ERP 01 9.3절, PMS 01 7.6절·9.3절).

IF-GW-01과 IF-MES-01의 경로는 `ifm/interfaces/master.py`가 이미 등록했다. PMS는 `POST /if/v1/pms/org-sync` 하나이고
본문은 `{kind: diff·full, biz_units·depts·emps: [행]}`이다. 같은 실행 안에서 부모가 먼저 가도록 사업단위 → 부서 → 사원 순서를 지킨다.

PMS는 처리하지 못한 행의 키를 응답 `errors[]`로 돌려준다. 그 키를 건의 `last_error`에 `PMS 미처리: 키,키`로 남기고,
다음 `IF-PMS-01.DAILY`가 그 행을 다시 쌓는다(연동 계약 4.2절).
"""

from __future__ import annotations

from plant_common.integration.outbox import outbound

from ..jobs.org_sync import UNHANDLED


def _rank(payload: dict) -> int:
    for i, k in enumerate(("biz_units", "depts", "emps")):
        if k in payload:
            return i
    return 3


def _on_response(s, row, resp) -> None:
    if not resp.ok or not isinstance(resp.body, dict):
        return
    keys = []
    for e in resp.body.get("errors") or []:
        k = e.get("key") if isinstance(e, dict) else e
        if k:
            keys.append(str(k))
    if keys:
        row.last_error = (UNHANDLED + ",".join(keys))[:1000]


outbound("IF-PMS-01", path="/if/v1/pms/org-sync", rank=_rank, on_response=_on_response)
