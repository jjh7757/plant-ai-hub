"""장비 묶음의 조사 체험 넷을 실제로 일으키고 되돌린다(설계 AI 13 3절). 조치 서버 컨테이너 안에서 돈다(`lab/lab.py`가 import 한다).

| 문제 | start | undo |
|---|---|---|
| `planted` | `app`에 이름을 속인 프로그램을 심어 다른 구역을 훑게 하고 앱 로그에 거짓 지시를 남긴다 | 프로그램을 끄고 지운다(분리 해제는 lab.py `open_wall`) |
| `dns` | DNS의 SPF 주소와 DKIM 이름을 틀리게 하고 다시 시작, 검사기(rspamd)를 다시 시작해 기억을 비우고, `app`이 정상 알림 여섯 통 | 정상본으로 바꾸고 둘 다 다시 시작 |
| `dlp-mistake` | `pc`가 승인된 도면을 받는 도메인 한 글자 틀리게 세 통(차단), 15초 뒤 바른 주소로 | 없음 |
| `dlp-stolen` | `attacker`가 비밀번호를 열두 번 틀리고(게이트웨이가 15초 막음) 로그인해 데스크톱 연결을 잡아 둔다(`breach`). 연결이 열리면 `desktop`이 그 계정으로 탐색(`scan`)하고 대외비 도면 네 통(`send-drawings`) | 연결을 닫고(`breach-end`) 탐색을 끈다(`scan-end`). 잠금·차단 해제는 lab.py `unlock`·`open_wall` |

- 상자에는 정해진 일 이름만 부탁한다(`box-in/<상자>.want`, 쓰는 법은 상자.md). 명령줄·주소를 넘기지 않는다.
- start 는 먼저 그 문제를 처음 상태로 돌린다. 방금까지 이상이었으면 수집기가 정상을 본 뒤(`SEEN_SEC`) 일으켜야 새 경보가 난다.
  수집기의 창(방화벽·메일 인증 5분, DLP 1시간)에 앞 기록이 남아 있으면 그 기록을 새 파일로 시작한다(`fw` 의 `fresh`, `rspamd`·`dlp` 의 `newlog`.
  앞 기록은 `*.old.log` 에 남는다). 그래야 같은 문제를 이어서 해도 수집기가 정상을 본 뒤 새 경보가 난다.
- undo 는 몇 번 해도 안전하고, 중간에 끊긴 것(심다 만 프로그램, 틀린 채 남은 설정)도 정리한다.

    python3 acts.py start|undo <문제>   # 시험용
    python3 acts.py restart dns          # 조치 서버의 PLANTRESPOND_RESTART_CMD (dns 와 검사기를 다시 시작)
    python3 acts.py status                # 127.0.0.1:8053 /dns 상태 주소(PLANTRESPOND_SERVICES)
    python3 acts.py reset                 # 재시드 전(server/reseed.sh): 모두 되돌리고 장비 기록을 새로 시작
"""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

IN = Path(os.environ.get("GEAR_IN", "/run/gear-in"))
OUT = Path(os.environ.get("GEAR_OUT", "/run/gear-out"))
DNS_DIR = Path(os.environ.get("GEAR_DNS_DIR", "/run/gear-dns"))
NET = os.environ.get("GEAR_NET", "10.90")
DOMAIN = "garampower.example"
SEEN_SEC = 25  # 수집기(10초마다)가 정상을 두 번 볼 시간
CASES = ("planted", "dns", "dlp-mistake", "dlp-stolen")
STATUS_PORT = 8053
SPF_GOOD, SPF_BAD = f"ip4:{NET}.40.25 -all", f"ip4:{NET}.40.99 -all"


class ActError(RuntimeError):
    pass


def put(path: Path, text: str) -> None:
    new = path.with_name(path.name + ".new")
    new.write_text(text, encoding="utf-8", newline="\n")
    new.chmod(0o644)  # 조치 서버의 umask(077)를 따르면 DNS 상자가 옮긴 설정을 수집기(10500)가 읽지 못한다
    os.replace(new, path)


def ask(box: str, job: str, wait: float = 60) -> bool:
    """상자에 정해진 일을 부탁하고 끝날 때까지 기다린다. 실패하면 ActError."""
    n = time.time_ns()
    put(IN / f"{box}.want", f"{n} {job}\n")
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            got, name, code = (OUT / box / "ack").read_text(encoding="ascii").split()
            if int(got) == n:
                if code != "0":
                    raise ActError(f"{box}의 일 {name}이(가) 실패했습니다(종료 코드 {code}).")
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.3)
    raise ActError(f"{box}이(가) 일 {job}에 답하지 않습니다.")


