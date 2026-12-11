"""IF-PMS-01 사용자·조직 동기화 받기 (설계서 01 7.6절·9.2절·9.3절, 연동 계약 4.2절).

`POST /if/v1/pms/org-sync` — 본문 `{kind: diff|full, biz_units[], depts[], emps[]}`. 서명·되풀이 거르기·`if_log`는 `@if_endpoint`가 한다.
응답 `{result, processed, skipped, held, errors[], warnings[]}`: 일부 행이 틀려도 나머지는 반영하고 200으로 답한다.
`errors[]`의 원소는 `{key, kind, message}`이고 `key`가 사업단위코드·부서코드·사번이다(ERP가 그 행을 다음 차분에 다시 보낸다).

7.10절: 이 인터페이스의 본문은 개인 정보가 있으므로 등급과 상관없이 `if_log.body`에 요약(인터페이스·키·항목 수·SHA-256)만 남는다.
공용 `@if_endpoint`는 `InboundResult.sec_grade`가 대외비 이상일 때 요약을 남기므로 늘 `대외비`로 돌려준다.
"""

from __future__ import annotations

from plant_common.codes import code
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint

from ..org_sync import apply_org_sync

_BUNDLES = (("biz_units", "biz-units", "biz_unit_cd"), ("depts", "depts", "dept_cd"), ("emps", "employees", "emp_no"))


def _key_of(payload) -> str | None:
    """연동 키: ERP가 쌓은 키(`{묶음}:{코드}`)와 같은 모양으로 첫 행의 키. ERP는 한 건에 한 행을 싣는다."""
    if not isinstance(payload, dict):
        return None
    for field, bundle, key_name in _BUNDLES:
        rows = payload.get(field)
        if isinstance(rows, list) and rows and isinstance(rows[0], dict) and rows[0].get(key_name):
            return f"{bundle}:{rows[0][key_name]}"
    return None


@if_endpoint("IF-PMS-01", "/pms/org-sync", key_of=_key_of)
def receive_org_sync(req: InboundRequest) -> InboundResult:
    out = apply_org_sync(req.session, req.payload,
                         actor_label=f"연동:{req.account_id}" + ("(재처리)" if req.reprocessing else ""))
    warnings = list(out["warnings"])
    if out["errors"]:
        keys = ", ".join(str(e["key"]) for e in out["errors"][:10] if e.get("key"))
        warnings.append(f"처리하지 못한 행 {len(out['errors'])}건({keys})")
    return InboundResult(processed=out["processed"], skipped=out["skipped"], errors=out["errors"], warnings=warnings,
                         if_key=_key_of(req.payload), sec_grade=code("1008", "대외비", session=req.session))
