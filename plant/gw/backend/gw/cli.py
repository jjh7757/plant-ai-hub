"""`uv run gw reset | serve | worker`.

- reset: 스키마를 지우고 다시 만든 뒤 seed를 넣는다(구현 공통 지시 3절). 기본은 시연 결재 문서까지 넣고 `--no-demo-docs`면 뺀다.
- serve: http://127.0.0.1:8400 (`--host`, `--port`).
- worker: 예약 작업 실행기. 연동 대기열 송신(IF.OUTBOX.DISPATCH, 01 4.7절)과 그 밖의 예약 작업을 돈다.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from plant_common.db import Database


def _reset(demo_docs: bool = True) -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .db import Base
    from .seed import run_all
    from .system import build_system

    settings = load_settings()
    cfg = build_system(settings)
    autodiscover("gw.modules")
    db: Database = cfg.database
    if db.is_sqlite:
        # 서로 가리키는 행이 있으면 SQLite는 외래 키를 켠 채로 테이블을 지울 수 없다. SQL Server는 필요 없다.
        with db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            Base.metadata.drop_all(conn)
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
    else:
        Base.metadata.drop_all(db.engine)
    Base.metadata.create_all(db.engine)
    with db.session() as s:
        done = run_all(s, demo_docs=demo_docs)
    print(f"스키마 {len(Base.metadata.tables)}개 테이블을 다시 만들고 seed {len(done)}개 파일을 넣었습니다{'' if demo_docs else '(시연 결재 문서 제외)'}. ({settings.database_url.split('@')[-1]})")
    return 0


def _serve(host: str, port: int) -> int:
    import uvicorn

    from .main import create_app

    uvicorn.run(create_app(), host=host, port=port)
    return 0


def _worker(interval: int, once: bool) -> int:
    from plant_common.jobs import run_due
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .system import build_system

    build_system(load_settings())
    autodiscover("gw.modules")
    log = logging.getLogger("gw.worker")
    log.info("예약 작업 실행기를 시작합니다(%s초 간격).", interval)
    while True:
        try:
            runs = run_due()
            if runs:
                log.info("실행: %s", runs)
        except Exception:  # 실행기는 멈추지 않는다
            log.exception("예약 작업 실행 중 오류")
        if once:
            return 0
        time.sleep(interval)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="gw")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("reset", help="스키마를 다시 만들고 seed를 넣는다(기본은 시연 결재 문서 포함)")
    rp.add_argument("--no-demo-docs", action="store_true", help="시연 결재 문서(A~D)를 넣지 않는다")
    sp = sub.add_parser("serve", help="서버")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8400)
    wp = sub.add_parser("worker", help="예약 작업 실행기")
    wp.add_argument("--interval", type=int, default=20)
    wp.add_argument("--once", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "reset":
        return _reset(demo_docs=not a.no_demo_docs)
    if a.cmd == "serve":
        return _serve(a.host, a.port)
    return _worker(a.interval, a.once)


if __name__ == "__main__":
    raise SystemExit(main())
