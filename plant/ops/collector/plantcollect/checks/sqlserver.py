"""SQL Server 점검(1시간). 점검 전용 로그인 `monitor_op`(VIEW SERVER STATE, msdb.dbo.backupset 읽기)만 쓴다.

DB별 마지막 전체·로그 백업 시각, 데이터·로그 파일 크기, 로그 사용률, 연결 가능을 본다. 판정은 AI 02 3.2절 "서버" 줄이다.

- 연결할 수 없으면 상(바로).
- 로그 사용률 80% 이상이면 중.
- 마지막 로그 백업이 1시간 넘었으면 중. **복구 모델이 FULL이고 전체 백업이 한 번이라도 있는 DB만** 본다
  (SIMPLE이거나 전체 백업 전의 DB는 로그 백업을 할 수 없다). 전체 백업이 24시간 안에 없는 것은 백업 서버가 IF-AI-21로 알리는 백업 줄의
  일이라 여기서는 판정하지 않고 숫자(`last_full`)만 둔다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..config import Config
from ..model import SRC_SERVER, CheckResult

SYSTEM_DBS = ("master", "model", "msdb", "tempdb")
LOG_USED_MID = 80.0
LOG_BACKUP_MAX = timedelta(hours=1)


@dataclass
class DbInfo:
    name: str
    recovery: str
    state: str = "ONLINE"
    last_full: datetime | None = None
    last_log: datetime | None = None
    log_used_pct: float | None = None
    log_mb: float | None = None
    data_mb: float | None = None
    open_tran: int | None = None  # 로그를 쓴 채 열려 있는 작업(세션) 수. 읽지 못했으면 None


@dataclass
class SqlSnapshot:
    server_now: datetime
    dbs: list[DbInfo] = field(default_factory=list)


class SqlError(Exception):
    pass


def fetch(cfg: Config) -> SqlSnapshot:
    import pymssql  # 늦게 불러온다(드라이버가 없어도 다른 점검은 돈다)

    try:
        conn = pymssql.connect(server=cfg.mssql_host, port=str(cfg.mssql_port), user=cfg.mssql_user,
                               password=cfg.mssql_password, database="master", login_timeout=10, timeout=30,
                               charset="UTF-8")
    except Exception as e:  # noqa: BLE001 - 드라이버 예외는 종류가 많다
        raise SqlError(f"연결 실패: {type(e).__name__}") from None
    try:
        cur = conn.cursor()
        cur.execute("SELECT GETDATE()")
        snap = SqlSnapshot(server_now=cur.fetchone()[0])
        cur.execute("SELECT name, recovery_model_desc, state_desc FROM sys.databases WHERE name NOT IN "
                    "('master','model','msdb','tempdb') ORDER BY name")
        dbs = {r[0]: DbInfo(r[0], r[1], r[2]) for r in cur.fetchall()}
        cur.execute("SELECT database_name, type, MAX(backup_finish_date) FROM msdb.dbo.backupset "
                    "WHERE type IN ('D','L') GROUP BY database_name, type")
        for name, typ, at in cur.fetchall():
            if name in dbs:
                setattr(dbs[name], "last_full" if typ == "D" else "last_log", at)
        # 로그 사용률·파일 크기는 성능 카운터(VIEW SERVER STATE)로 읽는다. 앱 DB에 사용자가 없는 로그인은
        # sys.master_files·DBCC SQLPERF에서 그 DB가 보이지 않지만 이 DMV는 서버 수준이라 보인다.
        cur.execute("SELECT RTRIM(instance_name), RTRIM(counter_name), cntr_value FROM sys.dm_os_performance_counters "
                    "WHERE object_name LIKE '%:Databases%' AND counter_name IN "
                    "('Percent Log Used','Log File(s) Size (KB)','Data File(s) Size (KB)')")
        for name, counter, val in cur.fetchall():
            d = dbs.get(name)
            if d is None:
                continue
            if counter == "Percent Log Used":
                d.log_used_pct = float(val)
            elif counter.startswith("Log File"):
                d.log_mb = round(val / 1024, 1)
            else:
                d.data_mb = round(val / 1024, 1)
        try:  # 열린 작업 수는 덧붙이는 숫자다. 못 읽어도 다른 점검은 그대로 간다(값이 없으면 판정에 쓰이지 않는다)
            cur.execute("SELECT DB_NAME(dt.database_id), COUNT(DISTINCT st.session_id) FROM sys.dm_tran_database_transactions dt "
                        "JOIN sys.dm_tran_session_transactions st ON st.transaction_id = dt.transaction_id "
                        "JOIN sys.dm_exec_sessions s ON s.session_id = st.session_id "
                        "WHERE dt.database_id > 4 AND s.is_user_process = 1 AND dt.database_transaction_log_bytes_used > 0 GROUP BY dt.database_id")
            open_ = dict(cur.fetchall())
            for name, d in dbs.items():
                d.open_tran = int(open_.get(name, 0))
        except Exception:  # noqa: BLE001
            pass
        snap.dbs = list(dbs.values())
        return snap
    except Exception as e:  # noqa: BLE001
        raise SqlError(f"조회 실패: {type(e).__name__}") from None
    finally:
        conn.close()


def _age_min(server_now: datetime, at: datetime | None) -> int | None:
    return None if at is None else int((server_now - at).total_seconds() // 60)


def evaluate(snap: SqlSnapshot) -> list[CheckResult]:
    out = [CheckResult(check_id="sql:conn", source=SRC_SERVER, category="SQL Server", asset="mssql", level="정상",
                       title="SQL Server 연결 실패", ok_title="SQL Server 연결", metrics={"dbs": len(snap.dbs)})]
    for d in snap.dbs:
        full_age, log_age = _age_min(snap.server_now, d.last_full), _age_min(snap.server_now, d.last_log)
        metrics = {"recovery": d.recovery, "state": d.state, "last_full_min_ago": full_age, "last_log_min_ago": log_age,
                   "log_used_pct": d.log_used_pct, "log_mb": d.log_mb, "data_mb": d.data_mb, "open_tran": d.open_tran}
        metrics = {k: v for k, v in metrics.items() if v is not None}
        used = d.log_used_pct
        out.append(CheckResult(
            check_id=f"sql:{d.name}:logused", source=SRC_SERVER, category="SQL Server", asset=d.name,
            level="중" if used is not None and used >= LOG_USED_MID else "정상",
            title=f"DB {d.name} 로그 사용률 {used}% (80% 이상)", ok_title=f"DB {d.name} 로그 사용률",
            detail=f"로그 {d.log_mb} MB 중 {used}% 사용", metrics=metrics))
        need = d.recovery == "FULL" and d.last_full is not None
        stale = need and (d.last_log is None or snap.server_now - d.last_log > LOG_BACKUP_MAX)
        out.append(CheckResult(
            check_id=f"sql:{d.name}:logbackup", source=SRC_SERVER, category="SQL Server", asset=d.name,
            level="중" if stale else "정상",
            title=f"DB {d.name} 로그 백업 1시간 초과" + ("(백업 이력 없음)" if log_age is None else f"({log_age}분 전)"),
            ok_title=f"DB {d.name} 로그 백업",
            detail="복구 모델 FULL, 마지막 로그 백업 " + ("-" if log_age is None else f"{log_age}분 전"), metrics=metrics))
    return out


def check_sql(cfg: Config, *, fetcher=fetch) -> list[CheckResult]:
    if not cfg.mssql_host:
        return []
    try:
        snap = fetcher(cfg)
        snap.dbs = [d for d in snap.dbs if d.name not in cfg.mssql_skip]
        return evaluate(snap)
    except SqlError as e:
        return [CheckResult(check_id="sql:conn", source=SRC_SERVER, category="SQL Server", asset="mssql", level="상",
                            failed=True, title="SQL Server 연결 실패", ok_title="SQL Server 연결",
                            detail=str(e), metrics={"ok": False})]
