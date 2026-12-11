"""시험 도우미: 연동 키 설치, 서명 검증하는 가짜 상대 시스템, 서명한 수신 호출."""

from __future__ import annotations

import json
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from plant_common.integration import accounts
from plant_common.integration import client as ifclient
from plant_common.integration.signing import SignatureError, derive_sign_key, sign_headers, verify

from hub.modules.ifm import keys
from hub.modules.ifm.models import IfAccount

RAW_KEYS = {s: f"test-key-for-{s}-0123456789abcdef" for s in ("erp", "pms", "mes", "gw")}
EXEC_KEY = "test-exec-enc-key-different"


def install_read_keys(db, systems=("erp", "pms", "mes", "gw")) -> None:
    with db() as s:
        for sys_ in systems:
            keys.ifkey_input(s, f"hub-to-{sys_}", RAW_KEYS[sys_])


class FakeSystems:
    """`/if/v1/{sys}/…` 요청을 받아 서명(v2)을 검증하고 `routes[(sys, 경로 앞부분)]`의 함수로 답한다."""

    def __init__(self):
        self.routes: dict[tuple[str, str], Callable[[httpx.Request], httpx.Response]] = {}
        self.calls: list[httpx.Request] = []

    def on(self, sys_: str, prefix: str, fn) -> None:
        self.routes[(sys_, prefix)] = fn

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        path = urlsplit(str(req.url)).path
        sys_ = path.split("/")[3]
        key = derive_sign_key(RAW_KEYS[sys_])
        try:
            verify(dict(req.headers), req.content, [key], method=req.method, path=path, query=req.url.query)
        except SignatureError as e:
            return httpx.Response(401, json={"code": "unauthenticated", "message": e.reason})
        if req.headers["X-IF-Account"] != f"hub-to-{sys_}":
            return httpx.Response(403, json={"code": "forbidden", "message": "계정"})
        for (s2, prefix), fn in self.routes.items():
            if s2 == sys_ and path.startswith(prefix):
                return fn(req)
        return httpx.Response(404, json={"code": "not_found", "message": path})

    def install(self) -> "FakeSystems":
        ifclient.set_transport(httpx.MockTransport(self))
        return self


def issue_inbound_key(db, account_id: str) -> bytes:
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()
        return derive_sign_key(accounts.issue_key(a, overlap_min=0))


def signed(client, account: str, key: bytes, url: str, body: dict | None = None, rid: str | None = None):
    raw = json.dumps(body, ensure_ascii=False).encode() if body is not None else b""
    method = "POST" if body is not None else "GET"
    h = sign_headers(account, key, raw, method=method, url=url, request_id=rid)
    if method == "GET":
        return client.get(url, headers=h)
    return client.post(url, content=raw, headers={**h, "Content-Type": "application/json"})
