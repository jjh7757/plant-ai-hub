# /// script
# requires-python = ">=3.12"
# dependencies = ["pywinrm==0.5.0"]
# ///
"""가상 데스크톱 풀의 실행 도구. plant/netlab 과 plant/adlab 이 떠 있어야 한다.

    uv run tools/vdi.py build v1     표준 이미지를 만든다(5~10분, 인터넷 필요)
    uv run tools/vdi.py ad           AD 준비: 가입 계정 권한, 개인 폴더 공유, LDAPS 인증서
    uv run tools/vdi.py join         자리마다 컴퓨터 계정과 키를 만든다(한 번)
    uv run tools/vdi.py use v1       앞으로 켜지는 데스크톱이 쓸 판을 정한다(되돌리기도 같은 명령)
    uv run tools/vdi.py up | down    풀을 켜고 끈다
    uv run tools/vdi.py gateway      원격 접속 게이트웨이에 AD 로그인과 풀을 넣는다
    uv run tools/vdi.py status       자리마다 누가 무엇을 쓰는지 본다
    uv run tools/vdi.py refresh      비어 있는 데스크톱을 다시 켠다(새 판을 바로 쓰게)
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADLAB, NETLAB = ROOT.parent / "adlab", ROOT.parent / "netlab"
sys.path.insert(0, str(ADLAB / "tools"))
import ad  # noqa: E402

HOST = "vdilab-host-1"
BASE = os.environ.get("VDI_BASE_IMAGE") or (Path.home() / "plant-lab" / "images" / "ubuntu-24.04-minimal-cloudimg-amd64.img").as_posix()
DESKTOPS = {"vdi01": "10.90.20.31", "vdi02": "10.90.20.32", "vdi03": "10.90.20.33"}
ENV = {**os.environ, "VDI_BASE_IMAGE": BASE}


def broker_password() -> str:
    f = ROOT / ".secrets" / "broker"
    if not f.exists():
        f.parent.mkdir(exist_ok=True)
        f.write_text(secrets.token_urlsafe(24), encoding="ascii")
    return f.read_text(encoding="ascii")


OU = "OU=GARAM,DC=corp,DC=garampower,DC=internal"


def compose(*args: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *args], cwd=ROOT, env={**ENV, "BROKER_PASSWORD": broker_password()}, check=True, **kw)


def host(*cmd: str, stdin: str | None = None, check: bool = True) -> str:
    r = subprocess.run(["docker", "exec", *(["-i"] if stdin else []), HOST, *cmd], input=stdin, capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode:
        raise SystemExit(f"{' '.join(cmd)[:80]} 실패: {(r.stdout + r.stderr)[-800:]}")
    return r.stdout


def volume(script: str) -> str:
    """풀이 꺼져 있어도 이미지·키 볼륨을 다룬다."""
    r = compose("run", "--rm", "--no-deps", "-T", "builder", "bash", "-c", script, capture_output=True, text=True, encoding="utf-8")
    return r.stdout


def build(version: str) -> None:
    compose("--profile", "build", "build", "-q", "builder")
    compose("run", "--rm", "-T", "builder", "bash", "/host/build.sh", version)


def prepare_ad() -> None:
    ad.upload((ROOT / "ps" / "vdi.ps1").read_text(encoding="utf-8"), "C:\\adlab\\vdi.ps1")
    out = ad.ps("& C:\\adlab\\vdi.ps1", timeout=300)
    pem = out[out.index("-----BEGIN"):].replace("\r", "") + "\n"
    (ROOT / ".generated").mkdir(exist_ok=True)
    (ROOT / ".generated" / "dc01-ldaps.pem").write_text(pem, encoding="ascii", newline="\n")
    print("AD 준비됨. 게이트웨이가 믿을 인증서: .generated/dc01-ldaps.pem")


def join() -> None:
    """컴퓨터 계정을 자리마다 하나 만들고 키를 볼륨에 둔다. 데스크톱은 초기화돼도 같은 키를 다시 받는다."""
    pw = ad.env()["VDIJOIN_PASSWORD"]
    for name in DESKTOPS:
        script = f"""set -e; cp /image/krb5.conf /etc/krb5.conf; rm -f /keys/{name}.keytab
adcli join --domain={ad.DOMAIN} --domain-controller=dc01.{ad.DOMAIN} --host-fqdn={name}.{ad.DOMAIN} --computer-name={name.upper()} \
  --domain-ou='OU=VDI,{OU}' --host-keytab=/keys/{name}.keytab --login-user=svc-vdijoin --stdin-password --os-name='Ubuntu VDI' --service-name=host
chmod 600 /keys/{name}.keytab"""
        r = compose("run", "--rm", "--no-deps", "-T", "host", "bash", "-c", f"ip route replace default via 10.90.20.254; {script}", input=pw,
                    capture_output=True, text=True, encoding="utf-8")
        print(name, "가입됨", r.stderr.strip()[-200:] if "!" in r.stderr else "")


def use(version: str) -> None:
    out = volume(f"test -f /images/golden-{version}.json && echo {version} > /images/current && cat /images/golden-{version}.json || echo 없음; ls /images")
    print(out.strip())
    if "없음" in out:
        raise SystemExit(f"표준 이미지 {version} 이 없습니다")


def status() -> dict:
    return json.loads(host("cat", "/scratch/state.json"))


def show() -> None:
    for name, s in sorted(status().items()):
        print(f"{name}  {s['state']:<6} {s.get('user') or '-':<8} 이미지 {s.get('image')}  {time.time() - s['since']:>6.0f}초째  "
              f"켜는 데 {s.get('boot_sec', '-')}초  초기화 {s['resets']}번" + (f"  문제: {s['error']}" if s.get("error") else ""))


def wait_ready(names: list[str] | None = None, sec: int = 180) -> dict:
    end = time.time() + sec
    while time.time() < end:
        try:
            s = status()
            if all(s.get(n, {}).get("state") == "준비됨" for n in names or DESKTOPS):
                return s
        except (SystemExit, ValueError):
            pass
        time.sleep(1)
    raise SystemExit(f"{sec}초 안에 준비되지 않음: {host('cat', '/scratch/state.json', check=False)}")


def refresh() -> None:
    for name, s in status().items():
        if s["state"] == "준비됨":
            host("sh", "-c", f"echo system_powerdown | socat - UNIX-CONNECT:/run/{name}.sock")
            print(name, "다시 켭니다")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    match sys.argv[1:]:
        case ["build", v]:
            build(v)
        case ["ad"]:
            prepare_ad()
        case ["join"]:
            join()
        case ["use", v]:
            use(v)
        case ["up"]:
            compose("up", "-d", "--build", "host")
            wait_ready()
            show()
        case ["down"]:
            compose("stop", "host")
        case ["gateway"]:
            import gateway

            gateway.apply()
        case ["status"]:
            show()
        case ["refresh"]:
            refresh()
        case _:
            raise SystemExit(__doc__)
