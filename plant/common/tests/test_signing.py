"""연동 계약 6절 서명, ERP 01 7.10절."""

import hashlib
import hmac
import uuid
from datetime import datetime, timedelta

import pytest

from plant_common import clock
from plant_common.integration import accounts
from plant_common.integration.signing import (
    SignatureError, canonical_path, canonical_query, derive_sign_key, sign_headers, signature, split_url, verify,
)

from . import toy


def test_sign_key_and_signature_follow_contract():
    """서명식 v2: 타임스탬프, 요청 ID, 메서드, 정규 경로, 정규 쿼리, 본문을 줄바꿈으로 잇는다(연동 계약 6절 "인증", 2026-12-11)."""
    key = "test-auth-key-0123456789"
    sk = derive_sign_key(key)
    assert sk == hmac.new(b"IF-SIGN-v1", key.encode(), hashlib.sha256).digest()
    body = '{"a":1}'
    msg = "\n".join(["1700000000", "rid", "POST", "/if/v1/erp/x", "a=1&b=2", body])
    expect = hmac.new(sk, msg.encode(), hashlib.sha256).hexdigest()
    assert signature(sk, "1700000000", "rid", "post", "/if/v1/erp/x", "b=2&a=1", body) == expect


def test_canonical_path_and_query():
    assert canonical_path("/if/v1/pms/projects/P 1/한") == "/if/v1/pms/projects/P%201/%ED%95%9C"
    assert canonical_path("") == "/"
    # 정렬은 (키, 값) 순, 키·값은 디코드한 뒤 다시 인코딩(+는 공백)
    assert canonical_query("b=2&a=1&a=0") == "a=0&a=1&b=2"
    assert canonical_query("q=a+b&e=") == "e=&q=a%20b"
    assert canonical_query({"doc": "결재", "n": 3, "m": ["y", "x"]}) == "doc=%EA%B2%B0%EC%9E%AC&m=x&m=y&n=3"
    assert canonical_query(None) == "" and canonical_query(b"") == ""
    # 보내는 주소(퍼센트 인코딩 그대로) → 디코드한 경로와 쿼리
    assert split_url("http://h:1/if/v1/a%2Fb/%ED%95%9C?x=1") == ("/if/v1/a/b/한", "x=1")


def _signed(**kw):
    sk = derive_sign_key("k" * 20)
    h = sign_headers("acc", sk, kw.pop("body", b""), method=kw.pop("method", "GET"),
                     url=kw.pop("url", "/if/v1/erp/files/A-1?x=1"), **kw)
    return sk, h


def test_verify_ok_and_tampered():
    sk = derive_sign_key("k" * 20)
    h = sign_headers("acc", sk, b'{"x":1}', method="POST", url="/if/v1/erp/r")
    verify(h, b'{"x":1}', [sk], method="POST", path="/if/v1/erp/r")
    with pytest.raises(SignatureError):
        verify(h, b'{"x":2}', [sk], method="POST", path="/if/v1/erp/r")
    with pytest.raises(SignatureError):
        verify(h, b'{"x":1}', [derive_sign_key("other-key-000000000")], method="POST", path="/if/v1/erp/r")


def test_path_query_and_method_are_signed():
    sk, h = _signed()
    verify(h, b"", [sk], method="GET", path="/if/v1/erp/files/A-1", query=b"x=1")
    with pytest.raises(SignatureError):  # 경로를 바꾸면
        verify(h, b"", [sk], method="GET", path="/if/v1/erp/files/A-2", query=b"x=1")
    with pytest.raises(SignatureError):  # 쿼리를 바꾸면
        verify(h, b"", [sk], method="GET", path="/if/v1/erp/files/A-1", query=b"x=2")
    with pytest.raises(SignatureError):  # 쿼리를 더하면
        verify(h, b"", [sk], method="GET", path="/if/v1/erp/files/A-1", query=b"x=1&y=1")
    with pytest.raises(SignatureError):  # 메서드를 바꾸면
        verify(h, b"", [sk], method="POST", path="/if/v1/erp/files/A-1", query=b"x=1")
    # 쿼리 순서와 인코딩이 달라도 같은 정규형이면 통한다
    sk, h = _signed(url="/if/v1/gw/approval-status?b=%EA%B0%80&a=1", params={"c": "z"})
    verify(h, b"", [sk], method="get", path="/if/v1/gw/approval-status", query=b"c=z&a=1&b=%EA%B0%80")
    verify(h, b"", [sk], method="GET", path="/if/v1/gw/approval-status", query={"a": "1", "b": "가", "c": "z"})


def test_old_v1_signature_is_rejected():
    sk = derive_sign_key("k" * 20)
    ts, rid = str(clock.epoch_seconds()), str(uuid.uuid4())
    v1 = hmac.new(sk, (ts + "\n" + rid + "\n").encode(), hashlib.sha256).hexdigest()  # 옛 서명식(본문 빈 GET)
    h = {"X-IF-Account": "acc", "X-IF-Request-Id": rid, "X-IF-Timestamp": ts, "X-IF-Signature": v1}
    with pytest.raises(SignatureError):
        verify(h, b"", [sk], method="GET", path="/if/v1/erp/files/A-1")


def test_get_signs_empty_body():
    sk = derive_sign_key("k" * 20)
    h = sign_headers("acc", sk, None, method="GET", url="/if/v1/x")
    verify(h, b"", [sk], method="GET", path="/if/v1/x")


def test_timestamp_skew_300s():
    sk = derive_sign_key("k" * 20)
    now = clock.epoch_seconds()
    h = sign_headers("acc", sk, b"", method="GET", url="/if/v1/x", timestamp=now - 301, request_id=str(uuid.uuid4()))
    with pytest.raises(SignatureError):
        verify(h, b"", [sk], method="GET", path="/if/v1/x", now_epoch=now)
    h = sign_headers("acc", sk, b"", method="GET", url="/if/v1/x", timestamp=now - 299, request_id=str(uuid.uuid4()))
    verify(h, b"", [sk], method="GET", path="/if/v1/x", now_epoch=now)


def test_if_client_signs_the_url_it_sends():
    """`IfClient.request`가 실제로 나가는 경로·쿼리(퍼센트 인코딩한 프로젝트 번호, 사전 쿼리)로 서명한다."""
    import httpx

    from plant_common.integration.client import IfClient, set_transport

    sk = derive_sign_key("k" * 20)
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        verify(dict(req.headers), req.content, [sk], method=req.method, path=req.url.path, query=req.url.query)
        seen.append(req.headers["X-IF-Request-Id"])
        return httpx.Response(200, json={"result": "ok"})

    set_transport(httpx.MockTransport(handler))
    try:
        c = IfClient(base_url="http://peer", account_id="acc", sign_key=sk)
        assert c.request("GET", "/if/v1/pms/projects/P%2F1 가/wbs", params={"z": 1, "a": "가 나"}).ok
        assert c.request("POST", "/if/v1/x", payload={"a": 1}).ok
        assert c.request("POST", "/if/v1/x", payload={"a": 1}).ok
    finally:
        set_transport(None)
    assert len(set(seen)) == 3  # 시도마다 새 요청 ID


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
