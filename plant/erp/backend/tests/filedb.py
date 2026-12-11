"""파일 기반 SQLite로 ERP 앱을 띄우는 시험 도우미.

보통 시험(`conftest.py`의 `app`)은 메모리 DB이고 연결 하나를 같이 쓴다. 그래서 "요청 처리 중 주 세션이 쓴 뒤
다른 세션(`write_if_log(own_session=True)`)이 쓰는" 꼴의 잠김(`database is locked`)이 드러나지 않는다.
시연·실연동은 파일 DB라 연결 풀이 연결을 따로 연다. 이 도우미는 메모리 앱에 준비한 자료를 그대로 파일로 옮겨
그 파일로 새 앱을 띄운다(복사·잠김 감시는 공용 `plant_common.testing`).

```python
def test_x(app, setup, tmp_path):            # setup이 메모리 앱에 자료를 만든 뒤
    fapp = file_app(app, tmp_path)           # 같은 자료의 파일 DB 앱
    c = file_login(fapp, "drafter")
```
"""

from __future__ import annotations

import os

from fastapi.testclient import TestClient

from plant_common import codes
from plant_common.testing import copy_memory_db, guard_new_session

from erp.main import create_app

from .conftest import PASSWORD, _settings, do_login


def file_app(mem_app, tmp_path, *, busy_timeout: float = 5.0):
    """메모리 앱의 DB를 `tmp_path/erp_file.db`로 복사해 그 파일로 새 앱을 만든다(연결 풀이 연결을 따로 연다).

    `busy_timeout`은 sqlite3 기본값(5초)과 같게 둔다: 잠김이 있으면 실제처럼 기다리다 `database is locked`가 난다."""
    database = copy_memory_db(mem_app.state.system.database, tmp_path / "erp_file.db")
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach_file")
    if busy_timeout != 5.0:
        from sqlalchemy import event

        @event.listens_for(database.engine, "connect")
        def _timeout(dbapi_conn, _rec):  # pragma: no cover - 시험 설정
            dbapi_conn.execute(f"PRAGMA busy_timeout={int(busy_timeout * 1000)}")
    application = create_app(settings, database)
    codes.invalidate()
    guard_new_session(database)
    return application


def file_login(application, user_id: str, password: str = PASSWORD) -> TestClient:
    """500을 예외로 올리지 않고 응답으로 받는 클라이언트(화면이 보는 것과 같게).
    원인 예외(`database is locked` 등)를 보려면 환경 변수 `FILEDB_RAISE=1`로 돌린다."""
    c = TestClient(application, raise_server_exceptions=os.environ.get("FILEDB_RAISE") == "1")
    do_login(c, user_id, password)
    return c
