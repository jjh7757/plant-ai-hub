"""방화벽 흐름 검증: 모든 서버에서 다른 구역의 모든 서버·포트로 접속을 시도해 lab.toml 과 대조한다.

    python tools/verify.py            # 실습 환경이 떠 있어야 한다

허용한 것이 막혀도, 적지 않은 것이 열려도 실패다. 결과는 .generated/verify-flows.txt 에도 남긴다.
"""

from __future__ import annotations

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
        if src["zone"] not in f["from"] and src["name"] not in f["from"]:
            continue
        for t in f["to"]:
            name, ports = t.split(":")
            if name == dst["name"] and str(port) in ports.split(","):
                return f["id"]
    return None


def probe(lab: dict, src: dict) -> list[tuple[dict, int, bool]]:
    targets = [(d, p) for d in lab["host"] if d["zone"] != src["zone"] for p in d["ports"]]
    script = "".join(f"(nc -z -w 2 {d['addr']} {p} 2>/dev/null && echo '{i} 1' || echo '{i} 0') & "
                     for i, (d, p) in enumerate(targets)) + "wait"
    r = compose("exec", "-T", f"{src['name']}-net", "sh", "-c", script)
    got = dict(line.split() for line in r.stdout.split("\n") if line.strip())
    if len(got) != len(targets):
        raise SystemExit(f"{src['name']}: 시험을 돌리지 못함 ({r.stderr.strip()[:300]})")
    return [(d, p, got[str(i)] == "1") for i, (d, p) in enumerate(targets)]


def main() -> int:
    lab = load()
    with ThreadPoolExecutor(6) as ex:
        results = list(zip(lab["host"], ex.map(lambda s: probe(lab, s), lab["host"])))

    lines, fails, opened, closed = [], 0, 0, 0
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

    # 서버가 침해돼도 경로를 바꿔 방화벽을 돌아가지 못해야 한다
    r = compose("exec", "-T", "app", "ip", "route", "del", "default")
    if r.returncode == 0:
        fails += 1
        lines.append("실패 app 컨테이너가 기본 경로를 지울 수 있음")
    else:
        lines.append("통과 서버 컨테이너는 경로를 바꾸지 못함(NET_ADMIN 없음)")

    dns = compose("exec", "-T", "pc-net", "nslookup", "mx.garampower.example", "10.90.40.53")
    if "10.90.15.25" not in dns.stdout:
        fails += 1
        lines.append("실패 사내 DNS(UDP) 질의")
    else:
        lines.append("통과 사내 DNS(UDP) 질의")

    drops = compose("exec", "-T", "fw", "sh", "-c", "grep -c ' IP ' /var/log/fw/drops.log")
    count = int(drops.stdout.strip() or 0)
    if not count:
        fails += 1
        lines.append("실패 차단 기록이 비어 있음")
    else:
        lines.append(f"통과 차단 기록 {count}줄")

    summary = f"허용 {opened}건 열림, 차단 {closed}건 막힘, 실패 {fails}건"
    write(GEN / "verify-flows.txt", "\n".join([summary, *sorted(lines)]) + "\n")
    print(summary)
    for line in lines:
        if not line.startswith("허용"):
            print(line)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
