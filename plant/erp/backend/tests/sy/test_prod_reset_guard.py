"""운영(`ERP_ENV=prod`)에서 `erp reset`과 관리자 비밀번호 (ERP 01 검토 지적): 알려진 비밀번호로 관리자를 만들지 않고, 확인 없이 데이터를 지우지 않는다."""

import pytest

from erp import cli
from erp.config import DEFAULT_ADMIN_PASSWORD, resolve_admin_password

GOOD = "Zq9!vX2#rL7w"


@pytest.fixture()
def prod_env(monkeypatch, tmp_path):
    db = tmp_path / "prod_guard.db"
    monkeypatch.setenv("ERP_DATABASE_URL", f"sqlite:///{db.as_posix()}")
    monkeypatch.setenv("ERP_ENV", "prod")
    monkeypatch.setenv("ERP_SECRET_KEY", "s" * 40)
    monkeypatch.setenv("ERP_ENC_KEY", "k" * 32)
    monkeypatch.delenv("ERP_ADMIN_PASSWORD", raising=False)
    return db


def test_dev_keeps_default_admin_password(monkeypatch):
    monkeypatch.delenv("ERP_ADMIN_PASSWORD", raising=False)
    assert resolve_admin_password("dev") == DEFAULT_ADMIN_PASSWORD
    monkeypatch.setenv("ERP_ADMIN_PASSWORD", "Custom!2026x")
    assert resolve_admin_password("dev") == "Custom!2026x"


def test_prod_needs_admin_password_from_env(monkeypatch):
    monkeypatch.delenv("ERP_ADMIN_PASSWORD", raising=False)
    with pytest.raises(SystemExit) as e:
        resolve_admin_password("prod")
    assert "ERP_ADMIN_PASSWORD" in str(e.value)
    monkeypatch.setenv("ERP_ADMIN_PASSWORD", DEFAULT_ADMIN_PASSWORD)  # 저장소에 공개된 값은 거절
    with pytest.raises(SystemExit):
        resolve_admin_password("prod")
    monkeypatch.setenv("ERP_ADMIN_PASSWORD", "short1!")  # 로그인 정책(길이)에 어긋난다
    with pytest.raises(SystemExit) as e:
        resolve_admin_password("prod")
    assert "9자" in str(e.value)
    monkeypatch.setenv("ERP_ADMIN_PASSWORD", GOOD)
    assert resolve_admin_password("prod") == GOOD


def test_prod_reset_needs_confirmation_flag_and_stops_before_touching_db(prod_env, monkeypatch):
    monkeypatch.setenv("ERP_ADMIN_PASSWORD", GOOD)
    with pytest.raises(SystemExit) as e:
        cli.main(["reset"])
    assert "--yes-i-know" in str(e.value)
    assert not prod_env.exists()  # 아무것도 만들거나 지우지 않았다


def test_prod_reset_without_admin_password_stops_before_touching_db(prod_env):
    with pytest.raises(SystemExit) as e:
        cli.main(["reset", "--yes-i-know"])
    assert "ERP_ADMIN_PASSWORD" in str(e.value)
    assert not prod_env.exists()


def test_seed_marks_prod_admin_password_as_temporary():
    from erp.modules.sy.seed.s190_if_accounts_admin import admin_pw_type_name

    assert admin_pw_type_name("prod") == "임시암호" and admin_pw_type_name("dev") == "인증암호"
