"""코어마다 하나 돌며 VRRP가 실제 장비처럼 굴게 한다. 두 가지를 맡는다.

1. 되찾기 지연(Cisco의 `vrrp preempt delay`): 바깥으로 가는 길을 배우기 전에는 VRRP를 켜지 않는다.
   다시 켜진 코어가 길도 모르면서 게이트웨이부터 되찾으면 그동안 인터넷이 끊긴다.
2. 예비일 때 가상 MAC으로 온 패킷을 버린다(RFC 5798). Linux의 macvlan은 막힌(protodown) 상태에서도 받은 것을 넘겨준다.
"""

import subprocess
import sys
import time

NAME = sys.argv[1]
WAIT, SETTLE = 30, 2  # 이만큼 기다려도 길이 없으면(회선이 모두 죽음) 사내 통신만이라도 맡는다


def vtysh(*args: str) -> None:
    """다른 쪽이 설정을 잠그고 있으면 될 때까지 다시 한다. 못 넣고 지나가면 경로가 옛 상태로 굳는다."""
    for _ in range(50):
        if "locked" not in subprocess.run(["vtysh", "-N", NAME, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout:
            return
        time.sleep(0.1)
    raise SystemExit(f"{NAME}: 설정을 넣지 못함")


def ip(*a: str) -> str:
    return subprocess.run(["ip", *a], capture_output=True, text=True).stdout


def backup(vips: set[str]) -> None:
    items = f"add element inet acl backup {{ {', '.join(sorted(vips))} }}\n" if vips else ""
    subprocess.run(["nft", "-f", "-"], input="flush set inet acl backup\n" + items, text=True, check=True)


def blocked() -> set[str]:
    return {l.split(": ")[1].split("@")[0] for l in ip("-o", "link", "show", "type", "macvlan").splitlines() if "NO-CARRIER" in l or "LOWER_UP" not in l}


# 먼저 모두 막고 시작한다
backup({l.split(": ")[1].split("@")[0] for l in ip("-o", "link", "show", "type", "macvlan").splitlines()})
watch = subprocess.Popen(["ip", "-o", "monitor", "link"], stdout=subprocess.PIPE, text=True)
end = time.time() + WAIT
while time.time() < end and "default" not in ip("route", "show", "default"):
    time.sleep(0.1)
time.sleep(SETTLE)
subprocess.run(["/usr/lib/frr/vrrpd", "-d", "-N", NAME, "-A", "127.0.0.1", "--log", "syslog", "--limit-fds", "1024"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
vtysh("-d", "vrrpd", "-b")
print(time.strftime("%H:%M:%S"), NAME, "VRRP 시작", flush=True)
now = None
for _ in watch.stdout:
    if (b := blocked()) != now:
        now = b
        backup(b)
