"""조치 서버 컨테이너 안에서 함께 도는 실습 자리 관리(시연 서버에만). 방문자가 용량 조치를 실제로 눌러 볼 수 있게 한다.

| 자리 | 무엇 | 비운 뒤 |
|---|---|---|
| 실습용 DB `erp_hist` | 로그 128MB 고정. 86%까지 채워 둔다 | 3분 뒤 다시 채운다 |
| 실습용 폴더 `applog` | 보관 기간이 지난 로그 14개(2.0GB)와 오늘 로그(0.9GB). **크기만 있고 디스크를 쓰지 않는 파일**이다 | 3분 뒤 다시 만든다 |

- 누가 조사 체험을 시작하면 기다리지 않고 바로 채운다. 허브가 `LAB_SIGNAL` 파일을 새로 쓰는 것으로 안다(허브는 이 자리에 다른 길이 없다).
  그래야 앞사람이 비운 직후에 맡긴 조사에서도 조치를 실행할 수 있다.
- 업무 DB와 서버의 실제 로그는 여기서 다루지 않는다. 로그인 `lab_op`는 실습용 DB만 채우고 백업할 수 있다.
- 채울 때마다 백업 자리를 비우고 전체 백업을 새로 받는다. 그래서 여러 번 눌러도 백업 파일이 쌓이지 않고 로그 백업의 순서는 이 자리 안에서 이어진다.
- 실패해도 조치 서버는 계속 돈다. 그때 화면에는 용량 조치를 할 수 없다고 나온다.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from relay import HOST, PORT, respond_side

log = logging.getLogger("lab")
DB = "erp_hist"
LOGS = Path(os.environ.get("LAB_LOG_DIR", "/var/lib/plant/lab-log"))
REPO = Path(os.environ.get("PLANTBACKUP_DATA_DIR", "/var/lib/plant/lab-backup"))
STAGING = Path(os.environ.get("PLANTBACKUP_STAGING_DIR", "/var/lib/plant/lab-staging"))
BACKUP = os.environ.get("LAB_BACKUP_BIN", "/app/plant/ops/backup/.venv/bin/plantbackup")
SIGNAL = Path(os.environ.get("LAB_SIGNAL", "/run/lab-signal/want"))
FILL_PCT, LOW_PCT = 86, 80  # 여기까지 채운다 / 이보다 낮으면 누군가 비운 것이다
AGAIN_SEC = 180
KEEP_DAYS, OLD_FILES = 7, 14
OLD_SIZE, TODAY_SIZE = 150_000_000, 930_000_000
MAX_BATCH = 400  # 채우기 한 번의 상한(한 묶음이 약 0.5MB라 로그 크기를 넘지 않는다)


# ---------------------------------------------------------------- 폴더

def old_files(now: float | None = None) -> int:
    limit = (now or time.time()) - KEEP_DAYS * 86400
    return sum(1 for p in LOGS.glob("*.log") if p.stat().st_mtime < limit)


def make_files(now: float | None = None) -> None:
    now = now or time.time()
    for p in LOGS.glob("*.log"):
        p.unlink()
    today = date.fromtimestamp(now)
    for ago in [0, *range(KEEP_DAYS + 1, KEEP_DAYS + 1 + OLD_FILES)]:
        p = LOGS / f"app-{today - timedelta(days=ago)}.log"
        with p.open("wb") as f:
            f.truncate(TODAY_SIZE if ago == 0 else OLD_SIZE)  # 빈 구멍만 있는 파일: 크기는 보이지만 자리를 쓰지 않는다
        os.utime(p, (now - ago * 86400,) * 2)


# ---------------------------------------------------------------- DB

def connect(db: str):
    import pymssql

    return pymssql.connect(server=HOST, port=str(PORT), user=os.environ["PLANTRESPOND_MSSQL_USER"], password=os.environ["PLANTRESPOND_MSSQL_PASSWORD"],
                           database=db, login_timeout=10, timeout=60, charset="UTF-8", autocommit=True)


def used_pct(cur) -> int:
    cur.execute("SELECT cntr_value FROM sys.dm_os_performance_counters WHERE object_name LIKE '%%:Databases%%' "
                "AND counter_name = 'Percent Log Used' AND RTRIM(instance_name) = %s", (DB,))
    return int(cur.fetchone()[0])


def clear(folder: Path) -> None:
    for p in folder.iterdir():
        shutil.rmtree(p) if p.is_dir() else p.unlink()


def fill_log() -> int:
    """백업 자리를 비우고 전체 백업을 받은 뒤(이때부터 로그가 쌓인다) 로그를 채운다."""
    clear(REPO)
    clear(STAGING)
    p = subprocess.run([BACKUP, "full", "--only", DB, "--no-report"], capture_output=True, timeout=300)
    if p.returncode:
        raise RuntimeError(f"전체 백업 실패(종료 코드 {p.returncode})")
    with connect(DB) as conn:
        cur = conn.cursor()
        for _ in range(MAX_BATCH):
            if (pct := used_pct(cur)) >= FILL_PCT:
                break
            cur.execute("INSERT dbo.hist_row(pad) SELECT TOP 110 'x' FROM sys.all_objects")
        cur.execute("TRUNCATE TABLE dbo.hist_row")  # 자료는 남기지 않는다(로그는 백업할 때까지 남는다)
        return pct


def log_low() -> bool:
    with connect("master") as conn:
        return used_pct(conn.cursor()) < LOW_PCT


# ---------------------------------------------------------------- 돌보기

class Spot:
    """비워진 지 `AGAIN_SEC`초가 지나면 다시 채운다. 처음 볼 때는 바로 채운다."""

    def __init__(self, name: str, empty, fill, clock=time.monotonic):
        self.name, self.empty, self.fill, self.clock = name, empty, fill, clock
        self.since: float | None = None
        self.first = True

    def tick(self, at_once: bool = False) -> bool:
        if not self.empty():
            self.since, self.first = None, False
            return False
        now = self.clock()
        self.since = now if self.since is None else self.since
        if not self.first and not at_once and now - self.since < AGAIN_SEC:
            return False
        self.fill()
        self.since, self.first = None, False
        log.info("실습 자리를 채웠습니다: %s", self.name)
        return True


def asked() -> float:
    """허브가 마지막으로 알린 때(없으면 0)."""
    try:
        return SIGNAL.stat().st_mtime
    except OSError:
        return 0.0


def wait(seen: float, every: float, step: float = 1, sleep=time.sleep) -> bool:
    """`every`초를 기다린다. 그 사이에 허브가 알리면 곧바로 True."""
    for _ in range(int(every / step)):
        if asked() != seen:
            return True
        sleep(step)
    return asked() != seen


def keep(spots: list[Spot], every: float = 20) -> None:
    seen, at_once = asked(), False
    while True:
        for s in spots:
            try:
                s.tick(at_once)
            except Exception as e:  # noqa: BLE001 - 실습 자리의 오류가 조치 서버를 멈추지 않는다
                log.warning("실습 자리 %s: %s: %s", s.name, type(e).__name__, str(e)[:200])
        if at_once := wait(seen, every):
            seen = asked()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    spots = [Spot("applog", lambda: old_files() == 0, make_files), Spot(DB, log_low, fill_log)]
    threading.Thread(target=keep, args=(spots,), daemon=True).start()
    asyncio.run(respond_side())


if __name__ == "__main__":
    main()
