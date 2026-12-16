"""용량 기록(IF-AI-25 종류 `용량`, 설계 `docs/설계/50-AI/11-용량-부족.md` 2절): DB 로그와 폴더가 왜 차는지 조사할 재료.

| `service` | 원본 | 보내는 때 |
|---|---|---|
| `db-log` | SQL Server `sys.databases`(`log_reuse_wait_desc`은 `wait_raw`에 두고 `wait`는 `judge_wait`로 직접 판정), 성능 카운터, `msdb.dbo.backupset` | 사용률이 1%p 이상 바뀌었거나 이유가 바뀌었거나 10분이 지났을 때 |
| `db-tran` | 열린 트랜잭션(`sys.dm_tran_*`, `sys.dm_exec_sessions`). 열린 지 5분이 넘었거나 로그를 10MB 넘게 쓴 것만, DB마다 로그를 많이 쓴 순서로 다섯까지 | 목록이 바뀌었거나 10분이 지났을 때 |
| `folder` | `PLANTCOLLECT_FOLDERS`의 폴더 바로 아래 일반 파일(심볼릭 링크는 건너뜀) | 크기가 1% 이상 바뀌었거나 보관 기간이 지난 파일 수가 바뀌었거나 10분이 지났을 때 |

- 로그인은 `monitor_op`(VIEW SERVER STATE)뿐이다. **SQL 문장(`dm_exec_sql_text`)은 읽지도 보내지도 않는다**(업무 자료가 들어 있을 수 있다).
  세션은 앱 DB의 사용자가 아니어도 서버 수준 보기로 보인다.
- 경과 시간은 서버 시계(`GETDATE()`)로 잰다(수집기와 DB 서버의 시계가 다를 수 있다).
- 로그인 계정·프로그램·파일 이름은 남이 정할 수 있는 글이다. 만들기는 `Maker.make`(`word`·`mask`·`clean_values`)를 거치고, 글에 넣기 전에 구분자(`·`)를 바꾼다.
- 지난 값(마지막으로 보낸 크기·사용률)은 커서(`state.data["rec"]`)에 둔다. `Ctx.done`이므로 허브가 받은 뒤에만 앞으로 간다.
"""

from __future__ import annotations

import fnmatch
import os
import stat
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from .checks.mail import ReadError
from .config import Config
from .model import iso

if TYPE_CHECKING:  # records가 이 모듈을 불러오므로 실행 때는 불러오지 않는다
    from .records import Ctx

CAP_EVERY = timedelta(minutes=10)  # 바뀌지 않아도 이만큼마다 다시 보낸다
PCT_STEP = 1.0  # 로그 사용률이 이만큼(%p) 바뀌면 바로 보낸다
FOLDER_STEP = 0.01  # 폴더 크기가 이만큼(비율) 바뀌면 바로 보낸다
TRAN_MIN_OPEN = 5  # 분
TRAN_MIN_LOG_MB = 10.0
TRAN_PER_DB = 5
NAME_MAX = 40  # 글에 적는 이름(파일·프로그램)의 상한
GB = 1024 ** 3
MB = 1024 ** 2


# ---------------------------------------------------------------- 읽은 값

@dataclass
class DbLog:
    name: str
    used_pct: float
    log_mb: float | None
    wait: str  # 직접 판정한 이유(`judge_wait`)
    last_log_min_ago: float | None  # 이력이 없으면 None. 분으로 자르지 않는다(트랜잭션과 앞뒤를 가린다). 글에 적을 때만 자른다
    wait_raw: str = ""  # `sys.databases.log_reuse_wait_desc` 그대로
    recovery: str = "FULL"


@dataclass
class Tran:
    db: str
    session_id: int
    login: str
    client: str
    program: str
    status: str
    open_min: float
    log_mb: float


