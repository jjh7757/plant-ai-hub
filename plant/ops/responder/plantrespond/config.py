"""설정은 환경 변수로만 받는다.

| 이름 | 기본 | 뜻 |
|---|---|---|
| `PLANTRESPOND_FW` | (없음) | 방화벽. `docker:<컨테이너>`면 그 컨테이너의 nft, `local`이면 이 서버의 nft. 없으면 방화벽 조치를 할 수 없다고 알린다 |
| `PLANTRESPOND_REMOTE_DB` | (없음) | 원격 접속 게이트웨이(Guacamole)의 DB. 컨테이너 이름, 또는 이 서버의 psql이 쓸 유닉스 소켓 폴더 `socket:<절대 경로>`. 없으면 계정 잠금을 할 수 없다고 알린다 |
| `PLANTRESPOND_PROTECT` | (없음) | 막거나 분리하지 않을 주소·대역(쉼표). 방화벽 자신, DNS, 허브처럼 막으면 복구할 길까지 끊기는 것 |
| `PLANTRESPOND_SERVICES` | (없음) | 다시 시작할 수 있는 서비스(쉼표). `erp=<컨테이너>@<상태 주소>`. 여기 적은 것만 된다 |
| `PLANTRESPOND_RESTART_CMD` | `["docker","restart","-t","10"]` | 다시 시작하는 명령의 앞부분. JSON 목록. 뒤에 컨테이너 이름이 붙는다. 셸을 거치지 않는다 |
| `PLANTRESPOND_CONFIGS` | (없음) | 바뀌기 전으로 되돌릴 수 있는 설정 파일. `이름=설정 파일\\|정상본`(여러 개면 `;`). 이름은 `PLANTRESPOND_SERVICES`에 있어야 하고 경로는 모두 절대 경로다 |
| `PLANTRESPOND_LOG_BACKUP_CMD` | (없음) | 로그 백업 명령의 앞부분. JSON 목록(예 `["uv","run","--project","C:/plant/backup","plantbackup"]`). 뒤에 `log --only <DB>`가 붙는다. 셸을 거치지 않고 90초 안에 끝나야 한다 |
| `PLANTRESPOND_LOG_BACKUP_DBS` | (없음) | 로그 백업을 할 수 있는 DB(쉼표). 여기 적은 것만 된다. 적으면 아래 SQL Server 로그인도 있어야 한다 |
| `PLANTRESPOND_MSSQL_HOST`·`_PORT`·`_USER`·`_PASSWORD` | (없음)·`1433`·`monitor_op`·(없음) | 로그 사용률을 읽는 로그인(VIEW SERVER STATE만). 백업 뒤 사용률이 내려갔는지 다시 읽는 데 쓴다 |
| `PLANTRESPOND_CLEAN` | (없음) | 오래된 파일을 지울 폴더. `이름=경로\\|패턴\\|보관일`(여러 개면 `;`). 경로는 절대 경로이고 드라이브·파일 시스템의 뿌리가 아니어야 하며 보관일은 1 이상. 어기면 시작할 때 멈춘다. 되돌릴 수 없다 |
| `PLANTRESPOND_LABEL` | `방화벽` | 화면에 보일 장비 이름 |
| `PLANTRESPOND_ENC_KEY` | (필수) | 연동 서명 키를 묶는 Fernet 키 |
| `PLANTRESPOND_DATA_DIR` | `data` | 묶은 서명 키를 두는 폴더 |
| `PLANTRESPOND_HOST`·`PLANTRESPOND_PORT` | `127.0.0.1`·`8700` | 받는 주소 |
"""

from __future__ import annotations

import os
import json
import re
from dataclasses import dataclass
from ipaddress import IPv4Network, ip_network
from pathlib import Path


DB_NAME = re.compile(r"[\w.\-가-힣]{1,128}")
CLEAN_NAME = re.compile(r"[\w.\-가-힣]{1,40}")


