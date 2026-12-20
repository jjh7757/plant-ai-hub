"""네 시스템의 시연 견본(상대가 실제로 보낸 본문)을 한 번에 다시 뽑는다.

각 시스템의 시연 seed는 "상대가 이런 것을 보냈다"를 **상대 시연 DB의 연동 대기열(`if_outbox`)에서 뽑은 견본 JSON**으로 받는다
(`plant/docs/시연-자료-대조.md`). 견본은 서로 다른 시점에 뽑히면 어긋나므로, 이 도구가 네 시스템을 임시 DB로 새로 reset해
견본을 전부 다시 뽑고 저장소의 것과 비교한다. **견본 다시 뽑기는 이 도구 하나로 한다.**

저장소 루트에서(표준 라이브러리만 쓴다. 각 시스템의 가상 환경은 `uv run --directory`로 부른다)::

    python plant/tools/refresh_fixtures.py                     # 다시 뽑아 달라진 파일을 쓰고 알린다
    python plant/tools/refresh_fixtures.py --check             # 쓰지 않는다. 달라진 파일이 있으면 종료 코드 1
    python plant/tools/refresh_fixtures.py --until-stable      # 달라지는 것이 없을 때까지 되풀이(최대 5회)
    python plant/tools/refresh_fixtures.py --only erp,gw       # 그 시스템에서 뽑는 견본만 쓴다(비교는 전부 한다)

## 견본과 뽑는 기준

네 시스템을 임시 SQLite 파일 DB `plant/<시스템>/backend/data/<시스템>_fixture.db`로 `reset`한다(시연 seed 포함, 기준일 `*_DEMO_TODAY=2026-12-18`.
`*_demo.db`·`*_live.db`는 건드리지 않는다). 시연 seed가 올리는 첨부 파일은 `data/<시스템>_fixture_attach/`(`<시스템>_ATTACH_DIR`)에 두어 실제 서버의 `data/attach`에 섞이지 않게 하고, 끝나면 임시 DB와 그 폴더를 지운다. ERP는 reset과 전체 동기화의 시계를 고정해(아래) 벽시계가 견본에 들어가지 않게 한다.

| 견본(저장소 안 위치) | 뽑는 곳 | 기준 |
|---|---|---|
| `erp/backend/erp/demo/fixture/pms_outbox.json` | PMS 시연 DB | IF-PMS-04(WBS)·IF-PMS-05(진척) 보냄 건 |
| `erp/backend/erp/demo/fixture/mes_outbox.json` | MES 시연 DB | IF-MES-03·04·05·06·07 보냄 건 |
| `erp/backend/erp/demo/fixture/gw_outbox.json` | 그룹웨어 시연 DB | IF-GW-03(결재 이벤트) 보냄 건 |
| `pms/backend/pms/demo_fixture/erp_outbox.json` | ERP 시연 DB | IF-PMS-* 보냄 건 |
| `mes/backend/mes/demo_fixture/erp_master.json` | ERP 시연 DB, **전체 동기화 뒤** | IF-MES-01 보냄 건 전부(reset 때 쌓인 것 + 전체 동기화 `IF-MES-01.DAILY` `{"full": true}`) |
| `mes/backend/mes/demo_fixture/erp_work.json` | ERP 시연 DB | IF-MES-02·08·09 보냄 건 |
| `gw/backend/gw/demo_fixture/erp_outbox.json` | ERP 시연 DB, **전체 동기화 뒤** | IF-GW-01(조직 전체 동기화 `IF-GW-01.DAILY` `{"full": true}` 포함)·IF-GW-04(회신) 보냄 건 |
| `gw/backend/gw/demo_fixture/erp_appr_docs.json` | ERP 시연 DB | ERP가 그룹웨어 결재를 거쳐 확정했다고 가진 완료 문서(결재 연동 건 중 그룹웨어 seed가 손으로 만드는 A·B-1·B-2·C를 뺀 것). 문서마다 `sy_appr_link`(번호·상신 요청 시각)·`sy_appr_link_event`(이벤트)·IF-GW-04 회신(대기열 본문과 쌓은 시각)·IF-GW-02 본문(`appr._draft_payload`가 지금 만드는 본문) |
| `gw/backend/tests/ex/fixture/erp_drafts.json` | ERP 시연 DB | IF-GW-02 요청 본문 셋: B-2 구매품의 회차 2·A 실행예산·C 회계전표(ERP 시험 `tests/demo/test_gw_draft_samples.py`의 `build_samples`와 같다. 실행예산 A는 상신하던 때의 상태로 만든다). 그룹웨어 시험이 읽는다 |
| `gw/backend/gw/demo_fixture/erp_drafts.json` | ERP 시연 DB | 위와 같은 내용 그대로. 그룹웨어 시연 seed(`s950_demo_docs.py`)가 손으로 만드는 문서 A·B-1·B-2·C의 본문(ERP가 실제로 보내는 모양)으로 읽는다(seed가 시험 폴더를 읽지 않게 따로 둔다) |

- `export_if_fixture.py`와 같은 규칙: 받은 보류 건(`hold_reason`)은 빼고 생성 순서(`outbox_seq`)대로, 한 건 = `{seq, if_no, if_key, created_at, payload, …}`, 키 정렬, 들여쓰기 1칸.
- 전체 동기화는 서버 없이 ERP 예약 작업을 `{"full": true}`로 돌려 대기열에만 쌓는다(`live_run.py job … full`과 같다). 보내지 않는다.
- ERP의 reset 시계는 `2026-12-18 09:00:00`, 전체 동기화 시계는 `09:10:00`로 고정한다. 안 그러면 기준정보 행의 원천 변경시각(`changed_at`)과 전체 동기화 건의 만든 시각이
  뽑을 때마다(벽시계대로) 달라져 견본이 영영 수렴하지 않는다.
- 파일은 개행 `\\n`, UTF-8로 쓴다. 비교는 개행 차이(`\\r\\n`)를 무시한다.

## 서로 물려 있다

ERP는 PMS·MES·그룹웨어의 견본을, 그 셋은 ERP의 견본을 받는다. 한 번 돌려 달라진 견본이 다음 reset의 입력이 되어 또 달라질 수 있으므로,
`--until-stable`은 한 바퀴(네 시스템 reset → 견본 뽑기 → 달라진 파일 쓰기)를 달라지는 것이 없을 때까지 되풀이한다(최대 5회).
마지막 `--check`가 0으로 끝나면 수렴한 것이다.

## 안에서 도는 방식

이 파일은 두 얼굴이다. 위의 호출은 부모(표준 라이브러리만)이고, 부모가 `uv run --directory plant/<시스템>/backend python plant/tools/refresh_fixtures.py --worker …`로
부르는 것이 그 시스템의 가상 환경 안에서 도는 일꾼이다(`reset`·`job`·`erp-docs`·`erp-drafts`). 서버는 띄우지 않는다.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANT = HERE.parent
SYSTEMS = ("erp", "pms", "mes", "gw")
DEMO_TODAY = "2026-12-18"
RESET_AT = datetime(2026, 12, 18, 9, 0, 0)  # ERP reset 시계
SYNC_AT = datetime(2026, 12, 18, 9, 10, 0)  # ERP 전체 동기화 시계
MAX_ROUNDS = 5

# 그룹웨어 seed(`s950_demo_docs.py`)가 손으로 만드는 문서의 결재 문서 ID. 나머지 ERP 완료 문서가 `erp_appr_docs.json`이다.
HANDMADE_DOCS = ("GW20260209-000001", "GW20261016-000005", "GW20261018-000007", "GW20261217-000003")

# 대기열에서 뽑는 견본: (파일, 뽑는 시스템, 인터페이스 번호 앞부분들)
EXPORTS = [
    ("erp/backend/erp/demo/fixture/pms_outbox.json", "pms", ("IF-PMS-04", "IF-PMS-05")),
    ("erp/backend/erp/demo/fixture/mes_outbox.json", "mes", ("IF-MES-03", "IF-MES-04", "IF-MES-05", "IF-MES-06", "IF-MES-07")),
    ("erp/backend/erp/demo/fixture/gw_outbox.json", "gw", ("IF-GW-03",)),
    ("pms/backend/pms/demo_fixture/erp_outbox.json", "erp", ("IF-PMS",)),
    ("mes/backend/mes/demo_fixture/erp_master.json", "erp", ("IF-MES-01",)),
    ("mes/backend/mes/demo_fixture/erp_work.json", "erp", ("IF-MES-02", "IF-MES-08", "IF-MES-09")),
    ("gw/backend/gw/demo_fixture/erp_outbox.json", "erp", ("IF-GW",)),
]
APPR_DOCS = "gw/backend/gw/demo_fixture/erp_appr_docs.json"
DRAFTS = "gw/backend/tests/ex/fixture/erp_drafts.json"
DRAFTS_SEED = "gw/backend/gw/demo_fixture/erp_drafts.json"  # DRAFTS와 같은 내용
DRAFTS_NOTE = "ERP가 시연 자료로 만든 IF-GW-02 요청 본문. 손으로 고치지 않는다. 만드는 명령은 옆 README.md"


def backend(sysname: str) -> Path:
    return PLANT / sysname / "backend"


def db_path(sysname: str) -> Path:
    return backend(sysname) / "data" / f"{sysname}_fixture.db"


# ================================================================ 견본 뽑기 (표준 라이브러리만)


def export_outbox(db: Path, prefixes: tuple[str, ...]) -> list[dict]:
    """`export_if_fixture.py`와 같다: 보냄 건 중 보류가 아닌 것을 `outbox_seq` 순으로."""
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("pragma table_info(if_outbox)")}
        if not cols:
            raise SystemExit(f"{db}: if_outbox 표가 없습니다.")
        out = []
        for r in con.execute("select * from if_outbox order by outbox_seq"):
            d = dict(r)
            if not any(d["if_no"].startswith(p) for p in prefixes):
                continue
            if d.get("hold_reason"):
                continue
            row = {"seq": d["outbox_seq"], "if_no": d["if_no"], "if_key": d["if_key"], "created_at": d["created_at"],
                   "payload": json.loads(d["payload"]) if d["payload"] else None}
            for extra in ("seq_no", "method", "path"):  # MES·그룹웨어 대기열에만 있는 칸
                if extra in cols and d.get(extra) is not None:
                    row[extra] = d[extra]
            out.append(row)
        return out
    finally:
        con.close()


def dump(obj, *, sort_keys: bool = False, indent: int = 1) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=sort_keys) + "\n"


def norm(text: str) -> str:
    return text.replace("\r\n", "\n")


# ================================================================ 일꾼 (각 시스템의 가상 환경 안)


def _worker_env(sysname: str) -> None:
    sys.path.insert(0, str(HERE))
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(backend(sysname)))


def w_reset(sysname: str) -> int:
    from plant_common import clock

    if sysname == "erp":
        clock.set_frozen(RESET_AT)  # 기준정보 행의 `changed_at`이 벽시계가 되지 않게
    mod = __import__(f"{sysname}.cli", fromlist=["main"])
    rc = mod.main(["reset"])
    clock.set_frozen(None)
    return rc


def w_job(sysname: str, task: str) -> int:
    from plant_common import clock

    import live_run

    clock.set_frozen(SYNC_AT)
    try:
        return live_run.main([sysname, "job", task, "full"])
    finally:
        clock.set_frozen(None)


def _erp_boot():
    from plant_common.screen import autodiscover

    from erp.config import load_settings
    from erp.system import build_system

    cfg = build_system(load_settings())
    autodiscover("erp.modules")
    return cfg


def w_erp_docs() -> list[dict]:
    """`erp_appr_docs.json`: ERP가 그룹웨어 결재를 거쳐 확정했다고 가진 완료 문서(그룹웨어 seed가 손으로 만드는 4건을 뺀 나머지)."""
    from sqlalchemy import select

    from plant_common.db import bind_session

    from erp.demo.util import principal_of
    from erp.modules.ac.models import AcSlip
    from erp.modules.sy import appr
    from erp.modules.sy.models import SyApprDocCfg, SyApprLink, SyUser

    cfg = _erp_boot()
    path = db_path("erp")
    con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    links = [dict(r) for r in con.execute("select * from sy_appr_link where appr_doc_id is not null order by link_seq")]
    events = {}
    for r in con.execute("select * from sy_appr_link_event order by link_seq, event_serl"):
        events.setdefault(r["link_seq"], []).append(dict(r))
    replies: dict[str, list[dict]] = {}
    for r in con.execute("select * from if_outbox where if_no = 'IF-GW-04' order by outbox_seq"):
        replies.setdefault(r["if_key"], []).append(dict(r))
    con.close()
    out = []
    s = cfg.database.new_session()
    try:
        with bind_session(s):
            for lk in links:
                if lk["appr_doc_id"] in HANDMADE_DOCS:
                    continue
                c = s.get(SyApprDocCfg, lk["doc_kind_seq"])
                rep = replies.get(lk["appr_doc_id"]) or []
                if not rep:
                    raise SystemExit(f"결재 문서 {lk['appr_doc_id']}의 IF-GW-04 회신이 대기열에 없습니다.")
                user = principal_of(s, s.get(SyUser, lk["drafter_user_seq"]))
                if c.doc_kind_cd == "Slip":  # 본문 처리가 승인된 전표를 막는다. 상신하던 때의 상태로(이 세션은 되돌린다)
                    s.get(AcSlip, lk["erp_doc_seq"]).is_approved = False
                doc = appr.SourceDoc(s, appr.doc_prog(s, c), lk["erp_doc_seq"])
                payload, _, _ = appr._draft_payload(s, c, doc, lk["erp_doc_seq"], user, lk["appr_round"])
                out.append({
                    "erp_link_seq": lk["link_seq"], "appr_doc_id": lk["appr_doc_id"], "appr_doc_no": lk["appr_doc_no"],
                    "requested_at": lk["requested_at"],
                    "events": [{k: e[k] for k in ("event_serl", "event_kind", "actor_emp_no", "actor_name", "event_at", "comment",
                                                  "line_no", "line_kind")} for e in events.get(lk["link_seq"], [])],
                    "reply_at": rep[-1]["created_at"], "reply": json.loads(rep[-1]["payload"]),
                    "draft": json.loads(json.dumps(payload, ensure_ascii=False, default=str)),
                })
    finally:
        s.rollback()
        s.close()
    return out


def w_erp_drafts() -> dict:
    """`erp_drafts.json`: ERP 시험 `test_gw_draft_samples.build_samples`와 같은 방법(그 시험이 이 파일과 같은지 본다)."""
    c = _erp_boot()
    from tests.demo.test_gw_draft_samples import build_samples

    return {"_설명": DRAFTS_NOTE, "drafts": build_samples(c.database)}


def worker_main(argv: list[str]) -> int:
    sysname, cmd, rest = argv[0], argv[1], argv[2:]
    _worker_env(sysname)
    if cmd == "reset":
        return w_reset(sysname)
    if cmd == "job":
        return w_job(sysname, rest[0])
    if cmd in ("erp-docs", "erp-drafts"):
        obj = w_erp_docs() if cmd == "erp-docs" else w_erp_drafts()
        Path(rest[0]).write_text(dump(obj, indent=1 if cmd == "erp-docs" else 2), encoding="utf-8", newline="\n")
        return 0
    raise SystemExit(f"알 수 없는 일꾼 명령: {cmd}")


# ================================================================ 부모


def run_worker(sysname: str, *args: str, log: bool = True) -> None:
    env = dict(os.environ)
    prefix = sysname.upper()
    env[f"{prefix}_DATABASE_URL"] = f"sqlite:///data/{sysname}_fixture.db"
    env[f"{prefix}_DEMO_TODAY"] = DEMO_TODAY
    env[f"{prefix}_ATTACH_DIR"] = str(attach_dir(sysname))  # 시연 seed가 올린 첨부 파일(ERP 성적서 등)이 실제 서버의 data/attach에 섞이지 않게
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("ERP_GW_MODE", None)
    cmd = ["uv", "run", "--directory", str(backend(sysname)), "python", str(HERE / "refresh_fixtures.py"), "--worker", sysname, *args]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        tail = "\n".join((p.stdout + p.stderr).splitlines()[-25:])
        raise SystemExit(f"{sysname} {' '.join(args)} 실패(종료 코드 {p.returncode}):\n{tail}")
    if log:
        last = [x for x in p.stdout.splitlines() if x.strip()][-1:]
        print(f"  {sysname} {args[0]}: {last[0][:140] if last else ''}", flush=True)


def attach_dir(sysname: str) -> Path:
    return backend(sysname) / "data" / f"{sysname}_fixture_attach"


def clean(sysname: str) -> None:
    shutil.rmtree(attach_dir(sysname), ignore_errors=True)
    for suffix in ("", "-journal", "-wal", "-shm"):
        f = Path(str(db_path(sysname)) + suffix)
        if f.exists():
            f.unlink()


def one_round(only: set[str] | None, check: bool) -> list[tuple[str, str]]:
    """한 바퀴. 달라진 파일 [(상대 경로, 요약)]을 돌려주고, `check`가 아니면 쓴다."""
    for s in SYSTEMS:
        clean(s)
    try:
        print("네 시스템을 임시 DB로 reset", flush=True)
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda s: run_worker(s, "reset"), SYSTEMS))
        print("ERP 전체 동기화(IF-MES-01.DAILY·IF-GW-01.DAILY, 대기열에만 쌓는다)", flush=True)
        run_worker("erp", "job", "IF-MES-01.DAILY")
        run_worker("erp", "job", "IF-GW-01.DAILY")
        tmp = PLANT / "tools" / "_refresh_tmp"
        tmp.mkdir(exist_ok=True)
        results: dict[str, str] = {}
        for rel, src, prefixes in EXPORTS:
            rows = export_outbox(db_path(src), prefixes)
            results[rel] = dump(rows, sort_keys=True)
        run_worker("erp", "erp-docs", str(tmp / "docs.json"), log=False)
        run_worker("erp", "erp-drafts", str(tmp / "drafts.json"), log=False)
        results[APPR_DOCS] = (tmp / "docs.json").read_text(encoding="utf-8")
        results[DRAFTS] = results[DRAFTS_SEED] = (tmp / "drafts.json").read_text(encoding="utf-8")
        for f in tmp.glob("*"):
            f.unlink()
        tmp.rmdir()
    finally:
        for s in SYSTEMS:
            clean(s)
    changed: list[tuple[str, str]] = []
    owner = {rel: src for rel, src, _ in EXPORTS} | {APPR_DOCS: "erp", DRAFTS: "erp", DRAFTS_SEED: "erp"}
    for rel, new in results.items():
        f = PLANT / rel
        old = f.read_text(encoding="utf-8") if f.exists() else None
        if old is not None and norm(old) == new:
            continue
        changed.append((rel, summarize(old, new)))
        if not check and (only is None or owner[rel] in only):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(new, encoding="utf-8", newline="\n")
    return changed


def summarize(old: str | None, new: str) -> str:
    if old is None:
        return "새 파일"
    try:
        a, b = json.loads(old), json.loads(new)
    except ValueError:
        return "내용이 다름"
    if isinstance(a, dict):
        a, b = a.get("drafts", a), b.get("drafts", b)
    if isinstance(a, list) and isinstance(b, list):
        diff = sum(1 for x, y in zip(a, b) if x != y) + abs(len(a) - len(b))
        return f"{len(a)}건 -> {len(b)}건, 달라진 건 {diff}"
    return "내용이 다름"


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if argv and argv[0] == "--worker":
        return worker_main(argv[1:])
    ap = argparse.ArgumentParser(description="네 시스템의 시연 견본을 한 번에 다시 뽑는다.")
    ap.add_argument("--check", action="store_true", help="쓰지 않는다. 저장소의 견본이 다시 뽑은 것과 다르면 종료 코드 1")
    ap.add_argument("--until-stable", action="store_true", help=f"달라지는 것이 없을 때까지 되풀이한다(최대 {MAX_ROUNDS}회)")
    ap.add_argument("--only", help="쓸 견본을 뽑는 시스템(쉼표로 여럿). 예: erp,gw")
    a = ap.parse_args(argv)
    only = {x.strip() for x in a.only.split(",") if x.strip()} if a.only else None
    if only and not only <= set(SYSTEMS):
        raise SystemExit(f"--only는 {', '.join(SYSTEMS)} 중에서 고릅니다.")
    rounds = 1 if (a.check or not a.until_stable) else MAX_ROUNDS
    for n in range(1, rounds + 1):
        print(f"== {n}번째 바퀴", flush=True)
        changed = one_round(only, a.check)
        if not changed:
            print("달라진 견본이 없습니다.")
            return 0
        verb = "다릅니다" if a.check else "고쳐 썼습니다"
        for rel, why in changed:
            print(f"  {rel}: {why} ({verb})")
        if a.check:
            return 1
        if not a.until_stable:
            print("연동된 견본은 서로 물려 있으니 `--until-stable`로 달라지는 것이 없을 때까지 돌리십시오.")
            return 0
    print(f"{MAX_ROUNDS}번을 돌았는데도 달라지는 견본이 있습니다. 수렴하지 않았습니다.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
