"""사내망 이중화 실습을 만든다. 컨테이너 안에서 돈다.

스위치(core1·core2·acc1·acc2)는 Open vSwitch 다리, 라우터와 단말은 네트워크 이름 공간 하나씩이다.
L3 스위치인 코어는 같은 이름의 다리(L2)와 이름 공간(L3)을 트렁크 하나로 이은 것이다.

    python3 lab.py run                 # 만들고 계속 돈다(컨테이너의 시작 명령)
    python3 lab.py sh core1            # 장비 안의 셸
    python3 lab.py vtysh core1 [명령]   # 라우터 명령줄
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = tomllib.loads((HERE / "lab.toml").read_text(encoding="utf-8"))
VLANS = [int(v) for v in LAB["vlan"]]
ROUTERS = ["core1", "core2", "edge1", "edge2"]
INTERNET = "198.51.100.10"      # 인터넷의 서버
PROBE = {"edge1": "192.0.2.6", "edge2": "203.0.113.6"}  # 회선 감시가 묻는, 통신사 너머의 주소


def sh(cmd: str, ns: str | None = None, check: bool = True) -> str:
    full = (["ip", "netns", "exec", ns] if ns else []) + ["sh", "-c", cmd]
    r = subprocess.run(full, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"[{ns or '-'}] {cmd}\n{r.stdout}{r.stderr}")
    return r.stdout


def vtysh(name: str, *cmds: str) -> str:
    return subprocess.run(["vtysh", "-N", name, *[x for c in cmds for x in ("-c", c)]], capture_output=True, text=True).stdout


def port(sw: str, peer: str, i: int = 0) -> str:
    return f"{sw}-{peer}" + (f"-{i}" if i else "")


def switches() -> None:
    for sw, pri in LAB["switch"].items():
        sh(f"ovs-vsctl add-br {sw} -- set bridge {sw} rstp_enable=true other_config:rstp-priority={pri}")
    for t in LAB["trunk"]:
        a, b = t["between"]
        vl = ",".join(map(str, t.get("vlans", VLANS)))
        n = t.get("cables", 1)
        for i in range(1, n + 1) if n > 1 else [0]:
            sh(f"ip link add {port(a, b, i)} type veth peer name {port(b, a, i)}")
        for x, y in ((a, b), (b, a)):
            if n > 1:  # LACP 묶음. OVS의 자체 묶음에는 RSTP를 걸 수 없어 커널의 묶음을 쓴다
                sh(f"ip link add {port(x, y)} type bond mode 802.3ad miimon 50 lacp_rate fast xmit_hash_policy layer3+4")
                for i in range(1, n + 1):
                    sh(f"ip link set {port(x, y, i)} master {port(x, y)}")
                    sh(f"ip link set {port(x, y, i)} up")
            sh(f"ip link set {port(x, y)} up")
            sh(f"ovs-vsctl add-port {x} {port(x, y)} vlan_mode=trunk trunks={vl}")


def namespaces() -> None:
    names = ROUTERS + ["isp1", "isp2", "inet", *LAB["host"]]
    for n in names:
        sh(f"ip netns add {n}")
        sh("ip link set lo up; sysctl -qw net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.default.rp_filter=0", n)
    for n in ROUTERS + ["isp1", "isp2", "inet"]:
        sh("sysctl -qw net.ipv4.ip_forward=1", n)

    for n in ("core1", "core2"):  # 코어의 L3 쪽: 스위치로 가는 트렁크 하나와 VLAN마다 주소
        host = {"core1": 252, "core2": 253}[n]
        sh(f"ip link add {n}-l3 type veth peer name eth0 netns {n}")
        sh(f"ip link set {n}-l3 up; ovs-vsctl add-port {n} {n}-l3 vlan_mode=trunk trunks={','.join(map(str, VLANS))} other_config:rstp-port-admin-edge=true")
        sh("ip link set eth0 up; sysctl -qw net.ipv4.conf.all.arp_ignore=1 net.ipv4.conf.all.arp_announce=2", n)
        for v in VLANS:
            sh(f"ip link add link eth0 name eth0.{v} type vlan id {v}; ip addr add 10.90.{v}.{host}/24 dev eth0.{v}; ip link set eth0.{v} up", n)
            if v != 100:  # VRRP 가상 주소를 얹는 장치. 가상 MAC은 표준(RFC 5798) 값
                sh(f"ip link add vip{v} link eth0.{v} type macvlan mode bridge; ip link set vip{v} address 00:00:5e:00:01:{v:02x}; "
                   f"ip addr add 10.90.{v}.254/32 dev vip{v}; ip link set vip{v} up", n)
        sh(f"nft -f {HERE}/conf/core.nft", n)

    for name, h in LAB["host"].items():
        for i, sw in enumerate(h["at"]):
            sh(f"ip link add {sw}-{name} type veth peer name e{i} netns {name}; ip link set {sw}-{name} up")
            sh(f"ovs-vsctl add-port {sw} {sw}-{name} tag={h['vlan']} other_config:rstp-port-admin-edge=true")
        if len(h["at"]) > 1:
            # 자리를 옮겼다는 알림을 0.1초 간격으로 열 번 보낸다. 한 번(기본값)이면 스위치의 주소표가 옛 자리로 되돌아가 굳는 일이 있다(README "걸린 것")
            sh("ip link add e type bond mode active-backup miimon 50 num_grat_arp 10 peer_notify_delay 100; " + "; ".join(f"ip link set e{i} master e; ip link set e{i} up" for i in range(len(h["at"])))
               + "; ip link set e type bond active_slave e0", name)
        else:
            sh("ip link set e0 name e", name)
        sh(f"ip link set e up; ip addr add 10.90.{h['vlan']}.{h['ip']}/24 dev e; ip route add default via 10.90.{h['vlan']}.254", name)

    for w in LAB["wire"]:
        (a, ia, aa), (b, ib, ab) = [(e.split(":")[0], *e.split(":")[1].split("=")) for e in w["ends"]]
        sh(f"ip link add {ia} netns {a} type veth peer name {ib} netns {b}")
        sh(f"ip addr add {aa} dev {ia}; ip link set {ia} up", a)
        sh(f"ip addr add {ab} dev {ib}; ip link set {ib} up", b)
    sh(f"ip addr add {INTERNET}/32 dev lo; ip route add 192.0.2.0/30 via 192.0.2.5; ip route add 203.0.113.0/30 via 203.0.113.5", "inet")
    sh("ip route add 198.51.100.0/24 via 192.0.2.6", "isp1")
    sh("ip route add 198.51.100.0/24 via 203.0.113.6", "isp2")
    for n, probe in PROBE.items():  # 사내 주소는 회선 주소로 바꿔 나간다. 감시용 주소는 늘 이 회선으로
        gw = {"edge1": "192.0.2.1", "edge2": "203.0.113.1"}[n]
        sh(f"ip route add {probe}/32 via {gw}; nft 'table ip nat {{ chain post {{ type nat hook postrouting priority 100; oifname wan masquerade; }}; }}'", n)


def start_router(n: str) -> None:
    etc, run = Path(f"/etc/frr/{n}"), Path(f"/var/run/frr/{n}")
    for d in (etc, run):
        d.mkdir(parents=True, exist_ok=True)
    (etc / "frr.conf").write_text((HERE / "conf" / f"{n}.conf").read_text(encoding="utf-8"), encoding="utf-8")
    (etc / "vtysh.conf").write_text("service integrated-vtysh-config\n")
    sh(f"chown -R frr:frr {etc} {run}")
    daemons = ["mgmtd", "zebra", "staticd", "bfdd", "ospfd"]
    for d in daemons:
        sh(f"/usr/lib/frr/{d} -d -N {n} -A 127.0.0.1 --log syslog --limit-fds 1024 >/dev/null 2>&1", n)  # 출력을 쥐고 있으면 sh()가 끝나지 않는다
    for _ in range(20):  # 막 뜬 프로그램들이 설정을 잠그고 있으면 거절된다. 그때만 다시 한다
        out = sh(f"vtysh -N {n} -b 2>&1", n)
        if "locked" not in out:
            break
        time.sleep(0.3)
    bad = [l for l in out.splitlines() if l.startswith("%") or "rror" in l or "nknown" in l or "ailure" in l]
    if bad:  # 거절된 줄을 지나치면 설정했다고 믿은 것이 없는 채로 돈다
        raise RuntimeError(f"{n}: 라우터가 거절한 설정: {bad}")
    if n.startswith("core"):  # VRRP는 바깥 길을 배운 뒤에 guard.py가 켠다
        subprocess.Popen(["ip", "netns", "exec", n, "python3", "-u", str(HERE / "guard.py"), n])
    if n in PROBE:
        gw = {"edge1": "192.0.2.1", "edge2": "203.0.113.1"}[n]
        subprocess.Popen(["ip", "netns", "exec", n, "python3", "-u", str(HERE / "track.py"), n, gw, PROBE[n]])


def router_pids(n: str, name: str = "*") -> list[int]:
    """라우터의 프로그램들. `ip netns pids`는 다른 사용자(frr)의 것을 권한이 없어 빠뜨리므로 pid 파일로 찾는다."""
    pids = [int(f.read_text()) for f in Path(f"/run/frr/{n}").glob(f"{name}.pid")]
    if name == "*":
        pids += [int(p) for p in sh(f"pgrep -f '(track|guard).py {n}'", check=False).split()]
    return [p for p in pids if Path(f"/proc/{p}").exists() and "Z" not in Path(f"/proc/{p}/stat").read_text().split(") ")[1][:1]]


def stop_router(n: str) -> None:
    pids = router_pids(n)
    if len(pids) < 5:
        raise RuntimeError(f"{n}: 죽일 프로그램이 {len(pids)}개뿐입니다. 고장을 낸 것이 아닙니다")
    sh("kill -9 " + " ".join(map(str, pids)))
    while router_pids(n):
        time.sleep(0.02)


def build() -> None:
    # ovs-ctl은 쓰지 않는다: 호스트의 커널 모듈(bridge)을 빼려 든다. 필요한 모듈은 커널이 알아서 올린다
    sh("mount -o remount,rw /proc/sys; sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1")  # 컨테이너에는 읽기 전용이다. 쓰는 것은 이름 공간마다 따로인 net.* 뿐
    sh("""rm -rf /run/netns/* /run/openvswitch/* /run/frr/*   # 컨테이너를 다시 시작한 경우 지난번 흔적
          mkdir -p /var/run/openvswitch /var/run/netns
          rm -f /etc/openvswitch/conf.db; ovsdb-tool create /etc/openvswitch/conf.db /usr/share/openvswitch/vswitch.ovsschema
          ovsdb-server --remote=punix:/var/run/openvswitch/db.sock --pidfile --detach --log-file
          ovs-vsctl --no-wait init; ovs-vswitchd --pidfile --detach --log-file""")
    switches()
    namespaces()
    for n in ROUTERS:
        start_router(n)


def main() -> None:
    match sys.argv[1:]:
        case ["run"]:
            build()
            print("사내망이 떴습니다", flush=True)
            while True:
                time.sleep(3600)
        case ["sh", n]:
            os.execvp("ip", ["ip", "netns", "exec", n, "bash"])
        case ["vtysh", n, *cmd]:
            os.execvp("vtysh", ["vtysh", "-N", n, *(["-c", " ".join(cmd)] if cmd else [])])
        case _:
            raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
