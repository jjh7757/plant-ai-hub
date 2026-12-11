"""시험 도우미: 메모리 DB 자료를 파일 SQLite로 옮기고, "쓰기를 연 채 다른 세션 열기"를 바로 실패시킨다.

보통 시험은 메모리 DB(연결 하나를 같이 씀)라 요청 처리 중 주 세션이 쓴 뒤 다른 세션(`write_if_log(own_session=True)` 등)이
쓰는 꼴의 잠김(`database is locked`)이 드러나지 않는다. 시연·실연동은 파일 DB라 연결 풀이 연결을 따로 열어 잠긴다.
각 시스템의 `tests/filedb.py`가 이 두 함수로 자기 앱을 파일 DB로 다시 띄운다.

운영 코드는 이 모듈을 쓰지 않는다.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .db import Database


def copy_memory_db(mem_database: Database, path: Path) -> Database:
    """메모리 앱의 DB 내용을 `path` 파일로 복사하고, 그 파일을 여는 새 `Database`(연결 풀이 연결을 따로 연다)를 돌려준다."""
    src = mem_database.engine.raw_connection().driver_connection
    dst = sqlite3.connect(str(path))
    src.backup(dst)
    dst.close()
    database = Database(f"sqlite:///{path.as_posix()}")
    assert "StaticPool" not in type(database.engine.pool).__name__  # 연결을 따로 여는 풀이어야 잠김이 드러난다
    return database


def guard_new_session(database: Database) -> None:
    """요청 처리의 주 세션이 DB에 쓰기 트랜잭션을 연 채로 다른 세션을 열면 바로 실패시킨다.

    잠김은 그 다른 세션이 쓸 때 5초 기다린 뒤에야 드러나고, 주 세션의 쓰기가 아직 DB로 나가지 않았으면(flush 전)
    우연히 드러나지 않는다. 그 우연에 기대지 않게, 다른 세션을 여는 순간 주 세션에 나갈 변경이 있는지,
    주 세션의 sqlite 연결이 쓰기 트랜잭션 중인지를 본다."""
    from .db.engine import current_session, has_current_session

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
