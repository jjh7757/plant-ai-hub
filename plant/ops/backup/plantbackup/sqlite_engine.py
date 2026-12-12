"""`sqlite` 엔진: 개발 PC·실연동 점검의 `*_live.db`용. 같은 절차를 SQLite로 한다(AI 03 5.4절).

차이(실연동 점검 문서에도 적는다): 전체 사본뿐이다(차등·로그 백업·시점 복구 없음). 암호화하지 않는다(`encrypted` = 안함).
백업은 SQLite 백업 API, 검사는 `PRAGMA integrity_check`, 행 수 대조, 첨부 표본, 허브는 감사 사슬 + 앵커 대조.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from .checks import compare_rows, load_anchor_rows, sample_files, verify_chain
from .config import Config
from .mssql_engine import EngineError
from .store import list_manifests, write_manifest
from .util import new_run_id, now, sha256_file


def _tables(conn: sqlite3.Connection) -> dict[str, int]:
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    return {n: conn.execute('SELECT COUNT(*) FROM "%s"' % n.replace('"', '""')).fetchone()[0] for n in names}


def backup(cfg: Config, target: str, kind: str) -> dict:
    t0 = now()
    run_id = new_run_id(target, kind, t0)
    base = {"run_id": run_id, "engine": "sqlite", "kind": kind, "target": target, "started_at": t0.isoformat(), "encrypted": False}
    try:
        if kind != "전체":
            raise EngineError("sqlite 엔진은 전체 사본만 만듭니다(차등·로그 백업 없음).")
        src = cfg.sqlite.get(target)
        if not src or not Path(src).exists():
            raise EngineError(f"{target} DB 파일을 찾을 수 없습니다({src or '설정 없음'}).")
        dest = cfg.target_dir(target) / f"{target}_full_{t0.strftime('%Y%m%dT%H%M%S')}_{run_id[-4:]}.db"
        dest.parent.mkdir(parents=True, exist_ok=True)
        s = sqlite3.connect(f"file:{Path(src).as_posix()}?mode=ro", uri=True)
        d = sqlite3.connect(dest)
        try:
            s.backup(d)  # 백업 API: 쓰는 중이어도 일관된 사본
            rows = _tables(d)
        finally:
            d.close()
            s.close()
        m = {**base, "ended_at": now().isoformat(), "result": "성공", "rows": rows,
             "files": [{"name": dest.name, "size": dest.stat().st_size, "sha256": sha256_file(dest)}]}
        m["size_bytes"] = m["files"][0]["size"]
    except Exception as e:  # noqa: BLE001
        return {**base, "ended_at": now().isoformat(), "result": "실패", "files": [], "message": f"{type(e).__name__}: {str(e)[:300]}"}
    return write_manifest(cfg, m)


def restore_test(cfg: Config, target: str, *, now_fn=now) -> dict:
    steps: list[str] = []
    checks = {"checksum": "안함", "verifyonly": "안함", "checkdb": "안함", "row_compare": "안함", "sample_files": "안함", "encrypted": "안함"}
    problems: list[str] = []
    started = now_fn()
    run_id = new_run_id(target, "복구시험", started)
    out = {"run_id": run_id, "kind": "복구시험", "target": target, "started_at": started.isoformat(), "checks": checks}
    rto = None
    tmp = Path(tempfile.mkdtemp(prefix="plantbackup-rt-"))
    try:
        ms = [m for m in list_manifests(cfg, target=target, kind="전체") if m.get("engine") == "sqlite" and m["result"] == "성공"]
        if not ms:
            raise EngineError(f"{target}: 전체 백업이 없습니다.")
        m = ms[-1]
        f = m["files"][0]
        p = cfg.target_dir(target) / f["name"]
        steps.append("⓪ 암호화 인증서 없음(sqlite 엔진은 암호화하지 않는다)")
        # ① 사본의 해시를 목록과 맞춘다(VERIFYONLY의 대용)
        if not p.exists() or sha256_file(p) != f["sha256"]:
            raise EngineError(f"① 백업 사본이 목록과 다릅니다(없거나 해시 불일치): {f['name']}")
        checks["checksum"] = checks["verifyonly"] = "통과"
        steps.append("① 사본 해시가 목록과 같다")
        t = time.perf_counter()
        rt = tmp / f"{target}_rt.db"
        shutil.copy2(p, rt)  # ② 복원
        steps.append(f"② {rt.name} 복원")
        conn = sqlite3.connect(rt)
        try:
            res = conn.execute("PRAGMA integrity_check").fetchall()
            if [r[0] for r in res] != ["ok"]:
                checks["checkdb"] = "실패"
                problems.append("integrity_check: " + "; ".join(r[0] for r in res[:3]))
            else:
                checks["checkdb"] = "통과"
            steps.append(f"③ integrity_check {checks['checkdb']}")
            actual = _tables(conn)
            ok, probs, diffs = compare_rows(m.get("rows") or {}, actual, cfg.row_tolerance)
            checks["row_compare"] = "통과" if ok else "실패"
            problems += probs
            steps.append(f"④ 행 수 대조 {'통과' if ok else '실패'}: 표 {len(m.get('rows') or {})}개" + (f", 차이 {len(diffs)}개" if diffs else ", 차이 없음"))
            db_hashes, note = None, "첨부 표가 없는 DB라 DB 쪽 첨부 확인은 건너뜁니다."
            for table, col in (("sy_attach_file", "file_hash"), ("dv_file_ver", "sha256")):
                if table in actual:
                    extra = " WHERE is_deleted = 0" if table == "sy_attach_file" else ""
                    db_hashes = [r[0] for r in conn.execute(f"SELECT {col} FROM {table}{extra} ORDER BY RANDOM() LIMIT 20")]
                    break
            sr = sample_files(cfg, target, run_id, db_hashes=db_hashes, db_note=note)
            checks["sample_files"] = "안함" if sr.checked == -1 else ("통과" if sr.ok else "실패")
            problems += sr.problems
            steps.append(f"⑤ 첨부 표본 {max(sr.checked, 0)}개 " + ("; ".join(sr.notes + sr.problems) or "통과"))
            if target == "hub" and "au_event" in actual:
                conn.row_factory = sqlite3.Row
                rows = (dict(r) for r in conn.execute("SELECT * FROM au_event ORDER BY seq"))
                cr = verify_chain(rows, load_anchor_rows(cfg))
                problems += cr.problems
                steps.append(f"⑥ 감사 사슬 {'통과' if cr.ok else '실패'}: 사건 {cr.checked}건, 앵커 {cr.anchors_checked}개 대조" +
                             ("; " + "; ".join(cr.notes) if cr.notes else ""))
        finally:
            conn.close()
        rt.unlink()  # ⑦ 삭제
        rto = int(round(time.perf_counter() - t))
        steps.append(f"⑦ {rt.name} 삭제, rto_sec={rto}")
    except Exception as e:  # noqa: BLE001
        problems.append(f"{type(e).__name__}: {str(e)[:300]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = bool(problems) or "실패" in checks.values()
    out.update({"ended_at": now_fn().isoformat(), "result": "실패" if failed else "성공", "rto_sec": rto,
                "message": ("; ".join(problems) if problems else "복구 시험 통과")[:1000], "steps": steps})
    return out
