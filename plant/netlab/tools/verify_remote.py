"""원격 접속 검증: 암호화된 주소로만 열리고, 비밀번호만으로는 못 들어오고, 2단계 인증 뒤 게이트웨이를 거쳐 가상 데스크톱 화면이 열려야 한다.

    python tools/verify_remote.py     # 실습 환경이 떠 있어야 한다

처음 실행에서 시험 계정의 TOTP 를 등록하고 비밀을 .secrets/totp 에 둔다(다시 만들려면 `docker compose down -v`).
휴대전화 인증 앱으로 먼저 등록한 계정은 이 스크립트가 비밀을 모르므로 검증할 수 없다.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import ssl
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from gen import GEN, GUAC_USER, ROOT, SECRETS, lab_env, write

BASE = "https://127.0.0.1:8443"
TOTP_FILE = SECRETS / "totp"
# 자체 서명 인증서를 믿는 곳에 넣고 이름·서명을 그대로 검사한다(검사를 끄지 않는다)
urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(
    context=ssl.create_default_context(cafile=str(SECRETS / "remote" / "remote.crt")))))


def post(path: str, data: dict, timeout: int = 30) -> tuple[int, str]:
    req = urllib.request.Request(BASE + path, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, res.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def totp(secret: str) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", int(time.time()) // 30), hashlib.sha1).digest()
    at = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[at:at + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def screen(token: str, connection: str) -> str:
    """게이트웨이에 터널을 열고 처음 받는 명령들을 돌려준다."""
    form = {"token": token, "GUAC_DATA_SOURCE": "postgresql", "GUAC_ID": connection, "GUAC_TYPE": "c",
            "GUAC_WIDTH": "1024", "GUAC_HEIGHT": "768", "GUAC_DPI": "96", "GUAC_IMAGE": "image/png"}
    got = ""
    try:
        with urllib.request.urlopen(f"{BASE}/tunnel?connect", urllib.parse.urlencode(form).encode(), timeout=30) as res:
            tunnel = res.read().decode()
            tunnel_token = res.headers.get("Guacamole-Tunnel-Token", tunnel)
        req = urllib.request.Request(f"{BASE}/tunnel?read:{tunnel}:0", headers={"Guacamole-Tunnel-Token": tunnel_token})
        with urllib.request.urlopen(req, timeout=20) as res:
            end = time.time() + 20
            while time.time() < end and len(got) < 200_000:
                chunk = res.read1(65536)
                if not chunk:
                    break
                got += chunk.decode(errors="replace")
                if "3.img" in got and "4.sync" in got:
                    break
    except urllib.error.HTTPError as e:
        got += f" [HTTP {e.code} {e.headers.get('Guacamole-Error-Message', '')}]"
    except OSError as e:
        got += f" [{type(e).__name__}]"
    return got


def main() -> int:
    password = lab_env()["GUAC_USER_PASSWORD"]
    checks: list[tuple[str, bool, str]] = []

    try:
        with urllib.request.urlopen(BASE.replace("https", "http"), timeout=10) as res:
            plain = res.status
    except urllib.error.HTTPError as e:
        plain = e.code
    except OSError as e:
        plain = type(e).__name__
    checks.append(("평문 HTTP 로는 열리지 않음", plain != 200, str(plain)))

    status, _ = post("/api/tokens", {"username": "guacadmin", "password": "guacadmin"})
    checks.append(("기본 계정 guacadmin 로그인 거부", status in (400, 403), str(status)))

    status, body = post("/api/tokens", {"username": GUAC_USER, "password": password})
    asked = json.loads(body) if body.startswith("{") else {}
    challenge = [f for f in asked.get("expected", []) if f.get("name") == "guac-totp"]
    checks.append(("비밀번호만으로는 토큰을 주지 않음", status != 200 and bool(challenge), str(status)))

    if challenge and challenge[0].get("secret"):  # 첫 로그인: 등록 화면이 비밀을 준다
        TOTP_FILE.write_text(challenge[0]["secret"], encoding="ascii")
    if not TOTP_FILE.exists():
        raise SystemExit("이 계정의 TOTP 는 다른 곳(휴대전화)에서 등록했다. `down -v` 뒤 다시 만들어야 검증할 수 있다.")
    secret = TOTP_FILE.read_text(encoding="ascii").strip()

    status, body = post("/api/tokens", {"username": GUAC_USER, "password": password, "guac-totp": "000000"})
    checks.append(("틀린 인증번호 거부", status != 200, str(status)))

    time.sleep(30 - time.time() % 30 + 1)  # 새 구간의 번호를 쓴다(같은 번호 재사용 거부)
    status, body = post("/api/tokens", {"username": GUAC_USER, "password": password, "guac-totp": totp(secret)})
    token = json.loads(body).get("authToken") if status == 200 else None
    checks.append(("2단계 인증 뒤 로그인", bool(token), str(status)))

    if token:
        with urllib.request.urlopen(f"{BASE}/api/session/data/postgresql/connections?token={token}", timeout=20) as res:
            conns = json.load(res)
        cid = next(iter(conns))
        out = screen(token, cid)
        checks.append(("가상 데스크톱 화면 수신(게이트웨이 → 방화벽 → 데스크톱)", "3.img" in out and "5.error" not in out, out[:80]))
        time.sleep(3)
        rec = subprocess.run(["docker", "compose", "--env-file", ".secrets/lab.env", "exec", "-T", "guacd", "sh", "-c",
                              "ls /recordings"], cwd=ROOT, capture_output=True, text=True)
        checks.append(("접속 화면 녹화 파일 생성", GUAC_USER in rec.stdout, rec.stdout.strip()[:80]))

    fails = sum(1 for _, ok, _ in checks if not ok)
    lines = [f"{'통과' if ok else '실패'} {name} | {detail}" for name, ok, detail in checks]
    summary = f"원격 접속 검증 {len(checks) - fails}/{len(checks)} 통과"
    write(GEN / "verify-remote.txt", "\n".join([summary, *lines]) + "\n")
    print("\n".join([summary, *lines]))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
