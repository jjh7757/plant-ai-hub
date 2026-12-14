"""방화벽 차단 기록(15분): 포트 탐색, 같은 곳으로의 반복 차단, 출발지 위조.

방화벽이 버린 패킷의 기록(tcpdump 한 줄씩, UTC)을 읽는다. 원본은 `plant/netlab/fw`의 `drops.log`·`spoof.log`다.

판정(AI 05 5절). 안에서 나온 것을 밖에서 온 것보다 무겁게 본다: 밖의 탐색은 늘 있는 일이지만, 안의 탐색은 이미 뚫린 서버일 수 있다.
- 포트 탐색: 한 출발지가 서로 다른 (목적지, 포트) 10곳 이상에서 막힘. 안이면 상, 밖이면 중
- 반복 차단: 안의 한 출발지가 같은 (목적지, 포트)에서 5번 이상 막힘. 중(규칙 누락이거나 서버 설정이 틀린 것)
- 출발지 위조: 1건 이상이면 중. 기록의 출발지는 거짓이므로 범인으로 적지 않는다
재전송은 (출발지, 출발 포트, 목적지, 포트)로 한 번만 센다.
"""

from __future__ import annotations

import ipaddress
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..config import Config
from ..model import SRC_FW, CheckResult
from .mail import ReadError, _docker

SCAN_TARGETS = 10
REPEAT_TIMES = 5
MAX_LINES = 200_000  # 한 번에 읽는 줄 수의 상한(기록이 폭주해도 수집기가 멈추지 않게)
# `2026-12-13 05:15:57.516861 IP 10.90.60.11.40883 > 10.90.40.12.1433: Flags [S], …`(UDP는 Flags가 없다)
LINE = re.compile(r"^\d{4}-\d\d-\d\d \S+ IP (?P<src>\d+\.\d+\.\d+\.\d+)\.(?P<sp>\d+) > "
                  r"(?P<dst>\d+\.\d+\.\d+\.\d+)\.(?P<dp>\d+): (?P<rest>.*)")


@dataclass
class FwStats:
    inside: int = 0  # 안에서 나와 막힌 연결 시도
    outside: int = 0
    spoofed: int = 0
    targets: dict[str, set[tuple[str, int]]] = field(default_factory=lambda: defaultdict(set))
    repeats: Counter = field(default_factory=Counter)  # (출발지, 목적지, 포트) → 시도 수


def attempts(text: str) -> set[tuple[str, int, str, int]]:
    """새 연결 시도만(TCP는 SYN, UDP는 모두). 읽지 못하는 줄은 건너뛴다."""
    out = set()
    for line in text.splitlines():
        m = LINE.match(line)
        if m and (not m["rest"].startswith("Flags") or m["rest"].startswith("Flags [S],")):
            out.add((m["src"], int(m["sp"]), m["dst"], int(m["dp"])))
    return out


def is_outside(ip: str, nets: list[str]) -> bool:
    return any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in nets)


def parse(drops: str, spoofs: str, external: list[str]) -> FwStats:
    st = FwStats(spoofed=len(attempts(spoofs)))
    for src, _, dst, port in attempts(drops):
        if is_outside(src, external):
            st.outside += 1
        else:
            st.inside += 1
        st.targets[src].add((dst, port))
        st.repeats[(src, dst, port)] += 1
    return st


