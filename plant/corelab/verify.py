"""사내망 검증: 설계대로 나뉘고 묶였는지 본 뒤, 장애 열 가지를 실제로 내고 끊긴 시간을 잰다. 컨테이너 안에서 돈다(약 7분).

    docker compose exec lab python3 verify.py           # 모두
    docker compose exec lab python3 verify.py 기본       # 장애 시험 없이
"""

from __future__ import annotations

import subprocess
import sys
import time

import faults
from lab import HERE, INTERNET, LAB, sh

RESULTS: list[str] = []
FAILS = 0
SRV, PC2, GUEST, POP = "10.90.40.11", "10.90.10.12", "10.90.99.11", "10.90.30.11"


def check(name: str, ok: bool, detail: object = "") -> None:
    global FAILS
    FAILS += not ok
    RESULTS.append(f"{'통과' if ok else '실패'}  {name}" + (f" | {detail}" if detail != "" else ""))
    print(RESULTS[-1], flush=True)


def reach(ns: str, ip: str) -> bool:
    return " 0% packet loss" in sh(f"ping -n -c 3 -i 0.1 -W 0.5 {ip}", ns, check=False)


def sniff(dev: str, want: str, act: str, act_ns: str, ns: str | None = None, sec: float = 2) -> list[str]:
    """dev를 엿보면서 act를 하고, 잡힌 줄을 준다."""
    p = subprocess.Popen([*(["ip", "netns", "exec", ns] if ns else []), "timeout", str(sec + 1), "tcpdump", "-lnei", dev, want],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    while "listening" not in p.stderr.readline():
        pass
    sh(act, act_ns, check=False)
    return [l for l in p.communicate()[0].splitlines() if l.strip()]


def basics() -> None:
    faults.steady()
    now = faults.where()
    check("평소에는 코어1이 게이트웨이, 회선 1로 나감", faults.normal(), now)

    # VLAN과 트렁크
    got = sniff("acc1-core1", f"vlan 10 and icmp and host {PC2}", f"ping -c 3 -i 0.1 {PC2}", "pc1")
    check("스위치 사이 선에는 802.1Q 꼬리표가 붙어 다님", any("vlan 10" in l for l in got), f"{len(got)}개")
    got = sniff("acc1-pc1", f"icmp and host {PC2}", f"ping -c 3 -i 0.1 {PC2}", "pc1")
    check("단말 포트에는 꼬리표 없이 나감", bool(got) and not any("vlan" in l for l in got), f"{len(got)}개")
    check("같은 VLAN은 다른 동의 스위치와도 통함", reach("pc1", PC2))
    arp = "arping -c 2 -w 2 -I e 10.90.10.77 || ping -c 2 -W 0.5 10.90.10.77"
    same, other = sniff("e", "arp and host 10.90.10.77", arp, "pc1", "pc2"), sniff("e", "arp and host 10.90.10.77", arp, "pc1", "guest")
    check("방송은 같은 VLAN에만 퍼짐", bool(same) and not other, f"같은 VLAN {len(same)}개, 다른 VLAN {len(other)}개")
    # 단말이 스스로 업무 서버 VLAN의 꼬리표를 달아 보낸다(VLAN 뛰어넘기)
    sh("ip link add link e name e.40 type vlan id 40; ip addr add 10.90.40.66/24 dev e.40; ip link set e.40 up", "pc1")
    try:
        got = sniff("e", "arp and host 10.90.40.66", f"ping -c 3 -i 0.2 -W 0.3 -I e.40 {SRV}", "pc1", "srv")
        sent = sniff("e", "vlan 40", f"ping -c 2 -i 0.2 -W 0.3 -I e.40 {SRV}", "pc1", "pc1")
        check("단말이 다른 VLAN의 꼬리표를 달아 보내도 닿지 않음", bool(sent) and not got, f"보냄 {len(sent)}개, 서버에 닿음 {len(got)}개")
    finally:
        sh("ip link del e.40", "pc1")

    # VLAN 사이 접근 제한. 막힌 것마다 통하는 짝을 같이 본다
    check("손님 무선: 인터넷은 되고 사내는 안 됨", reach("guest", INTERNET) and not reach("guest", SRV) and not reach("guest", "10.90.10.11"))
    check("공장 단말: 업무 서버는 되고 인터넷은 안 됨", reach("pop", SRV) and not reach("pop", INTERNET))
    check("관리 VLAN: 사용자 PC에서 못 들어감", not reach("pc1", "10.90.70.253") and reach("core1", "10.90.70.253"))

    # 묶음과 루프
    bond = sh("cat /proc/net/bonding/core1-core2")
    check("코어 사이 두 선이 LACP로 한 묶음", "Number of ports: 2" in bond and bond.count("MII Status: up") == 3)
    state = {s: sh(f"ovs-appctl rstp/show {s}") for s in LAB["switch"]}
    blocked = [l.split()[0] for t in state.values() for l in t.splitlines() if " Discarding " in l]
    check("뿌리는 코어1 하나, 접속 스위치의 예비 선만 막힘", "This bridge is the root" in state["core1"] and sorted(blocked) == ["acc1-core2", "acc2-core2"], blocked)
    rx = lambda: int(sh("cat /sys/class/net/e/statistics/rx_packets", "pc2"))
    sh("ip link add loop1 type veth peer name loop2; ip link set loop1 up; ip link set loop2 up")
    try:  # 누가 두 동의 스위치를 선 하나로 잘못 이었다
        sh("ovs-vsctl add-port acc1 loop1 vlan_mode=trunk trunks=10 -- add-port acc2 loop2 vlan_mode=trunk trunks=10")
        time.sleep(4)
        a = rx()
        sh("ping -c 10 -i 0.05 -W 0.1 -b 10.90.10.255", "pc1", check=False)
        time.sleep(1)
        n = rx() - a
        shut = [l.split()[0] for s in ("acc1", "acc2") for l in sh(f"ovs-appctl rstp/show {s}").splitlines() if "loop" in l and " Discarding " in l]
        check("스위치끼리 선을 잘못 이어도 방송이 돌지 않음", n < 200 and len(shut) == 1 and reach("pc1", PC2), f"방송 10개에 {n}개 받음, 막힌 포트 {shut}")
    finally:
        sh("ovs-vsctl del-port acc1 loop1 -- del-port acc2 loop2; ip link del loop1")


def broken() -> None:
    for f in faults.FAULTS:
        r = faults.measure(f)
        show = lambda g: "·".join(f"{k} {v}" for k, v in g.items())
        worst = max(r["down"].values())
        moved = all(r["where"][k] == v for k, v in f.expect.items())
        check(f"{f.name} [{f.how}]", worst <= f.limit and moved and max(r["up"].values()) <= 3000,
              f"끊김 ms {show(r['down'])} (한도 {f.limit}) / 복구 때 {show(r['up'])} / {r['where']['게이트웨이']}, {r['where']['인터넷']}")


if __name__ == "__main__":
    t0 = time.time()
    try:
        basics()
        if sys.argv[1:] != ["기본"]:
            broken()
    except Exception as e:  # noqa: BLE001 - 멈춰도 그때까지의 결과와 이유를 남긴다
        check("검증이 끝까지 돎", False, repr(e)[:400])
    summary = f"사내망 검증 {len(RESULTS) - FAILS}/{len(RESULTS)} 통과 ({time.time() - t0:.0f}초)"
    print(summary)
    with (HERE / ".generated" / "verify-core.txt").open("a", encoding="utf-8") as out:
        out.write("\n".join([time.strftime("== %Y-%m-%d %H:%M:%S  ") + summary, *RESULTS]) + "\n")
    sys.exit(bool(FAILS))
