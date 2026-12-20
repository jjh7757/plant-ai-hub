"""서버 CPU·메모리(5분). 서버마다 도는 표준 exporter의 `/metrics`를 읽는다(AI 02 4.4절).

Linux는 node_exporter, Windows는 windows_exporter다. 어느 쪽인지는 지표 이름으로 안다.
서버에 접속 계정을 두지 않아도 되고, exporter는 읽기 전용이다. 대신 로그인이 없으므로 수집기에서만 닿게 방화벽으로 막는다.

판정:
- 응답: 2회 연속 응답이 없으면 상
- CPU: 5분 평균 90% 이상이 3회 이어지면 중. 잠깐 바쁜 것은 정상이라 한 번으로는 알리지 않는다
- 메모리: 사용 가능 메모리 10% 미만 중, 5% 미만 상
- 서비스(Windows, AI 25 3절): 설정 `PLANTCOLLECT_HOST_SERVICES`에 든 서버는 같은 응답의 `windows_service_state`도 읽는다.
  점검 ID `host:<서버>:svc:<서비스>`. 실행 중이면 정상, 멈췄으면 상(2회 연속), 지표에 그 서비스가 없으면 중.
  Linux 지표인데 설정에 서비스가 있으면 중 한 건(`host:<서버>:svcs`, 설정 확인). 서비스 이름은 대소문자를 가리지 않는다

CPU는 "켠 뒤로 논 시간"의 누적이라 한 번 읽어서는 알 수 없다. 지난번 값과의 차이로 계산하고, 지난번이 없거나 재부팅했거나
너무 오래됐으면 이번에는 판정하지 않는다(정상이라고 하지 않는다).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from ..config import Config
from ..model import SRC_SERVER, CheckResult, no_scheme

TIMEOUT = 5.0
MAX_BYTES = 5_000_000
CPU_HIGH = 90.0
CPU_TIMES = 3
GAP_SEC = (10, 900)  # 지난번과의 간격이 이 안일 때만 CPU를 계산한다
GB = 1024 ** 3

LINE = re.compile(r'^(?P<name>[A-Za-z_:][\w:]*)(?:\{(?P<labels>.*)\})? (?P<value>\S+)')
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
CPU = ("node_cpu_seconds_total", "windows_cpu_time_seconds_total")
MEM_FREE = ("node_memory_MemAvailable_bytes", "windows_memory_available_bytes")
MEM_TOTAL = ("node_memory_MemTotal_bytes", "windows_memory_physical_total_bytes")


SERVICE_STATE = "windows_service_state"


class NotExporter(Exception):
    """200이지만 CPU·메모리 지표가 없다(다른 서비스의 주소거나 수집 항목이 꺼져 있다)."""


def parse(text: str) -> dict[str, Any]:
    """{idle: 모든 코어의 논 시간 합(초), cores, mem_free, mem_total}."""
    idle, cores, free, total = 0.0, 0, None, None
    for line in text.splitlines():
        m = LINE.match(line)
        if not m or m["name"] not in CPU + MEM_FREE + MEM_TOTAL:
            continue
        try:
            v = float(m["value"])
        except ValueError:
            continue
        if m["name"] in MEM_FREE:
            free = v
        elif m["name"] in MEM_TOTAL:
            total = v
        elif dict(LABEL.findall(m["labels"] or "")).get("mode") == "idle":
            idle, cores = idle + v, cores + 1
    if not cores or free is None or not total:
        raise NotExporter("CPU·메모리 지표가 없습니다(exporter 주소인지, cpu·memory 수집이 켜져 있는지 확인)")
    return {"idle": idle, "cores": cores, "mem_free": free, "mem_total": total}


def is_windows(text: str) -> bool:
    """windows_exporter의 응답인가(지표 이름이 `windows_`로 시작하는 줄이 있다)."""
    return re.search(r"(?m)^windows_\w+", text) is not None


def parse_services(text: str) -> dict[str, float]:
    """`windows_service_state{name="ntds",state="running"} 1` → {소문자 서비스 이름: running 값}.

    exporter 판에 따라 서비스 이름 라벨이 `name` 또는 `service`다. `state="running"` 줄만 쓴다."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if not m or m["name"] != SERVICE_STATE:
            continue
        labels = dict(LABEL.findall(m["labels"] or ""))
        svc = labels.get("name") or labels.get("service")
        if not svc or labels.get("state") != "running":
            continue
        try:
            out[svc.lower()] = float(m["value"])
        except ValueError:
            continue
    return out


