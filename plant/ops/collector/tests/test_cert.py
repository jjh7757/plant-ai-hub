"""TLS 인증서 만료 점검: 파일·tls:// 두 꼴, 30일·7일·지남 경계, 읽기 실패 2회 연속, 설정 형식 오류."""

import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from plantcollect.checks import cert as certmod
from plantcollect.config import CertSpec, Config, ConfigError, parse_certs
from plantcollect.runner import Hooks, run_cycle, status_report

from .conftest import at

NOW = datetime(2027, 1, 18, 12, 0, tzinfo=timezone.utc)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)  # 시험마다 만들면 느리다


def make(days: float, cn: str = "서버.example", issuer_cn: str = "시험 CA", now: datetime = NOW) -> x509.Certificate:
    """`now`에서 `days`일 뒤에 끝나는 인증서(시각이 어긋나지 않게 끝을 고정한다)."""
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn)])
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(KEY.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=400))
            .not_valid_after(now + timedelta(days=days)).sign(KEY, hashes.SHA256()))


def pem(c: x509.Certificate) -> bytes:
    return c.public_bytes(serialization.Encoding.PEM)


def run(cfg: Config, **kw):
    return {r.check_id: r for r in certmod.check_certs(cfg, now=NOW, **kw)}


def test_파일_인증서의_남은_날수와_요약을_읽는다(tmp_path):
    f = tmp_path / "a.crt"
    f.write_bytes(pem(make(100, cn="mx.example", issuer_cn="가람 CA")))
    res = run(Config(certs=[CertSpec("mx", path=str(f))]))
    d = res["cert:mx:days"]
    assert d.level == "정상" and d.asset == "mx" and d.source == "서버점검"
    assert d.metrics == {"days_left": 100, "not_after": (NOW + timedelta(days=100)).astimezone(certmod.KST).strftime("%Y-%m-%d %H:%M"),
                         "issuer_cn": "가람 CA", "subject_cn": "mx.example"}
    assert res["cert:mx:read"].level == "정상" and not res["cert:mx:read"].failed


@pytest.mark.parametrize("days,level", [(31, "정상"), (30.5, "중"), (30, "중"), (8, "중"), (7.5, "상"), (7, "상"), (1, "상"), (0.2, "상"), (-0.5, "상"), (-3, "상")])
def test_경계는_30일_7일_지남(tmp_path, days, level):
    f = tmp_path / "a.crt"
    f.write_bytes(pem(make(days)))
    d = run(Config(certs=[CertSpec("x", path=str(f))]))["cert:x:days"]
    assert d.level == level
    if level != "정상":
        assert d.title and d.ok_title and "만료" in d.title


def test_지난_인증서는_며칠_전인지_적는다(tmp_path):
    f = tmp_path / "a.crt"
    f.write_bytes(pem(make(-3)))
    d = run(Config(certs=[CertSpec("x", path=str(f))]))["cert:x:days"]
    assert d.level == "상" and d.metrics["days_left"] == -3 and "만료됨" in d.title and "3일 전" in d.detail


def test_인증서_본문과_키는_싣지_않는다(tmp_path):
    f = tmp_path / "a.crt"
    f.write_bytes(pem(make(5)))
    d = run(Config(certs=[CertSpec("x", path=str(f))]))["cert:x:days"]
    blob = repr((d.metrics, d.detail, d.title))
    assert "BEGIN" not in blob and set(d.metrics) == {"days_left", "not_after", "issuer_cn", "subject_cn"}


def test_읽기_실패는_두_번_이어져야_중(tmp_path, cfg, state):
    cfg.certs = [CertSpec("gone", path=str(tmp_path / "없음.crt"))]
    hooks = Hooks(cert=certmod.check_certs)
    r1 = run_cycle(cfg, state, now=at(0), only={"cert"}, send=False, hooks=hooks)
    assert r1.new_events == []  # 한 번으로는 알리지 않는다
    r2 = run_cycle(cfg, state, now=at(1), only={"cert"}, send=False, hooks=hooks, force=True)
    ev = [e for e in r2.new_events if "cert:gone:read" in e["source_event_id"]]
    assert len(ev) == 1 and ev[0]["severity"] == "중" and ev[0]["asset"] == "gone"
    assert not [e for e in r2.new_events if ":days" in e["source_event_id"]]  # 읽지 못한 날수는 판정하지 않는다
    # 파일이 생기면 읽기 점검이 복구된다
    (tmp_path / "없음.crt").write_bytes(pem(make(100)))
    r3 = run_cycle(cfg, state, now=at(2), only={"cert"}, send=False, hooks=hooks, force=True)
    assert [(e["severity"], e["source_event_id"].split("|")[0]) for e in r3.new_events] == [("정보", "cert:gone:read")]


def test_PEM이_아니면_읽기_실패(tmp_path):
    f = tmp_path / "a.crt"
    f.write_text("인증서가 아님")
    res = run(Config(certs=[CertSpec("x", path=str(f))]))
    assert list(res) == ["cert:x:read"] and res["cert:x:read"].failed and res["cert:x:read"].fail_threshold == 2


