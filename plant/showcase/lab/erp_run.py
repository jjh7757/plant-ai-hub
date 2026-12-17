"""**업무 ERP**를 띄우고 돌보는 작은 관리 프로그램(컨테이너 `erp`의 첫 프로그램). 시연 서버에만 있다.

- 설정 파일 `erp.env`(비밀 아님)를 컨테이너의 환경 변수 위에 얹어 `erp serve`를 띄운다. 파일이 없으면 환경 변수만 쓴다.
- ERP가 스스로 끝나면 5초 뒤 다시 띄운다(컨테이너의 `restart`가 하던 일). 설정이 틀리면 시작과 종료를 되풀이한다.
- `erp.want`가 바뀌면 설정을 새로 읽어 다시 띄우고 `erp.ack`에 적는다. 조치 서버의 "설정 되돌리기"와 "다시 시작"이 이 길로 온다(`svc.py`).
- ERP가 화면에 낸 글을 `erp.log`에도 적는다(업무 서버의 로그 볼륨 `svc.ERP_LOG`). 운영 수집기가 이 파일과 `erp.env`를 읽어 허브에 보낸다(IF-AI-25).
  로그 볼륨이 가득 차 못 적어도 ERP는 멈추지 않는다(조사 체험 `disklog`).

조사 체험 `erpconf`(`lab.py`)는 `erp.env`에 개발용 키 한 줄을 실제로 넣는다. 그러면 운영 ERP가 시작을 거절하고 화면이 정말로 열리지 않는다.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import svc

AGAIN_SEC = 5
LOG_MAX = 5 * 1024 * 1024
COMMAND = ["/app/plant/erp/backend/.venv/bin/erp", "serve", "--host", "0.0.0.0", "--port", "8100"]


class Erp:
    def __init__(self, conf: Path = svc.ERP_CONF, run: Path = svc.ERP_RUN, command: list[str] | None = None, clock=time.monotonic, logs: Path | None = None):
        self.conf, self.dir, self.command, self.clock, self.logs = conf, run, command or COMMAND, clock, logs or svc.ERP_LOG
        self.child: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self.seen, self.again = 0, 0.0

    # ------------------------------------------------ 글

    def say(self, line: str) -> None:
        print(line, flush=True)
        try:
            p = self.logs / "erp.log"
            with p.open("a" if p.exists() and p.stat().st_size < LOG_MAX else "w", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        except OSError:
            pass  # 기록하지 못해도 ERP는 돈다

    def _read(self, child: subprocess.Popen) -> None:
        for raw in child.stdout:
            if line := raw.decode("utf-8", errors="replace").rstrip():
                self.say(line)

    # ------------------------------------------------ 띄우기와 멈추기

    def wanted(self) -> int:
        try:
            return int(json.loads((self.conf / "erp.want").read_text(encoding="utf-8"))["n"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def start(self) -> None:
        try:
            extra = svc.read_env((self.conf / "erp.env").read_text(encoding="utf-8"))
        except OSError:
            extra = {}
        self.child = subprocess.Popen(self.command, env={**os.environ, **extra}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.reader = threading.Thread(target=self._read, args=(self.child,), daemon=True)
        self.reader.start()

    def stop(self) -> None:
        if self.child and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(8)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        self.child = None

    def tick(self) -> None:
        n = self.wanted()
        if self.seen and n == self.seen or not n and self.child:
            if self.child and self.child.poll() is not None:
                self.reader.join(2)  # 남긴 글을 먼저 적는다
                self.say(f"ERP 프로그램이 끝났습니다(종료 코드 {self.child.returncode}). {AGAIN_SEC}초 뒤에 다시 시작합니다.")
                self.child, self.again = None, self.clock() + AGAIN_SEC
            if self.child is None and self.clock() >= self.again:
                self.start()
            return
        if self.child:
            self.say("ERP를 다시 시작합니다.")
        self.stop()
        self.start()
        if n:
            self.seen = n
            svc.put(self.dir / "erp.ack", str(n))


def main() -> None:
    erp = Erp()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        while True:
            erp.tick()
            time.sleep(0.2)
    finally:
        erp.stop()


if __name__ == "__main__":
    main()
