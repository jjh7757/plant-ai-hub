"""`hub ifkey` 설치 길과 실행 계정 키 분리 (AI 01 5.3절, 02 1절)."""

import pytest
from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.integration import accounts
from plant_common.integration.signing import derive_sign_key

from hub import cli
from hub.modules.ifm import keys
from hub.modules.ifm.models import IfAccount
from hub.modules.tl import peers

from .helpers import EXEC_KEY

RAW = "peer-issued-key-0123456789abcdefghij"


@pytest.fixture()
def boot(app, monkeypatch):
    monkeypatch.setattr(cli, "_boot", lambda: app.state.system)
    monkeypatch.delenv("HUB_EXEC_ENC_KEY", raising=False)
    monkeypatch.delenv("PLANT_IF_KEY", raising=False)
    return app


def acct(db, account_id):
    with db() as s:
        return s.scalars(select(IfAccount).where(IfAccount.account_id == account_id)).one()


def test_seeded_accounts(db):
    with db() as s:
        rows = {a.account_id: a for a in s.scalars(select(IfAccount))}
        assert len(rows) == 14
        assert rows["hub-to-erp"].allowed_if == "IF-AI-01,IF-AI-02,IF-AI-03,IF-AI-04,IF-AI-09" and code_name(rows["hub-to-erp"].direction) == "보냄"
        assert all(rows[f"hubx-to-{x}"].key_wrap == "실행" and rows[f"hubx-to-{x}"].allowed_if == "IF-AI-11,IF-AI-12"
                   for x in ("erp", "pms", "mes", "gw"))
        assert all(rows[f"hub-to-{x}"].key_wrap == "일반" for x in ("erp", "pms", "mes", "gw"))
        assert rows["backup-to-hub"].allowed_if == "IF-AI-21,IF-AI-23" and rows["ops-to-hub"].allowed_if == "IF-AI-22,IF-AI-24,IF-AI-25,IF-AI-29"
        assert code_name(rows["backup-to-hub"].peer_system) == "백업서버"
        assert (rows["hub-to-ops"].allowed_if, rows["hub-to-ops"].key_wrap) == ("IF-AI-31", "일반")  # 허브 서버는 상태만 읽는다
        assert (rows["hubx-to-ops"].allowed_if, rows["hubx-to-ops"].key_wrap) == ("IF-AI-32", "실행")


def test_issue_prints_key_only_once(boot, db, capsys):
    assert cli.main(["ifkey", "issue", "backup-to-hub"]) == 0
    out, err = capsys.readouterr()
    key = out.strip()
    assert "\n" not in key and len(key) >= 40 and key[-4:] in err and key not in err
    a = acct(db, "backup-to-hub")
    assert a.key_hash and key not in (a.key_hash or "") and a.key_hint == key[-4:]
    # 보냄 계정은 발급할 수 없다
    assert cli.main(["ifkey", "issue", "hub-to-erp"]) == 1


def test_input_read_account(boot, db, monkeypatch, capsys):
    assert cli.main(["ifkey", "input", "hub-to-pms"]) == 1  # 키는 환경 변수로만
    monkeypatch.setenv("PLANT_IF_KEY", RAW)
    assert cli.main(["ifkey", "input", "hub-to-pms", "--base-url", "http://10.0.0.5:8200"]) == 0
    a = acct(db, "hub-to-pms")
    assert a.base_url == "http://10.0.0.5:8200" and RAW not in capsys.readouterr().err
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "hub-to-pms")).one()
        assert accounts.sign_key_for_send(a) == derive_sign_key(RAW)


def test_exec_account_needs_exec_key_and_is_separated(boot, db, monkeypatch):
    monkeypatch.setenv("PLANT_IF_KEY", RAW)
    with pytest.raises(SystemExit, match="HUB_EXEC_ENC_KEY"):
        cli.main(["ifkey", "input", "hubx-to-pms"])
    monkeypatch.setenv("HUB_EXEC_ENC_KEY", EXEC_KEY)
    assert cli.main(["ifkey", "input", "hubx-to-pms"]) == 0
    with db() as s:
        a = s.scalars(select(IfAccount).where(IfAccount.account_id == "hubx-to-pms")).one()
        # 허브 서버의 키(HUB_ENC_KEY)로는 풀리지 않는다
        with pytest.raises(ValueError):
            accounts.sign_key_for_send(a)
        assert keys.exec_sign_key(a, EXEC_KEY) == derive_sign_key(RAW)
        # 서버 코드의 송신 길은 실행 계정을 아예 받지 않는다
        with pytest.raises(PermissionError):
            peers.call(s, "hubx-to-pms", "IF-AI-11", "POST", "/if/v1/pms/ai/accounts/1/unlock")


def test_exec_key_must_differ(boot, monkeypatch):
    from hub.config import exec_enc_key

    monkeypatch.setenv("HUB_ENC_KEY", "same-key")
    monkeypatch.setenv("HUB_EXEC_ENC_KEY", "same-key")
    with pytest.raises(SystemExit, match="같습니다"):
        exec_enc_key()


def test_read_path_refuses_wrong_interface(db):
    from .helpers import install_read_keys

    install_read_keys(db, ("pms",))
    with db() as s:
        with pytest.raises(peers.PeerUnavailable, match="IF-AI-03"):
            peers.call(s, "hub-to-pms", "IF-AI-03", "GET", "/if/v1/pms/ai/employees")


def test_numbering_rule_for_approvals(db):
    # 01 5.1절 승인 번호 A-YYYYMMDD-nnn (승인 게이트는 순서 5)
    from datetime import date

    from plant_common.numbering import next_no

    with db() as s:
        assert next_no("AP_NO", date(2027, 1, 19), session=s) == "A-20270119-001"
        assert next_no("AP_NO", date(2027, 1, 19), session=s) == "A-20270119-002"