def judge_wait(raw: str, recovery: str, used_pct: float, log_mb: float | None, last_log_min_ago: float | None,
               trans: list[Tran]) -> str:
    """로그를 비우지 못하는 이유를 직접 정한다(설계 AI 11 1.1절). `log_reuse_wait_desc`는 **마지막으로 비우려 했을 때**의 값이라
    로그가 67% 찼는데 `NOTHING`, 열린 작업이 붙잡고 있는데 `LOG_BACKUP`이 나온다(2026-12-16 실측).
    조치 서버 `plantrespond/devices.py`의 `judge_wait`와 같은 규칙이다(따로 배포되어 복사했다. 고치면 둘 다).

    `trans`는 로그를 쓴 열린 트랜잭션 **전부**(5분·10MB 기준으로 거르기 전).
    1. 하나라도 마지막 로그 백업보다 먼저 열렸거나(백업 이력이 없으면 이 조건은 보지 않는다), 혼자서 지금 쓰는 로그(사용률 × 로그 크기)의
       절반 이상을 썼으면 `ACTIVE_TRANSACTION`.
    2. 아니고 복구 모델이 FULL이며 `raw`가 `NOTHING`·`LOG_BACKUP`·`ACTIVE_TRANSACTION`·`CHECKPOINT`이거나 비었으면 `LOG_BACKUP`.
    3. 그 밖(`REPLICATION` 등, 복구 모델이 FULL이 아닌 DB)은 `raw` 그대로.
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


@dataclass
class SqlSnap:
    dbs: list[DbLog] = field(default_factory=list)
    trans: list[Tran] = field(default_factory=list)


@dataclass
class FolderScan:
    total_bytes: int
    files: int
    largest: tuple[str, int] | None  # (이름, 바이트)
    old_files: int
    old_bytes: int


def read_sql(cfg: Config) -> SqlSnap:
    """서버 수준 보기만 읽는다. 문장·계획은 읽지 않는다. 시험은 이 함수를 바꿔 끼운다."""
    import pymssql  # 늦게 불러온다

    try:
        conn = pymssql.connect(server=cfg.mssql_host, port=str(cfg.mssql_port), user=cfg.mssql_user,
                               password=cfg.mssql_password, database="master", login_timeout=10, timeout=30, charset="UTF-8")
    except Exception as e:  # noqa: BLE001 - 드라이버 예외는 종류가 많다
        raise ReadError(f"SQL 연결 실패 {type(e).__name__}") from None
    try:
        cur = conn.cursor()
        cur.execute("SELECT GETDATE()")
        server_now = cur.fetchone()[0]
        cur.execute("SELECT name, log_reuse_wait_desc, recovery_model_desc FROM sys.databases WHERE database_id > 4 AND state_desc = 'ONLINE' ORDER BY name")
        dbs = {r[0]: DbLog(r[0], -1.0, None, "", None, str(r[1] or ""), str(r[2] or "")) for r in cur.fetchall()}
        cur.execute("SELECT RTRIM(instance_name), RTRIM(counter_name), cntr_value FROM sys.dm_os_performance_counters "
                    "WHERE object_name LIKE '%:Databases%' AND counter_name IN ('Percent Log Used','Log File(s) Size (KB)')")
        for name, counter, val in cur.fetchall():
            if (d := dbs.get(name)) is not None:
                if counter == "Percent Log Used":
                    d.used_pct = float(val)
                else:
                    d.log_mb = round(val / 1024, 1)
        cur.execute("SELECT database_name, MAX(backup_finish_date) FROM msdb.dbo.backupset WHERE type = 'L' GROUP BY database_name")
        for name, at in cur.fetchall():
            if (d := dbs.get(name)) is not None and at is not None:
                d.last_log_min_ago = max(0.0, (server_now - at).total_seconds() / 60)
        # 로그를 쓴 트랜잭션만(`database_transaction_begin_time`이 있는 것이 로그를 쓴 것). 문장은 읽지 않는다.
        cur.execute("SELECT DB_NAME(dt.database_id), st.session_id, s.login_name, s.host_name, s.program_name, s.status, "
                    "dt.database_transaction_begin_time, dt.database_transaction_log_bytes_used "
                    "FROM sys.dm_tran_database_transactions dt "
                    "JOIN sys.dm_tran_session_transactions st ON st.transaction_id = dt.transaction_id "
                    "JOIN sys.dm_exec_sessions s ON s.session_id = st.session_id "
                    "WHERE dt.database_id > 4 AND s.is_user_process = 1 AND dt.database_transaction_begin_time IS NOT NULL")
        agg: dict[tuple[str, int], Tran] = {}
        for db, sid, login, host, prog, status, begin, used in cur.fetchall():
            if db not in dbs or begin is None:
                continue
            open_min = max(0.0, (server_now - begin).total_seconds() / 60)
            t = agg.get((db, sid))
            if t is None:
                agg[(db, sid)] = Tran(db, int(sid), str(login or ""), str(host or ""), str(prog or ""), str(status or ""),
                                      open_min, (used or 0) / MB)
            else:  # 한 세션이 같은 DB에 트랜잭션이 여럿이면 가장 오래된 시간·로그 합계
                t.open_min, t.log_mb = max(t.open_min, open_min), t.log_mb + (used or 0) / MB
        trans = list(agg.values())
        for d in dbs.values():
            d.wait = judge_wait(d.wait_raw, d.recovery, d.used_pct, d.log_mb, d.last_log_min_ago, [t for t in trans if t.db == d.name])
        return SqlSnap([d for d in dbs.values() if d.used_pct >= 0], trans)
    except ReadError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ReadError(f"SQL 조회 실패 {type(e).__name__}") from None
    finally:
        conn.close()


def scan_folder(path: str, pattern: str, keep_days: int, now_ts: float) -> FolderScan:
    """폴더 바로 아래 일반 파일만. 심볼릭 링크와 하위 폴더는 건너뛴다. 보관일이 지난 것은 패턴에 맞는 파일만 센다(조치 서버가 지울 수 있는 것과 같다)."""
    total = files = old_n = old_b = 0
    largest: tuple[str, int] | None = None
    limit = now_ts - keep_days * 86400
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_symlink() or not e.is_file(follow_symlinks=False):
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue  # 읽는 사이에 사라진 파일
                if not stat.S_ISREG(st.st_mode):
                    continue
                total += st.st_size
                files += 1
                if largest is None or st.st_size > largest[1]:
                    largest = (e.name, st.st_size)
                if st.st_mtime < limit and fnmatch.fnmatch(e.name, pattern):
                    old_n += 1
                    old_b += st.st_size
    except OSError as e:
        raise ReadError(f"폴더를 읽지 못함 {type(e).__name__}") from None
    return FolderScan(total, files, largest, old_n, old_b)


# ---------------------------------------------------------------- 글 만들기

def _tidy(s: str) -> str:
    """남이 정한 이름을 글에 넣기 전에: 글의 구분자를 바꾸고 길이를 자른다."""
    return " ".join(s.replace("·", ".").split())[:NAME_MAX] or "-"


def _size(n: float) -> str:
    return f"{n / GB:.1f}GB" if n >= GB else f"{n / MB:.1f}MB"


def _stale(old: dict[str, Any] | None, now: datetime) -> bool:
    try:
        return old is None or now - datetime.fromisoformat(old["at"]).replace(tzinfo=now.tzinfo) >= CAP_EVERY
    except (KeyError, ValueError, TypeError):
        return True


def _db_rows(c: "Ctx", snap: SqlSnap) -> None:
    for d in snap.dbs:
        key, old = f"cap:db:{d.name}", c.cur.get(f"cap:db:{d.name}")
        if isinstance(old, dict) and not _stale(old, c.now) and old.get("wait") == d.wait and abs(old.get("pct", -99.0) - d.used_pct) < PCT_STEP:
            continue
        level = "오류" if d.used_pct >= 90 else "경고" if d.used_pct >= 80 else "정보"
        parts = [f"로그 {d.log_mb:.0f}MB 중 {d.used_pct:.0f}% 사용" if d.log_mb is not None else f"로그 {d.used_pct:.0f}% 사용",
                 f"비우지 못하는 이유 {d.wait}"]
        if d.last_log_min_ago is not None:
            parts.append(f"마지막 로그 백업 {int(d.last_log_min_ago)}분 전")
        row = c.mk.make("용량", ("db-log", d.name, iso(c.now)), c.now, d.name, service="db-log", level=level, text=" · ".join(parts),
                        values={"used_pct": d.used_pct, "log_mb": d.log_mb, "wait": d.wait, "wait_raw": d.wait_raw, "last_log_min_ago": None if d.last_log_min_ago is None else int(d.last_log_min_ago)})
        c.done(key, [row], {"at": iso(c.now), "pct": d.used_pct, "wait": d.wait})


def _tran_rows(c: "Ctx", snap: SqlSnap) -> None:
    by_db: dict[str, list[Tran]] = {}
    for t in snap.trans:
        if t.open_min > TRAN_MIN_OPEN or t.log_mb > TRAN_MIN_LOG_MB:
            by_db.setdefault(t.db, []).append(t)
    for name in {d.name for d in snap.dbs} | set(by_db):
        top = sorted(by_db.get(name, []), key=lambda t: -t.log_mb)[:TRAN_PER_DB]
        key, old = f"cap:tran:{name}", c.cur.get(f"cap:tran:{name}") or {}
        sig = ",".join(sorted(f"{t.session_id}/{t.login}/{t.program}" for t in top))  # 열린 시간·로그 크기는 계속 변하니 목록만 비교한다
        if not top:
            if old.get("sig"):  # 모두 끝났다: 같은 것이 다시 열리면 바로 보내도록 지난 목록을 비운다
                c.done(key, [], {"sig": "", "at": iso(c.now)})
            continue
        if old.get("sig") == sig and not _stale(old, c.now):
            continue
        rows = [c.mk.make("용량", ("db-tran", name, t.session_id, iso(c.now)), c.now, name, service="db-tran", level="경고",
                          text=(f"세션 {t.session_id} · 로그인 {_tidy(t.login)} · 접속한 곳 {_tidy(t.client)} · 프로그램 {_tidy(t.program)} · "
                                f"{int(t.open_min)}분째 열림 · 로그 {t.log_mb:.0f}MB · 상태 {_tidy(t.status)}"),
                          values={"session_id": t.session_id, "open_min": int(t.open_min), "log_mb": t.log_mb, "status": t.status,
                                  "login": t.login, "client": t.client, "program": t.program}) for t in top]
        c.done(key, rows, {"sig": sig, "at": iso(c.now)})


def _folder_rows(c: "Ctx") -> None:
    for f in c.cfg.folders:
        with c.guard(f"폴더 {f.name}"):
            s = c.io.scan_folder(f.path, f.pattern, f.keep_days, c.now.timestamp())
            key, old = f"cap:folder:{f.name}", c.cur.get(f"cap:folder:{f.name}")
            old = old if isinstance(old, dict) else None
            prev = old.get("bytes") if old else None
            if old and not _stale(old, c.now) and old.get("old") == s.old_files and isinstance(prev, int) \
                    and abs(s.total_bytes - prev) <= FOLDER_STEP * max(prev, 1) and not (prev == 0 and s.total_bytes):
                continue
            grew = (s.total_bytes - prev) / GB if isinstance(prev, int) else None
            parts = [f"폴더 {_tidy(f.name)} · {_size(s.total_bytes)} · 파일 {s.files}개"]
            if grew is not None:
                parts.append(f"지난 기록보다 {grew:+.1f}GB")
            if s.largest:
                parts.append(f"가장 큰 파일 {_tidy(s.largest[0])} {_size(s.largest[1])}")
            parts.append(f"보관 {f.keep_days}일 지난 것 {s.old_files}개 {_size(s.old_bytes)}")
            row = c.mk.make("용량", ("folder", f.name, iso(c.now)), c.now, f.label, service="folder",
                            level="경고" if s.old_files else "정보", text=" · ".join(parts),
                            values={"folder": f.name, "gb": s.total_bytes / GB, "files": s.files, "grew_gb": grew,
                                    "keep_days": f.keep_days, "old_files": s.old_files, "old_gb": s.old_bytes / GB})
            c.done(key, [row], {"at": iso(c.now), "bytes": s.total_bytes, "old": s.old_files})


def capacity(c: "Ctx") -> None:
    """DB 로그·열린 트랜잭션·폴더. 한 곳이 틀려도 다른 곳은 읽고, 틀린 곳은 커서를 옮기지 않는다."""
    if c.cfg.mssql_host and c.cfg.mssql_password:
        with c.guard("용량(SQL Server)"):
            snap = c.io.sql_cap(c.cfg)
            snap.dbs = [d for d in snap.dbs if d.name not in c.cfg.mssql_skip]
            snap.trans = [t for t in snap.trans if t.db not in c.cfg.mssql_skip]
            _db_rows(c, snap)
            _tran_rows(c, snap)
    if c.cfg.folders:
        _folder_rows(c)
