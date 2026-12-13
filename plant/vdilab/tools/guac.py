"""원격 접속 게이트웨이를 사람처럼 쓰는 작은 클라이언트(검증용): 사번·비밀번호·인증번호로 들어가 데스크톱을 열고, 키를 치고, 화면을 그림으로 남긴다."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://127.0.0.1:8443"
SECRETS = ROOT / ".secrets"
CTX = ssl.create_default_context(cafile=str(ROOT.parent / "netlab" / ".secrets" / "remote" / "remote.crt"))
KEYS = {"\n": 0xFF0D, "ctrl": 0xFFE3, "alt": 0xFFE9, "esc": 0xFF1B, "f2": 0xFFBF}
USED: dict[str, int] = {}  # 같은 인증번호는 두 번 받아 주지 않는다


def call(path: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 30) -> tuple[int, str, dict]:
    req = urllib.request.Request(BASE + path, data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as res:
            return res.status, res.read().decode(), dict(res.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(), dict(e.headers)


def code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    d = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    at = d[-1] & 15
    return f"{(struct.unpack('>I', d[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def login(user: str, password: str, second_factor: bool = True) -> tuple[int, dict]:
    """(상태, 응답). 첫 로그인이면 인증 앱 등록까지 한다."""
    form = {"username": user, "password": password}
    status, body, _ = call("/api/tokens", urllib.parse.urlencode(form).encode())
    got = json.loads(body) if body.startswith("{") else {}
    ask = next((f for f in got.get("expected", []) if f.get("name") == "guac-totp"), None)
    if not ask or not second_factor:
        return status, got
    SECRETS.mkdir(exist_ok=True)
    f = SECRETS / f"totp-{user}"
    if ask.get("secret"):
        f.write_text(ask["secret"], encoding="ascii")
    while (step := int(time.time()) // 30) <= USED.get(user, 0):
        time.sleep(0.5)
    USED[user] = step
    status, body, _ = call("/api/tokens", urllib.parse.urlencode({**form, "guac-totp": code(f.read_text().strip(), step)}).encode())
    return status, json.loads(body) if body.startswith("{") else {}


def groups(token: str) -> dict:
    _, body, _ = call(f"/api/session/data/postgresql/connectionGroups/ROOT/tree?token={token}")
    return json.loads(body)


def ins(*parts: object) -> str:
    return ",".join(f"{len(str(p))}.{p}" for p in parts) + ";"


class Desktop:
    """열린 데스크톱 하나."""

    def __init__(self, token: str, target: str, kind: str = "g", size: tuple[int, int] = (1280, 720)):
        form = {"token": token, "GUAC_DATA_SOURCE": "postgresql", "GUAC_ID": target, "GUAC_TYPE": kind, "GUAC_WIDTH": size[0],
                "GUAC_HEIGHT": size[1], "GUAC_DPI": 96, "GUAC_IMAGE": "image/png"}
        status, body, head = call("/tunnel?connect", urllib.parse.urlencode(form).encode(), timeout=60)
        if status != 200:
            raise ConnectionError(f"HTTP {status} {head.get('Guacamole-Error-Message', body[:80])}")
        self.id, self.seq, self.error, self.alive = body, 0, "", True
        self.head = {"Guacamole-Tunnel-Token": head.get("Guacamole-Tunnel-Token", body)}
        self.layers: dict[int, Image.Image] = {0: Image.new("RGB", size)}
        self.streams: dict[str, tuple] = {}
        self.images = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._alive, daemon=True).start()

    def _alive(self) -> None:
        """웹 화면처럼 5초마다 살아 있다고 알린다. 안 보내면 게이트웨이가 15초 만에 끊는다."""
        while self.alive:
            self.send(ins("nop"))
            time.sleep(5)

    def _read(self) -> None:
        buf = ""
        n = 0
        while self.alive:
            try:
                req = urllib.request.Request(f"{BASE}/tunnel?read:{self.id}:{n}", headers=self.head)
                n += 1
                with urllib.request.urlopen(req, timeout=30, context=CTX) as res:
                    dec = __import__("codecs").getincrementaldecoder("utf-8")()
                    while chunk := res.read1(65536):
                        buf = self._parse(buf + dec.decode(chunk))
            except urllib.error.HTTPError as e:
                self.error = self.error or f"HTTP {e.code} {e.headers.get('Guacamole-Error-Message', '')}"
                self.alive = False
            except OSError as e:
                if not isinstance(e, TimeoutError):
                    self.error = self.error or type(e).__name__
                    self.alive = False

    def _parse(self, buf: str) -> str:
        pos = 0
        while True:
            parts, i = [], pos
            while True:
                dot = buf.find(".", i)
                if dot < 0:
                    return buf[pos:]
                end = dot + 1 + int(buf[i:dot])
                if end >= len(buf):
                    return buf[pos:]
                parts.append(buf[dot + 1:end])
                i = end + 1
                if buf[end] == ";":
                    break
            pos = i
            self._do(parts[0], parts[1:])

    def _layer(self, n: str) -> Image.Image:
        return self.layers.setdefault(int(n), Image.new("RGB", (1, 1)))

    def _do(self, op: str, a: list[str]) -> None:
        match op:
            case "sync":
                self.send(ins("sync", a[0]))
            case "error":
                self.error, self.alive = f"{a[1]} {a[0]}", False
            case "disconnect":
                self.alive = False
            case "size":
                new = Image.new("RGB", (max(1, int(a[1])), max(1, int(a[2]))))
                new.paste(self._layer(a[0]), (0, 0))
                self.layers[int(a[0])] = new
            case "img":
                self.streams[a[0]] = (a[2], int(a[4]), int(a[5]), [])
            case "blob" if a[0] in self.streams:
                self.streams[a[0]][3].append(a[1])
            case "end" if a[0] in self.streams:
                layer, x, y, data = self.streams.pop(a[0])
                self._layer(layer).paste(Image.open(io.BytesIO(b"".join(base64.b64decode(d) for d in data))).convert("RGB"), (x, y))
                self.images += 1
            case "copy":
                x, y, w, h = map(int, a[1:5])
                self._layer(a[6]).paste(self._layer(a[0]).crop((x, y, x + w, y + h)), (int(a[7]), int(a[8])))
            case "rect":
                self.rect = tuple(map(int, a[1:5]))
            case "cfill" if hasattr(self, "rect"):
                x, y, w, h = self.rect
                self._layer(a[1]).paste(tuple(map(int, a[2:5])), (x, y, x + w, y + h))

    def send(self, text: str) -> None:
        with self.lock:
            call(f"/tunnel?write:{self.id}:{self.seq}", text.encode(), {**self.head, "Content-Type": "application/octet-stream"})
            self.seq += 1

    def press(self, *names: str) -> None:
        ks = [KEYS.get(n) or (ord(n) if ord(n) < 256 else 0x01000000 + ord(n)) for n in names]
        self.send("".join(ins("key", k, 1) for k in ks) + "".join(ins("key", k, 0) for k in reversed(ks)))
        time.sleep(0.03)

    def type(self, text: str) -> None:
        for ch in text:
            self.press(ch)

    def terminal(self) -> None:
        self.press("ctrl", "alt", "t")
        time.sleep(4)

    def shot(self, path: Path) -> None:
        path.parent.mkdir(exist_ok=True)
        self.layers[0].save(path)

    def close(self) -> None:
        """창을 닫는다(로그아웃이 아니라 연결만 끊는다)."""
        self.send(ins("disconnect"))
        end = time.time() + 5
        while self.alive and time.time() < end:  # 게이트웨이가 끝났다고 할 때까지 읽는다
            time.sleep(0.2)
        self.alive = False
