"""메일 시스템 대역(mail-system)의 STARTTLS용 자체 서명 인증서를 `plant/ops/mail/certs/`에 만든다.

    uv run --directory plant/ops/collector python ../mail/make_cert.py [--force]

시연용이라 자체 서명이다. 메일 중계는 `smtp_tls_security_level = encrypt`(암호화 필수, 인증서 검증은 안 함)로 보내므로 이것으로 된다.
운영에서는 사내 인증기관이 발급한 인증서와 `verify` 수준으로 바꾼다. 개인 키 파일(`*.key`)은 저장소에 넣지 않는다(`.gitignore`).
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

OUT = Path(__file__).resolve().parent / "certs"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="이미 있어도 다시 만든다")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    crt, key = OUT / "mail-system.crt", OUT / "mail-system.key"
    if crt.exists() and key.exists() and not a.force:
        print("이미 있습니다. 다시 만들려면 --force")
        return 0
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mail-system")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("mail-system"), x509.DNSName("localhost")]), critical=False)
            .sign(k, hashes.SHA256()))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()))
    print(f"만들었습니다: {crt.name}, {key.name} (자체 서명, 825일)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
