"""연동 수신·송신 시험 도우미 (그룹웨어 01 7.13·7.14절). `IF-GW-01`·`02`·`04`·`05` 수신 시험과 04 송신 시험이 그대로 쓴다.

```python
from tests.ifhelp import signed_post, signed_get, issue_key, peer_erp

def test_receive(client):                                  # client 픽스처(로그인하지 않은 TestClient)
    r = signed_post(client, "/gw/org/depts", {"rows": []})  # 받음 계정 erp-to-gw에 키를 만들어(앱마다 한 번) 서명해서 부른다
    r = signed_get(client, "/gw/approval-status", {"doc_kind_cd": "Slip", "erp_doc_no": "S1"})
    assert r.status_code == 200

def test_send(app):
    sent = peer_erp(app)                                    # 보냄 계정 gw-to-erp에 키를 넣고 ERP를 흉내 낸다. 보낸 요청이 `sent`에 쌓인다
    ...  dispatch_due() ...  assert sent[0].url.path == "/if/v1/gw/approval-events"
```

- `issue_key(app, account_id="erp-to-gw")`: 키 원문. 같은 앱에서는 처음 만든 키를 다시 준다(`app.state.if_test_keys`).
- `signed_post(client, path, payload, *, account, key, request_id, timestamp, raw, headers)`: `path`는 `/if/v1` 뒤의 경로.
  `raw`를 주면 그 바이트를 본문으로 서명한다(깨진 JSON 시험). `key`를 주면 그 키로 서명한다(틀린 키 시험).
- `peer_erp(app, handler=None, status=200)`: `handler(httpx.Request) -> httpx.Response`를 주면 그것으로, 아니면 `status`와 `{"result": "ok"}`로 답한다.
"""

from __future__ import annotations

import json

import httpx
from sqlalchemy import select

from plant_common.integration import client as ifclient
from plant_common.integration.signing import derive_sign_key, sign_headers

from gw.modules.ifm import keys
from gw.modules.ifm.models import IfAccount
from gw.modules.sy.services import env_set

ERP_URL = "http://erp.test"
ERP_KEY = "erp-issued-key-0123456789abcdef0123456789abcdef"


def _cache(app) -> dict:
    if getattr(app.state, "if_test_keys", None) is None:
        app.state.if_test_keys = {}
    return app.state.if_test_keys


def issue_key(app, account_id: str = "erp-to-gw") -> str:
    cache = _cache(app)
    if account_id not in cache:
        with app.state.system.database.session() as s:
            a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()
            cache[account_id] = keys.issue_key(s, a, by_user=None, reason="시험")
    return cache[account_id]


def remember_key(app, account_id: str, raw: str) -> None:
    _cache(app)[account_id] = raw


def signed_post(client, path: str, payload=None, *, account: str = "erp-to-gw", key: str | None = None,
                request_id: str | None = None, timestamp: int | None = None, raw: bytes | None = None,
                headers: dict | None = None, signed_as: tuple[str, str] | None = None):
    """`signed_as=(메서드, 주소)`: 서명은 그 메서드·주소로 하고 요청은 POST `/if/v1{path}`로 보낸다(가로챈 서명을 옮겨 쓰는 시험)."""
    key = key or issue_key(client.app, account)
    body = raw if raw is not None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    s_method, s_url = signed_as or ("POST", "/if/v1" + path)
    h = sign_headers(account, derive_sign_key(key), body, method=s_method, url=s_url, timestamp=timestamp, request_id=request_id)
    h["Content-Type"] = "application/json; charset=utf-8"
    h.update(headers or {})
    return client.post("/if/v1" + path, content=body, headers=h)


def signed_get(client, path: str, params: dict | None = None, *, account: str = "erp-to-gw", key: str | None = None,
               request_id: str | None = None, timestamp: int | None = None, headers: dict | None = None,
               signed_as: tuple[str, str, dict | None] | None = None):
    """`signed_as=(메서드, 경로, 쿼리)`: 서명은 그것으로 하고 요청은 GET `/if/v1{path}?{params}`로 보낸다."""
    key = key or issue_key(client.app, account)
    s_method, s_path, s_params = signed_as or ("GET", path, params)
    h = sign_headers(account, derive_sign_key(key), b"", method=s_method, url="/if/v1" + s_path, params=s_params,  # GET은 본문 자리에 빈 문자열
                     timestamp=timestamp, request_id=request_id)
    h.update(headers or {})
    return client.get("/if/v1" + path, params=params, headers=h)


def peer_erp(app, handler=None, *, status: int = 200, body: dict | None = None, allowed: str | None = None) -> list[httpx.Request]:
    """보냄 계정 `gw-to-erp`에 ERP가 발급한 키를 넣고 ERP 주소를 정한 뒤 ERP를 흉내 낸다. 보낸 요청 목록을 돌려준다."""
    sent: list[httpx.Request] = []

    def fn(req: httpx.Request) -> httpx.Response:
        sent.append(req)
        if handler is not None:
            return handler(req)
        return httpx.Response(status, json=body if body is not None else {"result": "ok"})

    ifclient.set_transport(httpx.MockTransport(fn))
    with app.state.system.database.session() as s:
        env_set("if.erp_base_url", ERP_URL)
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "gw-to-erp")).one()
        if allowed:
            a.allowed_if = allowed
        if a.key_status != "유효":
            keys.input_key(s, a, ERP_KEY, by_user=None, reason="시험")
    return sent
