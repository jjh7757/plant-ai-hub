"""장비 다섯: 방화벽(nftables), 원격 접속 계정 DB(Guacamole, PostgreSQL), 정해 둔 서비스(컨테이너, 설정 파일), DB 로그 백업(SQL Server), 정해 둔 폴더의 오래된 파일.

- 방화벽은 **자기 표 `inet hubctl`만** 만들고 고친다. 원래 규칙(`netlab`이 정의에서 만든 것)은 건드리지 않는다.
  우선순위가 앞서서(-10) 이미 열린 연결도 바로 끊기고, 원소마다 시간이 있어 지나면 방화벽이 스스로 푼다.
- 값은 셸을 거치지 않는다. 주소는 `IPv4Address`로 읽은 것만, 계정은 정해진 글자만 받고 psql 변수로 넘긴다.
- 조치한 뒤 장비에서 다시 읽어 확인한다. 명령이 성공했다는 것만으로 됐다고 하지 않는다.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
import stat
import subprocess
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path

from .config import CleanRule, ConfigFile

log = logging.getLogger("plantrespond")

Run = Callable[[list[str], str], tuple[int, str, str]]

ACCOUNT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$")
SCHEMA = """\
table inet hubctl {
    set blocked { type ipv4_addr; flags timeout; counter; }
    set isolated { type ipv4_addr; flags timeout; counter; }
    chain forward {
        type filter hook forward priority -10; policy accept;
        ip saddr @blocked log group 1 counter drop comment "hub-blocked"
        ip daddr @blocked log group 1 counter drop comment "hub-blocked"
        ip saddr @isolated log group 1 counter drop comment "hub-isolated"
        ip daddr @isolated log group 1 counter drop comment "hub-isolated"
    }
}
"""


class DeviceError(Exception):
    """장비가 거절했거나 닿지 않는다. 메시지는 화면에 보여도 되는 글."""


def run(args: list[str], stdin: str, timeout: int = 40) -> tuple[int, str, str]:
    try:
        p = subprocess.run(args, input=stdin.encode(), capture_output=True, timeout=timeout)  # 바이트로: 윈도우의 글 모드는 줄바꿈을 CRLF로 바꿔 nft가 거절한다
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", type(e).__name__
    return p.returncode, p.stdout.decode("utf-8", "replace").replace("\r\n", "\n"), p.stderr.decode("utf-8", "replace")


class Firewall:
    def __init__(self, where: str, run: Run = run):
        self.cmd = ["nft"] if where == "local" else ["docker", "exec", "-i", where.removeprefix("docker:"), "nft"]
        self.run = run

    def _nft(self, *args: str, stdin: str = "", what: str) -> str:
        rc, out, err = self.run([*self.cmd, *args], stdin)
        if rc != 0:
            raise DeviceError(f"방화벽이 거절했습니다({what}): {(err.strip().splitlines() or ['응답 없음'])[0][:200]}")
        return out

    def ensure(self) -> None:
        if self.run([*self.cmd, "list", "table", "inet", "hubctl"], "")[0] != 0:
            self._nft("-f", "-", stdin=SCHEMA, what="조치용 표")

    def members(self, name: str) -> dict[str, tuple[int | None, int]]:
        """주소 → (풀리기까지 남은 초, 그동안 막은 패킷 수)."""
        doc = json.loads(self._nft("-j", "list", "set", "inet", "hubctl", name, what="조회"))
        rows = next((x["set"].get("elem") or [] for x in doc["nftables"] if "set" in x), [])
        out: dict[str, tuple[int | None, int]] = {}
        for e in rows:
            v = e["elem"] if isinstance(e, dict) else {"val": e}
            out[v["val"]] = v.get("expires"), (v.get("counter") or {}).get("packets") or 0
        return out

    def put(self, name: str, ip: IPv4Address, minutes: int) -> bool:
        """막는다. 이미 있으면 시간을 새로 준다(지우고 넣기를 한 묶음으로)."""
        self.ensure()
        old = f"delete element inet hubctl {name} {{ {ip} }}\n" if str(ip) in self.members(name) else ""
        self._nft("-f", "-", stdin=f"{old}add element inet hubctl {name} {{ {ip} timeout {int(minutes)}m }}\n", what="차단 규칙")
        return str(ip) in self.members(name)

    def drop(self, name: str, ip: IPv4Address) -> bool:
        self.ensure()
        if str(ip) in self.members(name):
            self._nft("-f", "-", stdin=f"delete element inet hubctl {name} {{ {ip} }}\n", what="해제")
        return str(ip) not in self.members(name)


class RemoteAccounts:
    def __init__(self, container: str, run: Run = run):
        at = ["psql", "-h", container.removeprefix("socket:")] if container.startswith("socket:") else ["docker", "exec", "-i", container, "psql"]
        self.cmd = [*at, "-U", "guacamole", "-d", "guacamole", "-XAtq", "-v", "ON_ERROR_STOP=1"]
        self.run = run

    def _sql(self, sql: str, account: str | None = None) -> list[list[str]]:
        rc, out, err = self.run([*self.cmd, *(["-v", f"acct={account}"] if account else []), "-F", "\t", "-f", "-"], sql)
        if rc != 0:
            raise DeviceError(f"원격 접속 계정 DB가 답하지 않았습니다: {(err.strip().splitlines() or ['응답 없음'])[0][:200]}")
        return [ln.split("\t") for ln in out.splitlines() if ln]

    def locked(self) -> list[str]:
        return [r[0] for r in self._sql("SELECT e.name FROM guacamole_user u JOIN guacamole_entity e USING (entity_id) WHERE u.disabled ORDER BY 1;")]

    def sessions(self) -> list[dict]:
        return [{"user": r[0], "from": r[1], "since": r[2]} for r in self._sql(
            "SELECT username, coalesce(remote_host, ''), to_char(start_date AT TIME ZONE 'Asia/Seoul', 'YYYY-MM-DD\"T\"HH24:MI:SS') "
            "FROM guacamole_connection_history WHERE end_date IS NULL ORDER BY start_date;")]

    def set_locked(self, account: str, on: bool) -> bool:
        rows = self._sql("UPDATE guacamole_user u SET disabled = " + ("true" if on else "false") + " FROM guacamole_entity e "
                         "WHERE e.entity_id = u.entity_id AND e.type = 'USER' AND e.name = :'acct' RETURNING e.name;", account)
        if not rows:
            raise DeviceError("원격 접속 서버에 그 계정이 없습니다.")
        return (account in self.locked()) == on


def http_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as r:  # noqa: S310  설정에 적은 주소만
            return r.status == 200
    except (OSError, ValueError):
        return False


class Services:
    """설정에 적은 서비스만 다시 시작한다. 컨테이너가 떴다는 것으로 끝내지 않고 상태 주소가 답할 때까지 본다. 로그는 컨테이너에 그대로 남는다."""

    def __init__(self, rows: tuple[tuple[str, str, str], ...], run: Run = run, up: Callable[[str], bool] = http_up, wait_sec: float = 45,
                 cmd: tuple[str, ...] = ("docker", "restart", "-t", "10"), configs: tuple[ConfigFile, ...] = ()):
        self.rows = {name: (box, url) for name, box, url in rows}
        self.run, self.up, self.wait_sec, self.cmd = run, up, wait_sec, list(cmd)
        self.configs = {c.name: c for c in configs}

    def state(self) -> list[dict]:
        return [{"name": n, "up": self.up(url)} for n, (_, url) in self.rows.items()]

    def restart(self, name: str) -> bool:
        box, url = self.rows[name]
        rc, _, err = self.run([*self.cmd, box], "")
        if rc != 0:
            raise DeviceError(f"서비스를 다시 시작하지 못했습니다: {(err.strip().splitlines() or ['응답 없음'])[0][:200]}")
        end = time.monotonic() + self.wait_sec
        while not (ok := self.up(url)) and time.monotonic() < end:
            time.sleep(1)
        return ok

    def changed(self, name: str) -> bool:
        """설정 파일이 정상본과 다른가."""
        c = self.configs[name]
        try:
            return Path(c.path).read_bytes() != Path(c.good).read_bytes()
        except OSError as e:
            raise DeviceError(f"{name}의 설정 파일을 읽지 못했습니다({type(e).__name__}).") from None

    def config_state(self) -> tuple[list[dict], list[str]]:
        rows, errors = [], []
        for name in self.configs:
            try:
                rows.append({"name": name, "changed": self.changed(name)})
            except DeviceError as e:
                errors.append(str(e))
        return rows, errors

    def revert(self, name: str) -> tuple[bool, str]:
        """설정 파일을 정상본으로 바꾸고 다시 시작해 답할 때까지 본다. 바꾸기 전 파일은 옆에 `.replaced`로 남긴다(원인을 볼 때 쓴다)."""
        c, was = self.configs[name], self.changed(name)
        file = os.path.basename(c.path)
        if was:
            try:
                keep, new = Path(c.path + ".replaced"), Path(c.path + ".new")
                keep.write_bytes(Path(c.path).read_bytes())
                new.write_bytes(Path(c.good).read_bytes())
                os.replace(new, c.path)  # 반만 쓰인 설정으로 시작하는 일이 없게 한 번에 바꾼다
            except OSError as e:
                raise DeviceError(f"{file}을(를) 바꾸지 못했습니다({type(e).__name__}).") from None
        ok = self.restart(name)
        did = f"설정({file})을 바뀌기 전으로 되돌리고 다시 시작했습니다." if was else f"설정({file})이 이미 바뀌기 전과 같아 다시 시작만 했습니다."
        return ok and not self.changed(name), did + (" 서비스가 정상으로 응답합니다." if ok else " 하지만 서비스가 아직 답하지 않습니다.")


# ---------------------------------------------------------------- DB 로그 백업

BACKUP_TIMEOUT = 90  # 초. 백업 명령이 이 안에 끝나지 않으면 실패로 본다
VERIFY_SEC = 20  # 백업이 끝난 뒤 사용률이 내려갔는지 다시 읽는 최대 시간
VERIFY_POLL = 2
FULL_PCT = 80.0  # 이 이상이면 아직 부족하다(수집기의 경보 기준과 같다)
MB = 1024 ** 2
GB = 1024 ** 3


@dataclass
class LogState:
    used_pct: float
    log_mb: float | None
    wait: str  # 직접 판정한 이유(`judge_wait`)
    wait_raw: str = ""


@dataclass
class TranInfo:
    open_min: float  # 분으로 자르지 않는다: 방금 한 백업과 방금 열린 트랜잭션의 앞뒤를 가려야 한다
    log_mb: float


def judge_wait(raw: str, recovery: str, used_pct: float, log_mb: float | None, last_log_min_ago: float | None,
               trans: list[TranInfo]) -> str:
    """로그를 비우지 못하는 이유를 직접 정한다(설계 AI 11 1.1절). `log_reuse_wait_desc`는 마지막으로 비우려 했을 때의 값이라
    로그가 찼는데 `NOTHING`, 열린 작업이 붙잡고 있는데 `LOG_BACKUP`이 나온다(2026-12-16 실측).
    수집기 `plantcollect/capacity.py`의 `judge_wait`와 같은 규칙이다(따로 배포되어 복사했다. 고치면 둘 다).

    `trans`는 로그를 쓴 열린 트랜잭션 전부. 1) 하나라도 마지막 로그 백업보다 먼저 열렸거나(백업 이력이 없으면 이 조건은 보지 않는다)
    혼자서 지금 쓰는 로그(사용률 x 로그 크기)의 절반 이상을 썼으면 `ACTIVE_TRANSACTION`. 2) 아니고 복구 모델이 FULL이며 `raw`가
    `NOTHING`·`LOG_BACKUP`·`ACTIVE_TRANSACTION`·`CHECKPOINT`이거나 비었으면 `LOG_BACKUP`. 3) 그 밖은 `raw` 그대로.
    """
    in_use = used_pct / 100 * log_mb if log_mb else None
    for t in trans:
        if last_log_min_ago is not None and t.open_min > last_log_min_ago:
            return "ACTIVE_TRANSACTION"
        if in_use and t.log_mb >= in_use / 2:
            return "ACTIVE_TRANSACTION"
    if recovery == "FULL" and raw in ("NOTHING", "LOG_BACKUP", "ACTIVE_TRANSACTION", "CHECKPOINT", ""):
        return "LOG_BACKUP"
    return raw


def sql_reader(host: str, port: int, user: str, password: str) -> Callable[[], dict[str, LogState]]:
    """DB 이름 → 로그 상태. 서버 수준 보기만 읽는다(VIEW SERVER STATE). SQL 문장은 읽지 않는다. 시험은 이 읽기를 바꿔 끼운다."""

    def read() -> dict[str, LogState]:
        import pymssql  # 늦게 불러온다(드라이버가 없어도 다른 장비는 돈다)

        try:
            conn = pymssql.connect(server=host, port=str(port), user=user, password=password, database="master",
                                   login_timeout=10, timeout=30, charset="UTF-8")
        except Exception as e:  # noqa: BLE001 - 드라이버 예외는 종류가 많다
            raise DeviceError(f"SQL Server에 연결하지 못했습니다({type(e).__name__}).") from None
        try:
            cur = conn.cursor()
            cur.execute("SELECT GETDATE()")
            now = cur.fetchone()[0]
            cur.execute("SELECT name, log_reuse_wait_desc, recovery_model_desc FROM sys.databases "
                        "WHERE database_id > 4 AND state_desc = 'ONLINE'")
            dbs = {r[0]: [str(r[1] or ""), str(r[2] or ""), -1.0, None, None] for r in cur.fetchall()}  # 원래 이유, 복구 모델, 사용률, 크기, 마지막 로그 백업
            cur.execute("SELECT RTRIM(instance_name), RTRIM(counter_name), cntr_value FROM sys.dm_os_performance_counters "
                        "WHERE object_name LIKE '%:Databases%' AND counter_name IN ('Percent Log Used','Log File(s) Size (KB)')")
            for name, counter, val in cur.fetchall():
                if name in dbs:
                    dbs[name][2 if counter == "Percent Log Used" else 3] = float(val) if counter == "Percent Log Used" else round(val / 1024, 1)
            cur.execute("SELECT database_name, MAX(backup_finish_date) FROM msdb.dbo.backupset WHERE type = 'L' GROUP BY database_name")
            for name, at in cur.fetchall():
                if name in dbs and at is not None:
                    dbs[name][4] = max(0.0, (now - at).total_seconds() / 60)
            cur.execute("SELECT DB_NAME(dt.database_id), st.session_id, dt.database_transaction_begin_time, dt.database_transaction_log_bytes_used "
                        "FROM sys.dm_tran_database_transactions dt "
                        "JOIN sys.dm_tran_session_transactions st ON st.transaction_id = dt.transaction_id "
                        "JOIN sys.dm_exec_sessions s ON s.session_id = st.session_id "
                        "WHERE dt.database_id > 4 AND s.is_user_process = 1 AND dt.database_transaction_begin_time IS NOT NULL")
            trans: dict[tuple[str, int], TranInfo] = {}
            for db, sid, begin, used in cur.fetchall():
                if db in dbs:
                    m, mb = max(0.0, (now - begin).total_seconds() / 60), (used or 0) / MB
                    t = trans.setdefault((db, sid), TranInfo(m, 0.0))
                    t.open_min, t.log_mb = max(t.open_min, m), t.log_mb + mb
            return {n: LogState(v[2], v[3], judge_wait(v[0], v[1], v[2], v[3], v[4], [t for (d, _), t in trans.items() if d == n]), v[0])
                    for n, v in dbs.items() if v[2] >= 0}
        except DeviceError:
            raise
        except Exception as e:  # noqa: BLE001
            raise DeviceError(f"SQL Server에서 로그 상태를 읽지 못했습니다({type(e).__name__}).") from None
        finally:
            conn.close()

    return read


def run_backup(args: list[str], stdin: str) -> tuple[int, str, str]:
    return run(args, stdin, BACKUP_TIMEOUT)


def _pct(before: float, after: float) -> tuple[str, str]:
    a, b = f"{before:.0f}", f"{after:.0f}"
    return (f"{before:.1f}", f"{after:.1f}") if a == b else (a, b)


class LogBackup:
    """정해 둔 DB의 로그 백업. 명령은 설정에 적은 것 뒤에 `log --only <DB>`만 붙이고 셸을 거치지 않는다(복구용 로그의 순서가 끊기지 않게 `plantbackup`으로)."""

    def __init__(self, cmd: tuple[str, ...], dbs: tuple[str, ...], read: Callable[[], dict[str, LogState]], run: Run = run_backup,
                 verify_sec: float = VERIFY_SEC, poll_sec: float = VERIFY_POLL, sleep: Callable[[float], None] = time.sleep):
        self.cmd, self.dbs, self.read, self.run = list(cmd), dbs, read, run
        self.verify_sec, self.poll_sec, self.sleep = verify_sec, poll_sec, sleep
        self._lock = threading.Lock()

    def state(self) -> list[dict]:
        rows = self.read()
        return [{"name": d, "used_pct": s.used_pct, "log_mb": s.log_mb, "wait": s.wait} for d in self.dbs if (s := rows.get(d))]

    def backup(self, db: str) -> tuple[bool, str]:
        """(확인됨, 문장). 확인은 DB에서 사용률을 다시 읽어서 한다.

        성공: 백업한 뒤 사용률이 경보 기준(80%)보다 낮을 때. 조금 내려갔어도 아직 기준을 넘으면 문제가 풀린 것이 아니므로 성공이라 하지 않는다."""
        if not self._lock.acquire(blocking=False):
            raise DeviceError("다른 로그 백업이 실행 중입니다.")
        try:
            before = self._get(db)
            rc, _, err = self.run([*self.cmd, "log", "--only", db], "")
            if rc != 0:
                why = f"({err.strip()})" if rc == 127 and re.fullmatch(r"\w{1,40}", err.strip()) else ""
                if rc == 127 and err.strip() == "TimeoutExpired":
                    raise DeviceError(f"로그 백업이 {BACKUP_TIMEOUT}초 안에 끝나지 않았습니다.")
                raise DeviceError(f"로그 백업 명령이 실패했습니다(종료 코드 {rc}){why}.")
            end, after = time.monotonic() + self.verify_sec, before
            while True:
                try:
                    after = self._get(db)
                except DeviceError as e:
                    raise DeviceError(f"로그 백업은 끝났지만 사용률을 다시 읽지 못했습니다: {e}") from None
                if after.used_pct < min(before.used_pct, FULL_PCT) or time.monotonic() >= end:
                    break
                self.sleep(self.poll_sec)
            if after.used_pct < FULL_PCT:
                if after.used_pct >= before.used_pct:
                    return True, f"로그를 백업했습니다. 로그 사용률은 {after.used_pct:.0f}%입니다."
                a, b = _pct(before.used_pct, after.used_pct)
                return True, f"로그 사용률이 {a}%에서 {b}%로 내려갔습니다."
            if after.wait == "ACTIVE_TRANSACTION":
                return False, f"로그 백업은 끝났지만 로그가 비워지지 않았습니다(사용률 {after.used_pct:.0f}%). 끝나지 않은 작업이 로그를 붙잡고 있습니다."
            return False, (f"로그 백업은 끝났지만 로그가 아직 부족합니다(사용률 {after.used_pct:.0f}%, "
                           f"비우지 못하는 이유 {after.wait if re.fullmatch(r'[A-Z_]{1,40}', after.wait) else '확인 필요'}).")
        finally:
            self._lock.release()

    def _get(self, db: str) -> LogState:
        s = self.read().get(db)
        if s is None:
            raise DeviceError("SQL Server에서 그 DB의 로그 상태를 찾지 못했습니다.")
        return s


# ---------------------------------------------------------------- 오래된 파일 정리

def _size(n: float) -> str:
    return f"{n / GB:.1f}GB" if n >= GB else f"{n / MB:.1f}MB"


class Folders:
    """설정한 폴더 바로 아래의 오래된 파일만 지운다. **되돌릴 수 없다.**

    지우는 파일은 모두 이 조건을 지킨다: 폴더 바로 아래, 패턴(fnmatch)에 맞는 이름, 일반 파일, 심볼릭 링크 아님, 수정 시각이 보관일보다 오래됨.
    하위 폴더는 건드리지 않는다. 지우기 직전에 파일마다 같은 조건을 다시 확인한다(목록을 만든 뒤 바뀐 파일을 지우지 않기 위해).
    설정한 폴더 자체가 링크나 정션이면 링크 밖의 파일을 지울 수 있어 거절한다."""

    def __init__(self, rules: tuple[CleanRule, ...], now: Callable[[], float] = time.time):
        self.rules = {r.name: r for r in rules}
        self.now = now
        self._lock = threading.Lock()

    def _old(self, r: CleanRule) -> list[tuple[str, int]]:
        """(경로, 크기)들. 지울 수 있는 것만."""
        if os.path.islink(r.path) or getattr(os.path, "isjunction", lambda _: False)(r.path):
            raise DeviceError(f"폴더 {r.name}이(가) 링크라 조치 서버가 거절했습니다.")
        limit = self.now() - r.keep_days * 86400
        out: list[tuple[str, int]] = []
        try:
            with os.scandir(r.path) as it:
                for e in it:
                    try:
                        if e.is_symlink() or not e.is_file(follow_symlinks=False) or not fnmatch.fnmatch(e.name, r.pattern):
                            continue
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISREG(st.st_mode) and st.st_mtime < limit:
                        out.append((e.path, st.st_size))
        except OSError as ex:
            raise DeviceError(f"폴더 {r.name}을(를) 읽지 못했습니다({type(ex).__name__}).") from None
        return out

    def state(self) -> tuple[list[dict], list[str]]:
        """(폴더 상태들, 읽지 못한 까닭들). 한 폴더가 틀려도 다른 폴더는 본다."""
        rows, errors = [], []
        for r in self.rules.values():
            try:
                old = self._old(r)
            except DeviceError as e:
                errors.append(str(e))
                continue
            rows.append({"name": r.name, "old_files": len(old), "old_mb": round(sum(n for _, n in old) / MB, 1), "keep_days": r.keep_days})
        return rows, errors

    def clean(self, name: str) -> tuple[bool, str]:
        r = self.rules[name]
        if not self._lock.acquire(blocking=False):
            raise DeviceError("다른 파일 정리가 실행 중입니다.")
        try:
            limit = self.now() - r.keep_days * 86400
            deleted = failed = freed = 0
            for path, size in self._old(r):
                try:  # 지우기 직전에 다시 확인한다
                    st = os.lstat(path)
                    if (not stat.S_ISREG(st.st_mode) or os.path.dirname(path) != r.path or not fnmatch.fnmatch(os.path.basename(path), r.pattern)
                            or st.st_mtime >= limit):
                        continue
                    os.unlink(path)
                    deleted += 1
                    freed += size
                except OSError:
                    failed += 1
            remaining = len(self._old(r))
            log.info("파일 정리 %s: 지움 %d, 못 지움 %d, 남음 %d", name, deleted, failed, remaining)
            if remaining:
                return False, f"파일 {deleted}개를 지웠고 {remaining}개가 남았습니다(지우지 못한 것 {failed}개)."
            return True, f"파일 {deleted}개, {_size(freed)}를 지웠습니다." if deleted else "지울 파일이 없습니다."
        finally:
            self._lock.release()