def service_results(name: str, wanted: list[str], text: str) -> list[CheckResult]:
    """서버 `name`의 서비스 점검. `wanted`는 설정한 서비스 이름들(AI 25 3.2절)."""
    def res(check_id: str, level: str, title: str, ok_title: str, detail: str, **kw) -> CheckResult:
        return CheckResult(check_id=check_id, source=SRC_SERVER, category="서버", asset=name, level=level, title=title, ok_title=ok_title,
                           detail=detail, **kw)

    if not is_windows(text):
        return [res(f"host:{name}:svcs", "중", f"서버 {name}은 Windows 지표가 아니라 서비스 상태를 볼 수 없습니다(설정 확인)",
                    f"서버 {name} 서비스 점검 설정", "PLANTCOLLECT_HOST_SERVICES는 windows_exporter 서버에만 쓸 수 있습니다")]
    states = parse_services(text)
    out: list[CheckResult] = []
    for svc in wanted:
        cid = f"host:{name}:svc:{svc}"
        if svc.lower() not in states:
            out.append(res(cid, "중", f"서버 {name} 서비스 {svc} 지표 없음(서비스 이름이나 exporter의 service 수집 항목 확인)",
                           f"서버 {name} 서비스 {svc}", "windows_service_state에 이 서비스가 없습니다"))
        elif states[svc.lower()] >= 1:
            out.append(res(cid, "정상", "", f"서버 {name} 서비스 {svc}", "실행 중"))
        else:
            out.append(res(cid, "상", f"서버 {name} 서비스 {svc} 멈춤(2회 연속)", f"서버 {name} 서비스 {svc}", "실행 중이 아닙니다",
                           failed=True, fail_threshold=2))
    return out


def cpu_pct(prev: dict | None, cur: dict) -> float | None:
    """지난번과 이번 사이의 평균 사용률. 계산할 수 없으면 없음."""
    if not prev or prev.get("cores") != cur["cores"]:
        return None
    sec, idle = cur["t"] - prev["t"], cur["idle"] - prev["idle"]
    if not GAP_SEC[0] <= sec <= GAP_SEC[1] or idle < 0:
        return None
    return round(min(100.0, max(0.0, 100 * (1 - idle / (sec * cur["cores"])))), 1)


def _fetch(client: httpx.Client, url: str) -> str:
    with client.stream("GET", url) as r:
        r.raise_for_status()
        body = b""
        for chunk in r.iter_bytes():
            body += chunk
            if len(body) > MAX_BYTES:
                raise NotExporter("응답이 너무 큽니다")
    return body.decode("utf-8", "replace")


def check_hosts(cfg: Config, prev: dict[str, Any], *, transport: httpx.BaseTransport | None = None,
                clock: Callable[[], float] = time.time) -> list[CheckResult]:
    """`prev`는 서버마다 지난번 값이다(상태 파일에 남는다). 이 함수가 이번 값으로 바꾼다."""
    out: list[CheckResult] = []
    for gone in set(prev) - {n for n, _ in cfg.hosts}:
        del prev[gone]
    with httpx.Client(transport=transport, timeout=TIMEOUT) as c:
        for name, url in cfg.hosts:
            def add(kind: str, level: str, title: str, ok_title: str, detail: str, **kw) -> None:
                out.append(CheckResult(check_id=f"host:{name}:{kind}", source=SRC_SERVER, category="서버", asset=name, level=level,
                                       title=title, ok_title=ok_title, detail=detail, **kw))

            why = ""
            try:
                text = _fetch(c, url)
                cur = {**parse(text), "t": clock()}
            except httpx.HTTPStatusError as e:
                why = f"HTTP {e.response.status_code}"
            except httpx.HTTPError as e:
                why = type(e).__name__
            except NotExporter as e:
                why = str(e)
            if why:
                add("up", "상", f"서버 {name} 응답 실패(2회 연속)", f"서버 {name} 응답", f"{no_scheme(url)} → {why}", failed=True, fail_threshold=2)
                continue  # CPU·메모리는 모르는 것이다. 지난 값은 시간이 지나면 허브가 "수집 안 됨"으로 본다
            old = prev.get(name)
            pct = cpu_pct(old, cur)
            high = (old or {}).get("high", 0) + 1 if pct is not None and pct >= CPU_HIGH else 0
            prev[name] = {"t": cur["t"], "idle": cur["idle"], "cores": cur["cores"], "high": high}

            add("up", "정상", "", f"서버 {name} 응답", url)
            if pct is not None:
                add("cpu", "중" if high >= CPU_TIMES else "정상", f"서버 {name} CPU {CPU_HIGH:.0f}% 이상 {CPU_TIMES}회 연속", f"서버 {name} CPU",
                    f"최근 평균 {pct}% ({cur['cores']}코어)", metrics={"cpu_pct": pct, "cores": cur["cores"]})
            free = round(cur["mem_free"] / cur["mem_total"] * 100, 1)
            level = "상" if free < 5 else "중" if free < 10 else "정상"
            add("mem", level, f"서버 {name} 사용 가능 메모리 {free}% ({'5% 미만' if level == '상' else '10% 미만'})", f"서버 {name} 메모리",
                f"사용 가능 메모리 {cur['mem_free'] / GB:.1f}GB / 전체 {cur['mem_total'] / GB:.1f}GB",
                metrics={"mem_pct": round(100 - free, 1), "free_gb": round(cur["mem_free"] / GB, 1), "total_gb": round(cur["mem_total"] / GB, 1)})
            if cfg.host_services.get(name):
                out += service_results(name, cfg.host_services[name], text)
    return out
