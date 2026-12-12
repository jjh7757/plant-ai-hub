"""`mssql` 엔진: 운영 SQL Server(`plant-mssql`)에 암호화 백업을 내리고, 복구 시험 인스턴스(`plant-mssql-rt`)에서 복원 시험을 한다.

백업(로그인 `backup_op`, 각 DB db_backupoperator만)
    BACKUP DATABASE/LOG … WITH CHECKSUM, COMPRESSION, ENCRYPTION (AES_256, SERVER CERTIFICATE = plant_backup_cert)
    → 백업 대기 볼륨(운영 서버가 쓴다) → 백업 서버가 **읽기 전용으로 가져온다**(공유 경로 또는 `docker cp`) → 해시·크기를 목록에 적는다.
복구 시험(로그인 `restore_rt`, 복구 시험 인스턴스의 dbcreator)
    AI 03 5.3절 ⓪~⑧. 운영 인스턴스에는 복원할 권한이 없다.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .checks import ChainResult, compare_rows, load_anchor_rows, sample_files, verify_chain
from .config import Config
from .store import list_manifests, write_manifest
from .util import new_run_id, now, sha256_file

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
KIND_FILE = {"전체": "full", "차등": "diff", "로그": "log"}
RT_IN = "/var/opt/mssql/rtin"  # 복구 시험 인스턴스 안의 작업 폴더(.bak을 가져다 놓는 곳)
RT_DATA = "/var/opt/mssql/data"


class EngineError(Exception):
    pass


def _q(name: str) -> str:
    if not NAME_RE.match(name):
        raise EngineError(f"이름이 올바르지 않습니다: {name!r}")
    return f"[{name}]"


def _lit(s: str) -> str:
    return "N'" + s.replace("'", "''") + "'"


def connect(host: str, port: int, user: str, password: str, database: str = "master"):
    import pymssql

    if not password:
        raise EngineError(f"{user} 비밀번호가 없습니다(환경 변수).")
    try:
        return pymssql.connect(server=host, port=str(port), user=user, password=password, database=database,
                               login_timeout=15, timeout=0, charset="UTF-8", autocommit=True)
    except Exception as e:  # noqa: BLE001
        raise EngineError(f"{host}:{port} 연결 실패({user}, {database}): {type(e).__name__} {str(e)[:160]}") from None


def prod_conn(cfg: Config, database: str = "master"):
    return connect(cfg.mssql_host, cfg.mssql_port, cfg.mssql_user, cfg.mssql_password, database)


def rt_conn(cfg: Config, database: str = "master"):
    return connect(cfg.rt_host, cfg.rt_port, cfg.rt_user, cfg.rt_password, database)


def _exec(conn, sql: str):
    cur = conn.cursor()
    cur.execute(sql)
    return cur


def _drain(cur) -> None:
    """BACKUP·RESTORE는 결과 집합이 없어도 끝까지 읽어야 오류가 올라온다."""
    try:
        while True:
            if cur.description:
                cur.fetchall()
            if not cur.nextset():
                break
    except Exception:  # noqa: BLE001 - 끝에 오는 정보 메시지
        pass


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise EngineError(f"docker {args[0]} 실패: {(p.stderr or p.stdout).strip()[:300]}")
    return p


# ---------------------------------------------------------------- 행 수


def table_rows_meta(conn) -> dict[str, int]:
    """메타데이터 뷰로 읽은 표별 행 수(데이터를 읽지 않는다: backup_op는 VIEW DEFINITION·VIEW DATABASE STATE만 가진다)."""
    cur = _exec(conn, "SELECT s.name + N'.' + t.name, SUM(p.row_count) FROM sys.dm_db_partition_stats p "
                      "JOIN sys.tables t ON t.object_id = p.object_id JOIN sys.schemas s ON s.schema_id = t.schema_id "
                      "WHERE p.index_id IN (0, 1) GROUP BY s.name, t.name")
    return {r[0]: int(r[1]) for r in cur.fetchall()}


def table_rows_exact(conn) -> dict[str, int]:
    cur = _exec(conn, "SELECT s.name, t.name FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id")
    names = cur.fetchall()
    out = {}
    for s, t in names:
        c = _exec(conn, f"SELECT COUNT_BIG(*) FROM [{s.replace(']', ']]')}].[{t.replace(']', ']]')}]")
        out[f"{s}.{t}"] = int(c.fetchone()[0])
    return out


# ---------------------------------------------------------------- 백업


def _pull(cfg: Config, name: str, dest: Path) -> None:
    """대기 볼륨의 .bak을 백업 서버 쪽 저장소로 가져온다(읽기만)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if cfg.staging_dir:
        shutil.copy2(Path(cfg.staging_dir) / name, dest)
    else:
        _docker("cp", f"{cfg.rt_container}:{cfg.staging_path}/{name}", str(dest))


