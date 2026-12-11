"""`pms ifkey issue|input` 명령줄(서버에서만 쓰는 인증키 설치 길) — 화면과 같은 서비스 함수·기록, 원문은 어디에도 남지 않는다."""

from __future__ import annotations

import argparse
import secrets

import pytest
from sqlalchemy import select, text

from plant_common.errors import Conflict, Invalid
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key

from pms.cli import _ifkey, ifkey_input, ifkey_issue
from pms.modules.sy.models import IfAccount
from pms.modules.sy.models import SyAuditLog

RECV = "erp-to-pms"  # 받음 계정
SEND = "pms-to-erp"  # 보냄 계정


def _acct(db, account_id: str) -> IfAccount:
    with db() as s:
        return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()


def _log_text(db) -> str:
    """키 조작의 기록(원문이 있으면 안 되고 끝 4자리는 있어야 하는 곳)."""
    with db() as s:
        return "\n".join(f"{r.after_val} {r.before_val} {r.reason} {r.target_label}" for r in s.scalars(select(SyAuditLog)))


def _everything(db) -> str:
    """모든 테이블의 모든 칸(원문이 어디에도 없어야 한다)."""
    out = []
    with db() as s:
        conn = s.connection()
        for (n,) in conn.execute(text("select name from sqlite_master where type='table'")).all():
            out.extend(str(v) for row in conn.execute(text(f'select * from "{n}"')) for v in row)
    return "\n".join(out)


def test_issue_makes_key_and_signature_verifies(app, db):
    with db() as s:
        raw, msg = ifkey_issue(s, RECV)
    a = _acct(db, RECV)
    assert len(raw) >= 16 and a.key_hint == raw[-4:] and a.issued_by is None
    assert raw not in msg and raw[-4:] in msg
    with db() as s:
        assert accounts.sign_keys_for_verify(s.get(IfAccount, a.acct_seq)) == [derive_sign_key(raw)]
    assert raw not in _everything(db)
    log = _log_text(db)
    assert raw[-4:] in log and "CLI ifkey" in log and raw not in log
    with db() as s:
        last = s.scalars(select(SyAuditLog).order_by(SyAuditLog.audit_seq.desc())).first()
        assert (last.actor_kind, last.actor_label, last.actor_user_seq) == ("시스템", "시스템/CLI", None)
        assert last.target_label == RECV and last.reason == "CLI ifkey"


def test_issue_again_drops_old_key_at_once(app, db):
    with db() as s:
        old, _ = ifkey_issue(s, RECV)
    with db() as s:
        new, msg = ifkey_issue(s, RECV)
    assert new != old and "재발급" in msg
    a = _acct(db, RECV)
    assert a.prev_key_enc is None and a.prev_valid_until is None  # 겹침 0: 옛 키를 바로 버린다
    with db() as s:
        assert accounts.sign_keys_for_verify(s.get(IfAccount, a.acct_seq)) == [derive_sign_key(new)]
    assert old not in _everything(db) and new not in _everything(db)


def test_issue_wrong_direction_or_missing_account_fails(app, db):
    with db() as s, pytest.raises(Conflict):
        ifkey_issue(s, SEND)
    with db() as s, pytest.raises(LookupError):
        ifkey_issue(s, "nobody-to-nobody")


def test_input_sets_key_and_base_url(app, db):
    raw = secrets.token_hex(32)
    with db() as s:
        msg = ifkey_input(s, SEND, raw, "http://127.0.0.1:9999")
    a = _acct(db, SEND)
    assert a.base_url == "http://127.0.0.1:9999" and a.key_hint == raw[-4:] and a.issued_by is None
    assert raw not in msg and raw[-4:] in msg
    with db() as s:
        assert accounts.sign_key_for_send(s.get(IfAccount, a.acct_seq)) == derive_sign_key(raw)
    assert raw not in _everything(db)
    log = _log_text(db)
    assert raw[-4:] in log and "CLI ifkey" in log and raw not in log
    with db() as s:
        last = s.scalars(select(SyAuditLog).order_by(SyAuditLog.audit_seq.desc())).first()
        assert (last.actor_kind, last.actor_label, last.actor_user_seq) == ("시스템", "시스템/CLI", None)
        assert last.target_label == SEND and last.reason == "CLI ifkey"


def test_input_same_key_changes_nothing_and_base_url_alone_is_allowed(app, db):
    raw = secrets.token_hex(32)
    with db() as s:
        ifkey_input(s, SEND, raw, "http://127.0.0.1:9999")
    before = _acct(db, SEND)
    with db() as s:
        msg = ifkey_input(s, SEND, raw)
    assert "이미 넣은 키" in msg
    with db() as s:
        msg = ifkey_input(s, SEND, raw, "https://example.test:8443")
    assert "https://example.test:8443" in msg
    after = _acct(db, SEND)
    assert after.key_hash == before.key_hash and after.base_url == "https://example.test:8443"


def test_input_rejects_wrong_direction_bad_url_short_key(app, db):
    raw = secrets.token_hex(32)
    with db() as s, pytest.raises(Conflict):
        ifkey_input(s, RECV, raw)
    with db() as s, pytest.raises(Invalid):
        ifkey_input(s, SEND, raw, "ftp://127.0.0.1")
    with db() as s, pytest.raises(Invalid):
        ifkey_input(s, SEND, "짧은키")
    with db() as s, pytest.raises(LookupError):
        ifkey_input(s, "nobody-to-nobody", raw)
    assert _acct(db, SEND).key_hint is None  # 실패하면 아무것도 바뀌지 않는다


def test_cli_input_without_env_var_fails_in_korean(monkeypatch, capsys):
    monkeypatch.delenv("PLANT_IF_KEY", raising=False)
    rc = _ifkey(argparse.Namespace(ifkey_cmd="input", account_id=SEND, base_url=None))
    cap = capsys.readouterr()
    assert rc == 1 and "PLANT_IF_KEY" in cap.err and cap.out == ""
