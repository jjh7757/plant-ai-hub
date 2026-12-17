"""조치 서버가 업무 DB `erp`의 로그 백업을 **백업 서비스에 부탁**하는 작은 프로그램(시연 서버에만).

조치 서버는 root이고 공격을 재현하는 망에 붙어 있으므로 업무 백업의 비밀번호·암호화 키·저장소를 주지 않는다. 대신 볼륨 둘로 말을 주고받는다.

- `backup-ask`(조치 서버만 쓴다): `want` 한 줄 `<id> log erp`. 임시 파일에 쓴 뒤 바꿔치기해서 반만 쓰인 줄을 읽지 않게 한다.
- `backup-out`(백업 서비스만 쓴다, 조치 서버는 읽기만): `ack`의 `<id> ok` 또는 `<id> fail <까닭>`. 다른 id의 답은 무시한다.

사용: `ask_backup.py log --only erp`(`PLANTRESPOND_LOG_BACKUP_CMD` 뒤에 조치 서버가 붙이는 꼴 그대로). 그 밖의 인자는 거절한다.
60초 안에 `ok`가 오지 않거나 `fail`이면 종료 코드 1. 같은 id는 서비스가 한 번만 처리하므로 부탁할 때마다 새 id를 쓴다.
조치 서버 안에서 동시에 두 곳(조치 화면과 lab.py)이 부탁해도 서로의 `want`를 덮지 않게 잠근다.
"""

from __future__ import annotations

import os
import secrets
import sys
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # 윈도우(개발 PC 시험)에는 없다. 서버는 리눅스다
    fcntl = None

ASK = Path(os.environ.get("LAB_BACKUP_ASK", "/run/backup-ask"))
OUT = Path(os.environ.get("LAB_BACKUP_OUT", "/run/backup-out"))
WAIT_SEC = 60
DB = "erp"


def answer(text: str, id_: str) -> tuple[bool, str] | None:
    """`ack`에서 이 id의 답(마지막 줄). 없으면 None."""
    got = None
    for ln in text.splitlines():
        head, _, rest = ln.strip().partition(" ")
        if head == id_:
            word, _, why = rest.partition(" ")
            got = (word == "ok", why.strip() if word != "ok" else "")
    return got


def ask(wait: float = WAIT_SEC, sleep=time.sleep, clock=time.monotonic) -> tuple[bool, str]:
    """(성공, 까닭). 부탁을 적고 답을 기다린다."""
    id_ = secrets.token_hex(8)
    try:
        with (ASK / ".lock").open("w") as lock:
            if fcntl:
                fcntl.flock(lock, fcntl.LOCK_EX)
            tmp = ASK / f".want.{id_}"
            tmp.write_text(f"{id_} log {DB}\n", encoding="ascii")
            os.replace(tmp, ASK / "want")
            end = clock() + wait
            while True:
                try:
                    if (r := answer((OUT / "ack").read_text(encoding="utf-8", errors="replace"), id_)) is not None:
                        return r
                except OSError:
                    pass
                if clock() >= end:
                    return False, "백업 서비스가 답하지 않았습니다"
                sleep(1)
    except OSError as e:
        return False, f"부탁을 적지 못했습니다({type(e).__name__})"


def main(argv: list[str]) -> int:
    if argv != ["log", "--only", DB]:
        print("사용: ask_backup.py log --only erp", file=sys.stderr)
        return 2
    ok, why = ask()
    if not ok:
        print(why, file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