def backup(cfg: Config, target: str, kind: str) -> dict:
    """kind: 전체·차등·로그. 반환은 목록(manifest) 사전이다(`result`가 실패면 `message`에 사유)."""
    t0 = now()
    run_id = new_run_id(target, kind, t0)
    fname = f"{target}_{KIND_FILE[kind]}_{t0.strftime('%Y%m%dT%H%M%S')}_{run_id[-4:]}.bak"  # 같은 초의 백업끼리 덮어쓰지 않는다
    base = {"run_id": run_id, "engine": "mssql", "kind": kind, "target": target, "started_at": t0.isoformat(),
            "encrypted": True, "cert": cfg.cert_name}
    try:
        db = _q(target)
        path = f"{cfg.staging_path}/{fname}"
        enc = f"ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = {_q(cfg.cert_name)})"
        if kind == "로그":
            sql = f"BACKUP LOG {db} TO DISK = {_lit(path)} WITH CHECKSUM, COMPRESSION, {enc}, INIT"
        else:
            diff = "DIFFERENTIAL, " if kind == "차등" else ""
            sql = f"BACKUP DATABASE {db} TO DISK = {_lit(path)} WITH {diff}CHECKSUM, COMPRESSION, {enc}, INIT"
        with prod_conn(cfg) as conn:
            _drain(_exec(conn, sql))
        dest = cfg.target_dir(target) / fname
        _pull(cfg, fname, dest)
        with prod_conn(cfg, target) as conn:
            rows = table_rows_meta(conn)
        m = {**base, "ended_at": now().isoformat(), "result": "성공",
             "files": [{"name": fname, "size": dest.stat().st_size, "sha256": sha256_file(dest)}], "rows": rows}
        m["size_bytes"] = m["files"][0]["size"]
    except Exception as e:  # noqa: BLE001
        m = {**base, "ended_at": now().isoformat(), "result": "실패", "files": [],
             "message": f"{type(e).__name__}: {str(e)[:400]}"}
        return m  # 실패한 백업은 목록(저장소)에 남기지 않는다. 보고만 간다.
    return write_manifest(cfg, m)


# ---------------------------------------------------------------- 인증서 보관(관리 작업)


def cert_export(cfg: Config, sa_password: str, key_password: str) -> list[Path]:
    """운영 인스턴스의 백업 인증서와 개인키를 파일로 내보내 `cert_dir`(저장소에서 무시)로 가져오고, 컨테이너 안의 파일은 지운다.
    개인키는 `BACKUP_CERT_KEY_PASSWORD`로 암호화된다. 이 파일들과 비밀번호의 봉인 보관은 ops/README.md의 절차다."""
    cfg.cert_dir.mkdir(parents=True, exist_ok=True)
    c = "plant-mssql"
    _docker("exec", "-u", "0", c, "bash", "-c",
            "rm -rf /var/opt/mssql/certexport && mkdir -p /var/opt/mssql/certexport && chown mssql:root /var/opt/mssql/certexport")
    try:
        with connect(cfg.mssql_host, cfg.mssql_port, "sa", sa_password) as conn:
            sql = (f"BACKUP CERTIFICATE {_q(cfg.cert_name)} TO FILE = N'/var/opt/mssql/certexport/{cfg.cert_name}.cer' "
                   f"WITH PRIVATE KEY (FILE = N'/var/opt/mssql/certexport/{cfg.cert_name}.pvk', "
                   f"ENCRYPTION BY PASSWORD = {_lit(key_password)})")
            _drain(_exec(conn, sql))
        out = []
        for ext in ("cer", "pvk"):
            dest = cfg.cert_dir / f"{cfg.cert_name}.{ext}"
            _docker("cp", f"{c}:/var/opt/mssql/certexport/{cfg.cert_name}.{ext}", str(dest))
            out.append(dest)
        return out
    finally:
        _docker("exec", "-u", "0", c, "rm", "-rf", "/var/opt/mssql/certexport", check=False)


