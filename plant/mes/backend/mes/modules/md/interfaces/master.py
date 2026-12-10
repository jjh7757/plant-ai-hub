"""IF-MES-01 기준정보 받는 주소 17개 — `POST /if/v1/mes/master/{묶음}` (MES 01 9.3절).

묶음마다 주소를 따로 등록한다(경로 변수 하나가 아니라). 보류 재처리가 대기열 건의 `path`로 받는 처리를 다시 찾기 때문이다.
받는 처리 본문은 `md/receive.py`의 `md_receive`다. 기록의 연동 키는 `{묶음 이름} {행 수}행`(7.13절), 사원 묶음은 늘 요약이다.
"""

from __future__ import annotations

from mes.modules.ifm.services import if_endpoint

from ..receive import BUNDLES, IF_NO, check_body, md_receive


def _register(name: str) -> None:
    b = BUNDLES[name]

    def key_of(body):
        rows = body.get("rows") if isinstance(body, dict) else None
        return f"{b.kor} {len(rows) if isinstance(rows, list) else 1}행"

    def handler(req):
        return md_receive(name, req)

    handler.__name__ = handler.__qualname__ = "receive_" + name.replace("-", "_")
    if_endpoint(IF_NO, f"/mes/master/{name}", key_of=key_of, validate=lambda body: check_body(name, body),
                log_summary=(name == "employees"))(handler)


for _name in BUNDLES:
    _register(_name)
