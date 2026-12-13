"""방화벽 흐름 검증: 모든 서버에서 다른 구역의 모든 서버로 접속을 시도해 lab.toml 과 대조한다.

    python tools/verify.py            # 실습 환경이 떠 있어야 한다

시도하는 포트는 lab.toml 에 적은 것과 서버에서 실제로 열려 있는 TCP 포트 전부다.
허용한 것이 막혀도, 적지 않은 것이 열려도 실패다. 결과는 .generated/verify-flows.txt 에도 남긴다.

kind = "vm" 인 서버(도메인 컨트롤러·데스크톱 풀)는 켜져 있을 때만 목적지로 본다. up_from 에 적은 서버(없으면 app)에서 첫 포트가 닿으면 켜진 것이다.

보지 않는 것: lab.toml 자체가 옳은지(기대값도 거기서 나온다), 같은 구역 안의 통신(방화벽을 거치지 않는다), 가상머신이 출발지인 통신.
"""

from __future__ import annotations

import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from gen import GEN, ROOT, load, write


def compose(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", "--env-file", ".secrets/lab.env", *args], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def expected(lab: dict, src: dict, dst: dict, port: int) -> str | None:
    """이 접속을 여는 흐름 ID. 없으면 None(막혀야 한다)."""
    for f in lab["flow"]:
        if (src["zone"] not in f["from"] and src["name"] not in f["from"]) or "tcp" not in f.get("proto", ["tcp"]):
            continue
        for t in f["to"]:
            name, ports = t.split(":")
            if name == dst["name"] and str(port) in ports.split(","):
                return f["id"]
    return None


def listening(host: dict) -> set[int]:
    """그 서버에서 실제로 열려 있는 TCP 포트. 자기 자신에게만 열린 것(127.*, ::1)은 뺀다."""
    r = compose("exec", "-T", f"{host['name']}-net", "netstat", "-ltn")
    addrs = [line.split()[3] for line in r.stdout.splitlines() if line.startswith("tcp")]
    return {int(a.rsplit(":", 1)[1]) for a in addrs if not a.startswith(("127.", "::1:", "::ffff:127."))}


def vm_up(host: dict) -> bool:
    """가상머신이 켜져 있나: 첫 포트에 닿을 수 있는 서버에서 본다."""
    return compose("exec", "-T", f"{host.get('up_from', 'app')}-net", "nc", "-z", "-w", "2", host["addr"], str(host["ports"][0])).returncode == 0


def probe(lab: dict, src: dict) -> list[tuple[dict, int, bool]]:
    targets = [(d, p) for d in lab["host"] if d["zone"] != src["zone"] for p in d["all_ports"]]
    script = "".join(f"(nc -z -w 2 {d['addr']} {p} 2>/dev/null && echo '{i} 1' || echo '{i} 0') & "
                     for i, (d, p) in enumerate(targets)) + "wait"
    r = compose("exec", "-T", f"{src['name']}-net", "sh", "-c", script)
    got = dict(line.split() for line in r.stdout.split("\n") if line.strip())
    if len(got) != len(targets):
        raise SystemExit(f"{src['name']}: 시험을 돌리지 못함 ({r.stderr.strip()[:300]})")
    return [(d, p, got[str(i)] == "1") for i, (d, p) in enumerate(targets)]


def drop_lines() -> int:
    r = compose("exec", "-T", "fw", "sh", "-c", "grep -c ' IP ' /var/log/fw/drops.log")
    return int(r.stdout.strip() or 0)


def drop_counter(comment: str) -> int:
    r = compose("exec", "-T", "fw", "nft", "list", "chain", "inet", "lab", "forward")
    found = re.search(rf'counter packets (\d+) bytes \d+ drop comment "{comment}"', r.stdout)
    return int(found.group(1)) if found else 0


def spoof_blocked(lab: dict) -> bool:
    """밖에서 관리 구역 주소로 위조해 app:22 로 보낸다. 위조 검사가 없으면 F10 규칙이 통과시킬 패킷이다."""
    app = next(h["addr"] for h in lab["host"] if h["name"] == "app")
    fake = next(h["addr"] for h in lab["host"] if h["name"] == "jump")
    before = drop_counter("spoof")
    compose("exec", "-T", "attacker-net", "sh", "-c",
            f"ip addr add {fake}/32 dev eth0; nc -z -w 2 -s {fake} {app} 22; ip addr del {fake}/32 dev eth0")
    return drop_counter("spoof") > before


def risky_services() -> list[str]:
    """방화벽을 돌아갈 수 있는 권한(NET_ADMIN=경로 변경, NET_RAW=패킷 직접 전송)을 가진 서비스 컨테이너."""
    names = [s for s in compose("config", "--services").stdout.split() if s != "fw" and not s.endswith("-net")]
    out = []
    for s in names:
        r = compose("exec", "-T", s, "grep", "CapBnd", "/proc/1/status")
        if r.returncode or int(r.stdout.split()[1], 16) & (1 << 12 | 1 << 13):
            out.append(s)
    return out if names else ["(서비스 목록을 읽지 못함)"]


def checks(lab: dict, drops_before: int) -> list[tuple[str, bool]]:
    risky = risky_services()
    route = compose("exec", "-T", "app", "ip", "route", "del", "default")
    # 방화벽 대신 도커 브리지(.1)로 프레임을 직접 보내는 길
    bridge = ".".join(next(h["addr"] for h in lab["host"] if h["name"] == "app").split(".")[:3]) + ".1"
    raw = compose("exec", "-T", "app", "arping", "-c", "1", "-w", "1", "-I", "eth0", bridge)
    dns = compose("exec", "-T", "pc-net", "nslookup", "mx.garampower.example", "10.90.40.53")
    spoof = spoof_blocked(lab)
    to_fw = compose("exec", "-T", "attacker-net", "sh", "-c", "nc -z -w 2 10.90.90.254 22")
    added = drop_lines() - drops_before
    return [
        (f"서비스 컨테이너에 NET_ADMIN·NET_RAW 없음{' — 있음: ' + ', '.join(risky) if risky else ''}", not risky),
        ("서버에서 경로를 바꾸지 못함", "not permitted" in route.stderr.lower()),
        ("서버에서 방화벽을 건너뛰는 패킷을 만들지 못함", "not permitted" in (raw.stdout + raw.stderr).lower()),
        ("사내 DNS(UDP) 질의", "10.90.15.25" in dns.stdout),
        ("출발지 위조 패킷을 버림", spoof),
        ("방화벽 자체에 접속 불가", to_fw.returncode != 0),
        (f"이번 검증의 차단이 기록에 남음({added}줄)", added > 0),
    ]


def main() -> int:
    lab = load()
    before = drop_lines()
    silent = []
    off = [h["name"] for h in lab["host"] if h["kind"] == "vm" and not vm_up(h)]
    lab["host"] = [h for h in lab["host"] if h["name"] not in off]
    for h in lab["host"]:
        if h["kind"] == "vm":  # 안에 들어가 볼 수 없다. Windows 방화벽이 막는 포트도 있어 적은 포트를 그대로 쓴다
            h["all_ports"] = h["ports"]
            continue
        opened_ports = listening(h)
        h["all_ports"] = sorted(set(h["ports"]) | opened_ports)
        silent += [f"실패 {h['name']}:{p} 가 열려 있지 않음(서비스가 안 떠 있으면 '막힘'을 믿을 수 없다)"
                   for p in sorted(set(h["ports"]) - opened_ports)]
    with ThreadPoolExecutor(6) as ex:
        sources = [h for h in lab["host"] if h["kind"] != "vm"]
        results = list(zip(sources, ex.map(lambda s: probe(lab, s), sources)))

    lines, fails, opened, closed = silent, len(silent), 0, 0
    for src, rows in results:
        for dst, port, ok in rows:
            flow = expected(lab, src, dst, port)
            if ok != (flow is not None):
                fails += 1
                lines.append(f"실패 {src['name']}({src['zone']}) → {dst['name']}:{port} "
                             f"{'열림' if ok else '막힘'} (기대: {flow or '막힘'})")
            elif ok:
                opened += 1
                lines.append(f"허용 {flow} {src['name']}({src['zone']}) → {dst['name']}:{port}")
            else:
                closed += 1

    for name, ok in checks(lab, before):
        fails += not ok
        lines.append(f"{'통과' if ok else '실패'} {name}")

    summary = f"허용 {opened}건 열림, 차단 {closed}건 막힘, 실패 {fails}건"
    if off:  # 보지 않은 것을 통과로 읽지 않게 요약에 붙인다
        summary += f"\n꺼져 있어 보지 않음: {', '.join(off)} (plant/adlab, plant/vdilab)"
    write(GEN / "verify-flows.txt", "\n".join([summary, *sorted(lines)]) + "\n")
    print(summary)
    for line in lines:
        if not line.startswith("허용"):
            print(line)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
