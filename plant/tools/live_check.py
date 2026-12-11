"""실연동 점검: 시험용 DB 네 개의 상태를 떠 두고(snapshot), 두 상태를 맞대어 달라진 것(diff)과 새 연동 기록(log)을 본다.

저장소 루트에서(표준 라이브러리만 쓴다. SQLite 파일 DB 전용)::

    python plant/tools/live_check.py snapshot seed            # 네 시스템의 data/<sys>_live.db → plant/.live/seed/
    python plant/tools/live_check.py diff pms seed            # seed 때와 지금의 PMS 자료 차이
    python plant/tools/live_check.py diff pms seed after 5 mf_mat   # 두 스냅샷 사이, 표본 5건, 표 이름에 mf_mat이 든 것만
    python plant/tools/live_check.py log erp seed             # seed 뒤에 생긴 ERP 연동 기록 요약

- diff: 표마다 기본 키로 맞대어 `+` 새 행, `~` 바뀐 칸을 보인다. 수신 시각·요청 ID처럼 받을 때마다 바뀌는 칸과 기록성 표는 뺀다.
- log: 방향 × 인터페이스 × HTTP 상태 × 결과별 건수와 사유 표본.

쓰임: 시연 seed가 "상대가 이런 것을 보냈다"고 넣어 둔 자료가 상대의 실제 송신과 같은지 확인한다. 네 시스템을 `reset` → 짝짓기 →
`snapshot seed` → 대기열 재전송(`live_run.py`) 뒤 `diff`에 뜻 있는 차이가 없어야 한다. 절차와 결과는 `plant/docs/실연동-점검.md`.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

PLANT = Path(__file__).resolve().parent.parent
SNAP = PLANT / ".live"
SYSTEMS = ("erp", "pms", "mes", "gw")
# 받을 때마다 바뀌는 칸(뜻 있는 차이가 아니다)
IGNORE_COLS = {"updated_at", "updated_by", "created_at", "created_by", "last_used_at", "last_recv_changed_at", "last_recv_at",
               "received_at", "if_request_id", "sync_changed_at", "last_batch_id", "mes_sent_at", "src_send_no", "send_no",
               "recv_no", "first_recv_at", "last_sync_at", "recv_at", "sent_at", "erp_changed_at", "acked_at",
               "full_seen_at", "last_notified_at"}
# 기록성 표(늘어나는 것이 정상이다)
SKIP_TABLES = ("if_log", "if_outbox", "if_key_state", "if_key_history", "sy_audit", "sy_change_log", "sy_job", "sy_access_log",
               "sy_account_change_log", "sy_login_log", "sy_data_change", "sy_api_log", "nt_", "wo_recv_log", "mt_issue_log",
               "pj_erp_event", "sy_ext_key_seq", "sy_session")


def db_path(sysname: str, where: str) -> Path:
    if where == "live":
        return PLANT / sysname / "backend" / "data" / f"{sysname}_live.db"
    return SNAP / where / f"{sysname}_live.db"


def connect(p: Path) -> sqlite3.Connection:
    if not p.is_file():
        raise SystemExit(f"{p} 파일이 없습니다.")
    con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def snapshot(name: str) -> int:
    dst = SNAP / name
    dst.mkdir(parents=True, exist_ok=True)
    for s in SYSTEMS:
        src = db_path(s, "live")
        if src.is_file():
            shutil.copy2(src, dst / src.name)
            print(f"{s}: {src.name} → .live/{name}/")
        else:
            print(f"{s}: {src} 없음(건너뜀)")
    return 0


def diff(sysname: str, a: str, b: str = "live", nsample: int = 3, only: str = "", verbose: bool = False) -> int:
    ca, cb = connect(db_path(sysname, a)), connect(db_path(sysname, b))
    tables = [r[0] for r in cb.execute("select name from sqlite_master where type='table' order by 1")]
    found = 0
    for t in tables:
        if (not verbose and any(t.startswith(p) for p in SKIP_TABLES)) or (only and only not in t):
            continue
        info = cb.execute(f"pragma table_info({t})").fetchall()
        cols = [r[1] for r in info]
        pk = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5] > 0] or cols[:1]
        try:
            ra = {tuple(r[k] for k in pk): tuple(r) for r in ca.execute(f"select {','.join(cols)} from {t}")}
        except sqlite3.Error as e:
            print(f"## {t}: 앞 DB에서 읽지 못함({e})")
            continue
        rb = {tuple(r[k] for k in pk): tuple(r) for r in cb.execute(f"select {','.join(cols)} from {t}")}
        added = [k for k in rb if k not in ra]
        removed = [k for k in ra if k not in rb]
        changed, colcnt = [], Counter()
        for k, row in rb.items():
            if k in ra:
                d = [(c, ra[k][i], row[i]) for i, c in enumerate(cols)
                     if (verbose or c not in IGNORE_COLS) and ra[k][i] != row[i]]
                if d:
                    changed.append((k, d))
                    colcnt.update(c for c, _, _ in d)
        if not (added or removed or changed):
            continue
        found += 1
        print(f"## {t}: 추가 {len(added)}, 삭제 {len(removed)}, 변경 {len(changed)} (전체 {len(rb)}) 바뀐 칸 {dict(colcnt)}")
        for k in added[:nsample]:
            print("   + " + ", ".join(f"{c}={str(v)[:60]}" for c, v in zip(cols, rb[k])
                                      if v not in (None, "") and c not in IGNORE_COLS)[:420])
        for k in removed[:nsample]:
            print(f"   - {k}")
        for k, d in changed[:nsample]:
            label = " ".join(str(v)[:30] for c, v in zip(cols, rb[k]) if c.endswith(("_no", "_cd", "_name", "_id")) and v)[:90]
            print(f"   ~ {k} [{label}] " + "; ".join(f"{c}: {str(x)[:70]!r} → {str(y)[:70]!r}" for c, x, y in d)[:520])
    if not found:
        print(f"{sysname}: {a} → {b} 뜻 있는 차이가 없습니다.")
    return 0


def code_names(con: sqlite3.Connection) -> dict[str, str]:
    out: dict[str, str] = {}
    for t, k, v in (("sy_minor_code", "minor_cd", "minor_name"), ("sy_code", "code_cd", "code_name")):
        try:
            out.update({str(r[0]): r[1] for r in con.execute(f"select {k}, {v} from {t}")})
        except sqlite3.Error:
            pass
    return out


def log(sysname: str, since: str, nsample: int = 3) -> int:
    old = connect(db_path(sysname, since))
    mx = old.execute("select coalesce(max(log_seq), 0) from if_log").fetchone()[0]
    con = connect(db_path(sysname, "live"))
    names = code_names(con)
    cols = [r[1] for r in con.execute("pragma table_info(if_log)")]
    dcol = "direction" if "direction" in cols else "direction_cd"
    res_cols = [c for c in cols if c.endswith(("_result", "_result_cd"))]
    det_cols = [c for c in cols if c.endswith("_detail")]
    cnt_cols = [c for c in ("processed_count", "skipped_count", "held_count", "error_count") if c in cols]
    rows = con.execute("select * from if_log where log_seq > ? order by log_seq", (mx,)).fetchall()
    print(f"== {sysname}: {since} 뒤의 연동 기록 {len(rows)}건")
    cnt: Counter = Counter()
    samples: dict = defaultdict(list)
    for r in rows:
        d = dict(r)
        key = (names.get(str(d[dcol]), d[dcol]), d["if_no"], d["http_status"],
               tuple(names.get(str(d[c]), d[c]) for c in res_cols), tuple(d[c] for c in cnt_cols))
        cnt[key] += 1
        det = " | ".join(f"{c}={str(d[c])[:300]}" for c in det_cols if d[c] and d[c] != "서명 확인")
        if det and len(samples[key]) < nsample:
            samples[key].append(f"[{d['if_key']}] {det}")
    for k in sorted(cnt, key=lambda x: tuple(str(i) for i in x)):
        print(f"  {k[0]} {k[1]} HTTP {k[2]} 결과 {'/'.join(str(x) for x in k[3])} "
              + (f"(처리·건너뜀·보류·오류 {k[4]}) " if k[4] else "") + f"x{cnt[k]}")
        for s in samples[k]:
            print(f"      {s}")
    return 0


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) >= 2 and argv[0] == "snapshot":
        return snapshot(argv[1])
    if len(argv) >= 3 and argv[0] == "diff":
        verbose = "--all" in argv
        a = [x for x in argv[1:] if x != "--all"]
        return diff(a[0], a[1], a[2] if len(a) > 2 else "live", int(a[3]) if len(a) > 3 else 3, a[4] if len(a) > 4 else "", verbose)
    if len(argv) >= 3 and argv[0] == "log":
        return log(argv[1], argv[2], int(argv[3]) if len(argv) > 3 else 3)
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
