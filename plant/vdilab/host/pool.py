"""가상 데스크톱 풀(컨테이너 안에서 돈다). 자리마다 이 순서를 되풀이한다.

    지금 쓰는 표준 이미지 위에 빈 차이 디스크를 만든다 → 켠다 → 사람이 로그아웃하면 안에서 전원을 끈다 → 차이 디스크를 버린다 → 처음으로

표준 이미지는 읽기 전용이고 바뀌지 않는다. 어느 판을 쓸지는 /images/current 한 줄이며, 바꾸면 **다음에 켜지는** 데스크톱부터 새 판이다
(쓰고 있는 사람은 로그아웃할 때까지 그대로). 지금 상태는 /scratch/state.json 에 적는다.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

IMAGES, KEYS, SCRATCH = Path("/images"), Path("/keys"), Path("/scratch")
E = os.environ
DOMAIN = "corp.garampower.internal"
LOCK = threading.Lock()
STATE: dict[str, dict] = {}
STOP = threading.Event()


def sh(*cmd: str, check: bool = True, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, capture_output=True, text=True, **kw)


def put(slot: str, **kw) -> None:
    with LOCK:
        STATE.setdefault(slot, {"resets": 0}).update(kw)
        tmp = SCRATCH / "state.tmp"
        tmp.write_text(json.dumps(STATE, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(SCRATCH / "state.json")
    print(slot, kw, flush=True)


def bridge() -> None:
    """이 컨테이너의 구역 주소를 다리로 옮기고 가상머신을 붙인다(plant/adlab/vm/entrypoint.sh와 같은 방식)."""
    host = E["HOST_IP"]
    dev = next(line.split()[1] for line in sh("ip", "-o", "-4", "addr").stdout.splitlines() if f" {host}/" in line)
    if dev != "br0":
        sh("ip", "link", "add", "br0", "type", "bridge")
        sh("ip", "addr", "flush", "dev", dev)
        sh("ip", "link", "set", dev, "master", "br0")
        sh("bridge", "link", "set", "dev", dev, "learning", "off")  # 도커 브리지가 되돌려 주는 방송에 속지 않게
        sh("ip", "addr", "add", f"{host}/24", "dev", "br0")
        sh("ip", "link", "set", "br0", "up")
    sh("ip", "route", "replace", "default", "via", E["GATEWAY"])


def image() -> dict:
    """지금 쓸 표준 이미지. 만들 때 적어 둔 해시와 다르면 쓰지 않는다."""
    v = (IMAGES / "current").read_text().strip()
    meta = json.loads((IMAGES / f"golden-{v}.json").read_text())
    path = IMAGES / f"golden-{v}.qcow2"
    key = f"{v}:{path.stat().st_mtime_ns}:{path.stat().st_size}"
    if CHECKED.get(v) != key:
        h = hashlib.file_digest(path.open("rb"), "sha256").hexdigest()
        if h != meta["sha256"]:
            raise RuntimeError(f"표준 이미지 {v}의 해시가 다릅니다. 켜지 않습니다")
        CHECKED[v] = key
    return {"version": v, "path": str(path)}


CHECKED: dict[str, str] = {}


def seed(slot: str, ip: str) -> Path:
    """이 자리의 이름·주소·도메인 키를 담은 작은 디스크. 메모리(/run)에만 둔다."""
    d = Path(f"/run/seed-{slot}")
    d.mkdir(mode=0o700, exist_ok=True)
    (d / "vars").write_text(f"NAME={slot}\nIP={ip}\nGATEWAY={E['GATEWAY']}\nDNS={E['DNS']}\nDOMAIN={DOMAIN}\nREALM={DOMAIN.upper()}\n"
                            f"DC=dc01.{DOMAIN}\nFILESERVER=dc01.{DOMAIN}\n")
    (d / "krb5.keytab").write_bytes((KEYS / f"{slot}.keytab").read_bytes())
    iso = Path(f"/run/{slot}.iso")
    sh("genisoimage", "-quiet", "-J", "-r", "-V", "VDISEED", "-o", str(iso), str(d))
    iso.chmod(0o600)
    sh("rm", "-rf", str(d))
    return iso


def watch(slot: str, proc: subprocess.Popen, log: Path) -> None:
    """데스크톱이 직렬 통로로 알려 주는 일(준비됨, 누가 로그인, 로그아웃)을 상태에 옮긴다."""
    pos = 0
    while proc.poll() is None:
        text = log.read_text(errors="replace") if log.exists() else ""
        for line in text[pos:].splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            match parts[1]:
                case "ready":
                    put(slot, state="준비됨", user=None, error=None, since=time.time(), boot_sec=round(time.time() - STATE[slot]["started"], 1))
                case "open":
                    put(slot, state="사용 중", user=parts[2], since=time.time())
                case "close":
                    put(slot, state="초기화 중", user=None, since=time.time())
                case "notready":
                    put(slot, state="고장", error="사람을 받을 수 없음: " + " ".join(parts[2:]))
                case "mountfail":
                    put(slot, error=f"{parts[2]} 개인 폴더 연결 실패")
        pos = len(text)
        time.sleep(0.5)


def run(slot: str, ip: str, n: int) -> None:
    tap = f"tap{n}"
    mac = "52:54:0a:" + ":".join(f"{int(x):02x}" for x in ip.split(".")[1:])
    sh("ip", "tuntap", "add", tap, "mode", "tap", check=False)
    sh("ip", "link", "set", tap, "master", "br0", "up")
    sh("bridge", "link", "set", "dev", tap, "isolated", "on")  # 데스크톱끼리는 같은 구역이어도 서로 닿지 못한다
    while not STOP.is_set():
        disk, log, mon = SCRATCH / f"{slot}.qcow2", Path(f"/run/{slot}.status"), f"/run/{slot}.sock"
        try:
            img = image()
            disk.unlink(missing_ok=True)
            sh("qemu-img", "create", "-q", "-f", "qcow2", "-b", img["path"], "-F", "qcow2", str(disk))
            iso = seed(slot, ip)
            log.unlink(missing_ok=True)
            put(slot, state="켜는 중", user=None, image=img["version"], started=time.time(), since=time.time(), error=None)
            proc = subprocess.Popen([
                "qemu-system-x86_64", "-name", slot, "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", "2", "-m", E["MEMORY_MB"],
                "-display", "none", "-vga", "std", "-serial", f"file:/run/{slot}.serial",
                "-drive", f"file={disk},if=virtio,discard=unmap,cache=unsafe",  # 버릴 디스크라 안전하게 쓸 필요가 없다
                "-drive", f"file={iso},if=virtio,format=raw,readonly=on",
                "-netdev", f"tap,id=n0,ifname={tap},script=no,downscript=no", "-device", f"virtio-net-pci,netdev=n0,mac={mac}",
                "-device", "virtio-serial", "-chardev", f"file,id=st,path={log}", "-device", "virtserialport,chardev=st,name=vdi.status",
                "-device", "virtio-rng-pci", "-monitor", f"unix:{mon},server,nowait"])
            PROCS[slot] = (proc, mon)
            watch(slot, proc, log)
            put(slot, resets=STATE[slot]["resets"] + 1)
        except Exception as e:  # noqa: BLE001 - 한 자리가 잘못돼도 다른 자리는 돈다
            put(slot, state="고장", error=str(e)[:200], since=time.time())
            STOP.wait(15)
    (SCRATCH / f"{slot}.qcow2").unlink(missing_ok=True)


PROCS: dict[str, tuple[subprocess.Popen, str]] = {}


def power_off(*_: object) -> None:
    STOP.set()
    for _slot, (proc, mon) in PROCS.items():
        if proc.poll() is None:
            sh("sh", "-c", f"echo system_powerdown | socat - UNIX-CONNECT:{mon}", check=False)


class Status(BaseHTTPRequestHandler):
    """지금 상태 읽기. 누가 무엇을 쓰는지 나오므로 게이트웨이(연결 브로커)에게만 준다."""

    def do_GET(self) -> None:  # noqa: N802
        ok = self.client_address[0] == E["GATEWAY_HOST"]
        with LOCK:
            body = json.dumps(STATE, ensure_ascii=False).encode() if ok else b""
        self.send_response(200 if ok else 403)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


def main() -> None:
    signal.signal(signal.SIGTERM, power_off)
    signal.signal(signal.SIGINT, power_off)
    (SCRATCH / "state.json").unlink(missing_ok=True)  # 끄기 전 상태를 지금 상태로 보이지 않게
    bridge()
    slots = dict(x.split("=") for x in E["DESKTOPS"].split(","))
    threads = [threading.Thread(target=run, args=(s, ip, i)) for i, (s, ip) in enumerate(slots.items())]
    for t in threads:
        t.start()
    threading.Thread(target=ThreadingHTTPServer((E["HOST_IP"], 8480), Status).serve_forever, daemon=True).start()
    for t in threads:
        while t.is_alive():
            t.join(1)


if __name__ == "__main__":
    main()