@dataclass(frozen=True)
class CleanRule:
    name: str
    path: str  # 절대 경로. 이 폴더 바로 아래 파일만 지운다
    pattern: str  # fnmatch. 파일 이름에만 맞춘다
    keep_days: int


def _is_root(path: str) -> bool:
    """드라이브나 파일 시스템의 뿌리(`C:\\`, `/`, UNC 공유의 맨 위)인가."""
    return os.path.dirname(path) == path


def parse_clean(text: str) -> tuple[CleanRule, ...]:
    """`이름=경로|패턴|보관일`을 `;`로 이은 글. 틀리면 시작할 때 멈춘다."""
    usage = "PLANTRESPOND_CLEAN은 `이름=경로|패턴|보관일`(여러 개면 `;`) 형식입니다"
    out: list[CleanRule] = []
    for part in (x.strip() for x in text.split(";")):
        if not part:
            continue
        name, eq, rest = part.partition("=")
        bits = rest.rsplit("|", 2)
        if not eq or len(bits) != 3:
            raise SystemExit(f"{usage}: '{part}'")
        name, path, pattern, days = name.strip(), bits[0].strip(), bits[1].strip(), bits[2].strip()
        if not CLEAN_NAME.fullmatch(name):
            raise SystemExit(f"{usage}: 이름은 글자·숫자·. _ - 40자까지입니다('{part}')")
        if not pattern or "/" in pattern or "\\" in pattern:
            raise SystemExit(f"{usage}: 패턴은 파일 이름에 맞추는 글이라 비어 있거나 경로 구분자가 있으면 안 됩니다('{part}')")
        if not days.isdigit() or int(days) < 1:
            raise SystemExit(f"{usage}: 보관일은 1 이상의 정수입니다('{part}')")
        if not os.path.isabs(path) or not (os.path.splitdrive(path)[0] or path.startswith(("/", "\\"))):
            raise SystemExit(f"{usage}: 경로는 절대 경로여야 합니다('{part}')")
        norm = os.path.normpath(path)
        if _is_root(norm):
            raise SystemExit(f"{usage}: 드라이브나 파일 시스템의 뿌리는 지울 폴더로 쓸 수 없습니다('{part}')")
        if any(r.name == name for r in out):
            raise SystemExit(f"{usage}: 이름이 겹칩니다('{name}')")
        out.append(CleanRule(name, norm, pattern, int(days)))
    return tuple(out)


@dataclass(frozen=True)
class ConfigFile:
    name: str  # 서비스 이름
    path: str  # 지금 쓰는 설정 파일
    good: str  # 되돌릴 때 쓰는 정상본(사람이 확인해 둔 것)


def parse_configs(text: str, services: set[str]) -> tuple[ConfigFile, ...]:
    """`이름=설정 파일|정상본`을 `;`로 이은 글. 틀리면 시작할 때 멈춘다."""
    usage = "PLANTRESPOND_CONFIGS는 `이름=설정 파일|정상본`(여러 개면 `;`) 형식입니다"
    out: list[ConfigFile] = []
    for part in filter(None, (x.strip() for x in text.split(";"))):
        name, eq, rest = part.partition("=")
        bits = [x.strip() for x in rest.split("|")]
        if not eq or len(bits) != 2 or not all(os.path.isabs(x) for x in bits) or os.path.normpath(bits[0]) == os.path.normpath(bits[1]):
            raise SystemExit(f"{usage}: 서로 다른 절대 경로 둘이어야 합니다('{part}')")
        if name.strip() not in services:
            raise SystemExit(f"{usage}: PLANTRESPOND_SERVICES에 없는 이름입니다('{name.strip()}')")
        if any(c.name == name.strip() for c in out):
            raise SystemExit(f"{usage}: 이름이 겹칩니다('{name.strip()}')")
        out.append(ConfigFile(name.strip(), os.path.normpath(bits[0]), os.path.normpath(bits[1])))
    return tuple(out)


