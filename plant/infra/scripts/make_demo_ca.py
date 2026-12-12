"""시연용 사내 CA 만들기: 자체 서명 CA 인증서와 서버·클라이언트 인증서를 만든다.

쓰임
  - ca.pem            IAM Roles Anywhere 신뢰 앵커에 올리는 CA 인증서(공개 정보). terraform 변수 ca_certificate_pem_path
  - hub.pem/.key      허브 서버가 Roles Anywhere 에 서명할 때 쓰는 클라이언트 인증서(CN=plant-hub)
  - backup.pem/.key   백업 서버용(CN=plant-backup)
  - mail.pem/.key     메일 중계 STARTTLS 용 서버 인증서(시연)

주의
  - 시연 전용이다. 실제 사내 CA 와 Roles Anywhere 운영은 2차다(설계 03 10절).
  - 개인키(.key)와 CA 키는 저장소에 올리지 않는다. 출력 폴더 scripts/out/ 은 .gitignore 대상이다.
  - 표준 입력 실행(python -)을 쓰지 말고 파일로 실행한다:  uv run --with cryptography python make_demo_ca.py

사용:  python make_demo_ca.py [--out DIR] [--days 365] [--hub-cn plant-hub] [--backup-cn plant-backup]
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DEFAULT_OUT = Path(__file__).resolve().parent / "out"


def _name(cn: str) -> x509.Name:
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Plant Demo"),
            x509.NameAttribute(NameOID.COMMON_NAME, cn),
        ]
    )


def _new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _write_key(path: Path, key: rsa.RSAPrivateKey) -> None:
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    try:
        os.chmod(path, 0o600)  # Windows 에서는 효과가 제한적이다
    except OSError:
        pass


def _write_cert(path: Path, cert: x509.Certificate) -> None:
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def make_ca(days: int) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _new_key()
    now = dt.datetime.now(dt.timezone.utc)
    name = _name("Plant Demo Internal CA")
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=days * 2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def make_leaf(
    ca_key: rsa.RSAPrivateKey,
    ca_cert: x509.Certificate,
    cn: str,
    days: int,
    *,
    server: bool,
    dns_names: list[str] | None = None,
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = _new_key()
    now = dt.datetime.now(dt.timezone.utc)
    usage = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=server,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
    )
    if dns_names:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.DNSName(n) for n in dns_names]), critical=False
        )
    return key, builder.sign(ca_key, hashes.SHA256())


def main() -> None:
    ap = argparse.ArgumentParser(description="시연용 사내 CA와 인증서 만들기")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="출력 폴더(기본 scripts/out, .gitignore 대상)")
    ap.add_argument("--days", type=int, default=365, help="서버·클라이언트 인증서 유효 일수")
    ap.add_argument("--hub-cn", default="plant-hub")
    ap.add_argument("--backup-cn", default="plant-backup")
    ap.add_argument("--mail-host", default="mail-relay.plant.local")
    args = ap.parse_args()

    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    ca_key, ca_cert = make_ca(args.days)
    _write_key(out / "ca.key", ca_key)
    _write_cert(out / "ca.pem", ca_cert)

    for stem, cn, server, dns in [
        ("hub", args.hub_cn, False, None),
        ("backup", args.backup_cn, False, None),
        ("mail", args.mail_host, True, [args.mail_host]),
    ]:
        key, cert = make_leaf(ca_key, ca_cert, cn, args.days, server=server, dns_names=dns)
        _write_key(out / f"{stem}.key", key)
        _write_cert(out / f"{stem}.pem", cert)

    print(f"만들었다: {out}")
    for p in sorted(out.iterdir()):
        print(" ", p.name)
    print("ca.pem 만 terraform 에 넘긴다. *.key 는 서버에만 두고 저장소에 올리지 않는다.")


if __name__ == "__main__":
    main()
