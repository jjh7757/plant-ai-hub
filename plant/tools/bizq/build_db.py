"""ERP·MES·PMS 시드 DB를 sqlite 파일로 만들고 해시를 MANIFEST.toml에 적는다(설계 AI 33, 0단계).

만드는 법은 각 시스템의 `cli.py` `reset` 그대로다: `uv run --directory plant/<시스템>/backend <시스템> reset`.
환경 변수로 DB 주소(`<시스템>_DATABASE_URL`)와 "오늘"(`<시스템>_DEMO_TODAY`)만 정하고, 첨부·메일 기록은 `db/work/`로 보낸다
(시스템 폴더의 `data/`를 건드리지 않게).

    uv run python build_db.py                 # db/ 에 만들고 MANIFEST.toml을 쓴다
    uv run python build_db.py --verify        # db/ 와 같은 명령으로 db/verify/ 에 한 번 더 만들어 정렬 덤프를 견준다

날짜: `<시스템>_DEMO_TODAY=2026-12-19`는 `plant_common.clock`의 "오늘"만 옮긴다(시·분·초는 실제대로 흐른다).
시연 seed 대부분은 시나리오 시각으로 시계를 고정하고 넣지만, 고정하지 않고 `clock.now()`를 쓰는 seed가 있으면 그 칸은 만들 때마다 달라진다.
`--verify`가 그런 칸을 찾아 보고한다.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from dbdump import column_diff, file_sha256, masked_rows, pk_columns, sorted_dump_digest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]  # 저장소 뿌리
PLANT = ROOT / "plant"
SYSTEMS = ("erp", "mes", "pms")
DEMO_TODAY = "2026-12-19"
# 시스템 폴더의 .env 나 셸에 남은 값이 섞이지 않게 지우는 환경 변수 머리
_SCRUB = ("DATABASE_URL", "DEMO_TODAY", "ATTACH_DIR", "MAIL_LOG", "ENV", "GW_MODE")


def command(system: str) -> list[str]:
    return ["uv", "run", "--directory", str(PLANT / system / "backend"), system, "reset"]


def command_text(system: str) -> str:
    return f"uv run --directory plant/{system}/backend {system} reset"


def env_for(system: str, out: Path, today: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV",)}
    up = system.upper()
    for suffix in _SCRUB:
        env.pop(f"{up}_{suffix}", None)
    work = out / "work" / system
    work.mkdir(parents=True, exist_ok=True)
    env[f"{up}_DATABASE_URL"] = f"sqlite:///{(out / f'{system}.db').as_posix()}"
    env[f"{up}_DEMO_TODAY"] = today
    env[f"{up}_MAIL_LOG"] = str(work / "mail.log")
    if system in ("erp", "mes"):  # PMS 설정에는 첨부 폴더 칸이 없다
        env[f"{up}_ATTACH_DIR"] = str(work / "attach")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONHASHSEED"] = "0"  # 집합 순서로 정해지는 기록 순서(변경 기록의 log_seq 등)를 만들 때마다 같게 한다
    return env


def build(out: Path, today: str) -> dict[str, dict]:
    """세 시스템의 reset을 나란히 돌린다. 다 끝날 때까지 기다린다(뒤에 남는 프로세스 없음)."""
    out.mkdir(parents=True, exist_ok=True)
    procs = {}
    for s in SYSTEMS:
        db = out / f"{s}.db"
        for p in (db, db.with_suffix(".db-journal"), db.with_suffix(".db-wal"), db.with_suffix(".db-shm")):
            if p.exists():
                p.unlink()
        w = out / "work" / s
        if w.exists():
            shutil.rmtree(w)
        log = (out / f"reset_{s}.log").open("w", encoding="utf-8")
        procs[s] = (subprocess.Popen(command(s), env=env_for(s, out, today), stdout=log, stderr=subprocess.STDOUT), log, time.time())
    result = {}
    for s, (p, log, t0) in procs.items():
        rc = p.wait()
        log.close()
        result[s] = {"rc": rc, "seconds": round(time.time() - t0)}
    bad = [s for s, r in result.items() if r["rc"] != 0]
    if bad:
        for s in bad:
            tail = (out / f"reset_{s}.log").read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
            print(f"--- {s} reset 실패(코드 {result[s]['rc']})\n" + "\n".join(tail), file=sys.stderr)
        raise SystemExit(1)
    return result




def summarize(out: Path, volatile: dict[str, dict[str, list[str]]] | None = None) -> dict[str, dict]:
    info = {}
    for s in SYSTEMS:
        db = out / f"{s}.db"
        d = sorted_dump_digest(db, (volatile or {}).get(s))
        tables = d["tables"]
        info[s] = {
            "file": db,
            "file_sha256": file_sha256(db),
            "dump_sha256": d["sha256"],
            "stable_dump_sha256": d["stable_sha256"],
            "tables": len(tables),
            "tables_with_rows": sum(1 for t in tables.values() if t["rows"]),
            "rows": sum(t["rows"] for t in tables.values()),
            "per_table": tables,
        }
    return info


def _q(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_manifest(info: dict, runs: dict, today: str, verify: dict | None, volatile: dict) -> Path:
    lines = [
        "# 업무 질의 측정의 시드 DB(설계 docs/설계/50-AI/33-업무-질의와-온톨로지.md 0단계). build_db.py가 쓴다. 손으로 고치지 않는다.",
        "# DB 파일은 db/ 에 있고 커밋하지 않는다. 측정 중에는 다시 만들지 않는다.",
        "# dump_sha256: 정렬 덤프(테이블 이름순, CREATE 문 뒤에 행을 모든 컬럼 값의 정해진 글 꼴로 정렬, dbdump.py)의 SHA-256. 이 파일 그대로의 값이다.",
        "# stable_dump_sha256: [volatile.*]의 칸(같은 명령으로 두 번 만들었을 때 달랐던 칸)을 '~'로 바꾼 정렬 덤프의 SHA-256.",
        "#   다시 만든 DB가 같은 자료인지는 이 값으로 본다(`uv run python build_db.py --verify`).",
        "",
        "[build]",
        f"script = {_q('plant/tools/bizq/build_db.py')}",
        f"demo_today = {_q(today)}",
        f"built_at = {_q(datetime.fromtimestamp(info['erp']['file'].stat().st_mtime).strftime('%Y-%m-%dT%H:%M:%S'))}",
        "note = " + _q("<시스템>_DEMO_TODAY는 plant_common.clock의 날짜만 옮긴다(시·분·초는 실제로 흐름). 시계를 고정하지 않고 넣는 seed 칸, "
                       "소금 친 해시, uuid4 요청 ID는 만들 때마다 달라진다([volatile.*])."),
        "",
    ]
    for s in SYSTEMS:
        i = info[s]
        up = s.upper()
        lines += [
            f"[db.{s}]",
            f"command = {_q(command_text(s))}",
            f"env = {{ {up}_DATABASE_URL = {_q('sqlite:///<bizq>/db/' + s + '.db')}, {up}_DEMO_TODAY = {_q(today)} }}",
            f"file = {_q('plant/tools/bizq/db/' + s + '.db')}",
            f"file_sha256 = {_q(i['file_sha256'])}",
            f"dump_sha256 = {_q(i['dump_sha256'])}",
            f"stable_dump_sha256 = {_q(i['stable_dump_sha256'])}",
            f"tables = {i['tables']}",
            f"tables_with_rows = {i['tables_with_rows']}",
            f"rows = {i['rows']}",
            f"reset_seconds = {runs[s]['seconds']}",
            "",
        ]
    if verify is not None:
        lines.append("[verify]")
        lines.append("# 같은 명령으로 db/verify/ 에 한 번 더 만들어 견준 결과")
        for s in SYSTEMS:
            v = verify[s]
            lines.append(f"{s}_dump_same = {'true' if v['same'] else 'false'}")
            lines.append(f"{s}_stable_same = {'true' if v['stable_same'] else 'false'}")
            lines.append(f"{s}_row_counts_same = {'true' if v['rows_same'] else 'false'}")
            lines.append(f"{s}_diff_tables = {len(v['tables'])}")
        lines.append("")
    for s in SYSTEMS:
        lines.append(f"[volatile.{s}]")
        lines.append("# 테이블 = 두 번 만들었을 때 값이 달랐던 컬럼")
        for t, cols in sorted(volatile.get(s, {}).items()):
            lines.append(f"{t} = [{', '.join(_q(c) for c in cols)}]")
        lines.append("")
    for s in SYSTEMS:
        lines.append(f"[rows.{s}]")
        for name, t in info[s]["per_table"].items():
            lines.append(f"{name} = {t['rows']}")
        lines.append("")
    path = HERE / "MANIFEST.toml"
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return path


def compare(a: Path, b: Path, info_a: dict, info_b: dict) -> dict:
    out = {}
    for s in SYSTEMS:
        ta, tb = info_a[s]["per_table"], info_b[s]["per_table"]
        diff = sorted(n for n in set(ta) | set(tb) if ta.get(n, {}).get("sha256") != tb.get(n, {}).get("sha256"))
        detail = {}
        for n in diff:
            if n in ta and n in tb:
                detail[n] = column_diff(a / f"{s}.db", b / f"{s}.db", n)
        out[s] = {"same": info_a[s]["dump_sha256"] == info_b[s]["dump_sha256"], "tables": diff, "detail": detail,
                  "rows_same": {n: t["rows"] for n, t in ta.items()} == {n: t["rows"] for n, t in tb.items()}}
    return out


def _old_manifest() -> dict:
    p = HERE / "MANIFEST.toml"
    if not p.is_file():
        return {}
    import tomllib

    return tomllib.loads(p.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", default=DEMO_TODAY)
    ap.add_argument("--verify", action="store_true", help="db/verify/ 에 한 번 더 만들어 정렬 덤프를 견주고, 달랐던 칸을 [volatile.*]에 적는다")
    ap.add_argument("--skip-build", action="store_true", help="db/ (와 --verify면 db/verify/)를 다시 만들지 않고 해시·비교만 다시 낸다")
    ap.add_argument("--detail", action="store_true", help="--verify에서 테이블마다 다른 컬럼을 모두 적는다")
    a = ap.parse_args(argv)
    out = HERE / "db"
    old = _old_manifest()
    volatile = {s: dict(old.get("volatile", {}).get(s, {})) for s in SYSTEMS}
    runs = {s: {"seconds": old.get("db", {}).get(s, {}).get("reset_seconds", 0)} for s in SYSTEMS}
    if not a.skip_build:
        runs = build(out, a.today)
        print("만듦:", {s: r["seconds"] for s, r in runs.items()}, "초")
    verify = None
    if a.verify:
        volatile = {s: {} for s in SYSTEMS}  # 이번 비교로 새로 정한다
        vout = out / "verify"
        if not a.skip_build:
            build(vout, a.today)
        info1, info2 = summarize(out), summarize(vout)
        verify = compare(out, vout, info1, info2)
        for s in SYSTEMS:
            v = verify[s]
            by_col: dict[str, list[str]] = {}
            for n, d in v["detail"].items():
                for c in d["columns"]:
                    by_col.setdefault(c, []).append(n)
                    volatile[s].setdefault(n, [])
                    if c not in volatile[s][n]:
                        volatile[s][n].append(c)
                if a.detail:
                    print(f"   - {s}.{n}: 행 {d['rows_a']}/{d['rows_b']}, 한쪽에만 있는 행 {d['rows_only_a']}/{d['rows_only_b']}, 다른 컬럼 {d['columns']}")
            print(f"[verify] {s}: 정렬 덤프 {'같음' if v['same'] else '다름'}, 테이블별 행 수 {'같음' if v['rows_same'] else '다름'}, "
                  f"파일 해시 {'같음' if info1[s]['file_sha256'] == info2[s]['file_sha256'] else '다름'}, 다른 테이블 {len(v['tables'])}")
            for c, ts in sorted(by_col.items(), key=lambda kv: -len(kv[1])):
                more = "" if len(ts) <= 6 else f" 외 {len(ts) - 6}"
                print(f"   컬럼 {c}: 테이블 {len(ts)}개 ({', '.join(ts[:6])}{more})")
            # 값 묶음은 같은데 어느 행에 붙는지가 다른 테이블(예: 변경 기록의 일련번호가 넣는 순서에 따라 달라짐)은 기본 키를 더한다
            for n in v["detail"]:
                if masked_rows(out / f"{s}.db", n, volatile[s].get(n, [])) != masked_rows(vout / f"{s}.db", n, volatile[s].get(n, [])):
                    pks = pk_columns(out / f"{s}.db", n)
                    volatile[s].setdefault(n, [])
                    volatile[s][n] += [c for c in pks if c not in volatile[s][n]]
                    print(f"   행 번호가 다른 테이블 {n}: 기본 키 {pks}를 더함")
        s2 = summarize(vout, volatile)
    info = summarize(out, volatile)
    if verify is not None:
        for s in SYSTEMS:
            verify[s]["stable_same"] = info[s]["stable_dump_sha256"] == s2[s]["stable_dump_sha256"]
            print(f"[verify] {s}: 달랐던 칸을 뺀 정렬 덤프 {'같음' if verify[s]['stable_same'] else '다름'}")
    elif old:
        for s in SYSTEMS:
            want = old.get("db", {}).get(s, {}).get("stable_dump_sha256")
            if want:
                print(f"[MANIFEST 대조] {s}: 달랐던 칸을 뺀 정렬 덤프가 앞의 값과 {'같음' if want == info[s]['stable_dump_sha256'] else '다름'}")
    for s in SYSTEMS:
        i = info[s]
        print(f"{s}: 테이블 {i['tables']}(자료 있는 것 {i['tables_with_rows']}), 행 {i['rows']}, 파일 {i['file_sha256'][:16]}…, "
              f"덤프 {i['dump_sha256'][:16]}…, 안정 덤프 {i['stable_dump_sha256'][:16]}…")
    path = write_manifest(info, runs, a.today, verify, volatile)
    print("썼음:", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
