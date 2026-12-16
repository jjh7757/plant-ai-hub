"""조치 서버 컨테이너 안에서 함께 도는 실습 자리 관리(시연 서버에만). 방문자가 용량 조치를 실제로 눌러 볼 수 있게 한다.

| 자리 | 무엇 | 비운 뒤 |
|---|---|---|
| 실습용 DB `erp_hist` | 로그 128MB 고정. 86%까지 채워 둔다 | 20분 뒤 다시 채운다 |
| 실습용 폴더 `applog` | 보관 기간이 지난 로그 14개(2.0GB)와 오늘 로그(0.9GB). **크기만 있고 디스크를 쓰지 않는 파일**이다 | 20분 뒤 다시 만든다 |
| 실습용 ERP(`svc.py`) | 멈춰 둔다. `erpconf` 문제를 시작하면 `ERP_ENV=prod`가 든 설정으로 띄워 시작하지 못하게 한다 | 20분 뒤 다시 멈춘다 |
| 실습용 DNS(`svc.py`) | 발신 메일의 SPF와 DKIM이 틀린 설정으로 띄워 둔다 | 20분 뒤 다시 틀리게 한다 |
| 원격 접속 계정(`accounts.sql`) | 잠기지 않은 상태 | 20분 뒤 잠금을 푼다 |

- 누가 조사 체험을 시작하면 기다리지 않고 모두 처음 상태로 돌린다. 화면에서 건 차단과 분리도 푼다. 허브가 `LAB_SIGNAL` 파일을 새로 쓰는 것으로 안다(허브는 이 자리에 다른 길이 없다).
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
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import svc
from relay import HOST, PORT, respond_side

log = logging.getLogger("lab")
DB = "erp_hist"
LOGS = Path(os.environ.get("LAB_LOG_DIR", "/var/lib/plant/lab-log"))
REPO = Path(os.environ.get("PLANTBACKUP_DATA_DIR", "/var/lib/plant/lab-backup"))
STAGING = Path(os.environ.get("PLANTBACKUP_STAGING_DIR", "/var/lib/plant/lab-staging"))
BACKUP = os.environ.get("LAB_BACKUP_BIN", "/app/plant/ops/backup/.venv/bin/plantbackup")
SIGNAL = Path(os.environ.get("LAB_SIGNAL", "/run/lab-signal/want"))
FILL_PCT, LOW_PCT = 86, 80  # 여기까지 채운다 / 이보다 낮으면 누군가 비운 것이다
AGAIN_SEC = 1200  # 조치한 화면이 보는 동안 다시 나빠지지 않게 넉넉히 둔다. 새 조사를 시작하면 기다리지 않는다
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


# ---------------------------------------------------------------- 실습용 ERP와 DNS

ERP_GOOD = "# 실습용 ERP의 설정\nERP_GW_MODE=fake\nERP_DOCS=0\n"
ERP_BAD = ERP_GOOD + "ERP_ENV=prod\n"  # 비밀 키 없이 운영 방식으로 바꿔 시작하지 못한다(조사 기록 erpconf와 같은 한 줄)
DKIM = "v=DKIM1; k=rsa; p=MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8A"  # 실습용 조각. 실제로 쓰는 공개 키가 아니다
DNS_GOOD = f'# 실습용 DNS의 설정\ntxt-record={svc.DOMAIN},"v=spf1 {svc.SENDER} -all"\ntxt-record=mail._domainkey.{svc.DOMAIN},"{DKIM}"\n'
DNS_BAD = DNS_GOOD.replace(svc.SENDER, "ip4:10.90.40.99").replace("mail._domainkey", "mail-old._domainkey")  # 조사 기록 dns와 같은 바뀜


def http_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:  # noqa: S310  이 컨테이너 안의 주소만
            return r.status == 200
    except OSError:
        return False


def erp_up() -> bool:
    return http_up(f"http://127.0.0.1:{svc.ERP_PORT}/api/v1/health")


def dns_up() -> bool:
    return http_up(f"http://127.0.0.1:{svc.STATUS_PORT}/dns")


def break_erp(case: str = "") -> None:
    """`erpconf`면 틀린 설정으로 시작하게 해 실패시키고, 그 밖에는 설정은 그대로 두고 멈춘다(프로세스만 죽은 사고 erpkill과 같다)."""
    bad = case == "erpconf"
    svc.put(svc.CONF / "erp.env.good", ERP_GOOD)
    svc.put(svc.CONF / "erp.env", ERP_BAD if bad else ERP_GOOD)
    if not svc.ask("erp", bad):
        raise RuntimeError("실습용 ERP가 답하지 않는다")


def break_dns(case: str = "") -> None:
    svc.put(svc.CONF / "dnsmasq.conf.good", DNS_GOOD)
    svc.put(svc.CONF / "dnsmasq.conf", DNS_BAD)
    if not svc.ask("dns", True):
        raise RuntimeError("실습용 DNS가 답하지 않는다")


# ---------------------------------------------------------------- 원격 접속 계정과 방화벽

PG = os.environ.get("LAB_PG_DIR", "/run/lab-pg")


def psql(sql: str) -> str:
    p = subprocess.run(["psql", "-h", PG, "-U", "guacamole", "-d", "guacamole", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", sql], capture_output=True, timeout=10)
    if p.returncode:
        raise RuntimeError("실습용 계정 DB가 답하지 않는다")
    return p.stdout.decode()


def locked() -> bool:
    return psql("SELECT count(*) FROM guacamole_user WHERE disabled").strip() != "0"


def unlock(case: str = "") -> None:
    psql("UPDATE guacamole_user SET disabled = false WHERE disabled")


def open_wall(case: str = "") -> None:
    """화면에서 건 차단과 분리를 푼다(바탕 규칙 lab.nft는 그대로). 아직 건 적이 없으면 표가 없다."""
    for s in ("blocked", "isolated"):
        subprocess.run(["nft", "flush", "set", "inet", "hubctl", s], capture_output=True, timeout=10)


# ---------------------------------------------------------------- 돌보기

class Spot:
    """비워진 지 `AGAIN_SEC`초가 지나면 다시 채운다. 처음 볼 때는 바로 채운다. `always`면 조사가 시작될 때 비었든 아니든 다시 만든다."""

    def __init__(self, name: str, empty, fill, clock=time.monotonic, always: bool = False):
        self.name, self.empty, self.fill, self.clock, self.always = name, empty, fill, clock, always
        self.since: float | None = None
        self.first = True

    def tick(self, at_once: bool = False, case: str = "") -> bool:
        if not (self.always and (at_once or self.first)) and not self.empty():
            self.since, self.first = None, False
            return False
        now = self.clock()
        self.since = now if self.since is None else self.since
        if not self.first and not at_once and now - self.since < AGAIN_SEC:
            return False
        self.fill(case) if self.always else self.fill()
        self.since, self.first = None, False
        log.info("실습 자리를 채웠습니다: %s", self.name)
        return True


def asked() -> float:
    """허브가 마지막으로 알린 때(없으면 0)."""
    try:
        return SIGNAL.stat().st_mtime
    except OSError:
        return 0.0


def case_now() -> str:
    """허브가 마지막으로 알린 문제의 이름."""
    try:
        return (SIGNAL.read_text(encoding="ascii").split() + ["", ""])[1]
    except (OSError, UnicodeDecodeError):
        return ""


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
        case = case_now() if at_once else ""
        for s in spots:
            try:
                s.tick(at_once, case)
            except Exception as e:  # noqa: BLE001 - 실습 자리의 오류가 조치 서버를 멈추지 않는다
                log.warning("실습 자리 %s: %s: %s", s.name, type(e).__name__, str(e)[:200])
        if at_once := wait(seen, every):
            seen = asked()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    spots = [Spot("방화벽", lambda: False, open_wall, always=True), Spot("원격 접속 계정", locked, unlock, always=True), Spot("실습용 ERP", erp_up, break_erp, always=True),
             Spot("실습용 DNS", dns_up, break_dns, always=True), Spot("applog", lambda: old_files() == 0, make_files), Spot(DB, log_low, fill_log)]
    threading.Thread(target=keep, args=(spots,), daemon=True).start()
    asyncio.run(respond_side())


if __name__ == "__main__":
    main()
