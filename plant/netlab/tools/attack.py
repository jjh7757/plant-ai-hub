"""공격과 설정 실수 흉내: 운영 수집기(plantcollect)와 아침 점검이 알아채는지 보려고 실습망 안에서만 일을 벌인다.

    python tools/attack.py            # 여섯 모두
    python tools/attack.py scan       # 하나만(아래 이름)

| 이름 | 하는 일 | 수집기가 내야 하는 것 |
|---|---|---|
| scan | 침해된 `app`이 다른 구역의 서버 포트를 훑는다 | 방화벽 상(사내에서 포트 탐색) |
| spoof-ip | 밖에서 관리 구역 주소로 꾸민 패킷을 보낸다 | 방화벽 중(출발지 위조) |
| phishing | 밖에서 사장 주소로 꾸민 메일 세 통을 보낸다 | 메일보안 하(사칭 거절) |
| bruteforce | 밖에서 원격 접속 비밀번호를 여섯 번 틀린다 | VPN 중(로그인 실패 반복) |
| no-rule | 규칙을 빠뜨린 채 백업 서버가 `app:445`를 여섯 번 부른다 | 방화벽 중(같은 곳으로 반복 차단) |
| bad-spf | DNS의 SPF 기록에 중계 주소를 잘못 적은 채 정상 메일을 보낸다(끝나면 되돌린다) | 메일보안 중(발신 인증 일부가 깨짐) |

상대는 모두 이 실습 환경의 컨테이너다. 바깥으로 나가는 길은 없다.
"""

from __future__ import annotations

import subprocess
import sys
import time

from gen import GEN, GUAC_USER, ROOT, load, write
from verify import compose, spoof_blocked
from verify_mail import STAFF, send


def scan(lab: dict) -> str:
    app = next(h for h in lab["host"] if h["name"] == "app")
    targets = [(h["addr"], p) for h in lab["host"] if h["zone"] != app["zone"] for p in (22, 80, 443, 1433, 3389)]
    script = "".join(f"nc -z -w 1 {a} {p} 2>/dev/null & " for a, p in targets) + "wait; true"
    r = compose("exec", "-T", "app", "sh", "-c", script)
    return f"app에서 {len(targets)}곳 시도" if r.returncode == 0 else "실패: " + r.stderr.strip()[:200]


def spoof_ip(lab: dict) -> str:
    return "위조 패킷을 방화벽이 버림" if spoof_blocked(lab) else "실패: 위조 패킷이 걸리지 않음"


def phishing(lab: dict) -> str:
    mx = next(h["addr"] for h in lab["host"] if h["name"] == "mx")
    got = [send("attacker", mx, "25", "ceo@garampower.example", STAFF, "ceo@garampower.example", f"급한 송금 요청 {i}") for i in range(3)]
    return f"사칭 메일 3통 중 {sum(r['result'] == 'refused' for r in got)}통 거절됨"


def bruteforce(lab: dict) -> str:
    remote = next(h["addr"] for h in lab["host"] if h["name"] == "remote")
    code = f"""
import ssl, urllib.error, urllib.parse, urllib.request
ctx = ssl._create_unverified_context()  # 공격자는 인증서를 따지지 않는다
out = []
for i in range(6):
    data = urllib.parse.urlencode({{"username": "{GUAC_USER}", "password": f"guess{{i}}"}}).encode()
    try:
        out.append(urllib.request.urlopen("https://{remote}/api/tokens", data, timeout=10, context=ctx).status)
    except urllib.error.HTTPError as e:
        out.append(e.code)
print(*out)
"""
    r = subprocess.run(["docker", "run", "--rm", "--network", "container:netlab-attacker-net-1", "python:3.13-slim-bookworm",
                        "python", "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return f"응답 {r.stdout.strip()} (429 = 게이트웨이가 주소를 막음)" if r.returncode == 0 else "실패: " + r.stderr.strip()[-200:]


def no_rule(lab: dict) -> str:
    app = next(h["addr"] for h in lab["host"] if h["name"] == "app")
    r = compose("exec", "-T", "backupsrv", "sh", "-c", f"for i in 1 2 3 4 5 6; do nc -z -w 1 {app} 445; done; true")
    return "백업 서버가 app:445를 6번 시도(첨부 백업 흐름이 규칙에 없음)" if r.returncode == 0 else "실패: " + r.stderr.strip()[:200]


def bad_spf(lab: dict) -> str:
    addr = {h["name"]: h["addr"] for h in lab["host"]}
    conf = GEN / "dnsmasq.conf"
    good = conf.read_text(encoding="utf-8")
    try:
        write(conf, good.replace(f"ip4:{addr['relay']} -all", "ip4:10.90.40.99 -all"))
        compose("restart", "dns")
        me = "alert@garampower.example"
        r = send("aihub", addr["relay"], "587", me, STAFF, me, "SPF가 틀린 채 보낸 정상 알림")
        time.sleep(5)  # 중계가 수신 서버로 넘기고 검사가 끝날 때까지
    finally:
        write(conf, good)
        compose("restart", "dns")
    return "정상 메일 1통 보냄, SPF 기록은 되돌림" if r["result"] == "accepted" else f"실패: {r}"


ACTS = {"scan": scan, "spoof-ip": spoof_ip, "phishing": phishing, "bruteforce": bruteforce, "no-rule": no_rule, "bad-spf": bad_spf}


def main() -> int:
    names = sys.argv[1:] or list(ACTS)
    if bad := set(names) - set(ACTS):
        raise SystemExit(f"모르는 이름: {', '.join(sorted(bad))} (가능: {', '.join(ACTS)})")
    lab, failed = load(), 0
    for n in names:
        msg = ACTS[n](lab)
        failed += msg.startswith("실패")
        print(f"{n}: {msg}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
