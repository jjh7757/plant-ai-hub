"""plant_common.health: 시간 제한을 넘기면 실패로 본다."""

from __future__ import annotations

import threading
import time

from plant_common.health import db_alive


class _SlowEngine:
    def connect(self):
        time.sleep(1.0)
        raise RuntimeError("늦음")


class _Db:
    engine = _SlowEngine()


def test_db_alive_gives_up_after_timeout():
    t0 = time.monotonic()
    assert db_alive(_Db(), timeout=0.2) is False
    assert time.monotonic() - t0 < 0.9


class _HangEngine:
    """풀어 줄 때까지 DB가 답하지 않는 엔진. 몇 번 연결을 시도했는지 센다."""

    def __init__(self):
        self.gate = threading.Event()
        self.calls = 0

    def connect(self):
        self.calls += 1
        self.gate.wait(5)
        return _Conn()


class _Conn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, _sql):
        return None


def test_db_alive_does_not_pile_up_threads_while_db_hangs():
    db = type("Db", (), {})()
    db.engine = _HangEngine()
    assert db_alive(db, timeout=0.1) is False  # 첫 확인은 시간 제한으로 실패하고 스레드는 매달린 채 남는다
    t0 = time.monotonic()
    for _ in range(5):
        assert db_alive(db, timeout=0.1) is False  # 매달린 확인이 있으면 새로 띄우지 않고 바로 실패
    assert time.monotonic() - t0 < 0.2
    assert db.engine.calls == 1
    db.engine.gate.set()  # DB가 돌아온다
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not db_alive(db, timeout=0.5):
        time.sleep(0.05)
    assert db_alive(db, timeout=0.5) is True
