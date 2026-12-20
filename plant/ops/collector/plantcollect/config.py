"""설정: 환경 변수(접두 `PLANTCOLLECT_`). 비밀값(암호화 키, SQL 비밀번호)은 환경 변수로만 받고 로그·화면에 내지 않는다.

| 환경 변수 | 기본값 | 뜻 |
|---|---|---|
| `PLANTCOLLECT_HUB_URL` | `http://127.0.0.1:8500` | 허브 주소(IF-AI-22는 `/if/v1/hub/ops/alerts`) |
| `PLANTCOLLECT_ACCOUNT` | `ops-to-hub` | 연동 계정 |
| `PLANTCOLLECT_ENC_KEY` | (필수) | 허브가 준 인증키(서명 키)를 디스크에 암호화해 두는 Fernet 키. DB가 아니라 이 환경 변수에만 둔다 |
| `PLANTCOLLECT_DATA_DIR` | `./data` | 상태 파일·암호화한 키. 저장소에서 무시된다 |
| `PLANTCOLLECT_SERVICES` | 다섯 시스템 | `이름=주소,…`. 에이전트(9510·9520)가 생기면 여기에 더한다 |
| `PLANTCOLLECT_EVERY_SEC` | (없음) | 모든 점검의 주기(초, 5 이상). 없으면 점검마다 정해진 주기(서비스·서버 5분, 디스크·SQL Server 1시간, 나머지·메일 왕복 15분, 인증서 6시간). 30보다 짧으면 수집기가 도는 간격도 같이 짧아진다. 5분보다 짧으면 메일·방화벽·메일 인증·원격 접속 점검은 읽은 자리와 상관없이 늘 최근 5분을 본다(한 창에 담겨야 판정되는 일이 주기 때문에 놓치지 않게. 이때 요약의 건수는 세지 않는다) |
| `PLANTCOLLECT_MAIL_SMTP` | `127.0.0.1:2525` | 메일 중계의 SMTP 응답 확인(EHLO) 주소. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_DISKS` | `작업볼륨=.` | `라벨=경로,…` 여유율을 볼 경로 |
| `PLANTCOLLECT_HOSTS` | (빈 값) | `이름=http://서버:9100/metrics,…` CPU·메모리를 읽을 exporter(Linux node_exporter, Windows windows_exporter 9182). 빈 값이면 건너뜀 |
| `PLANTCOLLECT_MSSQL_HOST`·`_PORT`·`_USER`·`_PASSWORD` | `127.0.0.1`·`1433`·`monitor_op`·(필수) | SQL Server 점검 로그인. 호스트가 비면 SQL 점검을 건너뜀 |
| `PLANTCOLLECT_MAIL_CONTAINER` | `plant-mail-relay` | 중계 기록을 `docker logs`·`docker exec postqueue`로 읽을 컨테이너. 빈 값이면 메일 점검을 건너뜀 |
| `PLANTCOLLECT_FW_CONTAINER` | (빈 값) | 방화벽 차단 기록(`/var/log/fw/drops.log`·`spoof.log`)을 읽을 컨테이너. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_FW_EXTERNAL` | (빈 값) | 회사 밖 대역(`10.90.90.0/24,…`). 여기서 온 탐색은 사내보다 낮게 본다 |
| `PLANTCOLLECT_FW_HOSTS` | (빈 값) | `주소=이름,…` 경보에 이름을 같이 적는다 |
| `PLANTCOLLECT_MAILAUTH_CONTAINER`·`_MAILAUTH_OWN` | (빈 값) | 수신 메일 검사기(rspamd) 컨테이너, 우리 발신 서버 주소들. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_REMOTE_CONTAINER`·`_REMOTE_DB_CONTAINER` | (빈 값) | 원격 접속 게이트웨이(Guacamole)와 그 DB 컨테이너. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_CERTS` | (빈 값) | `이름=대상,…` 만료를 볼 TLS 인증서. 대상은 PEM 파일 경로, 또는 `tls://주소:포트`(`@SNI이름`을 붙일 수 있다. 검증 없이 상대가 내민 인증서를 받는다). 남은 날수 30일 이하 중, 7일 이하·지남 상(6시간마다). 형식이 틀리면 시작 때 멈춘다. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_HOST_SERVICES` | (빈 값) | `서버이름=서비스\\|서비스,…`(AI 25 3절). `PLANTCOLLECT_HOSTS`에 있는 Windows 서버(windows_exporter)의 서비스 실행 상태를 같은 응답에서 읽는다. 예 `dc01=NTDS\\|DNS\\|Kdc\\|Netlogon\\|W32Time`. 멈추면 상(2회 연속), 지표에 없으면 중, Linux 서버에 걸면 중 한 건. 서버 이름이 `PLANTCOLLECT_HOSTS`에 없거나 형식이 틀리면 시작할 때 멈춘다 |
| `PLANTCOLLECT_MAIL_PROBE` | (빈 값) | `smtp=주소:포트,to=받는주소,api=메일함 API 주소`(AI 25 2.4절). 시험 메일을 보내고(기본 15분마다) 다음 주기들에서 메일함(mailpit)에 60초 안에 닿는지 찾아 닿은 메일은 지운다. 기다리며 주기를 붙잡지 않는다. 못 닿으면 상(2회 연속), 보내기 실패도 상(2회 연속). 형식이 틀리면 시작할 때 멈춘다. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_MAIL_PROBE_EVERY_SEC` | `900` | 시험 메일을 보내는 간격(초, 60 이상). `PLANTCOLLECT_EVERY_SEC`와 따로다: 그 값이 짧아도 시험 메일은 이 간격으로만 나가고, 찾기만 `EVERY_SEC`(없으면 30초) 주기로 한다 |
| `PLANTCOLLECT_DLP_CONTAINER` | (빈 값) | 자료 유출 방지 검사기(`plant/netlab/dlp`) 컨테이너. 표준 출력의 판정 JSON 줄(AI 07 3절)로 반출 경보와 기록(`반출`)을 만든다. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_REC_CONTAINERS` | (빈 값) | `이름=컨테이너,…` 기록(IF-AI-25)을 보낼 컨테이너. 이름은 `서버` 또는 `서버/서비스`. 로그(`docker logs`)·시작·중지·프로그램 목록(`docker top`)을 모은다 |
| `PLANTCOLLECT_REC_FILES` | (빈 값) | `서버/서비스=경로,…` 컨테이너가 아닌 프로그램의 로그 파일(시험 환경의 ERP 등). 읽은 위치를 상태에 두고 처음엔 끝 64KB만 읽는다 |
| `PLANTCOLLECT_REC_CONFIGS` | (빈 값) | `서버/이름=경로,…` 바뀐 줄을 기록으로 보낼 설정 파일. 비밀값이 든 파일은 넣지 않는다(상태 파일에 줄이 남는다) |
| `PLANTCOLLECT_MSSQL_SKIP` | (빈 값) | 점검과 용량 기록에서 뺄 DB(쉼표). 시연 서버의 실습용 DB처럼 일부러 채워 둔 것 |
| `PLANTCOLLECT_FOLDERS` | (빈 값) | `이름=디스크라벨:경로\\|패턴\\|보관일`(여러 개면 `;`) 용량 기록(`용량`/`folder`)으로 크기를 볼 폴더. 바로 아래 일반 파일만 본다. 형식이 틀리면 시작할 때 멈춘다. SQL Server 로그인(`MSSQL_HOST`·`MSSQL_PASSWORD`)이 있으면 DB 로그 용량 기록(`db-log`·`db-tran`)도 같이 보낸다 |
| `PLANTCOLLECT_GRAPH_LAB` | (빈 값) | 시스템 그래프(AI 50-AI/10)의 원본 `lab.toml` 파일. `graph build`가 읽는다 |
| `PLANTCOLLECT_GRAPH_EXTRA` | (빈 값) | 보충 정의 `sysgraph.toml`. 줄마다 근거 파일의 해시가 맞아야 한다 |
| `PLANTCOLLECT_GRAPH_ACCOUNTS` | (빈 값) | 연동 계정 목록 파이썬 파일들(쉼표로 구분). 실행하지 않고 상수만 읽는다 |
| `PLANTCOLLECT_BUSINESS_HOURS` | `7-20` | 업무 시간(평일). 밖의 원격 접속을 하로 알린다 |
| `PLANTCOLLECT_SUMMARY_AT` | `07:00` | 매일 요약을 보내는 시각(한국 표준시) |
| `PLANTCOLLECT_FIRST_BACK_SEC` | `900` | 읽은 자리(커서)가 없을 때 처음 읽는 폭(초). 기본은 15분. 사고마다 허브를 새로 띄우는 시험(`live_steps.py --isolate`)만 `1`로 줘서 앞 사고의 기록이 들어오지 않게 한다 |
| `PLANTCOLLECT_IGNORE_BEFORE` | (없음) | ISO 시각. 이 시각 전의 줄·기록은 모든 점검이 보지 않는다(읽는 창의 시작을 이 시각 이후로 민다). 기본 꺼짐. DLP는 늘 최근 1시간을 읽어 앞 사고의 판정이 섞이므로, 사고마다 허브를 새로 띄우는 시험(`live_steps.py --isolate`)이 시작 시각으로 준다 |
| `PLANTCOLLECT_DEMO_TODAY` | (없음) | 시연 날짜(`YYYY-MM-DD`, 또는 `시연날짜@실제기준일`=`2026-12-19@2026-12-16`이면 실제 하루마다 하루씩 넘어간다). 보내는 사건의 시각·요약 날짜만 이 날로 옮긴다(시각은 실제대로). 점검 주기·메일 중계 읽기 창은 실제 시계를 쓴다(중계 기록이 실제 시각이라서) |
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

DEFAULT_SERVICES = ("erp=http://127.0.0.1:8100/api/v1/health,pms=http://127.0.0.1:8200/api/v1/pms/health,"
                    "mes=http://127.0.0.1:8300/api/v1/health,gw=http://127.0.0.1:8400/api/v1/health,"
                    "hub=http://127.0.0.1:8500/api/v1/health")
LABELS = {"erp": "ERP", "pms": "PMS", "mes": "MES", "gw": "그룹웨어", "hub": "AI 허브", "mail-relay": "메일 중계",
          "ops-morning": "아침 점검 에이전트", "helpdesk": "헬프데스크 에이전트", "incident": "경보 조사 에이전트"}


def _pairs(text: str) -> list[tuple[str, str]]:
    out = []
    for part in text.split(","):
        part = part.strip()
        if part and "=" in part:
            k, _, v = part.partition("=")
            out.append((k.strip(), v.strip()))
    return out


def _demo(text: str) -> date | timedelta | None:
    """`PLANTCOLLECT_DEMO_TODAY`: `2026-12-19`는 날짜, `2026-12-19@2026-12-16`은 고정 옮김 폭(공용 시계와 같은 규칙)."""
    if not text:
        return None
    if "@" in text:
        from plant_common import clock

        return clock.demo_offset(text, date.today())
    return date.fromisoformat(text)


def _when(text: str) -> datetime | None:
    """ISO 시각(시간대가 없으면 한국 표준시). 빈 값이면 None."""
    text = text.strip()
    if not text:
        return None
    try:
        t = datetime.fromisoformat(text)
    except ValueError as e:
        raise ConfigError(f"PLANTCOLLECT_IGNORE_BEFORE는 ISO 시각이어야 합니다: '{text}'") from e
    return t if t.tzinfo else t.replace(tzinfo=timezone(timedelta(hours=9)))


class ConfigError(ValueError):
    """설정이 틀렸다. 시작할 때 이 글을 보이고 멈춘다."""


_WORD = re.compile(r"[\w가-힣.:/@\-]{1,100}")  # 허브의 글 칸 규칙(host)


@dataclass(frozen=True)
class FolderSpec:
    name: str
    label: str  # 디스크 라벨(경보의 asset과 같은 이름이 host가 된다)
    path: str
    pattern: str
    keep_days: int


def parse_folders(text: str) -> list[FolderSpec]:
    """`이름=디스크라벨:경로|패턴|보관일`을 `;`로 이은 글."""
    usage = "PLANTCOLLECT_FOLDERS는 `이름=디스크라벨:경로|패턴|보관일`(여러 개면 `;`) 형식이어야 합니다"
    out: list[FolderSpec] = []
    for part in (x.strip() for x in text.split(";")):
        if not part:
            continue
        name, eq, rest = part.partition("=")
        bits = rest.rsplit("|", 2)
        label, colon, path = bits[0].partition(":")
        if not (eq and colon and len(bits) == 3):
            raise ConfigError(f"{usage}: '{part}'")
        name, label, path, pattern, days = name.strip(), label.strip(), path.strip(), bits[1].strip(), bits[2].strip()
        if not (name and label and path and pattern):
            raise ConfigError(f"{usage}: '{part}'(빈 칸이 있습니다)")
        if not _WORD.fullmatch(label) or not _WORD.fullmatch(name):
            raise ConfigError(f"이름과 디스크라벨에는 글자·숫자와 . : / @ - 만 쓸 수 있습니다: '{part}'")
        if len(label) == 1 and label.isalpha() and path[:1] in "\\/":
            raise ConfigError(f"디스크라벨이 빠진 것 같습니다(드라이브 글자가 라벨로 읽힙니다): '{part}'")
        if not days.isdigit() or int(days) < 1:
            raise ConfigError(f"보관일은 1 이상의 정수여야 합니다: '{part}'")
        if any(f.name == name for f in out):
            raise ConfigError(f"폴더 이름이 겹칩니다: '{name}'")
        out.append(FolderSpec(name, label, path, pattern, int(days)))
    return out


@dataclass(frozen=True)
class CertSpec:
    name: str
    path: str = ""  # PEM 파일 경로. 비었으면 tls:// 대상이다
    host: str = ""
    port: int = 0
    sni: str = ""  # 비었으면 host

    @property
    def target(self) -> str:
        return self.path or f"tls://{self.host}:{self.port}" + (f"@{self.sni}" if self.sni else "")


_CERT_NAME = re.compile(r"[\w가-힣.\-]{1,60}")
_CERT_TLS = re.compile(r"tls://(?P<host>[A-Za-z0-9_.\-]+):(?P<port>\d{1,5})(?:@(?P<sni>[A-Za-z0-9_.\-]+))?")


def parse_certs(text: str) -> list[CertSpec]:
    """`이름=대상`을 쉼표로 이은 글. 대상은 PEM 파일 경로 또는 `tls://주소:포트[@SNI]`."""
    usage = "PLANTCOLLECT_CERTS는 `이름=PEM 파일 경로` 또는 `이름=tls://주소:포트[@SNI]`(여러 개면 `,`) 형식이어야 합니다"
    out: list[CertSpec] = []
    for part in (x.strip() for x in text.split(",")):
        if not part:
            continue
        name, eq, target = part.partition("=")
        name, target = name.strip(), target.strip()
        if not (eq and name and target):
            raise ConfigError(f"{usage}: '{part}'")
        if not _CERT_NAME.fullmatch(name):
            raise ConfigError(f"인증서 이름에는 글자·숫자와 . - 만 쓸 수 있습니다(60자까지): '{part}'")
        if any(c.name == name for c in out):
            raise ConfigError(f"인증서 이름이 겹칩니다: '{name}'")
        if target.startswith("tls://"):
            m = _CERT_TLS.fullmatch(target)
            if not m or not 1 <= int(m["port"]) <= 65535:
                raise ConfigError(f"{usage}: '{part}'(tls:// 대상은 주소:포트여야 합니다)")
            out.append(CertSpec(name, host=m["host"], port=int(m["port"]), sni=m["sni"] or ""))
        elif "://" in target:
            raise ConfigError(f"{usage}: '{part}'(tls:// 말고 다른 방식은 쓸 수 없습니다)")
        else:
            out.append(CertSpec(name, path=target))
    return out


_SVC_NAME = re.compile(r"[A-Za-z0-9_.\-]{1,80}")
_HOST_NAME = re.compile(r"[\w가-힣.:/@\-]{1,100}")


def parse_host_services(text: str) -> dict[str, list[str]]:
    """`서버=서비스|서비스`를 쉼표로 이은 글 → {서버: [서비스, …]}."""
    usage = "PLANTCOLLECT_HOST_SERVICES는 `서버이름=서비스|서비스`(여러 서버면 `,`) 형식이어야 합니다"
    out: dict[str, list[str]] = {}
    for part in (x.strip() for x in text.split(",")):
        if not part:
            continue
        name, eq, rest = part.partition("=")
        name = name.strip()
        svcs = [x.strip() for x in rest.split("|")]
        if not (eq and name) or not all(svcs):
            raise ConfigError(f"{usage}: '{part}'")
        if not _HOST_NAME.fullmatch(name):
            raise ConfigError(f"서버 이름에는 글자·숫자와 . : / @ - 만 쓸 수 있습니다: '{part}'")
        if name in out:
            raise ConfigError(f"서버 이름이 겹칩니다: '{name}'")
        for s in svcs:
            if not _SVC_NAME.fullmatch(s):
                raise ConfigError(f"서비스 이름에는 글자·숫자와 . _ - 만 쓸 수 있습니다: '{part}'")
        if len({s.lower() for s in svcs}) != len(svcs):
            raise ConfigError(f"서비스 이름이 겹칩니다: '{part}'")
        out[name] = svcs
    return out


@dataclass(frozen=True)
class MailProbeSpec:
    smtp_host: str
    smtp_port: int
    to: str  # 경보·상태에 싣지 않는다
    api: str  # 메일함(mailpit) API 주소. 끝의 /는 뗀다


_PROBE_HOST = re.compile(r"[A-Za-z0-9_.\-]{1,100}")
_PROBE_TO = re.compile(r"[^@\s,<>]{1,64}@[A-Za-z0-9_.\-]{1,100}")
_PROBE_API = re.compile(r"https?://[A-Za-z0-9_.\-]+(?::\d{1,5})?(?:/[^\s]*)?")


def parse_mail_probe(text: str) -> MailProbeSpec | None:
    """`smtp=주소:포트,to=받는주소,api=메일함 API 주소`. 빈 글이면 None(꺼짐)."""
    text = text.strip()
    if not text:
        return None
    usage = "PLANTCOLLECT_MAIL_PROBE는 `smtp=주소:포트,to=받는주소,api=http://메일함:8025` 형식이어야 합니다"
    kv: dict[str, str] = {}
    for k, v in _pairs(text):
        if k not in ("smtp", "to", "api") or k in kv or not v:
            raise ConfigError(f"{usage}: '{k}={v}'")
        kv[k] = v
    if set(kv) != {"smtp", "to", "api"}:
        raise ConfigError(f"{usage}(smtp·to·api 셋이 모두 있어야 합니다)")
    host, colon, port = kv["smtp"].rpartition(":")
    if not (colon and _PROBE_HOST.fullmatch(host) and port.isdigit() and 1 <= int(port) <= 65535):
        raise ConfigError(f"{usage}: smtp는 주소:포트여야 합니다('{kv['smtp']}')")
    if not _PROBE_TO.fullmatch(kv["to"]):
        raise ConfigError(f"{usage}: to는 메일 주소 하나여야 합니다")
    if not _PROBE_API.fullmatch(kv["api"]):
        raise ConfigError(f"{usage}: api는 http:// 또는 https:// 주소여야 합니다('{kv['api']}')")
    return MailProbeSpec(host, int(port), kv["to"], kv["api"].rstrip("/"))


@dataclass
class Config:
    hub_url: str = "http://127.0.0.1:8500"
    account: str = "ops-to-hub"
    enc_key: str = ""
    data_dir: Path = Path("data")
    services: list[tuple[str, str]] = field(default_factory=lambda: _pairs(DEFAULT_SERVICES))
    every_sec: int | None = None  # 모든 점검의 주기. 없으면 점검마다 정해진 주기
    mail_smtp: str = "127.0.0.1:2525"
    disks: list[tuple[str, str]] = field(default_factory=lambda: [("작업볼륨", ".")])
    hosts: list[tuple[str, str]] = field(default_factory=list)
    mssql_host: str = "127.0.0.1"
    mssql_port: int = 1433
    mssql_user: str = "monitor_op"
    mssql_password: str = ""
    mssql_skip: tuple[str, ...] = ()  # 점검하지도 기록하지도 않을 DB
    mail_container: str = "plant-mail-relay"
    fw_container: str = ""
    fw_external: list[str] = field(default_factory=list)
    fw_hosts: list[tuple[str, str]] = field(default_factory=list)
    mailauth_container: str = ""
    mailauth_own: list[str] = field(default_factory=list)
    remote_container: str = ""
    remote_db_container: str = ""
    dlp_container: str = ""
    certs: list[CertSpec] = field(default_factory=list)
    host_services: dict[str, list[str]] = field(default_factory=dict)  # 서버 → 서비스 이름들(Windows 서버의 서비스 실행 상태)
    mail_probe: MailProbeSpec | None = None
    mail_probe_every_sec: int = 900  # 시험 메일 보내기 간격(60 이상)
    rec_containers: list[tuple[str, str]] = field(default_factory=list)
    rec_files: list[tuple[str, str]] = field(default_factory=list)
    rec_configs: list[tuple[str, str]] = field(default_factory=list)
    folders: list[FolderSpec] = field(default_factory=list)
    graph_lab: str = ""
    graph_extra: str = ""
    graph_accounts: list[str] = field(default_factory=list)
    business_hours: tuple[int, int] = (7, 20)
    summary_at: time = time(7, 0)
    demo_today: date | timedelta | None = None  # 날짜, 또는 `시연날짜@실제기준일` 꼴이면 고정 옮김 폭
    ignore_before: datetime | None = None  # 이 시각 전 줄·기록은 모든 점검이 보지 않는다(기본 없음. 격리 시험이 앞 사고 흔적을 DLP의 1시간 창에서도 빼려고 쓴다, AI 12 E4)
    first_back_sec: int = 900  # 커서가 없을 때 처음 읽는 폭(초). 기본 15분. 사고마다 허브를 새로 띄우는 시험이 "지금부터"로 두려고 1로 준다(AI 12 E4)

    @property
    def state_path(self) -> Path:
        return self.data_dir / "state.json"

    @property
    def key_path(self) -> Path:
        return self.data_dir / "ifkeys" / f"{self.account}.json"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        e = os.environ if env is None else env
        g = lambda k, d="": e.get("PLANTCOLLECT_" + k, d)  # noqa: E731
        hh, _, mm = g("SUMMARY_AT", "07:00").partition(":")
        demo = g("DEMO_TODAY").strip()
        items = lambda k: [x.strip() for x in g(k).split(",") if x.strip()]  # noqa: E731
        start, _, end = g("BUSINESS_HOURS", "7-20").partition("-")
        pe = g("MAIL_PROBE_EVERY_SEC", "900").strip() or "900"
        if not pe.isdigit() or int(pe) < 60:
            raise ConfigError(f"PLANTCOLLECT_MAIL_PROBE_EVERY_SEC는 60 이상의 정수여야 합니다: '{pe}'")
        probe_every = int(pe)
        hosts = _pairs(g("HOSTS"))
        host_services = parse_host_services(g("HOST_SERVICES"))
        for name in host_services:
            if name not in dict(hosts):
                raise ConfigError(f"PLANTCOLLECT_HOST_SERVICES의 서버가 PLANTCOLLECT_HOSTS에 없습니다: '{name}'")
        return cls(
            hub_url=g("HUB_URL", "http://127.0.0.1:8500").rstrip("/"), account=g("ACCOUNT", "ops-to-hub"),
            enc_key=g("ENC_KEY"), data_dir=Path(g("DATA_DIR", "data")),
            services=_pairs(g("SERVICES", DEFAULT_SERVICES)), every_sec=max(5, int(g("EVERY_SEC"))) if g("EVERY_SEC").strip() else None, mail_smtp=g("MAIL_SMTP", "127.0.0.1:2525"),
            disks=_pairs(g("DISKS", "작업볼륨=.")) or [], hosts=hosts, mssql_host=g("MSSQL_HOST", "127.0.0.1"),
            mssql_port=int(g("MSSQL_PORT", "1433")), mssql_user=g("MSSQL_USER", "monitor_op"),
            mssql_password=g("MSSQL_PASSWORD"), mssql_skip=tuple(x.strip() for x in g("MSSQL_SKIP").split(",") if x.strip()), mail_container=g("MAIL_CONTAINER", "plant-mail-relay"),
            fw_container=g("FW_CONTAINER"), fw_external=items("FW_EXTERNAL"), fw_hosts=_pairs(g("FW_HOSTS")),
            mailauth_container=g("MAILAUTH_CONTAINER"), mailauth_own=items("MAILAUTH_OWN"),
            remote_container=g("REMOTE_CONTAINER"), remote_db_container=g("REMOTE_DB_CONTAINER"), dlp_container=g("DLP_CONTAINER"),
            rec_containers=_pairs(g("REC_CONTAINERS")), rec_files=_pairs(g("REC_FILES")), rec_configs=_pairs(g("REC_CONFIGS")), folders=parse_folders(g("FOLDERS")), certs=parse_certs(g("CERTS")),
            host_services=host_services, mail_probe=parse_mail_probe(g("MAIL_PROBE")), mail_probe_every_sec=probe_every,
            graph_lab=g("GRAPH_LAB").strip(), graph_extra=g("GRAPH_EXTRA").strip(), graph_accounts=items("GRAPH_ACCOUNTS"),
            business_hours=(int(start), int(end)),
            summary_at=time(int(hh), int(mm or 0)), demo_today=_demo(demo),
            first_back_sec=max(1, int(g("FIRST_BACK_SEC", "900") or 900)), ignore_before=_when(g("IGNORE_BEFORE")))
