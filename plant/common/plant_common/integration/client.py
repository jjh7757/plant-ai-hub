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
from dataclasses import dataclass
from typing import Any

import httpx

from .signing import H_REQUEST_ID, sign_headers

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


class IfClient:
    def __init__(self, *, base_url: str, account_id: str, sign_key: bytes, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.account_id = account_id
        self.sign_key = sign_key
        self.timeout = timeout

    def request(self, method: str, path: str, *, payload: Any = None, params: dict | None = None,
                request_id: str | None = None) -> IfResponse:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        headers = sign_headers(self.account_id, self.sign_key, body, request_id=request_id)
        headers["Content-Type"] = "application/json; charset=utf-8"
        url = self.base_url + "/" + path.lstrip("/")
        t0 = time.perf_counter()
        try:
            with httpx.Client(transport=_transport, timeout=self.timeout) as c:
                r = c.request(method, url, content=body if method != "GET" else None, params=params, headers=headers)
            elapsed = int((time.perf_counter() - t0) * 1000)
            try:
                data = r.json()
            except ValueError:
                data = None
            return IfResponse(r.status_code, data, r.text[:4000], elapsed, headers[H_REQUEST_ID])
        except (httpx.TimeoutException, httpx.TransportError) as e:
            elapsed = int((time.perf_counter() - t0) * 1000)
            return IfResponse(None, None, "", elapsed, headers[H_REQUEST_ID], error=f"{type(e).__name__}: {e}")
