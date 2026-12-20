"""업무 서버(PMS·MES·그룹웨어)를 띄우고 화면에 낸 글을 로그 볼륨에도 적는 작은 실행기. 시연 서버에만 있다.

    python3 logrun.py <이름> -- <명령> [인자...]

- 명령을 그대로 띄우고, 명령이 낸 글(표준 출력·표준 오류)을 한 줄씩 화면(컨테이너 로그)에 그대로 내보내면서
  `/var/log/plant-app/<이름>.log`(환경 변수 `LOGRUN_DIR`로 바꾼다)에도 적는다. 운영 수집기가 이 파일을 읽어 허브에 보낸다(IF-AI-25).
- 파일이 5MB를 넘으면 지우고 새로 쓴다(`erp_run.py`의 `say`와 같은 규칙. 오래된 글은 남기지 않는다).
- 로그 볼륨이 가득 차거나 쓸 수 없어도 글을 적지 못할 뿐 업무 서버는 계속 돈다(조사 체험 `disklog`).
- 명령이 끝나면 같은 종료 코드로 끝난다(컨테이너의 `restart`가 다시 띄운다). 종료 신호(SIGTERM)는 명령에 넘긴다.
ERP는 설정 되돌리기·다시 시작 기능이 있어 `erp_run.py`를 따로 쓴다. 이 실행기에는 그런 기능이 없다.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

LOG_MAX = 5 * 1024 * 1024
LOG_DIR = Path(os.environ.get("LOGRUN_DIR", "/var/log/plant-app"))


def say(line: str, path: Path, limit: int = LOG_MAX) -> None:
    """한 줄을 화면에 내고 파일에 덧붙인다. 파일이 한도를 넘었으면 새로 쓴다. 못 적어도 넘어간다."""
    print(line, flush=True)
    try:
        with path.open("a" if path.exists() and path.stat().st_size < limit else "w", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
    except OSError:
        pass  # 기록하지 못해도 업무 서버는 돈다


def run(name: str, command: list[str], logs: Path | None = None, limit: int = LOG_MAX) -> int:
    path = (logs or LOG_DIR) / f"{name}.log"
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def stop(*_):
        if child.poll() is None:
            child.terminate()

    signal.signal(signal.SIGTERM, stop)
    for raw in child.stdout:
        if line := raw.decode("utf-8", errors="replace").rstrip():
            say(line, path, limit)
    return child.wait()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 3 or args[1] != "--":
        print("사용법: logrun.py <이름> -- <명령> [인자...]", file=sys.stderr)
        return 2
    return run(args[0], args[2:])


if __name__ == "__main__":
    sys.exit(main())
