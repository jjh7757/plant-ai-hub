"""연동 계약 6절 서명, ERP 01 7.10절."""

import hashlib
import hmac
import uuid
from datetime import datetime, timedelta

import pytest

from plant_common import clock
from plant_common.integration import accounts
from plant_common.integration.signing import (
    SignatureError, derive_sign_key, sign_headers, signature, verify,
)

from . import toy


def test_sign_key_and_signature_follow_contract():
    key = "test-auth-key-0123456789"
    sk = derive_sign_key(key)
    assert sk == hmac.new(b"IF-SIGN-v1", key.encode(), hashlib.sha256).digest()
    body = '{"a":1}'
    expect = hmac.new(sk, f"1700000000\nrid\n{body}".encode(), hashlib.sha256).hexdigest()
    assert signature(sk, "1700000000", "rid", body) == expect


def test_verify_ok_and_tampered():
    sk = derive_sign_key("k" * 20)
    h = sign_headers("acc", sk, b'{"x":1}')
    verify(h, b'{"x":1}', [sk])
    with pytest.raises(SignatureError):
        verify(h, b'{"x":2}', [sk])
    with pytest.raises(SignatureError):
        verify(h, b'{"x":1}', [derive_sign_key("other-key-000000000")])


def test_get_signs_empty_body():
    sk = derive_sign_key("k" * 20)
    h = sign_headers("acc", sk, None)
    verify(h, b"", [sk])


def test_timestamp_skew_300s():
    sk = derive_sign_key("k" * 20)
    now = clock.epoch_seconds()
    h = sign_headers("acc", sk, b"", timestamp=now - 301, request_id=str(uuid.uuid4()))
    with pytest.raises(SignatureError):
        verify(h, b"", [sk], now_epoch=now)
    h = sign_headers("acc", sk, b"", timestamp=now - 299, request_id=str(uuid.uuid4()))
    verify(h, b"", [sk], now_epoch=now)


def test_key_storage_and_reissue_overlap(db):
    from plant_common.codes import code

    acct = toy.Account(peer_system_cd=code("1201", "MES"), direction_cd=code("1202", "받음"), account_id="mes-to-x",
                       allowed_if="IF-MES-03", use_yn=True)
    db.add(acct)
    old = accounts.issue_key(acct)
    # 원문은 저장하지 않는다: 해시·끝 4자리·암호화한 서명 키만
    assert acct.key_hint == old[-4:]
    assert acct.key_hash == hashlib.sha256(old.encode()).hexdigest()
    assert old.encode() not in (acct.key_enc or b"")
    assert accounts.sign_keys_for_verify(acct) == [derive_sign_key(old)]

    with clock.freeze(datetime(2026, 12, 9, 10, 0, 0)):
        new = accounts.issue_key(acct, overlap_min=10)
        keys = accounts.sign_keys_for_verify(acct)
        assert keys == [derive_sign_key(new), derive_sign_key(old)]  # 겹침 동안 옛 키도 받는다
    with clock.freeze(datetime(2026, 12, 9, 10, 11, 0)):
        assert accounts.sign_keys_for_verify(acct) == [derive_sign_key(new)]  # 겹침이 끝남
    # 겹침 0: 옛 키를 바로 버린다
    newer = accounts.issue_key(acct, overlap_min=0)
    assert accounts.sign_keys_for_verify(acct) == [derive_sign_key(newer)]
    assert accounts.same_key(acct, newer) and not accounts.same_key(acct, new)
    _ = timedelta
