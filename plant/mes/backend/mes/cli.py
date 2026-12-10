"""`uv run mes reset | serve | worker`.

- reset: 스키마를 지우고 다시 만든 뒤 seed를 넣는다(구현 공통 지시 3절).
- serve: http://127.0.0.1:8300 (`--host`, `--port`).
- worker: 예약 작업 실행기. 연동 대기열 송신(IF.OUTBOX.DISPATCH, 1분 간격, 01 4.8절)과 그 밖의 예약 작업을 돈다.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from plant_common.db import Database


def _reset(demo: bool = True) -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .main import MES_SUBPACKAGES
    from .db import Base
    from .seed import run_all
    from .system import build_system

    settings = load_settings()
    cfg = build_system(settings)
    autodiscover("mes.modules", MES_SUBPACKAGES)  # 서버와 같은 범위(POP 패널이 거는 공정완료 조건 등)를 등록한다
    db: Database = cfg.database
    if db.is_sqlite:
        # 부서 ↔ 사원(부서장)처럼 서로 가리키는 행이 있으면 SQLite는 외래 키를 켠 채로 테이블을 지울 수 없다.
        # SQL Server는 use_alter 제약을 먼저 지우므로 이 처리가 필요 없다.
        with db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            Base.metadata.drop_all(conn)
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
    else:
        Base.metadata.drop_all(db.engine)
    Base.metadata.create_all(db.engine)
    with db.session() as s:
        done = run_all(s, demo=demo)
    print(f"스키마 {len(Base.metadata.tables)}개 테이블을 다시 만들고 seed {len(done)}개 파일을 넣었습니다. ({settings.database_url.split('@')[-1]})")
    return 0


def _serve(host: str, port: int) -> int:
    import uvicorn

    from .main import create_app

    uvicorn.run(create_app(), host=host, port=port)
    return 0


def _worker(interval: int, once: bool) -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .main import MES_SUBPACKAGES
    from .modules.sy.job_services import run_due  # MES 실행기: 선행 대기·한도·경고(01 7.14절)
    from .system import build_system

    build_system(load_settings())
    autodiscover("mes.modules", MES_SUBPACKAGES)  # 서버와 같은 범위(POP 패널이 거는 공정완료 조건 등)를 등록한다
    log = logging.getLogger("mes.worker")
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
    p = argparse.ArgumentParser(prog="mes")
    sub = p.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("reset", help="스키마를 다시 만들고 seed를 넣는다(시연 자료 포함)")
    rp.add_argument("--no-demo", action="store_true", help="시연 거래 자료(`DEMO = True` seed)를 넣지 않는다")
    sp = sub.add_parser("serve", help="서버")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8300)
    wp = sub.add_parser("worker", help="예약 작업 실행기")
    wp.add_argument("--interval", type=int, default=20)
    wp.add_argument("--once", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "reset":
        return _reset(demo=not a.no_demo)
    if a.cmd == "serve":
        return _serve(a.host, a.port)
    return _worker(a.interval, a.once)


if __name__ == "__main__":
    raise SystemExit(main())
