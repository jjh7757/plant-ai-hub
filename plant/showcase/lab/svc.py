"""조사 화면의 "설정 되돌리기"와 "서비스 다시 시작"이 가는 길(시연 서버에만).

| 이름 | 무엇 | 정상으로 보는 때 |
|---|---|---|
| `erp` | **업무 ERP**. 컨테이너 `erp`의 관리 프로그램(`erp_run.py`)이 부탁을 받는다. 설정은 `erp.env` | `GET /api/v1/health`가 200 |
| `lab-dns` | 실습용  dnsmasq. 설정은 `dnsmasq.conf` | 발신 메일의 SPF와 DKIM 레코드를 물어 바른 답이 온다(`GET :8053/dns`) |

- `svc.py run`: 컨테이너 `lab-svc`가 돈다. 조치 서버와 같은 이름공간에서 127.0.0.1에만 연다. `<이름>.want`가 바뀌면 그대로 띄우거나 멈추고 `<이름>.ack`에 적는다.
- `svc.py restart erp`: 조치 서버가 부른다(`PLANTRESPOND_RESTART_CMD`). 부탁을 적고 받아들여질 때까지 기다린다. 살아났는지는 조치 서버가 상태 주소로 따로 본다.
- 설정 폴더(`CONF`, `ERP_CONF`)는 조치 서버만, 답 폴더(`ACK`, `ERP_RUN`)는 그 서비스의 컨테이너만 쓴다. ERP의 화면 글(`erp.log`)은 로그 볼륨(`ERP_LOG`)에 둔다.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

CONF = Path(os.environ.get("LAB_CONF_DIR", "/run/lab-conf"))
ACK = Path(os.environ.get("LAB_ACK_DIR", "/run/lab-svc"))
ERP_CONF = Path(os.environ.get("ERP_CONF_DIR", "/run/erp-conf"))
ERP_RUN = Path(os.environ.get("ERP_RUN_DIR", "/run/erp-run"))
ERP_LOG = Path(os.environ.get("ERP_LOG_DIR", "/var/log/plant-app"))  # 업무 서버의 로그 볼륨(크기가 정해진 파일 시스템). 가득 차도 ERP는 멈추지 않는다
NAMES = ("dns",)  # 이 컨테이너가 돌보는 것
TARGETS = {"erp": "erp", "lab-dns": "dns"}  # `restart`가 받는 이름
ERP_PORT, DNS_PORT, STATUS_PORT = 8100, 5353, 8053
DOMAIN, SENDER = "garampower.example", "ip4:10.90.40.25"


def put(path: Path, text: str) -> None:
    """반만 쓰인 파일을 읽지 않게 한 번에 바꾼다."""
    new = path.with_name(path.name + ".new")
    new.write_text(text, encoding="utf-8", newline="\n")
    os.replace(new, path)


def places(name: str) -> tuple[Path, Path]:
    """(부탁을 적는 폴더, 답이 오는 폴더)"""
    return (ERP_CONF, ERP_RUN) if name == "erp" else (CONF, ACK)


def ask(name: str, run: bool, wait_sec: float = 15) -> bool:
    """띄우거나(`run`) 멈추라고 적고, 받아들여질 때까지 기다린다."""
    n, (conf, ack) = time.time_ns(), places(name)
    put(conf / f"{name}.want", json.dumps({"n": n, "run": run}))
    end = time.monotonic() + wait_sec
    while time.monotonic() < end:
        try:
            if int((ack / f"{name}.ack").read_text()) >= n:
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.1)
    return False


def read_env(text: str) -> dict[str, str]:
    rows = (ln.strip() for ln in text.splitlines())
    return {k.strip(): v.strip() for k, _, v in (ln.partition("=") for ln in rows if ln and not ln.startswith("#"))}


def command(name: str) -> tuple[list[str], dict[str, str]]:
    base = {k: os.environ[k] for k in ("PATH", "TZ", "LANG") if k in os.environ}
    return (["dnsmasq", "--keep-in-foreground", f"--conf-file={CONF / 'dnsmasq.conf'}", f"--port={DNS_PORT}", "--listen-address=127.0.0.1", "--bind-interfaces",
             "--no-resolv", "--no-hosts", "--user=", "--pid-file="], base)


# ---------------------------------------------------------------- DNS에 실제로 물어보기


def txt(name: str, port: int = DNS_PORT) -> bytes:
    """TXT 레코드의 응답 원문(없으면 빈 글)."""
    q = struct.pack(">HHHHHH", 1, 0x0100, 1, 0, 0, 0) + b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">HH", 16, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1)
            s.sendto(q, ("127.0.0.1", port))
            got = s.recv(4096)
    except OSError:
        return b""
    return got[len(q):] if len(got) > len(q) and struct.unpack(">H", got[6:8])[0] else b""


def mail_records_ok(look=txt) -> bool:
    return SENDER.encode() in look(DOMAIN) and b"v=DKIM1" in look(f"mail._domainkey.{DOMAIN}")


class Status(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        ok = self.path == "/dns" and mail_records_ok()
        self.send_response(200 if ok else 503)
        self.end_headers()

    def log_message(self, *a):
        pass


# ---------------------------------------------------------------- 띄우고 멈추기


class Keeper:
    """부탁이 바뀔 때만 움직인다. 스스로 죽은 프로그램은 살리지 않는다(설정이 틀려 뜨지 못하는 것이 실습의 내용이다)."""

    def __init__(self, name: str, spawn=None):
        self.name, self.seen, self.child = name, 0, None
        self.spawn = spawn or (lambda: subprocess.Popen(command(name)[0], env=command(name)[1], cwd="/tmp", stdin=subprocess.DEVNULL))

    def stop(self) -> None:
        if self.child and self.child.poll() is None:
            self.child.terminate()
            try:
                self.child.wait(8)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        self.child = None

    def tick(self) -> bool:
        try:
            want = json.loads((CONF / f"{self.name}.want").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if want["n"] == self.seen:
            if self.child:
                self.child.poll()  # 끝난 자식을 거둔다
            return False
        self.stop()
        if want["run"]:
            self.child = self.spawn()
        self.seen = want["n"]
        put(ACK / f"{self.name}.ack", str(self.seen))
        print(f"{self.name}: {'띄움' if want['run'] else '멈춤'}", flush=True)
        return True


def run() -> None:
    keepers = [Keeper(n) for n in NAMES]
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    threading.Thread(target=HTTPServer(("127.0.0.1", STATUS_PORT), Status).serve_forever, daemon=True).start()
    try:
        while True:
            for k in keepers:
                k.tick()
            time.sleep(0.2)
    finally:
        for k in keepers:
            k.stop()


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run()
    elif len(sys.argv) == 3 and sys.argv[1] == "restart" and sys.argv[2] in TARGETS:
        sys.exit(0 if ask(TARGETS[sys.argv[2]], True) else "서비스가 답하지 않습니다.")
    else:
        sys.exit("사용: svc.py run | restart erp|lab-dns")
