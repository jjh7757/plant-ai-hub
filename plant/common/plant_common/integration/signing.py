"""연동 서명 v2 (연동 계약 6절 "인증", ERP 01 7.10절. 2026-12-11 서명식 v2).

- 헤더 네 개: `X-IF-Account`, `X-IF-Request-Id`(UUID), `X-IF-Timestamp`(초), `X-IF-Signature`.
- 서명(v2) = HMAC-SHA256(서명 키, 서명 문자열)의 16진 소문자. 서명 문자열은

      타임스탬프 \\n 요청 ID \\n 메서드(대문자) \\n 정규 경로 \\n 정규 쿼리 \\n 본문

  이다(`string_to_sign`). 옛 서명식(v1: 타임스탬프\\n요청 ID\\n본문)은 받지 않는다. 네 시스템이 함께 바뀌었으므로 겹침 기간이 없다.
- **정규 경로**(`canonical_path`): 요청 경로(호스트·쿼리 없이 `/if/v1/...`)를 퍼센트 디코드한 문자열을 UTF-8로 다시 퍼센트 인코딩한다.
  인코딩하지 않는 글자는 영문·숫자·`-._~/`뿐이다. 보내는 쪽은 보내는 주소의 경로를 한 번 디코드해서, 받는 쪽은 서버가 디코드해 준
  경로(ASGI `scope["path"]`)를 그대로 넣는다. 그래서 `%2F`와 `/`처럼 디코드하면 같은 경로는 같은 정규 경로가 된다(라우터도 디코드한
  경로로 찾는다). 받는 서버가 보는 경로를 서명하므로 접두를 붙였다 떼는 프록시를 사이에 두지 않는다.
- **정규 쿼리**(`canonical_query`): 쿼리 문자열을 키·값으로 디코드해(`+`는 공백, 빈 값 유지) (키, 값) 순으로 정렬한 뒤
  각각 UTF-8 퍼센트 인코딩(영문·숫자·`-._~` 밖 모두)해 `k=v&k=v`로 잇는다. 쿼리가 없으면 빈 문자열.
- 본문이 없는 GET은 본문 자리에 빈 문자열을 쓴다.
- 서명 키 = HMAC-SHA256("IF-SIGN-v1", 인증키). 라벨은 키 파생의 이름이라 서명식이 v2가 되어도 그대로 둔다.
  설계서의 `HMAC(a, b)`는 앞이 키, 뒤가 메시지다. 보내는 쪽과 받는 쪽이 같은 인증키에서 같게 만든다.
- 받는 쪽은 시각 차가 허용값(기본 300초)을 넘으면 거절한다. 같은 요청 ID의 거절은 수신 장식자가 한다.
- 보내는 쪽은 시도마다 새 요청 ID를 쓴다(재시도에서도 재사용하지 않는다). 중복 반영은 받는 쪽의 연동 키·통지 순번이 막는다.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from .. import clock

H_ACCOUNT = "X-IF-Account"
H_REQUEST_ID = "X-IF-Request-Id"
H_TIMESTAMP = "X-IF-Timestamp"
H_SIGNATURE = "X-IF-Signature"
SIGN_KEY_LABEL = b"IF-SIGN-v1"
SIGNATURE_VERSION = "v2"  # 서명 문자열에 메서드·경로·쿼리가 든다(헤더로는 보내지 않는다)
DEFAULT_SKEW_SEC = 300


class SignatureError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def new_auth_key() -> str:
    """인증키 원문. 발급 때 한 번만 보여 주고 저장하지 않는다."""
    return secrets.token_urlsafe(32)


def derive_sign_key(auth_key: str) -> bytes:
    return hmac.new(SIGN_KEY_LABEL, auth_key.encode("utf-8"), hashlib.sha256).digest()


def key_hash(auth_key: str) -> str:
    """대조용 해시: 키를 다시 넣었을 때 같은 키인지 확인하는 데만 쓴다."""
    return hashlib.sha256(auth_key.encode("utf-8")).hexdigest()


def key_hint(auth_key: str) -> str:
    return auth_key[-4:]


def _body_bytes(body: bytes | str | None) -> bytes:
    if body is None:
        return b""
    return body.encode("utf-8") if isinstance(body, str) else body


# ---------------------------------------------------------------- 정규형


def canonical_path(path: str) -> str:
    """**디코드한** 요청 경로 → 서명에 넣는 정규 경로(UTF-8 퍼센트 인코딩, `-._~/`와 영문·숫자만 그대로). 빈 경로는 `/`."""
    return quote(path or "/", safe="/")


def _pairs(query: Any) -> list[tuple[str, str]]:
    if query is None:
        return []
    if isinstance(query, bytes):
        query = query.decode("utf-8", "replace")
    if isinstance(query, str):
        return parse_qsl(query.lstrip("?"), keep_blank_values=True)
    items: Iterable[Any] = query.items() if isinstance(query, Mapping) else query
    out: list[tuple[str, str]] = []
    for k, v in items:
        for one in (v if isinstance(v, (list, tuple)) else [v]):
            out.append((str(k), "" if one is None else str(one)))
    return out


def canonical_query(query: str | bytes | Mapping | Iterable[tuple[str, Any]] | None) -> str:
    """쿼리 → 정규 쿼리. 문자열(바이트)이면 디코드해(`+`는 공백) 쓰고, 사전·(키, 값) 목록이면 값을 문자열로 쓴다(목록 값은 키를 되풀이).
    (키, 값)으로 정렬해 `quote(k)=quote(v)`를 `&`로 잇는다. 보내는 쪽과 받는 쪽은 **실제로 오간 쿼리 문자열**을 넣는다."""
    pairs = sorted(_pairs(query))
    return "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in pairs)


def split_url(url: str) -> tuple[str, str]:
    """보내는 주소(전체 URL 또는 `/if/v1/...?a=1`, 퍼센트 인코딩 그대로) → (디코드한 경로, 쿼리 문자열)."""
    parts = urlsplit(url)
    return unquote(parts.path or "/"), parts.query


def string_to_sign(timestamp: str, request_id: str, method: str, path: str, query: Any,
                   body: bytes | str | None) -> bytes:
    """서명 문자열(v2). `path`는 디코드한 경로, `query`는 쿼리 문자열이나 사전."""
    head = f"{timestamp}\n{request_id}\n{method.upper()}\n{canonical_path(path)}\n{canonical_query(query)}\n"
    return head.encode("utf-8") + _body_bytes(body)


def signature(sign_key: bytes, timestamp: str, request_id: str, method: str, path: str, query: Any,
              body: bytes | str | None) -> str:
    return hmac.new(sign_key, string_to_sign(timestamp, request_id, method, path, query, body), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------- 보내는 쪽·받는 쪽


def sign_headers(account_id: str, sign_key: bytes, body: bytes | str | None, *, method: str, url: str,
                 params: Any = None, timestamp: int | None = None, request_id: str | None = None) -> dict[str, str]:
    """서명 헤더 네 개. `url`은 보내는 주소 그대로(전체 URL 또는 `/if/v1/...`, 쿼리를 붙여도 된다).
    `params`는 주소에 붙지 않고 따로 보내는 쿼리(사전). 요청 ID를 주지 않으면 새로 만든다(재시도에서도 새로)."""
    ts = str(timestamp if timestamp is not None else clock.epoch_seconds())
    rid = request_id or str(uuid.uuid4())
    path, q = split_url(url)
    pairs = _pairs(q) + _pairs(params)
    return {
        H_ACCOUNT: account_id,
        H_REQUEST_ID: rid,
        H_TIMESTAMP: ts,
        H_SIGNATURE: signature(sign_key, ts, rid, method, path, pairs, body),
    }


def request_target(request: Any) -> tuple[str, str, bytes]:
    """받은 요청(Starlette `Request`) → (메서드, 디코드한 경로, 쿼리 문자열 바이트). 서버가 디코드한 `scope["path"]`를 쓴다
    (`request.url.path`는 `?`·`#`만 다시 인코딩해 디코드한 경로와도 원래 경로와도 다를 수 있다)."""
    scope = request.scope
    return request.method, scope.get("path") or "/", scope.get("query_string", b"") or b""


def verify(headers: dict[str, str], body: bytes | str | None, sign_keys: list[bytes], *, method: str, path: str,
           query: Any = None, skew_sec: int = DEFAULT_SKEW_SEC, now_epoch: int | None = None) -> None:
    """서명(v2)과 시각을 확인한다. 맞지 않으면 `SignatureError`. `path`는 디코드한 요청 경로, `query`는 받은 쿼리 문자열.

    `sign_keys`: 지금 키와, 재발급 겹침 시간 안이면 옛 키(ERP 01 5.56절).
    """
    low = {k.lower(): v for k, v in headers.items()}
    ts = low.get(H_TIMESTAMP.lower())
    rid = low.get(H_REQUEST_ID.lower())
    sig = low.get(H_SIGNATURE.lower())
    if not ts or not rid or not sig:
        raise SignatureError("서명 헤더가 없습니다.")
    try:
        ts_i = int(ts)
    except ValueError:
        raise SignatureError("타임스탬프 형식이 맞지 않습니다.") from None
    now_i = now_epoch if now_epoch is not None else clock.epoch_seconds()
    if abs(now_i - ts_i) > skew_sec:
        raise SignatureError(f"요청 시각이 허용 범위({skew_sec}초)를 벗어났습니다.")
    try:
        uuid.UUID(rid)
    except ValueError:
        raise SignatureError("요청 ID가 UUID가 아닙니다.") from None
    try:
        sig_bytes = sig.lower().encode("ascii")
    except UnicodeEncodeError:  # 비ASCII 헤더는 `compare_digest`가 TypeError를 낸다 → 서명 실패
        raise SignatureError("서명이 맞지 않습니다.") from None
    for k in sign_keys:
        if hmac.compare_digest(signature(k, ts, rid, method, path, query, body).encode("ascii"), sig_bytes):
            return
    raise SignatureError("서명이 맞지 않습니다.")


def verify_request(request: Any, body: bytes | str | None, sign_keys: list[bytes], **kw: Any) -> None:
    """받은 요청의 메서드·경로·쿼리로 `verify`한다."""
    method, path, query = request_target(request)
    verify(dict(request.headers), body, sign_keys, method=method, path=path, query=query, **kw)
