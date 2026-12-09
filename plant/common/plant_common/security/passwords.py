"""비밀번호 해시와 정책 검사 (ERP 01 7.4절).

해시는 Argon2id(ERP 01 6.3절 `sy_user.pw_hash`).
"""

from __future__ import annotations

from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_ph = PasswordHasher()

SPECIALS = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
MAX_LEN = 64


def hash_password(raw: str) -> str:
    return _ph.hash(raw)


def verify_password(hashed: str | None, raw: str) -> bool:
    if not hashed:
        return False
    try:
        return _ph.verify(hashed, raw)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


@dataclass
class PasswordPolicy:
    min_len: int = 9
    repeat_limit: int = 3  # 같은 문자가 이 횟수만큼 연속되면 거절
    req_digit: bool = True
    req_upper: bool = False
    req_lower: bool = True
    req_special: bool = True
    reuse_limit: int = 3  # 최근 n개 해시와 같으면 거절


def check_password(
    raw: str,
    policy: PasswordPolicy,
    *,
    personal: list[str | None] | None = None,
    history_hashes: list[str] | None = None,
) -> list[str]:
    """정책에 어긋나는 이유를 한국어 문장 목록으로 돌려준다. 빈 목록이면 통과."""
    errs: list[str] = []
    if len(raw) < policy.min_len:
        errs.append(f"비밀번호는 {policy.min_len}자 이상이어야 합니다.")
    if len(raw) > MAX_LEN:
        errs.append(f"비밀번호는 {MAX_LEN}자 이하여야 합니다.")
    if policy.repeat_limit and policy.repeat_limit > 1:
        run = 1
        for a, b in zip(raw, raw[1:]):
            run = run + 1 if a == b else 1
            if run >= policy.repeat_limit:
                errs.append(f"같은 문자를 {policy.repeat_limit}번 이상 연속해 쓸 수 없습니다.")
                break
    if policy.req_digit and not any(ch.isdigit() for ch in raw):
        errs.append("숫자를 넣어야 합니다.")
    if policy.req_upper and not any(ch.isupper() for ch in raw):
        errs.append("영문 대문자를 넣어야 합니다.")
    if policy.req_lower and not any(ch.islower() for ch in raw):
        errs.append("영문 소문자를 넣어야 합니다.")
    if policy.req_special and not any(ch in SPECIALS for ch in raw):
        errs.append("특수문자를 넣어야 합니다.")
    low = raw.lower()
    for p in personal or []:
        if p and len(p) >= 3 and p.lower() in low:
            errs.append("사용자ID·사원번호·이메일을 비밀번호에 그대로 쓸 수 없습니다.")
            break
    if policy.reuse_limit and history_hashes:
        for h in history_hashes[: policy.reuse_limit]:
            if verify_password(h, raw):
                errs.append(f"최근 {policy.reuse_limit}번 안에 쓴 비밀번호는 다시 쓸 수 없습니다.")
                break
    return errs
