"""TLS 인증서 만료(6시간). 설정 `PLANTCOLLECT_CERTS`의 인증서마다 남은 날수를 본다(AI 24 3절).

대상은 둘 중 하나다.
- PEM 파일 경로: 파일의 첫 인증서를 읽는다.
- `tls://주소:포트[@SNI]`: 접속해 상대가 내민 인증서를 받는다. 검증은 하지 않는다(자체 서명도 날짜는 봐야 한다).

판정(점검 ID `cert:<이름>:days`)
- 남은 날수 7일 이하이거나 이미 지났으면 상, 30일 이하면 중, 그 밖은 정상
- 읽지 못하면 2회 연속에 중(`cert:<이름>:read`). 읽기 점검은 읽으면 정상으로 돌아가며, 읽지 못한 주기에는 날수 판정을 하지 않는다

날짜만 본다. 인증서 사슬·폐기 여부·이름 일치는 보지 않는다. metrics에는 남은 날수·만료 시각·발급자와 주체의 CN만 싣고 인증서 본문은 싣지 않는다.
"""

from __future__ import annotations

import math
import socket
import ssl
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.x509.oid import NameOID

from ..config import CertSpec, Config
from ..model import KST, SRC_SERVER, CheckResult

CERT_HIGH_DAYS = 7
CERT_MID_DAYS = 30
TIMEOUT = 5.0
MAX_FILE = 1_000_000


class CertError(Exception):
    """인증서를 읽지 못했다(파일 없음·접속 불가·인증서가 아님)."""


def _cn(name: x509.Name) -> str:
    attrs = name.get_attributes_for_oid(NameOID.COMMON_NAME)
    return str(attrs[0].value) if attrs else ""


def load(spec: CertSpec) -> x509.Certificate:
    if spec.path:
        try:
            p = Path(spec.path)
            if p.stat().st_size > MAX_FILE:
                raise CertError("파일이 너무 큽니다")
            return x509.load_pem_x509_certificate(p.read_bytes())
        except CertError:
            raise
        except OSError as e:
            raise CertError(f"파일을 읽지 못했습니다: {type(e).__name__}") from e
        except ValueError as e:
            raise CertError("PEM 인증서가 아닙니다") from e
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((spec.host, spec.port), timeout=TIMEOUT) as sock:
            with ctx.wrap_socket(sock, server_hostname=spec.sni or spec.host) as tls:
                der = tls.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError) as e:
        raise CertError(f"{spec.host}:{spec.port}에 접속하지 못했습니다: {type(e).__name__}") from e
    if not der:
        raise CertError("상대가 인증서를 내밀지 않았습니다")
    try:
        return x509.load_der_x509_certificate(der)
    except ValueError as e:
        raise CertError("받은 인증서를 읽지 못했습니다") from e


def judge(spec: CertSpec, cert: x509.Certificate, now: datetime) -> CheckResult:
    end = cert.not_valid_after_utc
    days = math.floor((end - now.astimezone(timezone.utc)).total_seconds() / 86400)
    level = "상" if days <= CERT_HIGH_DAYS else "중" if days <= CERT_MID_DAYS else "정상"
    when = end.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    state = f"{-days}일 전에 만료됨" if days < 0 else f"{days}일 남음"
    return CheckResult(
        check_id=f"cert:{spec.name}:days", source=SRC_SERVER, category="인증서 만료", level=level, asset=spec.name,
        title=f"인증서 {spec.name} 만료 임박: {state}(만료 {when})" if days >= 0 else f"인증서 {spec.name} 만료됨(만료 {when})",
        ok_title=f"인증서 {spec.name} 유효 기간", detail=f"{spec.target}: {state}, 만료 {when} KST",
        metrics={"days_left": days, "not_after": when, "issuer_cn": _cn(cert.issuer), "subject_cn": _cn(cert.subject)})


def check_certs(cfg: Config, *, now: datetime | None = None, loader: Callable[[CertSpec], x509.Certificate] = load) -> list[CheckResult]:
    now = now or datetime.now(timezone.utc)
    out: list[CheckResult] = []
    for spec in cfg.certs:
        read = CheckResult(check_id=f"cert:{spec.name}:read", source=SRC_SERVER, category="인증서 읽기", level="정상", asset=spec.name,
                           title=f"인증서 {spec.name} 읽기 실패(2회 연속)", ok_title=f"인증서 {spec.name} 읽기")
        try:
            cert = loader(spec)
        except CertError as e:
            read.level, read.failed, read.fail_threshold = "중", True, 2
            read.detail = f"{spec.target}: {e}"
            out.append(read)
            continue
        out += [judge(spec, cert, now), read]
    return out
