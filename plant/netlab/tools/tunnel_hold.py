"""실습망 안(attacker 네트워크)에서 도는 원격 접속 세션 하나: 로그인하고 가상 데스크톱 연결(`/tunnel?connect`)을 열어 잡아 둔다(AI 12 E1).

`attack.py`가 `docker run -d`로 띄운다. 비밀번호·인증번호는 환경 변수로만 받는다.
실제로 사람이 화면을 열어 둔 것과 같게 3초마다 `nop`을 보내고 `sync`에 답한다(0단계 확인: sync 답만으로는 21초에 끊기고 nop을 보내면 75초 이상 유지된다).
SIGTERM이나 HOLD_SEC가 지나면 연결을 닫고 로그아웃한다.

환경 변수: REMOTE(게이트웨이 주소) LOGIN_USER LOGIN_PASSWORD CODE(TOTP) HOLD_SEC(최대 잡아 두는 초)
표준 출력(한 줄씩): `LOGIN <코드>` · `CONNECTED` · `CLOSED`
"""

import json
import os
import re
import signal
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://" + os.environ["REMOTE"]
CTX = ssl._create_unverified_context()  # 시험 환경의 자체 서명 인증서
STOP = threading.Event()
SYNC = re.compile(rb"4\.sync,(\d+)\.(\d+)")


def say(text: str) -> None:
    print(text, flush=True)


def call(path: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None, timeout: int = 30):
    req = urllib.request.Request(BASE + path, data=data, headers=headers or {}, method=method)
    return urllib.request.urlopen(req, timeout=timeout, context=CTX)


def main() -> int:
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    form = {"username": os.environ["LOGIN_USER"], "password": os.environ["LOGIN_PASSWORD"]}
    if os.environ.get("CODE"):
        form["guac-totp"] = os.environ["CODE"]
    try:
        with call("/api/tokens", urllib.parse.urlencode(form).encode()) as res:
            token = json.load(res)["authToken"]
    except urllib.error.HTTPError as e:
        say(f"LOGIN {e.code}")
        return 2
    say("LOGIN 200")
    with call(f"/api/session/data/postgresql/connections?token={token}") as res:
        cid = next(iter(json.load(res)))
    data = {"token": token, "GUAC_DATA_SOURCE": "postgresql", "GUAC_ID": cid, "GUAC_TYPE": "c", "GUAC_WIDTH": "1024", "GUAC_HEIGHT": "768",
            "GUAC_DPI": "96", "GUAC_IMAGE": "image/png"}
    with call("/tunnel?connect", urllib.parse.urlencode(data).encode()) as res:
        tid = res.read().decode()
        hdr = {"Guacamole-Tunnel-Token": res.headers.get("Guacamole-Tunnel-Token", tid)}

    def write(text: bytes) -> None:
        try:
            call(f"/tunnel?write:{tid}", text, hdr, timeout=15).close()
        except OSError:
            STOP.set()

    def reader() -> None:
        n = 0
        while not STOP.is_set():
            try:
                with call(f"/tunnel?read:{tid}:{n}", None, hdr, timeout=30) as res:
                    tail = b""
                    while not STOP.is_set():
                        chunk = res.read1(65536)
                        if not chunk:
                            break
                        if b"3.img" in chunk and not CONNECTED.is_set():
                            CONNECTED.set()
                        tail = (tail + chunk)[-8192:]
                        for m in SYNC.finditer(tail):
                            write(b"4.sync," + m.group(1) + b"." + m.group(2) + b";")
                        if b"5.error" in chunk:
                            STOP.set()
            except OSError:
                if not STOP.is_set():
                    time.sleep(1)
            n += 1

    CONNECTED = threading.Event()
    threading.Thread(target=reader, daemon=True).start()
    end = time.time() + float(os.environ.get("HOLD_SEC") or 120)
    said = False
    while not STOP.is_set() and time.time() < end:
        write(b"3.nop;")
        if CONNECTED.is_set() and not said:
            said = True
            say("CONNECTED")
        STOP.wait(3)
    STOP.set()
    try:
        write(b"10.disconnect;")
        call(f"/api/session/tokens/{token}", method="DELETE", timeout=10).close()
    except OSError:
        pass
    say("CLOSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
