"""파일 기반 SQLite로 MES 앱을 띄우는 시험 도우미(ERP `tests/filedb.py`와 같은 쓰임, 복사·잠김 감시는 공용 `plant_common.testing`).

보통 시험(`conftest.py`의 `app`)은 메모리 DB라 연결 하나를 같이 써서, 요청 처리 중 주 세션이 쓴 뒤 다른 세션
(`write_if_log(own_session=True)`)이 쓰는 꼴의 `database is locked`가 드러나지 않는다. 메모리 앱에 준비한 자료를 파일로 옮겨
그 파일로 새 앱을 띄운다.

```python
def test_x(app, erp_call, tmp_path):
    erp_call.issue()                       # 메모리 앱에 받음 계정 키를 만든 뒤
    fapp = file_app(app, tmp_path)         # 같은 자료의 파일 DB 앱
```
"""

from __future__ import annotations

from plant_common import codes
from plant_common.testing import copy_memory_db, guard_new_session

from mes.main import create_app

from .conftest import _settings


def file_app(mem_app, tmp_path):
    database = copy_memory_db(mem_app.state.system.database, tmp_path / "mes_file.db")
    settings = _settings()
    settings.attach_dir = str(tmp_path / "attach_file")
    application = create_app(settings, database)
    codes.invalidate()
    guard_new_session(database)
    return application
