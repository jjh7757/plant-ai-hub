"""DB까지 보는 생존 확인(`GET .../health/db`).

- 앱이 평소 쓰는 엔진으로 `SELECT 1`만 묻는다. 세션을 열지 않으므로 감사·연동 기록 훅이 돌지 않는다.
- 시간 제한 안에 답이 없거나 예외가 나면 503 `{"status": "fail", "db": "fail"}`. 오류 글·접속 정보는 싣지 않는다.
- DB가 답 없이 멈추면 묻는 스레드가 시간 제한 뒤에도 남는다. 앞 스레드가 아직 매달려 있으면 새로 띄우지 않고 바로 실패로 답한다.
  수집기가 10초마다 물어도 매달린 스레드(와 그 스레드가 붙든 연결)는 엔진마다 하나를 넘지 않는다(AI 25 2.3절, 검토에서 더함).
"""

from __future__ import annotations

import threading

from fastapi.responses import JSONResponse
from sqlalchemy import text

DB_CHECK_TIMEOUT = 3.0

_lock = threading.Lock()
_busy: dict[int, threading.Thread] = {}  # 엔진 id → 아직 끝나지 않은 확인 스레드


def db_alive(database, timeout: float = DB_CHECK_TIMEOUT) -> bool:
    box: dict[str, bool] = {}
    key = id(database.engine)

    def _ask() -> None:
        try:
            with database.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            box["ok"] = True
        except Exception:
            box["ok"] = False
        finally:
            with _lock:
                if _busy.get(key) is threading.current_thread():
                    del _busy[key]

    with _lock:
        prev = _busy.get(key)
        if prev is not None and prev.is_alive():
            return False  # 앞 확인이 아직 DB에 매달려 있다
        t = threading.Thread(target=_ask, daemon=True)
        _busy[key] = t
    t.start()
    t.join(timeout)
    return box.get("ok", False)


def db_health_response(database, timeout: float = DB_CHECK_TIMEOUT) -> JSONResponse:
    if db_alive(database, timeout):
        return JSONResponse({"status": "ok", "db": "ok"})
    return JSONResponse({"status": "fail", "db": "fail"}, status_code=503)
