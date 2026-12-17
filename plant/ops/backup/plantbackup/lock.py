"""저장소를 바꾸는 명령끼리 순서를 지키는 파일 잠금(`<data_dir>/.run.lock`).

백업 서비스의 일정 작업과 요청 작업, 사람이 손으로 돌리는 명령이 같은 저장소(목록·앵커·상태 파일)를 동시에 쓰지 않게 한다.
기다리는 상한은 `PLANTBACKUP_LOCK_WAIT_SEC`(기본 1800초). 넘으면 `EXIT_LOCK_TIMEOUT`(75)으로 끝난다.
fcntl이 없는 곳(Windows 개발 PC)은 msvcrt, 둘 다 없으면 잠금 없이 지나간다(로컬 개발용. 서버는 리눅스라 fcntl이 있다).
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

try:  # 리눅스(서버)
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:
    msvcrt = None

EXIT_LOCK_TIMEOUT = 75  # sysexits의 EX_TEMPFAIL: 잠시 뒤 다시 하면 된다
DEFAULT_WAIT_SEC = 1800.0
# 저장소를 바꾸는 명령. status·report 같은 읽기 위주 명령은 잠그지 않는다(report는 대기열을 옮기므로 잠근다)
LOCKED_CMDS = frozenset({"full", "diff", "log", "files", "restore-test", "anchors", "prune", "report", "offsite"})


class LockTimeout(Exception):
    pass


def wait_sec(env: dict[str, str] | None = None) -> float:
    e = os.environ if env is None else env
    try:
        return max(0.0, float(e.get("PLANTBACKUP_LOCK_WAIT_SEC", DEFAULT_WAIT_SEC)))
    except ValueError:
        return DEFAULT_WAIT_SEC


def _try(fd: int) -> bool:
    if fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False
    if msvcrt is not None:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    return True


def _release(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
    elif msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextmanager
def run_lock(data_dir: Path, wait: float | None = None, poll: float = 0.2):
    wait = wait_sec() if wait is None else wait
    data_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(data_dir / ".run.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + wait
        while not _try(fd):
            if time.monotonic() >= deadline:
                raise LockTimeout(f"다른 백업 작업이 끝나지 않아 {int(wait)}초를 기다렸다가 그만둡니다.")
            time.sleep(poll)
        try:
            yield
        finally:
            _release(fd)
    finally:
        os.close(fd)
