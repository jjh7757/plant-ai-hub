"""장애를 내고, 그동안 10ms 간격으로 통신해 얼마나 끊겼는지 잰다. 컨테이너 안에서 돈다.

    python3 faults.py              # 모두
    python3 faults.py 코어          # 이름에 '코어'가 든 것만
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable

from lab import INTERNET, sh, start_router, stop_router

PATHS = {"서버": ("pc1", "10.90.40.11"), "다른 동": ("pc1", "10.90.10.12"), "인터넷": ("pc1", INTERNET)}
EVERY = 0.01


class Watch:
    """길마다 ping을 돌려 두고, 끝나면 가장 길게 이어진 끊김(ms)을 준다."""

    def __enter__(self) -> "Watch":
        self.p = {k: subprocess.Popen(["ip", "netns", "exec", ns, "ping", "-n", "-i", str(EVERY), ip], stdout=subprocess.PIPE, text=True)
                  for k, (ns, ip) in PATHS.items()}
        time.sleep(1)
        return self

    def __exit__(self, *_: object) -> None:
        self.gap, self.lost = {}, {}
        for k, p in self.p.items():
            p.send_signal(2)
            out = p.communicate()[0]
            got = sorted({int(x) for x in re.findall(r"icmp_seq=(\d+) ttl", out)})
            sent = int(re.search(r"(\d+) packets transmitted", out)[1])
            marks = [0, *got, sent + 1]
            # 보낸 간격이 밀릴 수 있어 번호가 아니라 실제 보낸 시간으로 환산한다
            took = int(re.search(r"time (\d+)ms", out)[1])
            self.gap[k] = round(max(b - a - 1 for a, b in zip(marks, marks[1:])) * took / max(1, sent - 1))
            self.lost[k] = sent - len(got)


def steady(sec: float = 60) -> None:
    """세 길이 모두 이어서 통하고 게이트웨이와 회선이 평소 자리(core1, 회선 1)로 돌아올 때까지 기다린다."""
    # 서버는 고장 난 랜선이 살아나도 스스로 돌아가지 않는다. 사람이 확인하고 되돌리는 일을 여기서 한다
    if "Active Slave: e0" not in sh("cat /proc/net/bonding/e", "srv"):
        sh("ip link set e type bond active_slave e0", "srv")
    end = time.time() + sec
    while time.time() < end:
        if all("0% packet loss" in re.sub(r"\d+0% packet loss", "", sh(f"ping -n -c 20 -i 0.02 -W 0.3 {ip}", ns, check=False)) for ns, ip in PATHS.values()) and normal():
            time.sleep(2)
            return
        time.sleep(0.5)
    raise RuntimeError("평소 상태로 돌아오지 않음: " + str(where()))


def where() -> dict[str, str]:
    master = [c for c in ("core1", "core2") if "LOWER_UP" in sh(f"ip -n {c} link show vip10")]
    # 지금 실제로 나가는 회선: 통신사별로 지나간 패킷 수가 늘어나는 쪽
    count = lambda: [int(sh("cat /sys/class/net/cust/statistics/rx_packets", i)) for i in ("isp1", "isp2")]
    a = count()
    sh(f"ping -n -c 15 -i 0.01 -W 0.2 {INTERNET}", "pc1", check=False)
    grew = [y - x for x, y in zip(a, count())]
    line = "없음" if max(grew) < 14 else f"회선 {1 + grew.index(max(grew))}"
    return {"게이트웨이": "+".join(master) or "없음", "인터넷": line,
            "acc1 뿌리 쪽": next((l.split()[0] for l in sh("ovs-appctl rstp/show acc1").splitlines() if " Root " in l), "?")}


def normal() -> bool:
    return where() == {"게이트웨이": "core1", "인터넷": "회선 1", "acc1 뿌리 쪽": "acc1-core1"}


def link(dev: str, up: bool, ns: str | None = None) -> None:
    sh(f"ip link set {dev} {'up' if up else 'down'}", ns)


def mute(*devs: tuple[str | None, str], on: bool = True) -> None:
    """선은 붙어 있는데 아무것도 지나가지 않게 한다(양쪽 끝)."""
    for ns, dev in devs:
        sh(f"tc qdisc {'add' if on else 'del'} dev {dev} root netem loss 100%", ns) if on else sh(f"tc qdisc del dev {dev} root", ns)


CORE1 = ["core1-core2-1", "core1-core2-2", "core1-acc1", "core1-acc2", "core1-srv", "core1-l3"]


def core1(on: bool) -> None:
    """전원: 스위치 포트가 모두 죽고(상대도 선이 빠진 것을 안다) 라우팅 프로그램도 멈춘다."""
    if on:
        for d in ("up1", "up2"):
            link(d, True, "core1")
        for d in CORE1:
            link(d, True)
        start_router("core1")
    else:
        for d in CORE1:
            link(d, False)
        for d in ("up1", "up2"):
            link(d, False, "core1")
        stop_router("core1")


def edge1(on: bool) -> None:
    for d in ("c1", "c2", "wan"):
        link(d, on, "edge1")
    if on:
        sh("ip route replace 192.0.2.6/32 via 192.0.2.1", "edge1")
        start_router("edge1")
    else:
        stop_router("edge1")


@dataclass
class Fault:
    name: str
    how: str                         # 무엇이 알아차리는가
    down: Callable[[], None]
    up: Callable[[], None]
    hold: float = 10
    limit: int = 1000                # 고장 때 이보다 오래(ms) 끊기면 실패
    expect: dict[str, str] = field(default_factory=dict)  # 고장 중에 옮겨 가 있어야 하는 곳. 고장이 정말 났는지도 이것으로 안다


FAULTS = [
    Fault("코어 사이 선 하나 뽑힘", "LACP 묶음", lambda: link("core1-core2-1", False), lambda: link("core1-core2-1", True), limit=200, expect={"게이트웨이": "core1"}),
    Fault("사무동 스위치의 주 선 뽑힘", "RSTP(포트 꺼짐)", lambda: link("core1-acc1", False), lambda: link("core1-acc1", True), limit=500, expect={"acc1 뿌리 쪽": "acc1-core2"}),
    Fault("사무동 스위치의 주 선 먹통(붙어는 있음)", "RSTP(인사 끊김)", lambda: mute((None, "core1-acc1"), (None, "acc1-core1")),
          lambda: mute((None, "core1-acc1"), (None, "acc1-core1"), on=False), 15, limit=7000, expect={"acc1 뿌리 쪽": "acc1-core2"}),
    Fault("서버의 주 랜선 뽑힘", "서버의 이중 연결", lambda: link("core1-srv", False), lambda: link("core1-srv", True), limit=500, expect={"게이트웨이": "core1"}),
    Fault("코어1 전원 꺼짐", "VRRP·RSTP·OSPF", lambda: core1(False), lambda: core1(True), limit=1500, expect={"게이트웨이": "core2"}),
    Fault("코어1의 위쪽 선 둘 다 뽑힘", "OSPF(다른 코어로 돌아감)", lambda: [link(d, False, "core1") for d in ("up1", "up2")],
          lambda: [link(d, True, "core1") for d in ("up1", "up2")], limit=2000, expect={"게이트웨이": "core1", "인터넷": "회선 1"}),
    Fault("코어1–경계1 선 먹통(붙어는 있음)", "BFD·OSPF", lambda: mute(("core1", "up1"), ("edge1", "c1")), lambda: mute(("core1", "up1"), ("edge1", "c1"), on=False), limit=2000),
    Fault("경계1 전원 꺼짐", "OSPF", lambda: edge1(False), lambda: edge1(True), limit=2500, expect={"인터넷": "회선 2"}),
    Fault("회선 1 뽑힘", "기본 경로 사라짐", lambda: link("cust", False, "isp1"), lambda: link("cust", True, "isp1"), limit=2500, expect={"인터넷": "회선 2"}),
    Fault("회선 1은 붙어 있고 통신사 안쪽이 죽음", "회선 감시(track.py)", lambda: link("p1", False, "inet"),
          lambda: (link("p1", True, "inet"), sh("ip route replace 192.0.2.0/30 via 192.0.2.5", "inet")), limit=3000, expect={"인터넷": "회선 2"}),
]


def measure(f: Fault) -> dict:
    steady()
    with Watch() as w:
        f.down()
        time.sleep(f.hold)
        moved = where()
    with Watch() as back:
        f.up()
        time.sleep(f.hold + 5)
    return {"name": f.name, "how": f.how, "down": w.gap, "up": back.gap, "where": moved}


if __name__ == "__main__":
    want = sys.argv[1] if len(sys.argv) > 1 else ""
    for f in FAULTS:
        if want in f.name:
            r = measure(f)
            print(f"{r['name']} [{r['how']}]\n   고장  {r['down']}\n   복구  {r['up']}\n   고장 중 {r['where']}", flush=True)
