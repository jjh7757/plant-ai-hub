"""설정: 환경 변수(접두 `INCIDENT_`)와 에이전트 폴더의 `.env`(커밋하지 않는다), 규칙 파일 `playbooks.toml`.

| 환경 변수 | 뜻 |
|---|---|
| `INCIDENT_HUB_URL` | 허브 주소(기본 `http://127.0.0.1:8500`) |
| `INCIDENT_AGENT_CD` | 에이전트 코드(기본 `incident`) |
| `INCIDENT_AGENT_SECRET` | 설치 때 한 번 받은 비밀. 토큰 발급과 허브가 보내는 `/run`의 서명 검증에 쓴다 |
| `INCIDENT_PORT` | 서버 포트(기본 9530) |
| `INCIDENT_HUB_TIMEOUT_SEC` | 허브 호출 응답 대기(기본 60초). CPU로 사내 모델을 돌리는 서버(plant/showcase)는 모델 호출이 몇 분 걸려 늘린다 |
| `INCIDENT_INVESTIGATE_TIMEOUT_SEC` | 단계별 조사의 모델 호출(`llm/investigate`) 한 번의 응답 대기(기본 180초) |
| `INCIDENT_GRAPH_CARD` | `1`이면 단계별 조사 첫 자료에 경보 자산의 시스템 그래프 카드(`sys.host`) 한 장을 함께 넣는다(많아야 두 장, AI 10 6.4절). 기본 꺼짐. 허브가 `sys.*`를 허용하지 않았거나 판이 없으면 조용히 건너뛴다 |
| `INCIDENT_GRAPH_TABLE` | `1`이면 단계별 조사 첫 자료에 시스템 구성표(`sys.map` 결과 전부)를 넣는다(AI 10 8.1절 `table` 조건). 허브 `[sg] model_tools = false`와 함께 쓰면 모델은 `sys_*` 도구와 지침 9~11을 보지 못하고 표만 본다. 기본 꺼짐 |
| `INCIDENT_PRIOR` | `1`이면 단계별 조사 첫 자료에 최근 두 시간 안에 조사가 끝난 다른 경보의 ref(`ops.alerts`의 `inv_*` 칸이 붙은 것, 많아야 다섯)를 함께 넣는다(AI 12 5.3절). 허브 `[lg.investigate] prior_cases = true`일 때만 칸이 온다. 기본 꺼짐 |
| `INCIDENT_RULES` | 규칙 파일 경로(기본 `playbooks.toml`) |
| `INCIDENT_DEMO_TODAY` | 시연 날짜(`2027-01-19`). 허브와 같게 둔다: 허브 서명의 시각과 "지금"이 허브와 맞아야 한다 |
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AGENT_DIR = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


@dataclass
class Settings:
    hub_url: str
    agent_cd: str
    secret: str
    port: int
    rules_path: Path
    hub_timeout: float = 60.0
    investigate_timeout: float = 180.0
    graph_card: bool = False  # 첫 자료에 자산 카드를 넣을지(AI 10 6.4절 `도구+카드`)
    graph_table: bool = False  # 첫 자료에 구성표(sys.map)를 넣을지(AI 10 8.1절 `table`)
    prior: bool = False  # 첫 자료에 앞서 끝난 다른 조사의 경보 ref를 넣을지(AI 12 5.3절)

    def secret_missing(self) -> bool:
        return not self.secret


def load_settings() -> Settings:
    load_dotenv(AGENT_DIR / ".env")
    g = os.environ.get
    if (g("INCIDENT_DEMO_TODAY") or "").strip():
        from datetime import date

        from plant_common import clock

        clock.set_today(date.fromisoformat(g("INCIDENT_DEMO_TODAY").strip()))
    return Settings(hub_url=(g("INCIDENT_HUB_URL") or "http://127.0.0.1:8500").rstrip("/"),
                    agent_cd=g("INCIDENT_AGENT_CD") or "incident", secret=g("INCIDENT_AGENT_SECRET") or "",
                    port=int(g("INCIDENT_PORT") or 9530), rules_path=Path(g("INCIDENT_RULES") or AGENT_DIR / "playbooks.toml"),
                    hub_timeout=float(g("INCIDENT_HUB_TIMEOUT_SEC") or 60),
                    investigate_timeout=float(g("INCIDENT_INVESTIGATE_TIMEOUT_SEC") or 180),
                    graph_card=(g("INCIDENT_GRAPH_CARD") or "").strip().lower() in ("1", "true", "yes", "on"),
                    graph_table=(g("INCIDENT_GRAPH_TABLE") or "").strip().lower() in ("1", "true", "yes", "on"),
                    prior=(g("INCIDENT_PRIOR") or "").strip().lower() in ("1", "true", "yes", "on"))


def load_rules(path: Path | None = None) -> dict[str, Any]:
    p = path or (AGENT_DIR / "playbooks.toml")
    return tomllib.loads(p.read_text(encoding="utf-8"))
