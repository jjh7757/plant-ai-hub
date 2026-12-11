"""SMTP 메일러(사내 메일 중계로 보내기)와 환경 변수 선택."""
import smtplib

from plant_common import mail


class _FakeSMTP:
    sent: list = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.tls = host, port, False

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        self.tls = True

    def send_message(self, msg):
        _FakeSMTP.sent.append((self.host, self.port, self.tls, msg["To"], msg["Subject"], msg.get_content()))


def test_mailer_from_env_defaults_to_log(monkeypatch, tmp_path):
    monkeypatch.delenv("XX_SMTP_HOST", raising=False)
    m = mail.mailer_from_env("XX", str(tmp_path / "m.log"))
    assert isinstance(m, mail.LogMailer)


def test_smtp_mailer_sends_through_relay(monkeypatch, caplog):
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    _FakeSMTP.sent.clear()
    monkeypatch.setenv("XX_SMTP_HOST", "relay.local")
    monkeypatch.setenv("XX_SMTP_PORT", "2525")
    monkeypatch.setenv("XX_SMTP_STARTTLS", "1")
    m = mail.mailer_from_env("XX")
    assert isinstance(m, mail.SmtpMailer)
    with caplog.at_level("INFO", logger="plant.mail"):
        m.send(mail.Mail("kim.doyun@example.com", "인증번호", "인증번호 123456"))
    assert _FakeSMTP.sent == [("relay.local", 2525, True, "kim.doyun@example.com", "인증번호", "인증번호 123456\n")]
    # 로그에는 본문(인증번호)과 메일 주소 원문이 없다
    assert "123456" not in caplog.text and "kim.doyun@" not in caplog.text