def cert_present(conn, cert_name: str) -> bool:
    cur = _exec(conn, f"SELECT COUNT(*) FROM master.sys.certificates WHERE name = {_lit(cert_name)}")
    return cur.fetchone()[0] > 0


def cert_import(cfg: Config, rt_sa_password: str, key_password: str) -> str:
    """봉인 사본(`cert_dir`의 .cer·.pvk)에서 복구 시험 인스턴스로 인증서를 들여오고 restore_rt에 쓸 권한을 준다."""
    cer, pvk = (cfg.cert_dir / f"{cfg.cert_name}.{e}" for e in ("cer", "pvk"))
    if not (cer.exists() and pvk.exists()):
        raise EngineError(f"인증서 사본이 없습니다({cfg.cert_dir}). 봉인 보관 사본을 그 폴더에 풀어 놓으십시오.")
    c = cfg.rt_container
    _docker("exec", "-u", "0", c, "bash", "-c",
            "rm -rf /var/opt/mssql/certimport && mkdir -p /var/opt/mssql/certimport && chown mssql:root /var/opt/mssql/certimport")
    try:
        for f in (cer, pvk):
            _docker("cp", str(f), f"{c}:/var/opt/mssql/certimport/{f.name}")
        _docker("exec", "-u", "0", c, "bash", "-c", "chown -R mssql:root /var/opt/mssql/certimport && chmod 640 /var/opt/mssql/certimport/*")
        with connect(cfg.rt_host, cfg.rt_port, "sa", rt_sa_password) as conn:
            if cert_present(conn, cfg.cert_name):
                msg = "이미 있습니다."
            else:
                sql = (f"CREATE CERTIFICATE {_q(cfg.cert_name)} FROM FILE = N'/var/opt/mssql/certimport/{cer.name}' "
                       f"WITH PRIVATE KEY (FILE = N'/var/opt/mssql/certimport/{pvk.name}', "
                       f"DECRYPTION BY PASSWORD = {_lit(key_password)})")
                _drain(_exec(conn, sql))
                msg = "들여왔습니다."
            _drain(_exec(conn, f"GRANT VIEW DEFINITION ON CERTIFICATE::{_q(cfg.cert_name)} TO {_q(cfg.rt_user)}"))
        return f"복구 시험 인스턴스의 {cfg.cert_name}: {msg}"
    finally:
        _docker("exec", "-u", "0", c, "rm", "-rf", "/var/opt/mssql/certimport", check=False)


# ---------------------------------------------------------------- 복구 시험


def _header(conn, path: str) -> dict[str, Any]:
    cur = _exec(conn, f"RESTORE HEADERONLY FROM DISK = {_lit(path)}")
    cols = [d[0] for d in cur.description]
    row = dict(zip(cols, cur.fetchone()))
    _drain(cur)
    return row


