"""`uv run pms reset | serve | worker`.

- reset: 스키마를 지우고 다시 만든 뒤 seed를 넣는다(구현 공통 지시 3절).
- serve: http://127.0.0.1:8200 (`--host`, `--port`).
- worker: 예약 작업 실행기. 연동 대기열 송신(IF.OUTBOX.DISPATCH, 1분 간격)과 그 밖의 예약 작업을 돈다. 선행 작업이 오늘 끝나기를
  기다리는 PMS 실행기(`modules/sy/runner.py`)다(공용 `run_due`는 선행을 모른다).
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

from plant_common.db import Database


def _reset() -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .db import Base
    from .seed import run_all
    from .system import build_system

    settings = load_settings()
    cfg = build_system(settings)
    autodiscover("pms.modules")
    db: Database = cfg.database
    if db.is_sqlite:
        # 서로 가리키는 행(부서의 상위·후속 부서 등)이 있으면 SQLite는 외래 키를 켠 채로 테이블을 지울 수 없다.
        with db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            Base.metadata.drop_all(conn)
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn.commit()
    else:
        Base.metadata.drop_all(db.engine)
    Base.metadata.create_all(db.engine)
    with db.session() as s:
        done = run_all(s)
    print(f"스키마 {len(Base.metadata.tables)}개 테이블을 다시 만들고 seed {len(done)}개 파일을 넣었습니다. ({settings.database_url.split('@')[-1]})")
    from . import demo

    print(f"시연 seed의 기준일(D)은 {demo.demo_today()}(날짜는 시나리오 그대로 고정. 서버의 '오늘'은 PMS_DEMO_TODAY={settings.demo_today or '(없음, 실제 날짜)'}). 로그인: 사용자ID = 사번(150012 김도윤 PM, 080003 정민아 PMO), "
          "비밀번호는 pms/modules/sy/seed/s800_demo_org.py의 DEMO_PASSWORD")
    return 0


def _serve(host: str, port: int) -> int:
    import uvicorn

    from .main import create_app

    uvicorn.run(create_app(), host=host, port=port)
    return 0


def _worker(interval: int, once: bool) -> int:
    from plant_common.screen import autodiscover

    from .config import load_settings
    from .modules.sy.runner import run_due_with_prereq
    from .system import build_system

    build_system(load_settings())
    autodiscover("pms.modules")
    log = logging.getLogger("pms.worker")
    log.info("예약 작업 실행기를 시작합니다(%s초 간격).", interval)
    while True:
        try:
            runs = run_due_with_prereq()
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
    p = argparse.ArgumentParser(prog="pms")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("reset", help="스키마를 다시 만들고 seed를 넣는다")
    sp = sub.add_parser("serve", help="서버")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8200)
    wp = sub.add_parser("worker", help="예약 작업 실행기")
    wp.add_argument("--interval", type=int, default=20)
    wp.add_argument("--once", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "reset":
        return _reset()
    if a.cmd == "serve":
        return _serve(a.host, a.port)
    return _worker(a.interval, a.once)


if __name__ == "__main__":
    raise SystemExit(main())
