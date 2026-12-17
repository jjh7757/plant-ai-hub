"""조치 서버 컨테이너 안에서 함께 도는 체험용 자리 관리(시연 서버에만). 조사 체험의 문제를 **실제로 일으키고 되돌린다.**

| 문제 | 평소 | 시작하면(실제로 하는 일) | 되돌림 |
|---|---|---|---|
| `erpconf` | 업무 ERP 정상 | 운영 설정 파일에 개발용 키 한 줄을 넣고 다시 시작해 ERP가 멈춘다 | 설정을 정상본으로 |
| `dblog` | 업무 DB `erp`의 로그는 거의 비어 있다(로그 파일은 256MB로 고정) | 대량 입력용 표 `lab.bulk_in`에 자료를 실제로 넣어 로그 사용률을 86%쯤까지 올리고 표를 비운다. 90%에 닿으면 입력을 멈추고 로그 백업을 부탁한다 | 로그 백업을 **백업 서비스에 부탁**한다(`ask_backup.py`) |
| `disklog` | 업무 서버의 로그 볼륨(1GB 안팎의 실제 파일 시스템, ERP의 `erp.log`도 여기): 보관 기간이 지난 로그 14개 + 작은 오늘 로그, 여유 20% 이상 | 오늘 로그에 실제로 글을 써서 여유를 13%쯤으로 | 오래된 파일과 늘어난 오늘 로그를 처음 상태로 |
| `planted`·`dns`·`dlp-mistake`·`dlp-stolen` | 장비(gear/compose.yaml) 정상 | 장비에서 실제로 일으킨다(gear/acts.py의 표: 프로그램 심기, 사내 DNS 바꾸기, 틀린 주소로 도면 메일, 훔친 계정 침입) | `acts.undo` |
| 원격 접속 계정 | 잠기지 않은 상태 | (조치로 잠글 수 있다. 장비의 원격 접속 게이트웨이 DB) | 조사가 시작되면 잠금을 푼다 |

- 문제를 시작하면 먼저 모두 처음 상태로 돌린다(한 번에 하나). 화면에서 건 차단과 분리도 푼다. 허브가 `LAB_SIGNAL` 파일을 새로 쓰는 것으로 안다.
  되돌리지 못한 자리가 있으면 새 문제를 시작하지 않는다(그 문제는 경보가 오지 않아 허브에서 실패로 끝난다).
- 장비가 꺼져 있으면(서버의 host-guard가 걸리지 않은 경우 등) 장비의 네 문제만 실패하고 나머지 세 문제와 조치 서버는 그대로 돈다.
- 아무도 조치하지 않으면 8분 뒤 되돌린다(`ERP_BACK_SEC`). 방금까지 이상이었던 곳은 운영 수집기가 정상을 본 뒤에야 다시 일으킨다. 그래야 새 경보가 난다.
- ERP는 연습용이 아니다. 멈춘 동안 방문자 모두가 ERP를 쓰지 못하고, DB 로그가 찬 동안에도 저장이 느려질 수 있다. 그래서 되돌리는 시간을 짧게 둔다.
- **업무 DB의 로그 백업은 여기서 하지 않는다.** 조치 서버는 업무 백업의 비밀번호·키·저장소를 갖지 않는다. 백업 서비스에 부탁하고(`ask_backup.py`) 답을 기다릴 뿐이다.
  다른 저장소에 백업하거나 복구 모델을 바꿔 로그를 비우면 백업 체인이 끊기므로 하지 않는다. 로그인 `lab_op`는 `lab.bulk_in`에 넣고 비우기와 서버 상태 읽기만 된다.
- 실패해도 조치 서버는 계속 돈다. 그때 화면에는 조치를 할 수 없다고 나온다.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import ask_backup
import svc
from plant_common import clock
from relay import HOST, PORT, respond_side

sys.path.insert(0, os.environ.get("LAB_GEAR_DIR") or str(Path(__file__).resolve().parents[1] / "gear"))
import acts  # noqa: E402  장비의 네 문제(gear/acts.py)

log = logging.getLogger("lab")
DB = "erp"
BULK = "lab.bulk_in"
LOGS = Path(os.environ.get("LAB_LOG_DIR", "/var/log/plant-app"))
SIGNAL = Path(os.environ.get("LAB_SIGNAL", "/run/lab-signal/want"))
FILL_PCT, LOW_PCT, STOP_PCT = 86, 80, 90  # 여기까지 채운다 / 이보다 낮아야 정상이다 / 이에 닿으면 입력을 멈추고 로그 백업을 부탁한다
KEEP_DAYS, OLD_FILES = 7, 14
FREE_PCT, FREE_FILL = 20, 13  # 평소의 여유(%)는 이 이상이어야 한다 / 시작하면 여유를 이만큼으로 줄인다(10 미만이면 심각도가 달라진다)
AGAIN_SEC = 1200  # 아무도 지켜보지 않는 자리를 다시 채우기까지(Spot의 기본값)
ERP_BACK_SEC = 480  # 아무도 조치하지 않으면 이만큼 뒤 되돌린다
SEEN_SEC = 25  # 운영 수집기(10초마다)가 정상을 두 번 볼 시간. 그래야 다시 나빠졌을 때 새 경보를 보낸다
FRESH_SEC = 60  # 이보다 방금 고쳐졌으면 수집기가 정상을 볼 때까지 기다린다
MB = 1024 * 1024
AGES = [0, *range(KEEP_DAYS + 1, KEEP_DAYS + 1 + OLD_FILES)]  # 오늘과 보관 기간이 지난 열네 날(며칠 전)
# 로그 이름은 시연 날짜로 짓는다(화면·기록의 날짜와 같게). 옮기는 폭은 다른 시스템과 같은 규칙(plant_common.clock, 뜰 때 한 번).
# 수정 시각은 실제 시각 그대로다: 보관 기간은 수정 시각으로 본다
GEAR_ON = bool((os.environ.get("LAB_GEAR_ON") or "").strip())  # 장비가 켜진 서버(gear/guard-env.sh 가 막기를 확인했다). 꺼졌으면 허브는 장비의 문제를 저장된 기록으로 한다
_DEMO = (os.environ.get("LAB_DEMO_TODAY") or "").strip()
DEMO_SHIFT = clock.demo_offset(_DEMO, datetime.now(clock.KST).date()) if _DEMO else timedelta(0)
MAX_VOLUME = 2 * 1024 ** 3  # 로그 볼륨은 1GB 안팎이다. 이보다 크면 루프 볼륨이 붙지 않아 루트 디스크가 보이는 것이므로 아무것도 쓰거나 지우지 않는다
BATCH_ROWS = 500  # 입력 한 번(약 2MB의 로그)


# ---------------------------------------------------------------- 로그 볼륨

def free_pct() -> float:
    u = shutil.disk_usage(LOGS)
    return u.free / u.total * 100


def log_day(now: float) -> date:
    """`now`(실제 시각)의 시연 날짜."""
    return datetime.fromtimestamp(now, clock.KST).date() + DEMO_SHIFT


def log_names(now: float) -> set[str]:
    day = log_day(now)
    return {f"app-{day - timedelta(days=ago)}.log" for ago in AGES}


def old_files(now: float | None = None) -> int:
    limit = (now or time.time()) - KEEP_DAYS * 86400
    return sum(1 for p in LOGS.glob("app-*.log") if p.stat().st_mtime < limit)


def volume_ok() -> bool:
    return shutil.disk_usage(LOGS).total <= MAX_VOLUME


def _block() -> bytes:
    """한 줄이 로그처럼 보이는 1MB. 구멍이 아니라 쓰는 때의 시각으로 쓴 글이다."""
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} INFO erp.batch 정산 작업 처리 중 건수=120 소요=35ms 사용자=200031 요청=a1b2c3d4e5f6\n".encode()
    return (line * (MB // len(line) + 1))[:MB]


def write_text(path: Path, size: int) -> None:
    """`size`바이트를 실제로 쓴다(덧붙인다). 디스크가 가득 차면 거기서 멈춘다."""
    block, left = _block(), size
    with path.open("ab") as f:
        while left > 0:
            f.write(block[:min(left, MB)])
            left -= MB
        f.flush()


def make_files(now: float | None = None) -> None:
    """평소 상태: 보관 기간이 지난 로그 14개와 작은 오늘 로그. 여유는 약 25%다(ERP의 `erp.log`가 같은 볼륨을 쓴다)."""
    if not volume_ok():
        raise RuntimeError("로그 볼륨이 정한 크기보다 큽니다(루프 볼륨이 붙지 않았을 수 있습니다). 쓰지 않습니다.")
    now = now or time.time()
    for p in LOGS.glob("app-*.log"):
        p.unlink()
    total = shutil.disk_usage(LOGS).total
    today = log_day(now)
    for ago in AGES:
        p = LOGS / f"app-{today - timedelta(days=ago)}.log"
        write_text(p, 4 * MB if ago == 0 else int(total * 0.70 / OLD_FILES))
        os.utime(p, (now - ago * 86400,) * 2)


def disk_bad() -> bool:
    if not volume_ok():
        return False  # 손대지 않는다
    names = {p.name for p in LOGS.glob("app-*.log")}
    # 정리됐거나 만들다 만 상태, 자정·재시드로 시연 날짜가 바뀌어 이름이 어긋난 상태(앞 이름이 쌓이지 않게)도 평소가 아니다
    return free_pct() < FREE_PCT or old_files() < OLD_FILES or names != log_names(time.time())


def set_disk(case: str = "", sleep=time.sleep, now=time.time) -> None:
    """고른 문제가 `disklog`면 오늘 로그를 실제로 키워 여유를 줄이고, 아니면 이상이 남아 있을 때만 평소 상태로 되돌린다."""
    if not volume_ok():
        if case == "disklog":
            raise RuntimeError("로그 볼륨이 정한 크기보다 큽니다(루프 볼륨이 붙지 않았을 수 있습니다). 채우지 않습니다.")
        return
    if bad := disk_bad():
        make_files(now())
    if case != "disklog":
        return
    if bad or now() - LOGS.stat().st_mtime < FRESH_SEC:  # 방금까지 나빴거나 방금 정리됐다. 수집기가 정상을 본 뒤에 나빠져야 새 경보가 난다
        sleep(SEEN_SEC)
    today = LOGS / f"app-{log_day(now())}.log"
    while free_pct() > FREE_FILL:
        write_text(today, 8 * MB)


# ---------------------------------------------------------------- DB

def connect(db: str):
    import pymssql

    return pymssql.connect(server=HOST, port=str(PORT), user=os.environ["PLANTRESPOND_MSSQL_USER"], password=os.environ["PLANTRESPOND_MSSQL_PASSWORD"],
                           database=db, login_timeout=10, timeout=60, charset="UTF-8", autocommit=True)


def used_pct(cur) -> int:
    cur.execute("SELECT cntr_value FROM sys.dm_os_performance_counters WHERE object_name LIKE '%%:Databases%%' "
                "AND counter_name = 'Percent Log Used' AND RTRIM(instance_name) = %s", (DB,))
    return int(cur.fetchone()[0])


def log_pct() -> int:
    with connect("master") as conn:
        return used_pct(conn.cursor())


def backup_log(tries: int = 2) -> None:
    """로그 백업을 백업 서비스에 부탁한다. 실패하면 새 부탁으로 다시 해 본다."""
    why = ""
    for _ in range(tries):
        ok, why = ask_backup.ask()
        if ok:
            return
    raise RuntimeError(f"로그 백업을 받지 못했습니다: {why}")


def fill_log() -> int:
    """대량 입력용 표에 자료를 넣어 로그를 채우고 자료는 비운다(로그는 로그 백업 때까지 남는다). 90%에 닿으면 입력만 멈춘다."""
    with connect(DB) as conn:
        cur = conn.cursor()
        try:
            while (pct := used_pct(cur)) < FILL_PCT:
                cur.execute(f"INSERT {BULK}(pad) SELECT TOP {BATCH_ROWS} 'x' FROM sys.all_objects")
        finally:
            cur.execute(f"TRUNCATE TABLE {BULK}")
        return pct


def log_bad() -> bool:
    return log_pct() >= LOW_PCT


def back_age(cur) -> float:
    """마지막 로그 백업이 몇 초 전인가(없으면 아주 큰 값)."""
    cur.execute("SELECT DATEDIFF(second, MAX(backup_finish_date), GETDATE()) FROM msdb.dbo.backupset WHERE database_name = %s AND type = 'L'", (DB,))
    return float(v) if (v := cur.fetchone()[0]) is not None else 1e9


def set_db(case: str = "", sleep=time.sleep) -> None:
    """고른 문제가 `dblog`면 업무 DB의 로그를 실제로 채우고, 아니면 로그가 찬 채로 남아 있을 때만 로그 백업으로 되돌린다."""
    if log_bad():
        backup_log()
    if case != "dblog":
        return
    with connect("master") as conn:
        if back_age(conn.cursor()) < FRESH_SEC:  # 방금 비워졌다. 수집기가 정상을 본 뒤에 채워야 새 경보가 난다
            sleep(SEEN_SEC)
    try:
        fill_log()
    finally:
        if log_pct() >= STOP_PCT:  # 가득 차면 ERP의 저장이 모두 실패한다. 입력은 이미 멈췄고 비운다
            backup_log()


# ---------------------------------------------------------------- 업무 ERP

ERP_CASE = "erpconf"
ERP_GOOD = "# 업무 ERP의 운영 설정(비밀값은 여기에 두지 않는다)\nERP_ENV=prod\nERP_DOCS=0\n"
ERP_BAD = ERP_GOOD + "ERP_SECRET_KEY=change-me-long-random-secret\n"  # 저장소에 공개된 개발용 값. 운영에서는 ERP가 시작을 거절한다


def erp_up() -> bool:
    return http_up(f"http://127.0.0.1:{svc.ERP_PORT}/api/v1/health")


def erp_changed() -> bool:
    p = svc.ERP_CONF / "erp.env"
    return p.exists() and p.read_text(encoding="utf-8") != ERP_GOOD


def touched(now: float) -> float:
    """설정이나 다시 시작 부탁을 마지막으로 적은 지 몇 초."""
    at = [p.stat().st_mtime for n in ("erp.env", "erp.want") if (p := svc.ERP_CONF / n).exists()]
    return now - max(at) if at else 1e9


def write_erp(text: str) -> None:
    svc.put(svc.ERP_CONF / "erp.env", text)
    if not svc.ask("erp", True):
        raise RuntimeError("업무 ERP의 관리 프로그램이 답하지 않는다")


def set_erp(case: str = "", sleep=time.sleep, now=time.time) -> None:
    """고른 문제가 `erpconf`면 업무 ERP를 실제로 멈추고, 아니면 바뀐 설정이 남아 있을 때만 되돌린다."""
    svc.put(svc.ERP_CONF / "erp.env.good", ERP_GOOD)
    if not (svc.ERP_CONF / "erp.env").exists():
        svc.put(svc.ERP_CONF / "erp.env", ERP_GOOD)  # 처음 한 번. 컨테이너의 환경 변수와 같은 값이라 다시 시작하지 않는다
    elif erp_changed():
        write_erp(ERP_GOOD)
    if case != ERP_CASE:
        return
    if touched(now()) < 60:  # 방금까지 멈춰 있었다. 수집기가 정상을 보고 나서 멈춰야 새 경보가 난다
        for _ in range(60):
            if erp_up():
                break
            sleep(1)
        sleep(SEEN_SEC)
    write_erp(ERP_BAD)


# ---------------------------------------------------------------- 장비(gear/acts.py)

def http_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:  # noqa: S310  이 컨테이너 안의 주소만
            return r.status == 200
    except OSError:
        return False


def gear_dirty() -> bool:
    return any(acts.dirty(c) for c in acts.CASES)


def set_gear(case: str = "") -> None:
    """고른 문제가 장비의 것이면 일으키고(acts.start가 다른 장비 문제를 먼저 되돌린다), 아니면 남은 것을 되돌린다."""
    if case in acts.CASES and GEAR_ON:
        acts.start(case)
    else:
        acts.undo_all()


# ---------------------------------------------------------------- 원격 접속 계정과 방화벽

PG = os.environ.get("LAB_PG_DIR", "/run/gear-pg")  # 장비의 원격 접속 게이트웨이 DB(소켓 peer 인증: root → guacamole)


def psql(sql: str) -> str:
    p = subprocess.run(["psql", "-h", PG, "-U", "guacamole", "-d", "guacamole", "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", sql], capture_output=True, timeout=10)
    if p.returncode:
        raise RuntimeError("원격 접속 게이트웨이 DB가 답하지 않는다")
    return p.stdout.decode()


def db_up() -> bool:
    """게이트웨이 DB가 떠 있는가. 꺼져 있으면(장비를 끈 서버) 풀 잠금도 없다: 자료가 메모리에만 있어 다시 뜨면 처음 상태다."""
    return Path(PG, ".s.PGSQL.5432").exists()


def locked() -> bool:
    return db_up() and psql("SELECT count(*) FROM guacamole_user WHERE disabled").strip() != "0"


def unlock(case: str = "") -> None:
    if db_up():
        psql("UPDATE guacamole_user SET disabled = false WHERE disabled")


def open_wall(case: str = "") -> None:
    """화면에서 건 차단과 분리를 푼다(바탕 규칙 lab.nft는 그대로). 아직 건 적이 없으면 표가 없다."""
    for s in ("blocked", "isolated"):
        subprocess.run(["nft", "flush", "set", "inet", "hubctl", s], capture_output=True, timeout=10)


# ---------------------------------------------------------------- 돌보기

class Spot:
    """비워진 지 `again`초가 지나면 다시 채운다. 처음 볼 때는 바로 채운다. `always`면 조사가 시작될 때 비었든 아니든 다시 만든다."""

    def __init__(self, name: str, empty, fill, clock=time.monotonic, always: bool = False, again: float = AGAIN_SEC, cases=()):
        self.name, self.empty, self.fill, self.clock, self.always, self.again = name, empty, fill, clock, always, again
        self.cases = frozenset(cases)  # 이 자리가 일으키는 문제
        self.since: float | None = None
        self.first = True

    def tick(self, at_once: bool = False, case: str = "") -> bool:
        if not (self.always and (at_once or self.first)) and not self.empty():
            self.since, self.first = None, False
            return False
        now = self.clock()
        self.since = now if self.since is None else self.since
        if not self.first and not at_once and now - self.since < self.again:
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


def round_(spots: list[Spot], at_once: bool, case: str) -> None:
    """한 바퀴. 고른 문제를 일으키는 자리는 맨 뒤에 돌고, 앞의 자리를 되돌리지 못했으면 일으키지 않는다."""
    failed = False
    for s in sorted(spots, key=lambda s: case in s.cases):
        if failed and case in s.cases:
            log.warning("실습 자리 %s: 앞의 자리를 되돌리지 못해 %s를 시작하지 않습니다", s.name, case)
            continue
        try:
            s.tick(at_once, case)
        except Exception as e:  # noqa: BLE001 - 실습 자리의 오류가 조치 서버를 멈추지 않는다
            failed = failed or (at_once and case not in s.cases)
            log.warning("실습 자리 %s: %s: %s", s.name, type(e).__name__, str(e)[:200])


def keep(spots: list[Spot], every: float = 20) -> None:
    seen, at_once = asked(), False
    while True:
        round_(spots, at_once, case_now() if at_once else "")
        if at_once := wait(seen, every):
            seen = asked()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    spots = [Spot("업무 ERP", erp_changed, set_erp, always=True, again=ERP_BACK_SEC, cases=[ERP_CASE]), Spot("방화벽", lambda: False, open_wall, always=True),
             Spot("원격 접속 계정", locked, unlock, always=True), Spot("장비", gear_dirty, set_gear, always=True, again=ERP_BACK_SEC, cases=acts.CASES),
             Spot("로그 볼륨", disk_bad, set_disk, always=True, again=ERP_BACK_SEC, cases=["disklog"]),
             Spot("업무 DB 로그", log_bad, set_db, always=True, again=ERP_BACK_SEC, cases=["dblog"]),
             Spot("업무 DB 로그 안전장치", lambda: log_pct() >= STOP_PCT, backup_log, again=0)]  # 체험 중이 아닐 때도 90%에 닿으면 바로 백업을 부탁한다(실패하면 20초 뒤 다시)
    threading.Thread(target=acts.serve, daemon=True).start()  # 장비 사내 DNS의 상태 주소(127.0.0.1:8053/dns, PLANTRESPOND_SERVICES)
    threading.Thread(target=keep, args=(spots,), daemon=True).start()
    asyncio.run(respond_side())


if __name__ == "__main__":
    main()