def _chain(cfg: Config, target: str) -> list[dict]:
    """가장 최근 전체 + (그 뒤 가장 최근) 차등 + (그 뒤의) 로그 목록. 로그는 LSN으로 다시 걸러진다(`_restore_chain`)."""
    ms = [m for m in list_manifests(cfg, target=target) if m.get("engine") == "mssql" and m["result"] == "성공"]
    fulls = [m for m in ms if m["kind"] == "전체"]
    if not fulls:
        raise EngineError(f"{target}: 전체 백업이 없습니다.")
    full = fulls[-1]
    after = [m for m in ms if (m["started_at"], m.get("written_ns") or 0, m["run_id"]) > (full["started_at"], full.get("written_ns") or 0, full["run_id"])]
    diffs = [m for m in after if m["kind"] == "차등"]
    diff = diffs[-1] if diffs else None
    logs = [m for m in after if m["kind"] == "로그"]  # 어느 로그가 이미 포함됐는지는 LSN으로 거른다(restore_test)
    chain = [full] + ([diff] if diff else []) + logs
    return chain


def rt_in(cfg: Config) -> str:
    """복구 시험 인스턴스가 사본을 읽는 폴더(그 인스턴스 쪽 경로). 나눠 쓰는 폴더가 있으면 그 경로."""
    return cfg.rt_share_path if cfg.rt_share_dir else RT_IN


def _stage(cfg: Config, files: list[tuple[Path, str]]) -> None:
    if cfg.rt_share_dir:
        # 나눠 쓰는 폴더(시연 서버): 백업 서버 쪽에서 복사한다. 복구 시험 인스턴스(mssql 계정)가 읽도록 0644
        share = Path(cfg.rt_share_dir)
        _unstage(cfg)
        share.mkdir(parents=True, exist_ok=True)
        for local, name in files:
            dest = share / name
            shutil.copyfile(local, dest)
            dest.chmod(0o644)
        return
    c = cfg.rt_container
    _docker("exec", "-u", "0", c, "bash", "-c", f"rm -rf {RT_IN} && mkdir -p {RT_IN} && chown mssql:root {RT_IN}")
    for local, name in files:
        _docker("cp", str(local), f"{c}:{RT_IN}/{name}")
    _docker("exec", "-u", "0", c, "bash", "-c", f"chown -R mssql:root {RT_IN} && chmod 640 {RT_IN}/*")


def _unstage(cfg: Config) -> None:
    if cfg.rt_share_dir:
        share = Path(cfg.rt_share_dir)
        if share.is_dir():
            for f in share.iterdir():
                if f.is_file():
                    f.unlink()
        return
    _docker("exec", "-u", "0", cfg.rt_container, "rm", "-rf", RT_IN, check=False)