def _command(name: str, text: str) -> list[str]:
    try:
        cmd = json.loads(text or "[]")
    except ValueError:
        cmd = None
    if not isinstance(cmd, list) or not all(isinstance(x, str) and x for x in cmd):
        raise SystemExit(f'PLANTRESPOND_{name}는 JSON 목록입니다(예 ["plantbackup"]).')
    return cmd


@dataclass(frozen=True)
class Config:
    fw: str = ""
    remote_db: str = ""
    protect: tuple[IPv4Network, ...] = ()
    services: tuple[tuple[str, str, str], ...] = ()  # (이름, 컨테이너, 상태 주소)
    restart_cmd: tuple[str, ...] = ("docker", "restart", "-t", "10")
    configs: tuple[ConfigFile, ...] = ()
    log_backup_cmd: tuple[str, ...] = ()
    log_backup_dbs: tuple[str, ...] = ()
    mssql_host: str = ""
    mssql_port: int = 1433
    mssql_user: str = "monitor_op"
    mssql_password: str = ""
    clean: tuple[CleanRule, ...] = ()
    label: str = "방화벽"
    enc_key: str = ""
    data_dir: Path = Path("data")
    host: str = "127.0.0.1"
    port: int = 8700

    @classmethod
    def from_env(cls) -> Config:
        g = lambda k, d="": (os.environ.get("PLANTRESPOND_" + k) or d).strip()  # noqa: E731
        fw = g("FW")
        if fw and fw != "local" and not (fw.startswith("docker:") and len(fw) > 7):
            raise SystemExit("PLANTRESPOND_FW는 docker:<컨테이너> 또는 local입니다.")
        services = []
        for x in filter(None, map(str.strip, g("SERVICES").split(","))):
            m = re.fullmatch(r"([a-z][a-z0-9_-]{0,31})=([A-Za-z0-9][\w.-]*)@(https?://\S+)", x)
            if not m:
                raise SystemExit("PLANTRESPOND_SERVICES는 이름=컨테이너@상태 주소입니다.")
            services.append(m.groups())
        cmd, remote = _command("LOG_BACKUP_CMD", g("LOG_BACKUP_CMD")), g("REMOTE_DB")
        if remote.startswith("socket:") and not remote.removeprefix("socket:").startswith("/"):
            raise SystemExit("PLANTRESPOND_REMOTE_DB는 컨테이너 이름 또는 socket:<절대 경로>입니다.")
        dbs = tuple(x.strip() for x in g("LOG_BACKUP_DBS").split(",") if x.strip())
        if bad := [x for x in dbs if not DB_NAME.fullmatch(x)]:
            raise SystemExit(f"PLANTRESPOND_LOG_BACKUP_DBS에 쓸 수 없는 DB 이름이 있습니다: {bad[0]}")
        if cmd and dbs and not (g("MSSQL_HOST") and g("MSSQL_PASSWORD")):
            raise SystemExit("로그 백업을 켜려면 로그 사용률을 읽는 로그인(PLANTRESPOND_MSSQL_HOST·PLANTRESPOND_MSSQL_PASSWORD)이 필요합니다.")
        return cls(fw=fw, log_backup_cmd=tuple(cmd), log_backup_dbs=dbs, mssql_host=g("MSSQL_HOST"), mssql_port=int(g("MSSQL_PORT", "1433")),
                   mssql_user=g("MSSQL_USER", "monitor_op"), mssql_password=g("MSSQL_PASSWORD"), clean=parse_clean(g("CLEAN")), services=tuple(services), remote_db=remote,
                   restart_cmd=tuple(_command("RESTART_CMD", g("RESTART_CMD"))) or cls.restart_cmd, configs=parse_configs(g("CONFIGS"), {s[0] for s in services}),
                   protect=tuple(ip_network(x.strip()) for x in g("PROTECT").split(",") if x.strip()),
                   label=g("LABEL", "방화벽"), enc_key=g("ENC_KEY"), data_dir=Path(g("DATA_DIR", "data")),
                   host=g("HOST", "127.0.0.1"), port=int(g("PORT", "8700")))
