"""조사 화면의 "설정 되돌리기"와 "서비스 다시 시작"이 가는 길(시연 서버에만).

| 이름 | 무엇 | 정상으로 보는 때 |
|---|---|---|
| `erp` | **업무 ERP**. 컨테이너 `erp`의 관리 프로그램(`erp_run.py`)이 부탁을 받는다. 설정은 `erp.env` | `GET /api/v1/health`가 200 |
| `dns` | 장비의 사내 DNS(gear/compose.yaml의 gear-dns). 다시 시작은 `gear/acts.py`가 상자에 부탁한다. 설정은 `dnsmasq.conf` | 발신 메일의 SPF와 DKIM 레코드를 물어 바른 답이 온다(`GET :8053/dns`, lab.py가 연다) |

- `svc.py restart erp|dns`: 조치 서버가 부른다(`PLANTRESPOND_RESTART_CMD`). 부탁을 적고 받아들여질 때까지 기다린다. 살아났는지는 조치 서버가 상태 주소로 따로 본다.
- 설정 폴더(`ERP_CONF`)는 조치 서버만, 답 폴더(`ERP_RUN`)는 ERP 컨테이너만 쓴다. ERP의 화면 글(`erp.log`)은 로그 볼륨(`ERP_LOG`)에 둔다.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ERP_CONF = Path(os.environ.get("ERP_CONF_DIR", "/run/erp-conf"))
ERP_RUN = Path(os.environ.get("ERP_RUN_DIR", "/run/erp-run"))
ERP_LOG = Path(os.environ.get("ERP_LOG_DIR", "/var/log/plant-app"))  # 업무 서버의 로그 볼륨(크기가 정해진 파일 시스템). 가득 차도 ERP는 멈추지 않는다
ERP_PORT = 8100
TARGETS = ("erp", "dns")  # `restart`가 받는 이름


def put(path: Path, text: str) -> None:
    """반만 쓰인 파일을 읽지 않게 한 번에 바꾼다."""
    new = path.with_name(path.name + ".new")
    new.write_text(text, encoding="utf-8", newline="\n")
    os.replace(new, path)


def ask(name: str, run: bool, wait_sec: float = 15) -> bool:
    """업무 ERP를 띄우거나(`run`) 멈추라고 적고, 받아들여질 때까지 기다린다."""
    n = time.time_ns()
    put(ERP_CONF / f"{name}.want", json.dumps({"n": n, "run": run}))
    end = time.monotonic() + wait_sec
    while time.monotonic() < end:
        try:
            if int((ERP_RUN / f"{name}.ack").read_text()) >= n:
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    return False


def read_env(text: str) -> dict[str, str]:
    rows = (ln.strip() for ln in text.splitlines())
    return {k.strip(): v.strip() for k, _, v in (ln.partition("=") for ln in rows if ln and not ln.startswith("#"))}


def restart(name: str) -> bool:
    if name == "erp":
        return ask("erp", True)
    sys.path.insert(0, os.environ.get("LAB_GEAR_DIR") or str(Path(__file__).resolve().parents[1] / "gear"))
    import acts  # noqa: PLC0415  장비의 사내 DNS(와 그것을 읽는 메일 검사기)를 다시 띄운다

    try:
        acts.restart_dns()
    except acts.ActError:
        return False
    return True


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "restart" and sys.argv[2] in TARGETS:
        sys.exit(0 if restart(sys.argv[2]) else "서비스가 답하지 않습니다.")
    sys.exit("사용: svc.py restart erp|dns")
