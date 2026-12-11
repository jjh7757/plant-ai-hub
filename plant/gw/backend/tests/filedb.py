"""파일 기반 SQLite로 그룹웨어 앱을 띄우는 시험 도우미(ERP `tests/filedb.py`와 같은 쓰임, 복사·잠김 감시는 공용 `plant_common.testing`).

보통 시험(`conftest.py`의 `app`)은 메모리 DB라 연결 하나를 같이 써서, 한 요청 안에서 주 세션이 쓴 채 다른 세션이 쓰거나 읽는
꼴의 `database is locked`가 드러나지 않는다. 메모리 앱에 준비한 자료를 파일로 옮겨 그 파일로 새 앱을 띄운다.
새 앱을 만들면 `plant_common.system.configure`가 그 앱의 설정으로 바뀌므로, 그 시험 안에서는 파일 앱만 쓴다.
"""

from __future__ import annotations

from plant_common import codes
from plant_common.testing import copy_memory_db, guard_new_session

from gw.main import create_app

from .conftest import _settings


def file_app(mem_app, tmp_path, *, guard: bool = True):
    database = copy_memory_db(mem_app.state.system.database, tmp_path / "gw_file.db")
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach_file")
    application = create_app(settings, database)
    codes.invalidate()
    if guard:
        guard_new_session(database)
    return application
