"""연동 서명 (연동 계약 6절 "인증", ERP 01 7.10절).

- 헤더 네 개: `X-IF-Account`, `X-IF-Request-Id`(UUID), `X-IF-Timestamp`(초), `X-IF-Signature`.
- 서명 = HMAC-SHA256(서명 키, 타임스탬프 + "\\n" + 요청 ID + "\\n" + 본문)의 16진 소문자.
- 서명 키 = HMAC-SHA256("IF-SIGN-v1", 인증키). 설계서의 `HMAC(a, b)`는 앞이 키, 뒤가 메시지다.
  보내는 쪽과 받는 쪽이 같은 인증키에서 같게 만든다.
- 본문이 없는 GET은 본문 자리에 빈 문자열을 쓴다.
- 받는 쪽은 시각 차가 허용값(기본 300초)을 넘으면 거절한다. 같은 요청 ID의 거절은 `inbound.py`가 한다.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid

from .. import clock

H_ACCOUNT = "X-IF-Account"
H_REQUEST_ID = "X-IF-Request-Id"
H_TIMESTAMP = "X-IF-Timestamp"
H_SIGNATURE = "X-IF-Signature"
SIGN_KEY_LABEL = b"IF-SIGN-v1"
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


def signature(sign_key: bytes, timestamp: str, request_id: str, body: bytes | str | None) -> str:
    msg = f"{timestamp}\n{request_id}\n".encode("utf-8") + _body_bytes(body)
    return hmac.new(sign_key, msg, hashlib.sha256).hexdigest()


def sign_headers(account_id: str, sign_key: bytes, body: bytes | str | None, *,
                 timestamp: int | None = None, request_id: str | None = None) -> dict[str, str]:
    ts = str(timestamp if timestamp is not None else clock.epoch_seconds())
    rid = request_id or str(uuid.uuid4())
    return {
        H_ACCOUNT: account_id,
        H_REQUEST_ID: rid,
        H_TIMESTAMP: ts,
        H_SIGNATURE: signature(sign_key, ts, rid, body),
    }


def verify(headers: dict[str, str], body: bytes | str | None, sign_keys: list[bytes], *,
           skew_sec: int = DEFAULT_SKEW_SEC, now_epoch: int | None = None) -> None:
    """서명과 시각을 확인한다. 맞지 않으면 `SignatureError`.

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
        if hmac.compare_digest(signature(k, ts, rid, body).encode("ascii"), sig_bytes):
            return
    raise SignatureError("서명이 맞지 않습니다.")