def evaluate(st: FwStats, cfg: Config, window_min: float) -> list[CheckResult]:
    names = dict(cfg.fw_hosts)

    def label(ip: str) -> str:
        return f"{names[ip]}({ip})" if ip in names else ip

    metrics = {"blocked_inside": st.inside, "blocked_outside": st.outside, "spoofed": st.spoofed, "window_min": round(window_min, 1)}
    span = f"최근 {round(window_min)}분: "
    scanners = sorted(((len(t), ip) for ip, t in st.targets.items() if len(t) >= SCAN_TARGETS), reverse=True)

    def scan(check_id: str, where: str, level: str, outside: bool) -> CheckResult:
        hit = [(n, ip) for n, ip in scanners if is_outside(ip, cfg.fw_external) == outside]
        top = ", ".join(f"{label(ip)} {n}곳" for n, ip in hit[:3])
        return CheckResult(
            check_id=check_id, source=SRC_FW, category="포트 탐색", level=level if hit else "정상",
            asset=label(hit[0][1]) if hit else None, title=f"{where} 포트 탐색 의심: {top}", ok_title=f"{where} 포트 탐색",
            detail=span + (f"여러 목적지·포트에서 막힌 출발지 {len(hit)}곳. {top}" if hit else "포트 탐색이 없습니다."),
            # 출발지 수와 노린 포트는 경보 조사(AI 02 9절)가 쓴다. 허브는 숫자만 에이전트에게 주므로 따로 센다
            metrics={**metrics, "scanners": [{"src": ip, "targets": n} for n, ip in hit[:5]], "scanner_count": len(hit),
                     "ports": dict(Counter(str(p) for _, p in st.targets[hit[0][1]]).most_common(10)) if hit else {}})

    busy = {ip for _, ip in scanners}
    rep = [(n, k) for k, n in st.repeats.most_common()
           if n >= REPEAT_TIMES and k[0] not in busy and not is_outside(k[0], cfg.fw_external)]
    rep_top = ", ".join(f"{label(s)} → {label(d)}:{p} {n}번" for n, (s, d, p) in rep[:3])
    return [
        scan("fw:scan-in", "사내에서", "상", False),
        scan("fw:scan-out", "외부에서", "중", True),
        CheckResult(check_id="fw:repeat", source=SRC_FW, category="반복 차단", level="중" if rep else "정상",
                    asset=label(rep[0][1][0]) if rep else None, title=f"같은 곳으로 반복 차단(규칙 누락 또는 설정 오류): {rep_top}",
                    ok_title="반복 차단", detail=span + (rep_top or "반복 차단이 없습니다."), metrics=metrics),
        CheckResult(check_id="fw:spoof", source=SRC_FW, category="출발지 위조", level="중" if st.spoofed else "정상",
                    title=f"출발지를 위조한 패킷 {st.spoofed}건", ok_title="출발지 위조",
                    detail=span + f"구역과 주소가 맞지 않는 패킷 {st.spoofed}건을 차단했습니다. 기록된 출발지는 위조된 주소입니다.",
                    metrics=metrics),
    ]


def docker_reader(container: str) -> Callable[[str, datetime, datetime], str]:
    """기록 파일에서 [since, until) 구간만. 파일의 시각은 UTC다."""
    def read(name: str, since: datetime, until: datetime) -> str:
        s, u = (t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") for t in (since, until))
        return _docker(["exec", container, "awk", "-v", f"s={s}", "-v", f"u={u}", "-v", f"max={MAX_LINES}",
                        '{t=$1" "$2} t>=s && t<u && n++<max', f"/var/log/fw/{name}"])
    return read


def check_firewall(cfg: Config, since: datetime, until: datetime, *, reader=None) -> tuple[list[CheckResult], dict[str, int] | None]:
    """(판정 결과, 이 창의 건수). 기록을 못 읽으면 건수는 None이다(메일 중계 점검과 같은 규칙)."""
    reader = reader or docker_reader(cfg.fw_container)
    read = CheckResult(check_id="fw:read", source=SRC_FW, category="방화벽 기록", level="정상",
                       title="방화벽 기록 조회 실패(2회 연속)", ok_title="방화벽 기록 읽기")
    try:
        st = parse(reader("drops.log", since, until), reader("spoof.log", since, until), cfg.fw_external)
    except ReadError as e:
        read.level, read.failed, read.fail_threshold, read.detail = "중", True, 2, f"컨테이너 {cfg.fw_container}: {e}"
        return [read], None
    return ([*evaluate(st, cfg, (until - since).total_seconds() / 60), read],
            {"inside": st.inside, "outside": st.outside, "spoofed": st.spoofed})
