"""서명을 붙여 상대 시스템을 부르는 클라이언트.

테스트와 상대 시스템이 아직 없을 때는 `set_transport()`로 가짜 응답을 갈아 끼운다.

```python
from plant_common.integration.client import set_transport
import httpx
set_transport(httpx.MockTransport(lambda req: httpx.Response(200, json={"result": "ok"})))
```
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

from .signing import sign_headers

_transport: httpx.BaseTransport | None = None


def set_transport(t: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = t


@dataclass
class IfResponse:
    status: int | None  # None = 연결 오류·시간 초과
    body: Any
    text: str
    elapsed_ms: int
    request_id: str
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300

    @property
    def retryable(self) -> bool:
        """간격 재시도 대상: 5xx·시간 초과·연결 오류뿐이다(연동 계약 6절 "재처리")."""
        return self.status is None or self.status >= 500

    @property
    def duplicate_request(self) -> bool:
        """받는 쪽이 같은 요청 ID를 이미 받았다고 거절했다(409 `duplicate_request`).

        보내는 쪽은 시도마다 새 요청 ID를 쓰므로 이것은 업무 거절이 아니라 송신 결함이거나, 가로챈 같은 요청이 먼저 도착한 것이다.
        재시도하지 않고 실패로 두되 `last_error`에 `DUPLICATE_REQUEST_NOTE`를 앞에 붙인다(연동 계약 6절 "재처리")."""
        return self.status == 409 and isinstance(self.body, dict) and self.body.get("code") == "duplicate_request"


DUPLICATE_REQUEST_NOTE = "같은 요청 ID 재사용(송신 결함). 결함이 아니면 가로챈 요청이 먼저 도착했을 수 있다"


def failure_note(resp: IfResponse, detail: str) -> str:
    """실패 사유 문구. 409 `duplicate_request`면 송신 결함임이 드러나게 앞에 붙인다. 네 시스템 송신자가 같게 쓴다."""
    return f"{DUPLICATE_REQUEST_NOTE}: {detail}"[:1000] if resp.duplicate_request else detail


class IfClient:
    def __init__(self, *, base_url: str, account_id: str, sign_key: bytes, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.account_id = account_id
        self.sign_key = sign_key
        self.timeout = timeout

    def request(self, method: str, path: str, *, payload: Any = None, params: dict | None = None,
                request_id: str | None = None) -> IfResponse:
        """서명(v2)한 요청. 서명에는 실제로 나가는 주소(httpx가 만든 경로·쿼리)를 넣는다.
        `request_id`는 주지 않는다(시도마다 새 요청 ID). 주면 그 값을 쓰지만 같은 값을 두 번 보내면 받는 쪽이 409로 거절한다."""
        method = method.upper()
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        url = self.base_url + "/" + path.lstrip("/")
        t0 = time.perf_counter()
        rid = request_id or str(uuid.uuid4())
        try:
            with httpx.Client(transport=_transport, timeout=self.timeout) as c:
                req = c.build_request(method, url, content=body if method != "GET" else None, params=params)
                headers = sign_headers(self.account_id, self.sign_key, body if method != "GET" else b"", method=method,
                                       url=str(req.url), request_id=rid)
                headers["Content-Type"] = "application/json; charset=utf-8"
                req.headers.update(headers)
                r = c.send(req)
            elapsed = int((time.perf_counter() - t0) * 1000)
            try:
                data = r.json()
            except ValueError:
                data = None
            return IfResponse(r.status_code, data, r.text[:4000], elapsed, rid)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return IfResponse(None, None, "", elapsed, rid, error=f"{type(e).__name__}: {e}")
