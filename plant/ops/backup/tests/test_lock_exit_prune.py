"""잠금(PLANTBACKUP_LOCK_WAIT_SEC), 종료 코드 구분(보고 실패 ≠ 백업 실패), prune의 대기 폴더 정리."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from plantbackup import cli
from plantbackup.lock import EXIT_LOCK_TIMEOUT, LockTimeout, run_lock

from .conftest import make_erp

HAS_FLOCK = sys.platform != "win32"


def _env(monkeypatch, tmp_path, db: Path, **extra):
    for k, v in {"PLANTBACKUP_ENGINE": "sqlite", "PLANTBACKUP_DATA_DIR": str(tmp_path / "data"), "PLANTBACKUP_TARGETS": "erp",
                 "PLANTBACKUP_SQLITE": f"erp={db}", **extra}.items():
        monkeypatch.setenv(k, v)


def test_보고만_실패하면_종료_코드_0과_대기열_문구(monkeypatch, tmp_path, capsys):
    db = tmp_path / "erp.db"
    make_erp(db)
    _env(monkeypatch, tmp_path, db)  # 허브 인증키가 없다 → 보고는 대기열에 남는다
    assert cli.main(["full"]) == 0
    out = capsys.readouterr().out
    assert "성공" in out and "대기열에 남김" in out
    assert len(list((tmp_path / "data" / "outbox").glob("*.json"))) == 1


def test_백업_자체_실패는_종료_코드_1(monkeypatch, tmp_path, capsys):
    _env(monkeypatch, tmp_path, tmp_path / "없는.db")
    assert cli.main(["full"]) == 1
    assert "실패" in capsys.readouterr().out


@pytest.mark.skipif(not HAS_FLOCK, reason="fcntl이 없는 곳(Windows)은 잠금 없이 지나간다")
def test_두번째는_기다리고_상한을_넘으면_75(tmp_path):
    d = tmp_path / "d"
    with run_lock(d, wait=5):
        with pytest.raises(LockTimeout):
            with run_lock(d, wait=0.5, poll=0.05):
                pass
    with run_lock(d, wait=0.5):  # 풀리고 나면 잡힌다
        pass


@pytest.mark.skipif(not HAS_FLOCK, reason="fcntl이 없는 곳(Windows)은 잠금 없이 지나간다")
def test_기다리다가_풀리면_이어서_한다(tmp_path):
    d = tmp_path / "d"
    got = []

    def second():
        with run_lock(d, wait=10, poll=0.05):
            got.append(time.monotonic())

    with run_lock(d, wait=5):
        t = threading.Thread(target=second)
        t.start()
        time.sleep(0.4)
        assert not got
        released = time.monotonic()
    t.join(5)
    assert got and got[0] >= released


@pytest.mark.skipif(not HAS_FLOCK, reason="fcntl이 없는 곳(Windows)은 잠금 없이 지나간다")
def test_명령은_잠금에_막히면_75로_끝난다(monkeypatch, tmp_path, capsys):
    db = tmp_path / "erp.db"
    make_erp(db)
    _env(monkeypatch, tmp_path, db, PLANTBACKUP_LOCK_WAIT_SEC="0.3")
    with run_lock(tmp_path / "data", wait=5):
        # 같은 프로세스의 다른 파일 기술자라 flock이 서로 막는다
        assert cli.main(["full"]) == EXIT_LOCK_TIMEOUT
        assert cli.main(["status"]) == 0  # 읽기 명령은 잠그지 않는다
    assert "잠금 시간 초과" in capsys.readouterr().out


def test_prune은_대기_폴더의_오래된_bak도_지운다(monkeypatch, tmp_path, capsys):
    db = tmp_path / "erp.db"
    make_erp(db)
    st = tmp_path / "staging"
    st.mkdir()
    old, new, other = st / "erp_log_20260101T000000_ab12.bak", st / "erp_log_20270101T000000_cd34.bak", st / "other.bak"
    for f in (old, new, other):
        f.write_bytes(b"x")
    long_ago = time.time() - 30 * 86400
    os.utime(old, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))
    _env(monkeypatch, tmp_path, db, PLANTBACKUP_STAGING_DIR=str(st))
    assert cli.main(["prune", "--days", "14"]) == 0
    assert not old.exists() and new.exists() and other.exists()  # 대상 이름으로 시작하는 .bak만, 오래된 것만
    assert "대기 폴더" in capsys.readouterr().out