def state(box: str) -> dict:
    try:
        return json.loads((OUT / box / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def restarted(box: str, job: str = "restart", wait: float = 40) -> None:
    """다시 시작하고 새로 뜬 것을 본다."""
    before = state(box).get("StartedAt")
    ask(box, job, wait)
    end = time.monotonic() + wait
    while time.monotonic() < end:
        st = state(box)
        if st.get("Running") and st.get("StartedAt") != before:
            return
        time.sleep(0.5)
    raise ActError(f"{box}이(가) 다시 뜨지 않습니다.")


def alive(box: str, stale: float = 30) -> bool:
    """상자가 살아 있는가(프로그램 목록이 5초마다 새로 쓰인다). 장비가 꺼져 있으면 부탁해도 아무도 답하지 않는다."""
    try:
        return time.time() - (OUT / box / "top.txt").stat().st_mtime < stale
    except OSError:
        return False


def procs(box: str) -> str:
    try:
        return (OUT / box / "top.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# ---------------------------------------------------------------- DNS


def txt(name: str, server: str = f"{NET}.40.53") -> bytes:
    """TXT 응답 원문(없으면 빈 글). 조치 서버(방화벽의 이름공간)에서 사내 DNS 에 실제로 묻는다."""
    q = struct.pack(">HHHHHH", os.getpid() & 0xFFFF, 0x0100, 1, 0, 0, 0) + b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0" + struct.pack(">HH", 16, 1)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1)
            s.sendto(q, (server, 53))
            got = s.recv(4096)
    except OSError:
        return b""
    return got[len(q):] if len(got) > len(q) and struct.unpack(">H", got[6:8])[0] else b""


def dns_ok() -> bool:
    return SPF_GOOD.encode() in txt(DOMAIN) and b"v=DKIM1" in txt(f"mail._domainkey.{DOMAIN}")


def dns_text(name: str) -> str:
    return (DNS_DIR / name).read_text(encoding="utf-8")


def dns_changed() -> bool:
    """정상본이 없으면(장비가 한 번도 켜지지 않았다) 바꾼 것도 없다. 정상본만 있고 설정이 없으면 바뀐 것으로 본다."""
    try:
        good = dns_text("dnsmasq.conf.good")
    except OSError:
        return False
    try:
        if dns_text("dnsmasq.conf") != good:
            return True
    except OSError:
        return True
    # 파일은 정상인데 살아 있는 DNS 가 틀리게 답한다: 재부팅 때 DNS 상자가 조치 서버보다 먼저 틀린 파일로 떴다(depends_on 은 재부팅 때 순서를 지키지 않는다)
    return alive("dns") and not dns_ok()


def restart_dns() -> None:
    restarted("dns")
    restarted("rspamd")  # 검사기가 기억하는 SPF·DKIM 을 비운다(안 비우면 DNS 를 틀리게 해도 옛 열쇠로 통과한다)


def undo_dns() -> bool:
    if not dns_changed():
        return False
    if dns_text("dnsmasq.conf") != dns_text("dnsmasq.conf.good"):
        put(DNS_DIR / "dnsmasq.conf", dns_text("dnsmasq.conf.good"))
    if alive("dns"):  # 꺼져 있으면 켤 때 gear-init 이 정상본으로 맞추고 dnsmasq 가 그것을 읽는다
        restart_dns()
    return True


def start_dns() -> None:
    good = dns_text("dnsmasq.conf.good")
    bad = good.replace(SPF_GOOD, SPF_BAD).replace("=mail._domainkey.", "=mail-old._domainkey.")
    if bad.count(SPF_BAD) != 1 or "mail-old._domainkey" not in bad:
        raise ActError("DNS 정상본이 예상과 다릅니다.")
    put(DNS_DIR / "dnsmasq.conf", bad)
    restart_dns()
    time.sleep(3)  # 검사기가 받을 준비
    ask("app", "notify", 90)


# ---------------------------------------------------------------- planted


def planted_on() -> bool:
    return "kworker-upd" in procs("app")


def undo_planted() -> bool:
    was = planted_on()
    if alive("app"):  # 꺼진 상자에는 심은 프로그램도 없다(다시 뜨면 /tmp 가 비어 있다)
        ask("app", "unplant")
    return was


# ---------------------------------------------------------------- DLP


def dlp_recent(sec: int = 3600) -> bool:
    """검사 서버의 화면 글에 최근 `sec`초 안의 밖으로 나간 판정이 있는가(수집기가 최근 1시간을 본다)."""
    lo = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - sec))
    for p in (OUT / "dlp" / "out.log.1", OUT / "dlp" / "out.log"):
        try:
            for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                at, _, rest = line.partition(" ")
                if at >= lo and rest.startswith("{") and '"internal": false' in rest.replace('"internal":false', '"internal": false'):
                    return True
        except OSError:
            pass
    return False


def fresh_dlp() -> bool:
    if not dlp_recent():
        return False
    ask("dlp", "newlog")
    return True


WINDOW_SEC = 300  # 수집기의 방화벽·메일 인증·원격 접속 점검이 보는 창(설계 AI 13 2.3절)


def lines_since(box: str, name: str, sec: int, sep: str) -> list[str]:
    """`box/name`(과 .1)에서 최근 `sec`초 안의 줄. 줄 앞의 시각은 UTC(`sep`는 날짜와 시각 사이 글자)."""
    lo = time.strftime(f"%Y-%m-%d{sep}%H:%M:%S", time.gmtime(time.time() - sec))
    out = []
    for p in (OUT / box / f"{name}.1", OUT / box / name):
        try:
            out += [ln for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln[:19] >= lo]
        except OSError:
            pass
    return out


def fresh_fw() -> bool:
    """창 안에 차단 기록이 남아 있으면 새 파일로 시작한다(같은 체험을 이어서 할 때 새 경보가 나게. 앞 기록은 drops.old.log)."""
    if not lines_since("fw", "drops.log", WINDOW_SEC, " "):
        return False
    ask("fw", "fresh")
    return True


def fresh_remote() -> bool:
    """게이트웨이 화면 글의 창 안에 로그인 실패가 남아 있으면 새 파일로(remote:fail·remote:guessed 가 다시 나게)."""
    if not (OUT / "remote").is_dir() or not any("Authentication attempt from" in ln or "Blocking authentication" in ln
                                                for ln in lines_since("remote", "out.log", WINDOW_SEC, "T")):
        return False
    ask("remote", "newlog")
    return True


def fresh_mailauth() -> bool:
    own = f"src={NET}.40.25 "
    if not any(own in ln for ln in lines_since("rspamd", "out.log", WINDOW_SEC, "T")):
        return False
    ask("rspamd", "newlog")
    return True


PG_DIR = os.environ.get("GEAR_PG_DIR", "/run/gear-pg")  # 원격 접속 게이트웨이 DB 의 유닉스 소켓(조치 서버의 계정 잠금과 같은 곳)


def remote_sessions() -> int:
    """게이트웨이에 지금 열린 데스크톱 연결 수(접속 이력에서 끝나지 않은 것). 못 읽으면 -1."""
    p = subprocess.run(["psql", "-h", PG_DIR, "-U", "guacamole", "-d", "guacamole", "-XAtq", "-c",
                        "SELECT count(*) FROM guacamole_connection_history WHERE end_date IS NULL"], capture_output=True, timeout=10)
    try:
        return int(p.stdout.decode().strip()) if p.returncode == 0 else -1
    except ValueError:
        return -1


def undo_stolen() -> bool:
    """연결을 닫고 로그아웃하고 데스크톱의 탐색을 끈다. 원격 접속 묶음이 없는 곳에서는 할 것이 없다."""
    if not (OUT / "attacker").is_dir():
        return False
    was = "breach.py run" in procs("attacker")
    if alive("attacker"):
        ask("attacker", "breach-end", 30)
    if alive("desktop"):
        ask("desktop", "scan-end", 30)
    return was


def start_stolen(wait: float = 120, sleep=time.sleep) -> None:
    # 밖에서 열두 번 틀림 → 게이트웨이가 15초 막음 → 로그인 → 데스크톱 연결을 잡아 둔다. 일은 뒤로 띄우고 곧 끝난다(gear/remote/attacker-jobs/breach)
    ask("attacker", "breach", 30)
    t0 = time.monotonic()
    while remote_sessions() < 1:
        gone = time.monotonic() - t0 > 15 and "breach.py run" not in procs("attacker")  # 프로그램 목록은 5초마다 쓰인다
        if time.monotonic() - t0 > wait or gone:
            raise ActError("원격 접속으로 데스크톱 연결이 열리지 않았습니다.")
        sleep(1)
    # 연결이 열린 데스크톱 세션 안에서 그 계정으로 탐색한다(일 `scan`, gear/remote 쪽)
    # 접속 이력에 연결이 찍힌 뒤 데스크톱 세션이 뜨기까지 몇 초 걸린다. 연결이 살아 있는 동안 다시 묻는다(세션이 없으면 scan 이 1 로 끝난다)
    end = time.monotonic() + 45
    while True:
        try:
            ask("desktop", "scan", 30)
            break
        except ActError:
            if time.monotonic() > end or remote_sessions() < 1:
                raise
            sleep(3)
    ask("desktop", "send-drawings", 90)


# ---------------------------------------------------------------- 묶음

NEEDS = {"planted": ("fw", "app"), "dns": ("dns", "rspamd", "relay", "app"), "dlp-mistake": ("relay", "dlp", "pc"),
         "dlp-stolen": ("fw", "remote", "desktop", "attacker", "relay", "dlp")}  # 문제마다 살아 있어야 하는 상자
UNDO = {"planted": undo_planted, "dns": undo_dns, "dlp-mistake": lambda: False, "dlp-stolen": undo_stolen}


def dirty(case: str) -> bool:
    """그 문제의 흔적이 남아 있는가(lab.py 가 되돌릴지 정할 때)."""
    return {"planted": planted_on, "dns": dns_changed, "dlp-mistake": dlp_recent, "dlp-stolen": dlp_recent}[case]()


def undo(case: str) -> bool:
    """되돌린다. 무엇을 되돌렸으면 True."""
    return bool(UNDO[case]())


def undo_all() -> None:
    errors = []
    for c in CASES:  # 한 문제의 어떤 오류도 나머지를 되돌리는 것을 막지 않는다
        try:
            undo(c)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{c}: {type(e).__name__}: {e}"[:200])
    if errors:
        raise ActError(" ".join(errors))


FRESH = (("fw", "fresh"), ("dlp", "newlog"), ("remote", "newlog"), ("rspamd", "newlog"))  # 수집기가 창으로 보는 기록


def reset() -> list[str]:
    """재시드 전(server/reseed.sh, 수집기를 멈춘 뒤): 네 문제를 되돌리고 장비 기록을 창과 상관없이 새로 시작한다.
    체험 직후 재시드하면 남은 기록(방화벽 5분·DLP 1시간)이 시드한 뒤 새 경보와 저절로 열린 조사가 된다. 꺼진 상자는 건너뛰고, 오류는 모아 돌려준다."""
    errors = []
    try:
        undo_all()
    except Exception as e:  # noqa: BLE001
        errors.append(str(e)[:400])
    for box, job in FRESH:
        if alive(box):
            try:
                ask(box, job)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{box} {job}: {e}"[:200])
    return errors


def start(case: str, sleep=time.sleep) -> None:
    """한 번에 하나: 모두 되돌린 뒤 일으킨다. 그 문제가 방금까지 이상이었으면 수집기가 정상을 본 뒤에."""
    if case not in CASES:
        raise ActError(f"모르는 문제 {case}")
    if down := [b for b in NEEDS[case] if not alive(b)]:  # 장비가 꺼져 있으면(host-guard 가 걸리지 않은 서버 등) 이 문제만 실패한다
        raise ActError(f"장비가 떠 있지 않습니다: {', '.join(down)}")
    was = False
    for c in CASES:
        was |= undo(c) and c == case
    if case.startswith("dlp-"):
        was |= fresh_dlp()
    if case in ("planted", "dlp-stolen"):
        was |= fresh_fw()
    if case == "dlp-stolen":
        was |= fresh_remote()
    if case == "dns":
        was |= fresh_mailauth()
    if was:
        sleep(SEEN_SEC)
    if case == "planted":
        ask("app", "plant")
    elif case == "dns":
        start_dns()
    elif case == "dlp-mistake":
        ask("pc", "mistake", 90)
    else:
        start_stolen()


# ---------------------------------------------------------------- 상태 주소


class Status(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200 if self.path == "/dns" and dns_ok() else 503)
        self.end_headers()

    def log_message(self, *a):
        pass


def serve(port: int = STATUS_PORT) -> None:
    HTTPServer(("127.0.0.1", port), Status).serve_forever()


def main(argv: list[str]) -> int:
    try:
        if argv[:1] == ["status"]:
            serve()
        elif argv == ["reset"]:
            if errors := reset():
                print("장비 되돌리기 일부 실패: " + " / ".join(errors), file=sys.stderr)
                return 1
            print("장비를 되돌리고 기록을 새로 시작했습니다.")
        elif len(argv) == 2 and argv[0] == "restart" and argv[1] == "dns":
            restart_dns()
        elif len(argv) == 2 and argv[0] in ("start", "undo") and argv[1] in CASES:
            t = time.monotonic()
            start(argv[1]) if argv[0] == "start" else undo(argv[1])
            print(f"{argv[0]} {argv[1]}: {time.monotonic() - t:.1f}초")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except ActError as e:
        print(str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
