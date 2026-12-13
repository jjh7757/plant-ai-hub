# /// script
# requires-python = ">=3.12"
# dependencies = ["pywinrm==0.5.0"]
# ///
"""도메인 컨트롤러 실습의 실행 도구.

    uv run tools/ad.py up [--internet]   가상머신을 켠다. 디스크가 비었으면 무인 설치(약 15분). --internet은 설치·활성화할 때만
    uv run tools/ad.py shot 파일.png     지금 화면을 찍는다
    uv run tools/ad.py ps "명령"         Windows에서 PowerShell을 돌린다
    uv run tools/ad.py down              Windows를 정상 종료한다(디스크는 남는다)
"""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".secrets" / "ad.env"
CONTAINER = "adlab-dc01-1"
# 메일 도메인(garampower.example) 아래에 두지 못한다: Windows DNS 서버는 .example 로 끝나는 영역을 거절한다(오류 123, 2026-12-13 확인).
# .internal 은 ICANN이 사설용으로 예약한 최상위 이름이다(2024-07-29 이사회 결의)
DOMAIN, NETBIOS = "corp.garampower.internal", "GARAM"


def password() -> str:
    """길이 24. Windows 복잡성(대·소문자, 숫자, 기호)을 늘 만족하게 앞을 고정한다. 답안 파일·셸에서 말썽 없는 글자만 쓴다."""
    return "Aa1-" + secrets.token_hex(10)


def env() -> dict[str, str]:
    got = {}
    if ENV.exists():
        got = dict(x.split("=", 1) for x in ENV.read_text(encoding="utf-8").splitlines() if "=" in x)
    new = {k: password() for k in ("ADMIN_PASSWORD", "DSRM_PASSWORD", "USER_PASSWORD", "VDIJOIN_PASSWORD", "GUACBIND_PASSWORD") if k not in got}
    if "ADLAB_ISO" not in got:
        new["ADLAB_ISO"] = os.environ.get("ADLAB_ISO") or (Path.home() / "Downloads" / "SERVER_EVAL_x64FRE_en-us.iso").as_posix()
    if new:
        got |= new
        ENV.parent.mkdir(parents=True, exist_ok=True)
        ENV.write_text("".join(f"{k}={v}\n" for k, v in got.items()), encoding="utf-8")
    return got


def compose(*args: str, internet: bool = False) -> None:
    subprocess.run(["docker", "compose", "--env-file", str(ENV), *args], cwd=ROOT, check=True,
                   env={**os.environ, "INTERNET": "1" if internet else "0"})


def session(user: str = "Administrator", pw: str | None = None, timeout: int = 60):
    import winrm

    return winrm.Session("http://127.0.0.1:55985/wsman", auth=(user, pw or env()["ADMIN_PASSWORD"]), transport="ntlm",
                         operation_timeout_sec=timeout, read_timeout_sec=timeout + 10)


def ps(script: str, *, check: bool = True, timeout: int = 60) -> str:
    """Windows에서 PowerShell을 돌리고 출력을 돌려준다. 출력은 UTF-8로 맞춘다."""
    head = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop';\n"
    for left in range(6, -1, -1):  # 명령을 보내기 전에 연결부터 확인한다. 명령 자체는 다시 보내지 않는다(두 번 실행되면 안 되는 것이 있다)
        try:
            session(timeout=10).run_cmd("ver")
            break
        except OSError:  # requests의 연결 오류
            if not left:
                raise
            time.sleep(5)
    r = session(timeout=timeout).run_ps(head + script)
    out = r.std_out.decode("utf-8", "replace").strip()
    if check and r.status_code:
        raise SystemExit(f"Windows 명령 실패({r.status_code}): {out}\n{r.std_err.decode('utf-8', 'replace')[-1500:]}")
    return out


def upload(text: str, dest: str) -> None:
    """작은 글 파일을 Windows로. WinRM 명령 길이 제한(약 8KB) 때문에 나눠 보낸다. BOM을 붙여 PowerShell 5.1이 한글을 읽게 한다."""
    import base64

    data = base64.b64encode(b"\xef\xbb\xbf" + text.encode("utf-8")).decode()
    ps(f"New-Item -ItemType Directory -Force (Split-Path '{dest}') | Out-Null; Set-Content '{dest}.b64' '' -NoNewline")
    for i in range(0, len(data), 1800):
        ps(f"Add-Content '{dest}.b64' '{data[i:i + 1800]}' -NoNewline")
    ps(f"[IO.File]::WriteAllBytes('{dest}', [Convert]::FromBase64String((Get-Content '{dest}.b64' -Raw))); Remove-Item '{dest}.b64'")


def wait_ready(minutes: int = 40, probe: str = "Test-Path C:\\adlab-ready.txt", want: str = "True") -> None:
    end, last = time.time() + minutes * 60, ""
    while time.time() < end:
        state = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER], capture_output=True, text=True).stdout.strip()
        if state != "true":
            raise SystemExit("가상머신 컨테이너가 멈췄습니다: docker logs " + CONTAINER)
        try:
            if ps(probe, timeout=20) == want:
                return
        except SystemExit as e:
            last = str(e)
        except Exception as e:  # noqa: BLE001 - 켜지는 중에는 온갖 연결 오류가 난다
            last = type(e).__name__
        time.sleep(10)
    raise SystemExit(f"{minutes}분 안에 준비되지 않음({last})")


def up(internet: bool) -> None:
    env()
    compose("up", "-d", "--build", internet=internet)
    wait_ready()
    subprocess.run(["docker", "exec", CONTAINER, "touch", "/disk/DC01.qcow2.installed"], check=True)
    print(ps("(Get-CimInstance Win32_OperatingSystem).Caption + ' / ' + $env:COMPUTERNAME"))


def shot(path: str) -> None:
    subprocess.run(["docker", "exec", CONTAINER, "sh", "-c",
                    "echo 'screendump /run/shot.png -f png' | socat - UNIX-CONNECT:/run/monitor.sock >/dev/null; sleep 1"], check=True)
    subprocess.run(["docker", "cp", f"{CONTAINER}:/run/shot.png", path], check=True, capture_output=True)


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    match sys.argv[1:]:
        case ["up"]:
            up(False)
        case ["up", "--internet"]:
            up(True)
        case ["shot", path]:
            shot(path)
        case ["ps", script]:
            print(ps(script, timeout=300))
        case ["down"]:
            compose("stop")
        case _:
            raise SystemExit(__doc__)
