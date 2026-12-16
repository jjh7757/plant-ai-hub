"""설정은 환경 변수로만 받는다.

| 이름 | 기본 | 뜻 |
|---|---|---|
| `PLANTRESPOND_FW` | (없음) | 방화벽. `docker:<컨테이너>`면 그 컨테이너의 nft, `local`이면 이 서버의 nft. 없으면 방화벽 조치를 할 수 없다고 알린다 |
| `PLANTRESPOND_REMOTE_DB` | (없음) | 원격 접속 게이트웨이(Guacamole)의 DB 컨테이너. 없으면 계정 잠금을 할 수 없다고 알린다 |
| `PLANTRESPOND_PROTECT` | (없음) | 막거나 분리하지 않을 주소·대역(쉼표). 방화벽 자신, DNS, 허브처럼 막으면 복구할 길까지 끊기는 것 |
| `PLANTRESPOND_SERVICES` | (없음) | 다시 시작할 수 있는 서비스(쉼표). `erp=<컨테이너>@<상태 주소>`. 여기 적은 것만 된다 |
| `PLANTRESPOND_LABEL` | `방화벽` | 화면에 보일 장비 이름 |
| `PLANTRESPOND_ENC_KEY` | (필수) | 연동 서명 키를 묶는 Fernet 키 |
| `PLANTRESPOND_DATA_DIR` | `data` | 묶은 서명 키를 두는 폴더 |
| `PLANTRESPOND_HOST`·`PLANTRESPOND_PORT` | `127.0.0.1`·`8700` | 받는 주소 |
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from ipaddress import IPv4Network, ip_network
from pathlib import Path


@dataclass(frozen=True)
class Config:
    fw: str = ""
    remote_db: str = ""
    protect: tuple[IPv4Network, ...] = ()
    services: tuple[tuple[str, str, str], ...] = ()  # (이름, 컨테이너, 상태 주소)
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
        return cls(fw=fw, services=tuple(services), remote_db=g("REMOTE_DB"), protect=tuple(ip_network(x.strip()) for x in g("PROTECT").split(",") if x.strip()),
                   label=g("LABEL", "방화벽"), enc_key=g("ENC_KEY"), data_dir=Path(g("DATA_DIR", "data")),
                   host=g("HOST", "127.0.0.1"), port=int(g("PORT", "8700")))
