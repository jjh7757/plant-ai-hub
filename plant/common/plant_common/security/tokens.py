"""토큰, 해시, CSRF, 2단계 인증번호, 비밀값 암호화.

세션은 서버 쪽에 두고 브라우저에는 `HttpOnly` 쿠키로 무작위 토큰만 준다. DB에는 토큰의 SHA-256만 저장한다.
CSRF 토큰은 세션 토큰에서 HMAC으로 만든다. 그래서 따로 저장하지 않아도 서버가 다시 계산해 대조할 수 있다.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def hmac_hex(key: str | bytes, msg: str | bytes) -> str:
    k = key.encode("utf-8") if isinstance(key, str) else key
    m = msg.encode("utf-8") if isinstance(msg, str) else msg
    return hmac.new(k, m, hashlib.sha256).hexdigest()


def same(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return False
    try:
        # str 비교는 ASCII만 받아 비ASCII 헤더 값이 오면 TypeError(500)가 난다. 바이트로 바꿔 비교한다.
        return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
    except UnicodeEncodeError:
        return False


def csrf_for(secret: str, raw_session_token: str) -> str:
    return hmac_hex(secret, "csrf:" + raw_session_token)


# ---- 2단계 인증번호 (ERP 01 5.0절: 6자리, 유효 5분, 5회 틀리면 무효) ----

def new_mfa_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_mfa_code(secret: str, challenge_id: int | str, code: str) -> str:
    return hmac_hex(secret, f"mfa:{challenge_id}:{code}")


def sign_ticket(secret: str, value: str) -> str:
    """로그인 1단계를 통과한 클라이언트만 2단계를 부를 수 있게 하는 표(`{값}.{서명}`)."""
    return f"{value}.{hmac_hex(secret, 'ticket:' + value)[:32]}"


def read_ticket(secret: str, ticket: str) -> str | None:
    value, _, sig = (ticket or "").rpartition(".")
    if not value or not same(sig, hmac_hex(secret, "ticket:" + value)[:32]):
        return None
    return value


# ---- 비밀값 암호화 (연동 서명 키) ----

class Cipher:
    """연동 서명 키를 DB에 암호화해 둔다. 암호화 키는 DB 밖(환경 변수)에 둔다(연동 계약 6절)."""

    def __init__(self, key: str):
        raw = key.encode("utf-8")
        try:
            if len(base64.urlsafe_b64decode(raw)) == 32:
                self._f = Fernet(raw)
                return
        except Exception:
            pass
        derived = base64.urlsafe_b64encode(hashlib.sha256(raw).digest())
        self._f = Fernet(derived)

    def encrypt(self, data: bytes) -> bytes:
        return self._f.encrypt(data)

    def decrypt(self, token: bytes) -> bytes:
        try:
            return self._f.decrypt(token)
        except InvalidToken as e:
            raise ValueError("암호화된 값을 풀 수 없습니다(암호화 키가 바뀌었는지 확인하십시오).") from e


def new_fernet_key() -> str:
    return Fernet.generate_key().decode("ascii")
