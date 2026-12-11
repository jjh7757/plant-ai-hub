"""실연동 점검: 한 시스템의 연동 대기열을 다시 보내거나 예약 작업 하나를 손으로 돌린다.

그 시스템의 가상 환경에서 돈다(저장소 루트에서)::

    uv run --directory plant/erp/backend --env-file live.env python ../../tools/live_run.py erp requeue [IF-PMS-07,IF-PMS-08]
    uv run --directory plant/erp/backend --env-file live.env python ../../tools/live_run.py erp dispatch
    uv run --directory plant/erp/backend --env-file live.env python ../../tools/live_run.py erp job IF-MES-01.DAILY full
    uv run --directory plant/erp/backend --env-file live.env python ../../tools/live_run.py erp report

- requeue: 보냄 건을 모두(또는 준 인터페이스만) `대기`로 돌린다. 시연 seed가 "보냈다"고 적어 둔 건을 실제로 보내 보는 데 쓴다.
- dispatch: 더 보낼 것이 없을 때까지 송신 처리(보류가 풀린 받은 건의 재처리 포함)를 부른다.
- job: 예약 작업 하나를 지금 돌린다. `full`을 주면 전체 동기화(`{"full": true}`).
- report: 인터페이스 × 상태별 건수와 실패 사유.

**시험용 DB(`live.env`)에서만 쓴다.** 대기열 상태를 직접 바꾸므로 운영 DB에 쓰지 않는다. 절차와 결과는 `plant/docs/실연동-점검.md`.
"""

from __future__ import annotations

import importlib
import sys
from collections import Counter
from datetime import datetime

from sqlalchemy import select


def boot(sysname: str):
    settings = importlib.import_module(f"{sysname}.config").load_settings()
    cfg = importlib.import_module(f"{sysname}.system").build_system(settings)
    from plant_common.screen import autodiscover

    if sysname == "mes":  # 서버·실행기와 같은 범위(POP 패널까지)를 등록한다
        autodiscover("mes.modules", importlib.import_module("mes.main").MES_SUBPACKAGES)
    else:
        autodiscover(f"{sysname}.modules")
    return cfg


def dispatch_fn(sysname: str):
    if sysname == "mes":
        return importlib.import_module("mes.modules.ifm.services").dispatch_due
    if sysname == "gw":
        return importlib.import_module("gw.modules.ifm.outbound").dispatch_due
    from plant_common.integration.outbox import dispatch_due

    return dispatch_due


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if len(argv) < 2:
        print(__doc__)
        return 1
    sysname, cmd, rest = argv[0], argv[1], argv[2:]
    cfg = boot(sysname)
    from plant_common.codes import code, code_name

    b = cfg.b("outbox")
    major = cfg.code_majors

    def send_rows(s, only=None):
        rows = s.scalars(select(b.model).where(b.col("direction") == code(major["direction"], "보냄"))
                         .order_by(b.col("outbox_seq"))).all()
        return [r for r in rows if not only or r.if_no in only]

    def report() -> None:
        with cfg.database.session() as s:
            rows = send_rows(s)
            cnt = Counter((r.if_no, code_name(b.get(r, "state"))) for r in rows)
            for k in sorted(cnt):
                print(f"  {k[0]:10s} {k[1]:6s} {cnt[k]}")
            errs: Counter = Counter()
            sample: dict = {}
            for r in rows:
                if code_name(b.get(r, "state")) != "성공" and r.last_error:
                    key = (r.if_no, (r.last_error or "")[:160])
                    errs[key] += 1
                    sample.setdefault(key, r.if_key)
            for k, n in errs.most_common(60):
                print(f"  ! {k[0]} x{n} (예: {sample[k]}): {k[1]}")

    if cmd == "requeue":
        only = set(rest[0].split(",")) if rest else None
        with cfg.database.session() as s:
            n = 0
            for r in send_rows(s, only):
                b.set(r, "state", code(major["outbox_state"], "대기"))
                r.try_count = 0
                r.next_try_at = datetime(2000, 1, 1)
                r.last_error = None
                r.done_at = None
                n += 1
        print(f"{sysname}: {n}건을 대기로 돌렸습니다.")
    elif cmd == "dispatch":
        fn = dispatch_fn(sysname)
        prev = None
        for i in range(40):
            stats = fn()
            with cfg.database.session() as s:
                left = sum(1 for r in send_rows(s) if code_name(b.get(r, "state")) == "대기")
            print(f"  회차 {i + 1}: {stats} 남은 대기 {left}", flush=True)
            if left == 0 or left == prev:
                break
            prev = left
        report()
    elif cmd == "job":
        task = rest[0]
        params = {"full": True} if len(rest) > 1 and rest[1] == "full" else {}
        if sysname == "mes":
            run_job = importlib.import_module("mes.modules.sy.job_services").run_job
        else:
            from plant_common.jobs import run_job
        jb, rb = cfg.b("job"), cfg.b("job_run")
        with cfg.database.session() as s:
            j = s.scalars(select(jb.model).where(jb.col("task_name") == task)).first()
            if j is None:
                names = sorted(jb.get(x, "task_name") for x in s.scalars(select(jb.model)))
                print(f"작업 {task}이(가) 없습니다. 있는 것: {', '.join(names)}")
                return 1
            job_seq = jb.get(j, "job_seq")
        run_seq = run_job(job_seq, params=params) if params else run_job(job_seq)
        with cfg.database.session() as s:
            r = s.get(rb.model, run_seq)
            d = {c.key: getattr(r, c.key) for c in r.__table__.columns}
            skip = ("company_seq", "created_at", "created_by", "updated_at", "updated_by")
            print(f"{task}: " + ", ".join(f"{k}={v}" for k, v in d.items() if v not in (None, "") and k not in skip))
    elif cmd == "report":
        report()
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
