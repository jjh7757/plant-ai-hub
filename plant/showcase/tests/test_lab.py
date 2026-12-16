"""시연 서버의 실습 자리(lab/lab.py). DB와 컨테이너 없이 폴더와 다시 채우는 때만 본다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests
"""

from __future__ import annotations

import importlib
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_LOG_DIR", str(tmp_path))
    return importlib.reload(importlib.import_module("lab"))


def test_파일은_보관_기간이_지난_열네_개와_오늘_것_하나(lab, tmp_path):
    monkey = lab
    monkey.OLD_SIZE, monkey.TODAY_SIZE = 1000, 5000  # 윈도우는 구멍 파일을 만들지 않을 수 있어 작게 본다
    now = time.time()
    lab.make_files(now)
    assert lab.old_files(now) == 14 and len(list(tmp_path.glob("*.log"))) == 15
    for p in tmp_path.glob("*.log"):
        if p.stat().st_mtime < now - lab.KEEP_DAYS * 86400:
            p.unlink()
    assert lab.old_files(now) == 0
    lab.make_files(now)
    assert lab.old_files(now) == 14


def test_처음에는_바로_채우고_비운_뒤에는_10분을_기다린다(lab):
    t, empty, filled = [0.0], [True], []
    s = lab.Spot("x", lambda: empty[0], lambda: (filled.append(t[0]), empty.__setitem__(0, False)), clock=lambda: t[0])
    assert s.tick() and filled == [0.0]
    assert not s.tick()
    empty[0] = True  # 방문자가 비웠다
    t[0] = 100
    assert not s.tick()
    t[0] = 100 + lab.AGAIN_SEC - 1
    assert not s.tick()
    t[0] = 100 + lab.AGAIN_SEC
    assert s.tick() and len(filled) == 2


def test_채우지_못하면_다음에_다시_해_본다(lab):
    n = []

    def fill():
        n.append(1)
        if len(n) < 2:
            raise RuntimeError("아직 DB가 없다")
    s = lab.Spot("x", lambda: len(n) < 2, fill, clock=lambda: 0.0)
    with pytest.raises(RuntimeError):
        s.tick()
    assert s.tick() and len(n) == 2