def restore_test(cfg: Config, target: str, *, now_fn=now) -> dict:
    """한 DB의 복구 시험 ⓪~⑦. 반환: IF-AI-21 보고에 쓸 요약(`result`, `checks`, `rto_sec`, `message`, `steps`)."""
    steps: list[str] = []
    checks = {"checksum": "안함", "verifyonly": "안함", "checkdb": "안함", "row_compare": "안함", "sample_files": "안함",
              "encrypted": "안함"}
    problems: list[str] = []
    rt_db = f"{target}_rt"
    t_restore: float | None = None
    rto: int | None = None
    started = now_fn()
    run_id = new_run_id(target, "복구시험", started)
    out = {"run_id": run_id, "kind": "복구시험", "target": target, "started_at": started.isoformat(), "checks": checks}
    conn = None
    try:
        conn = rt_conn(cfg)
        # ⓪ 백업 인증서 확인
        if not cert_present(conn, cfg.cert_name):
            import os
            sa, kp = os.environ.get("MSSQL_RT_SA_PASSWORD", ""), os.environ.get("BACKUP_CERT_KEY_PASSWORD", "")
            if sa and kp and (cfg.cert_dir / f"{cfg.cert_name}.pvk").exists():
                steps.append("⓪ " + cert_import(cfg, sa, kp))
            else:
                raise EngineError("⓪ 복구 시험 인스턴스에 백업 인증서가 없고 봉인 사본에서 들여올 수도 없습니다(`plantbackup cert-import`).")
        else:
            steps.append("⓪ 백업 인증서 있음")
        # ① 사슬을 고르고 해시를 확인한 뒤 복구 시험 인스턴스로 옮겨 RESTORE VERIFYONLY
        chain = _chain(cfg, target)
        locals_: list[tuple[Path, str, dict]] = []
        for m in chain:
            f = m["files"][0]
            p = cfg.target_dir(target) / f["name"]
            if not p.exists() or sha256_file(p) != f["sha256"]:
                raise EngineError(f"① 백업 사본이 목록과 다릅니다(없거나 해시 불일치): {f['name']}")
            locals_.append((p, f["name"], m))
        _stage(cfg, [(p, n) for p, n, _ in locals_])
        headers = []
        for p, n, m in locals_:
            path = f"{rt_in(cfg)}/{n}"
            _drain(_exec(conn, f"RESTORE VERIFYONLY FROM DISK = {_lit(path)} WITH CHECKSUM"))
            headers.append(_header(conn, path))
        checks["checksum"] = checks["verifyonly"] = "통과"
        algo = {str(h.get("KeyAlgorithm") or "").lower() for h in headers}
        checks["encrypted"] = "통과" if algo == {"aes_256"} else "실패"
        if checks["encrypted"] == "실패":
            problems.append(f"암호화 알고리즘이 aes_256이 아닙니다({','.join(sorted(algo)) or '없음'}).")
        steps.append(f"① 사슬 {len(chain)}개({'+'.join(m['kind'] for m in chain)}) VERIFYONLY 통과, 암호화 {checks['encrypted']}")
        # ② 복원(NORECOVERY 사슬 → RECOVERY)
        t_restore = time.perf_counter()
        db = _q(rt_db)
        _drain(_exec(conn, f"IF DB_ID({_lit(rt_db)}) IS NOT NULL DROP DATABASE {db}"))
        first = f"{rt_in(cfg)}/{locals_[0][1]}"
        cur = _exec(conn, f"RESTORE FILELISTONLY FROM DISK = {_lit(first)}")
        cols = [d[0] for d in cur.description]
        fl = [dict(zip(cols, r)) for r in cur.fetchall()]
        moves, n_data = [], 0
        for f in fl:
            if f["Type"] == "L":
                dest = f"{RT_DATA}/{rt_db}_log.ldf"
            else:
                dest = f"{RT_DATA}/{rt_db}_{n_data}.{'mdf' if n_data == 0 else 'ndf'}"
                n_data += 1
            moves.append(f"MOVE {_lit(f['LogicalName'])} TO {_lit(dest)}")
        move_sql = ", ".join(moves)
        # 차등·로그는 앞 백업의 LSN 뒤에 이어지는 것만 적용한다(이미 포함된 로그는 건너뛴다)
        base = headers[0]
        applied = [0]
        _drain(_exec(conn, f"RESTORE DATABASE {db} FROM DISK = {_lit(first)} WITH {move_sql}, NORECOVERY, REPLACE"))
        base_lsn = int(base["LastLSN"])
        for (p, n, m), h in zip(locals_[1:], headers[1:]):
            path = f"{rt_in(cfg)}/{n}"
            if m["kind"] == "차등":
                _drain(_exec(conn, f"RESTORE DATABASE {db} FROM DISK = {_lit(path)} WITH NORECOVERY"))
                base_lsn = int(h["LastLSN"])
                applied.append(1)
            elif int(h["LastLSN"]) > base_lsn:
                _drain(_exec(conn, f"RESTORE LOG {db} FROM DISK = {_lit(path)} WITH NORECOVERY"))
                base_lsn = int(h["LastLSN"])
                applied.append(1)
        _drain(_exec(conn, f"RESTORE DATABASE {db} WITH RECOVERY"))
        steps.append(f"② {rt_db} 복원({sum(applied)}개 적용)")
        # ③ DBCC CHECKDB
        with rt_conn(cfg, rt_db) as dconn:
            _drain(_exec(dconn, f"DBCC CHECKDB ({db}) WITH NO_INFOMSGS"))
            checks["checkdb"] = "통과"
            steps.append("③ DBCC CHECKDB 통과")
            # ④ 행 수 대조: 목록(사슬의 마지막 백업이 적은 값)과 복원본
            expected = chain[-1].get("rows") or {}
            actual = table_rows_exact(dconn)
            ok, probs, diffs = compare_rows(expected, actual, cfg.row_tolerance)
            checks["row_compare"] = "통과" if ok else "실패"
            problems += probs
            steps.append(f"④ 행 수 대조 {'통과' if ok else '실패'}: 표 {len(expected)}개" +
                         (f", 차이 {len(diffs)}개 {diffs if len(str(diffs)) < 200 else '…'}" if diffs else ", 차이 없음"))
            # ⑤ 첨부 표본
            db_hashes, db_note = _db_attach_hashes(dconn)
            sr = sample_files(cfg, target, run_id, db_hashes=db_hashes, db_note=db_note)
            if sr.checked == -1:
                checks["sample_files"] = "안함"
            else:
                checks["sample_files"] = "통과" if sr.ok else "실패"
            problems += sr.problems
            steps.append(f"⑤ 첨부 표본 {sr.checked if sr.checked >= 0 else 0}개 " + ("; ".join(sr.notes + sr.problems) or "통과"))
            # ⑥ 허브: 감사 사슬 + 앵커
            if target == "hub":
                cur = _exec(dconn, "SELECT seq, at, actor_kind, actor_id, on_behalf, agent_cd, event, target, args_hash, result, "
                                   "detail, prev_hash, row_hash FROM au_event ORDER BY seq")
                cols = [d[0] for d in cur.description]
                cr: ChainResult = verify_chain((dict(zip(cols, r)) for r in cur.fetchall()), load_anchor_rows(cfg))
                problems += cr.problems
                steps.append(f"⑥ 감사 사슬 {'통과' if cr.ok else '실패'}: 사건 {cr.checked}건, 앵커 {cr.anchors_checked}개 대조" +
                             ("; " + "; ".join(cr.notes) if cr.notes else ""))
        # ⑦ 삭제
        _drain(_exec(conn, f"DROP DATABASE {db}"))
        rto = int(round(time.perf_counter() - t_restore))
        steps.append(f"⑦ {rt_db} 삭제, rto_sec={rto}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"{type(e).__name__}: {str(e)[:300]}")
        if t_restore is not None and rto is None:
            rto = int(round(time.perf_counter() - t_restore))
        try:  # 실패해도 시험 DB는 남기지 않는다
            if conn is not None:
                _drain(_exec(conn, f"IF DB_ID({_lit(rt_db)}) IS NOT NULL BEGIN ALTER DATABASE [{rt_db}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{rt_db}]; END"))
        except Exception:  # noqa: BLE001
            pass
    finally:
        _unstage(cfg)
        if conn is not None:
            conn.close()
    failed = bool(problems) or "실패" in checks.values()
    out.update({"ended_at": now_fn().isoformat(), "result": "실패" if failed else "성공", "rto_sec": rto,
                "message": ("; ".join(problems) if problems else "복구 시험 통과")[:1000], "steps": steps})
    return out


def _db_attach_hashes(dconn) -> tuple[list[str] | None, str | None]:
    """복원본의 첨부 행이 가리키는 파일 해시(표본 20개). 첨부 표가 없는 DB는 (None, 안내)."""
    for table, col in (("sy_attach_file", "file_hash"), ("dv_file_ver", "sha256")):
        cur = _exec(dconn, f"SELECT COUNT(*) FROM sys.columns c JOIN sys.tables t ON t.object_id = c.object_id "
                           f"WHERE t.name = {_lit(table)} AND c.name = {_lit(col)}")
        if cur.fetchone()[0]:
            extra = " WHERE is_deleted = 0" if table == "sy_attach_file" else ""
            cur = _exec(dconn, f"SELECT TOP 20 {col} FROM {table}{extra} ORDER BY NEWID()")
            return [r[0] for r in cur.fetchall()], None
    return None, "첨부 표가 없는 DB라 DB 쪽 첨부 확인은 건너뜁니다."