def test_상태_보고와_주기와_켜기(tmp_path, cfg, state):
    f = tmp_path / "a.crt"
    f.write_bytes(pem(make(5)))
    from plantcollect.runner import INTERVALS, enabled, every
    assert INTERVALS["cert"] == 6 * 3600 and every(cfg, "cert") == 21600 and not enabled(cfg, "cert")
    cfg.certs = [CertSpec("x", path=str(f))]
    assert enabled(cfg, "cert")
    cfg.every_sec = 10
    assert every(cfg, "cert") == 10  # PLANTCOLLECT_EVERY_SEC는 모든 점검에 같다
    cfg.every_sec = None
    r = run_cycle(cfg, state, now=at(0), only={"cert"}, send=False, hooks=Hooks(cert=lambda c: certmod.check_certs(c, now=NOW)))
    assert r.ran == ["cert"] and [e["severity"] for e in r.new_events] == ["상"]
    assert r.new_events[0]["metrics"]["days_left"] == 5
    ids = {c["check_id"]: c for c in status_report(cfg, state, at(0))["checks"]}
    assert ids["cert:x:days"]["every_sec"] == 21600 and ids["cert:x:days"]["level"] == "상"
    # 설정에서 지우면 지금 상태에서도 빠진다
    cfg.certs = [CertSpec("y", path=str(f))]
    run_cycle(cfg, state, now=at(400), only={"cert"}, send=False, hooks=Hooks(cert=lambda c: certmod.check_certs(c, now=NOW)), force=True)
    assert not [k for k in status_report(cfg, state, at(400))["checks"] if k["check_id"].startswith("cert:x:")]


def tls_server(c: x509.Certificate, tmp_path: Path):
    """자체 서명 인증서를 내미는 TLS 서버 하나(받은 SNI를 `seen`에 적는다)."""
    certf, keyf = tmp_path / "s.crt", tmp_path / "s.key"
    certf.write_bytes(pem(c))
    keyf.write_bytes(KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certf, keyf)
    seen: list[str | None] = []
    ctx.sni_callback = lambda sock, name, c_: seen.append(name)
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    srv.settimeout(5)

    def serve():
        try:
            while True:
                conn, _ = srv.accept()
                try:
                    with ctx.wrap_socket(conn, server_side=True) as t:
                        t.recv(1)
                except (OSError, ssl.SSLError):
                    pass
        except OSError:
            return

    threading.Thread(target=serve, daemon=True).start()
    return srv, srv.getsockname()[1], seen


def test_tls_대상은_접속해서_상대_인증서를_받는다(tmp_path):
    srv, port, seen = tls_server(make(20, cn="remote.example"), tmp_path)
    try:
        cfg = Config(certs=parse_certs(f"remote=tls://127.0.0.1:{port}@gw.example.com"))
        d = run(cfg)["cert:remote:days"]
        assert d.level == "중" and d.metrics["days_left"] == 20 and d.metrics["subject_cn"] == "remote.example"
        assert seen == ["gw.example.com"]  # @뒤 이름을 SNI로 쓴다
    finally:
        srv.close()


def test_tls_접속이_안_되면_읽기_실패():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()  # 닫은 포트
    res = run(Config(certs=parse_certs(f"x=tls://127.0.0.1:{port}")))
    assert list(res) == ["cert:x:read"] and res["cert:x:read"].failed and "접속하지 못했습니다" in res["cert:x:read"].detail


def test_설정_파싱():
    c = parse_certs("remote=/certs/remote.crt, mx=C:\\certs\\mx.crt,web=tls://caddy:443@plant.example.com,db=tls://10.0.0.5:1433")
    assert [(x.name, x.path, x.host, x.port, x.sni) for x in c] == [
        ("remote", "/certs/remote.crt", "", 0, ""), ("mx", "C:\\certs\\mx.crt", "", 0, ""),
        ("web", "", "caddy", 443, "plant.example.com"), ("db", "", "10.0.0.5", 1433, "")]
    assert [x.target for x in c][2:] == ["tls://caddy:443@plant.example.com", "tls://10.0.0.5:1433"]
    assert parse_certs("") == [] and parse_certs(" , ") == []
    assert Config.from_env({"PLANTCOLLECT_CERTS": "a=/x.crt"}).certs == [CertSpec("a", path="/x.crt")]
    assert Config.from_env({}).certs == []


@pytest.mark.parametrize("text", ["깨짐", "a=", "=/x.crt", "a b=/x.crt", "a=tls://호스트", "a=tls://h:abc", "a=tls://h:0", "a=tls://h:70000",
                                  "a=https://h/x.crt", "a=/x.crt,a=/y.crt", "a=tls://h:443@"])
def test_형식이_틀리면_시작_때_멈춘다(text):
    with pytest.raises(ConfigError):
        Config.from_env({"PLANTCOLLECT_CERTS": text})
