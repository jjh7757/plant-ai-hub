"""연동 계정과 인증키 저장 (연동 계약 6절 "인증키 저장"·"재발급", ERP 01 5.56절).

- 화면에는 끝 4자리(`key_hint`)만 보인다. DB에는 대조용 해시(`key_hash`)와 암호화한 서명 키(`key_enc`)만 둔다.
- 받음 계정의 재발급은 옛 서명 키를 `prev_key_enc`에 두고 겹침 시간(0~60분, 기본 10분)이 끝날 때까지 함께 받는다.
  겹침 0이면 옛 키를 바로 버린다(키가 새었다고 의심될 때).
- 바인딩 `if_account`와 `SystemConfig.enc_key`(환경 변수의 암호화 키)를 쓴다.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clock
from ..codes import code
from ..errors import Invalid
from ..security.tokens import Cipher
from ..system import cfg
from .signing import derive_sign_key, key_hash, key_hint, new_auth_key

MAX_OVERLAP_MIN = 60
DEFAULT_OVERLAP_MIN = 10


def cipher() -> Cipher:
    key = cfg().enc_key
    if not key:
        raise RuntimeError("연동 서명 키를 암호화할 키(환경 변수)가 없습니다.")
    return Cipher(key)


def direction_code(name: str) -> str:
    return code(cfg().major("direction"), name)


def find_account(session: Session, account_id: str, direction: str | None = None) -> Any | None:
    b = cfg().b("if_account")
    q = select(b.model).where(b.col("account_id") == account_id)
    if direction:
        q = q.where(b.col("direction") == direction_code(direction))
    return session.scalars(q).first()


def send_account_for(session: Session, peer_name: str) -> Any | None:
    """상대시스템으로 보낼 때 쓸 계정(방향 보냄, 사용, 유효기간 안)."""
    b = cfg().b("if_account")
    rows = session.scalars(
        select(b.model)
        .where(b.col("peer_system") == code(cfg().major("peer_system"), peer_name))
        .where(b.col("direction") == direction_code("보냄"))
    ).all()
    for a in rows:
        if is_usable(a):
            return a
    return None


def is_usable(account: Any, today: date | None = None) -> bool:
    b = cfg().b("if_account")
    t = today or clock.today()
    if not b.get(account, "use_yn", True):
        return False
    vf, vt = b.get(account, "valid_from"), b.get(account, "valid_to")
    if vf and t < vf:
        return False
    if vt and t > vt:
        return False
    return bool(b.get(account, "key_enc"))


def allowed_ifs(account: Any) -> set[str]:
    raw = cfg().b("if_account").get(account, "allowed_if") or ""
    return {x.strip() for x in raw.replace(";", ",").split(",") if x.strip()}


def issue_key(account: Any, *, overlap_min: int = DEFAULT_OVERLAP_MIN, by_user: int | None = None) -> str:
    """받음 계정의 인증키 발급·재발급. 원문을 돌려준다(한 번만 보여 준다)."""
    if not 0 <= overlap_min <= MAX_OVERLAP_MIN:
        raise Invalid(f"겹침 시간은 0~{MAX_OVERLAP_MIN}분입니다.")
    b = cfg().b("if_account")
    if b.get(account, "direction") != direction_code("받음"):
        # 보냄 계정의 키는 상대가 발급한다([인증키입력], 5.56절)
        from ..errors import Conflict

        raise Conflict("인증키 발급은 받음 계정만 합니다.")
    raw = new_auth_key()
    old = b.get(account, "key_enc")
    if old and overlap_min > 0:
        b.set(account, "prev_key_enc", old)
        b.set(account, "prev_valid_until", clock.now() + timedelta(minutes=overlap_min))
    else:
        b.set(account, "prev_key_enc", None)
        b.set(account, "prev_valid_until", None)
    _store(account, raw, by_user)
    return raw


def input_key(account: Any, raw: str, *, by_user: int | None = None) -> None:
    """보냄 계정: 상대가 발급한 키를 넣는다."""
    if not raw or len(raw) < 16:
        raise Invalid("인증키가 너무 짧습니다.")
    _store(account, raw, by_user)


def same_key(account: Any, raw: str) -> bool:
    return cfg().b("if_account").get(account, "key_hash") == key_hash(raw)


def revoke_key(account: Any) -> None:
    b = cfg().b("if_account")
    for f in ("key_hash", "key_enc", "prev_key_enc", "prev_valid_until", "key_hint"):
        b.set(account, f, None)


def _store(account: Any, raw: str, by_user: int | None) -> None:
    b = cfg().b("if_account")
    b.set(account, "key_hash", key_hash(raw))
    b.set(account, "key_enc", cipher().encrypt(derive_sign_key(raw)))
    b.set(account, "key_hint", key_hint(raw))
    b.set(account, "issued_by", by_user)
    b.set(account, "issued_at", clock.now())


def sign_keys_for_verify(account: Any) -> list[bytes]:
    b = cfg().b("if_account")
    keys = []
    if b.get(account, "key_enc"):
        keys.append(cipher().decrypt(b.get(account, "key_enc")))
    prev, until = b.get(account, "prev_key_enc"), b.get(account, "prev_valid_until")
    if prev and until and clock.now() <= until:
        keys.append(cipher().decrypt(prev))
    elif prev:
        # 겹침 기간이 끝난 옛 키(또는 기간 없는 옛 키)의 암호문은 쓸 일이 없으니 이때 지운다.
        b.set(account, "prev_key_enc", None)
    return keys


def sign_key_for_send(account: Any) -> bytes:
    enc = cfg().b("if_account").get(account, "key_enc")
    if not enc:
        raise RuntimeError("연동 계정에 인증키가 없습니다.")
    return cipher().decrypt(enc)
