"""파일 기반 SQLite로 ERP 앱을 띄우는 시험 도우미.

보통 시험(`conftest.py`의 `app`)은 메모리 DB이고 연결 하나를 같이 쓴다. 그래서 "요청 처리 중 주 세션이 쓴 뒤
다른 세션(`write_if_log(own_session=True)`)이 쓰는" 꼴의 잠김(`database is locked`)이 드러나지 않는다.
시연·실연동은 파일 DB라 연결 풀이 연결을 따로 연다. 이 도우미는 메모리 앱에 준비한 자료를 그대로 파일로 옮겨
그 파일로 새 앱을 띄운다.

```python
def test_x(app, setup, tmp_path):            # setup이 메모리 앱에 자료를 만든 뒤
    fapp = file_app(app, tmp_path)           # 같은 자료의 파일 DB 앱
    c = file_login(fapp, "drafter")
```
"""

from __future__ import annotations

import os
import sqlite3

from fastapi.testclient import TestClient

from plant_common import codes
from plant_common.db import Database

from erp.main import create_app

from .conftest import PASSWORD, _settings, do_login


def file_app(mem_app, tmp_path, *, busy_timeout: float = 5.0):
    """메모리 앱의 DB를 `tmp_path/erp_file.db`로 복사해 그 파일로 새 앱을 만든다(연결 풀이 연결을 따로 연다).

    `busy_timeout`은 sqlite3 기본값(5초)과 같게 둔다: 잠김이 있으면 실제처럼 기다리다 `database is locked`가 난다."""
    src = mem_app.state.system.database.engine.raw_connection().driver_connection
    path = tmp_path / "erp_file.db"
    dst = sqlite3.connect(str(path))
    src.backup(dst)
    dst.close()
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach_file")
    database = Database(f"sqlite:///{path.as_posix()}")
    assert "StaticPool" not in type(database.engine.pool).__name__  # 연결을 따로 여는 풀이어야 잠김이 드러난다
    if busy_timeout != 5.0:
        from sqlalchemy import event

        @event.listens_for(database.engine, "connect")
        def _timeout(dbapi_conn, _rec):  # pragma: no cover - 시험 설정
            dbapi_conn.execute(f"PRAGMA busy_timeout={int(busy_timeout * 1000)}")
    application = create_app(settings, database)
    codes.invalidate()
    _guard_new_session(database)
    return application


def _guard_new_session(database: Database) -> None:
    """요청 처리의 주 세션이 DB에 쓰기 트랜잭션을 연 채로 다른 세션을 열면 바로 실패시킨다.

    잠김은 그 다른 세션이 쓸 때 5초 기다린 뒤에야 드러나고, 주 세션의 쓰기가 아직 DB로 나가지 않았으면(flush 전)
    우연히 드러나지 않는다. 그 우연에 기대지 않게, 다른 세션을 여는 순간 주 세션의 sqlite 연결이 쓰기 트랜잭션 중인지 본다."""
    from plant_common.db.engine import current_session, has_current_session

    orig = database.new_session

    def guarded():
        if has_current_session():
            s = current_session()
            if s.new or s.dirty or s.deleted:  # 아직 flush 전이어도 다음 조회의 autoflush가 언제든 쓰기를 내보낸다
                raise AssertionError("주 세션에 DB로 나갈 변경이 있는데 다른 세션을 열었습니다(SQLite 파일 DB에서 잠길 수 있습니다).")
            if s.in_transaction() and s.bind is not None:
                dbapi = s.connection().connection.dbapi_connection
                if getattr(dbapi, "in_transaction", False):
                    raise AssertionError("주 세션이 쓰기 트랜잭션 중인데 다른 세션을 열었습니다(SQLite 파일 DB에서 잠깁니다).")
        return orig()

    database.new_session = guarded


def file_login(application, user_id: str, password: str = PASSWORD) -> TestClient:
    """500을 예외로 올리지 않고 응답으로 받는 클라이언트(화면이 보는 것과 같게).
    원인 예외(`database is locked` 등)를 보려면 환경 변수 `FILEDB_RAISE=1`로 돌린다."""
    c = TestClient(application, raise_server_exceptions=os.environ.get("FILEDB_RAISE") == "1")
    do_login(c, user_id, password)
    return c
