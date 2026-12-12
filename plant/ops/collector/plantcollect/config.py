"""설정: 환경 변수(접두 `PLANTCOLLECT_`). 비밀값(암호화 키, SQL 비밀번호)은 환경 변수로만 받고 로그·화면에 내지 않는다.

| 환경 변수 | 기본값 | 뜻 |
|---|---|---|
| `PLANTCOLLECT_HUB_URL` | `http://127.0.0.1:8500` | 허브 주소(IF-AI-22는 `/if/v1/hub/ops/alerts`) |
| `PLANTCOLLECT_ACCOUNT` | `ops-to-hub` | 연동 계정 |
| `PLANTCOLLECT_ENC_KEY` | (필수) | 허브가 준 인증키(서명 키)를 디스크에 암호화해 두는 Fernet 키. DB가 아니라 이 환경 변수에만 둔다 |
| `PLANTCOLLECT_DATA_DIR` | `./data` | 상태 파일·암호화한 키. 저장소에서 무시된다 |
| `PLANTCOLLECT_SERVICES` | 다섯 시스템 | `이름=주소,…`. 에이전트(9510·9520)가 생기면 여기에 더한다 |
| `PLANTCOLLECT_MAIL_SMTP` | `127.0.0.1:2525` | 메일 중계의 SMTP 응답 확인(EHLO) 주소. 빈 값이면 건너뜀 |
| `PLANTCOLLECT_DISKS` | `작업볼륨=.` | `라벨=경로,…` 여유율을 볼 경로 |
| `PLANTCOLLECT_MSSQL_HOST`·`_PORT`·`_USER`·`_PASSWORD` | `127.0.0.1`·`1433`·`monitor_op`·(필수) | SQL Server 점검 로그인. 호스트가 비면 SQL 점검을 건너뜀 |
| `PLANTCOLLECT_MAIL_CONTAINER` | `plant-mail-relay` | 중계 기록을 `docker logs`·`docker exec postqueue`로 읽을 컨테이너. 빈 값이면 메일 점검을 건너뜀 |
| `PLANTCOLLECT_SUMMARY_AT` | `07:00` | 매일 요약을 보내는 시각(한국 표준시) |
| `PLANTCOLLECT_DEMO_TODAY` | (없음) | 시연 날짜(`YYYY-MM-DD`). 보내는 사건의 시각·요약 날짜만 이 날로 옮긴다(시각은 실제대로). 점검 주기·메일 중계 읽기 창은 실제 시계를 쓴다(중계 기록이 실제 시각이라서) |
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, time
from pathlib import Path

DEFAULT_SERVICES = ("erp=http://127.0.0.1:8100/api/v1/health,pms=http://127.0.0.1:8200/api/v1/pms/health,"
                    "mes=http://127.0.0.1:8300/api/v1/health,gw=http://127.0.0.1:8400/api/v1/health,"
                    "hub=http://127.0.0.1:8500/api/v1/health")
LABELS = {"erp": "ERP", "pms": "PMS", "mes": "MES", "gw": "그룹웨어", "hub": "AI 허브", "mail-relay": "메일 중계"}


def _pairs(text: str) -> list[tuple[str, str]]:
    out = []
    for part in text.split(","):
        part = part.strip()
        if part and "=" in part:
            k, _, v = part.partition("=")
            out.append((k.strip(), v.strip()))
    return out


@dataclass
class Config:
    hub_url: str = "http://127.0.0.1:8500"
    account: str = "ops-to-hub"
    enc_key: str = ""
    data_dir: Path = Path("data")
    services: list[tuple[str, str]] = field(default_factory=lambda: _pairs(DEFAULT_SERVICES))
    mail_smtp: str = "127.0.0.1:2525"
    disks: list[tuple[str, str]] = field(default_factory=lambda: [("작업볼륨", ".")])
    mssql_host: str = "127.0.0.1"
    mssql_port: int = 1433
    mssql_user: str = "monitor_op"
    mssql_password: str = ""
    mail_container: str = "plant-mail-relay"
    summary_at: time = time(7, 0)
    demo_today: date | None = None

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
        return cls(
            hub_url=g("HUB_URL", "http://127.0.0.1:8500").rstrip("/"), account=g("ACCOUNT", "ops-to-hub"),
            enc_key=g("ENC_KEY"), data_dir=Path(g("DATA_DIR", "data")),
            services=_pairs(g("SERVICES", DEFAULT_SERVICES)), mail_smtp=g("MAIL_SMTP", "127.0.0.1:2525"),
            disks=_pairs(g("DISKS", "작업볼륨=.")) or [], mssql_host=g("MSSQL_HOST", "127.0.0.1"),
            mssql_port=int(g("MSSQL_PORT", "1433")), mssql_user=g("MSSQL_USER", "monitor_op"),
            mssql_password=g("MSSQL_PASSWORD"), mail_container=g("MAIL_CONTAINER", "plant-mail-relay"),
            summary_at=time(int(hh), int(mm or 0)), demo_today=date.fromisoformat(demo) if demo else None)
