"""모니터링 화면의 "시스템 구성" 탭 자료(AI 30). 점검을 구성 그림의 상자에 잇고, 상자마다 상태를 센다.

- 감지는 운영 수집기가 한다. 여기서는 수집기가 잰 점검을 그림의 자리에 옮길 뿐이다.
- 점검이 이어지지 않은 상자는 `nodes`에 넣지 않는다. 화면이 "점검 없음"으로 그린다(모르는 것을 정상이라고 하지 않는다).
- 그림에 자리가 없는 점검(방화벽 반복 차단, DLP, 작업 볼륨 등)은 `loose`에 둔다. 버리지 않는다.
"""

from __future__ import annotations

import re

from .monitor import HIGH, OK, RANK, STALE
from .path import ROWS, WHERE

N_OK, N_WARN, N_BAD, N_STALE = "정상", "주의", "이상", "수집 끊김"
SYSTEMS = ("erp", "pms", "mes", "gw")
AIHUB = ("hub", "incident", "ops-morning", "helpdesk")
CERTS = {"mx": "mx", "remote": "remote", "partner": "partner"}


def _name(asset) -> str:
    return re.sub(r"\(.*\)$", "", str(asset or "")).strip()


def _host(name: str) -> str | None:
    """그림의 서버 이름(`app`, `db` …)이면 그 상자, 아니면 없음."""
    return WHERE.get(name)


def place(c: dict, down: frozenset[str] = frozenset()) -> str | None:
    """점검 하나가 놓일 상자. 자리가 없으면 None.
    `down`은 정상이 아닌(오래됨 포함) 업무 시스템 이름이다. `svc:<x>-db`는 그 시스템의 웹을 거쳐 DB를 묻는다.
    그래서 `<x>`가 멈춘 동안의 `svc:<x>-db` 실패는 DB가 아니라 `<x>` 상자의 일로 본다."""
    cid = c["check_id"]
    head, _, rest = cid.partition(":")
    if head == "svc":
        if rest in SYSTEMS:
            return rest
        if rest.endswith("-db"):
            sys = rest[:-3]
            return sys if sys in down else "db"
        if rest in AIHUB:
            return "aihub"
        return "relay" if rest == "mail-relay" else None
    if head == "sql":
        return "db"
    if head == "mail":
        return "relay"
    if head == "mailauth":
        return "relay" if rest == "own" else "mx"
    if head == "remote":
        return "remote"
    if head == "cert":
        return CERTS.get(rest.split(":")[0])
    if head == "disk":
        return _host(rest)
    if head == "fw":
        return _host(_name(c.get("asset"))) if rest in ("scan-in", "scan-out") else None
    if head == "backup":
        return "backupsrv"
    if head == "host":
        return _host(rest.split(":")[0])
    return None


def box_level(checks: list[dict]) -> tuple[str, str]:
    """(상자 상태, 그 아래 작은 글). 점검이 하나 이상이어야 한다.
    오래된(`stale`) 점검은 상·중이면 그대로 두고, 정상·하는 새 점검이 있으면 빼며, 모두 오래됐으면 "수집 끊김"이다."""
    shown = [(c, STALE if c["stale"] and RANK[c["level"]] < RANK[STALE] else c["level"]) for c in checks]
    live = [(c, s) for c, s in shown if s != STALE]
    if not live:
        return N_STALE, "수집 끊김"
    c, s = max(live, key=lambda x: RANK[x[1]])
    if s == HIGH:
        return N_BAD, c["title"]
    if s != OK:
        return N_WARN, c["title"]
    return N_OK, f"점검 {len(live)}개 정상"


def build_map(checks: list[dict], every_sec: int | None) -> dict:
    """`{rows, nodes[{id, level, note, checks[]}], loose[], checks[], every_sec}`. `checks`는 위 점검 모두의 내용이다."""
    by: dict[str, list[dict]] = {}
    loose: list[str] = []
    down = frozenset(c["check_id"][4:] for c in checks if c["check_id"][4:] in SYSTEMS and c["check_id"].startswith("svc:") and (c["level"] != OK or c["stale"]))
    for c in checks:
        nid = place(c, down)
        (by.setdefault(nid, []).append(c) if nid else loose.append(c["check_id"]))
    nodes = []
    for _, row in ROWS:
        for nid, _, _ in row:
            if cs := by.get(nid):
                level, note = box_level(cs)
                nodes.append({"id": nid, "level": level, "note": note, "checks": [c["check_id"] for c in cs]})
    rows = [{"name": n, "nodes": [{"id": i, "name": t, "hosts": list(h)} for i, t, h in nodes_]} for n, nodes_ in ROWS]
    return {"rows": rows, "nodes": nodes, "loose": loose, "checks": checks, "every_sec": every_sec}
