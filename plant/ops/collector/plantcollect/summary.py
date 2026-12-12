"""매일 07:00 요약(AI 02 4.4절). 변화가 없는 날에도 아침 점검에 숫자가 있게 한다.

요약은 출처마다 한 건이다: `서버점검`(서비스·디스크·SQL Server의 지금 상태)과 `메일중계`(지난 요약 이후의 보냄·지연·반송 합계).
심각도는 `정보`이고 출처 사건 ID는 `summary|날짜`라 다시 보내도 허브가 건너뛴다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .model import SRC_MAIL, SRC_SERVER, iso
from .state import State


def _db_part(name: str, m: dict) -> str:
    used = "-" if m.get("log_used_pct") is None else f"{float(m['log_used_pct']):.0f}%"
    full = "없음" if m.get("last_full_min_ago") is None else f"{m['last_full_min_ago']}분 전"
    return f"{name} {used}({full})"


def build(state: State, at: datetime) -> list[dict[str, Any]]:
    day = at.date().isoformat()
    server = {k: v for k, v in state.latest.items() if v["source"] == SRC_SERVER}
    levels = {"상": 0, "중": 0, "하": 0}
    bad = []
    for k, v in sorted(server.items()):
        if v["level"] in levels:
            levels[v["level"]] += 1
            bad.append(f"[{v['level']}] {v['title']}")
    svc = [v for k, v in server.items() if k.startswith("svc:")]
    up = sum(1 for v in svc if v["level"] == "정상")
    disks = {v["asset"]: v["metrics"].get("free_pct") for k, v in server.items() if k.startswith("disk:")}
    dbs: dict[str, dict] = {}
    for k, v in server.items():
        if k.startswith("sql:") and v["metrics"].get("recovery"):
            m = v["metrics"]
            dbs[v["asset"]] = {x: m.get(x) for x in ("last_full_min_ago", "last_log_min_ago", "log_used_pct", "data_mb", "log_mb")}
    total = sum(levels.values())
    lines = [f"서비스 {up}/{len(svc)} 정상. 이상 {total}건." + (" " + " / ".join(bad) if bad else ""),
             "디스크 여유: " + (", ".join(f"{a} {p}%" for a, p in disks.items()) or "점검 없음")]
    if dbs:  # 아침 점검 본문에 숫자가 보이게 한 줄(02 7.2절 "디스크·로그 사용률"). 같은 값이 metrics에도 있다
        lines.append("DB 로그 사용률(마지막 전체 백업): " + ", ".join(_db_part(a, m) for a, m in sorted(dbs.items())))
    out = [{
        "source": SRC_SERVER, "source_event_id": f"summary|{day}", "severity": "정보", "category": "요약",
        "title": f"서버 점검 요약 {day}", "detail": "\n".join(lines), "asset": None, "occurred_at": iso(at),
        "metrics": {"services_up": up, "services_total": len(svc), "abnormal": total, "levels": levels,
                    "disk_free_pct": disks, "databases": dbs}, "sample": False}]
    acc = state.data["mail_acc"]
    queue = (state.latest.get("mail:queue") or {}).get("metrics", {}).get("queue")
    if acc.get("since"):
        att = acc["sent"] + acc["bounced"]
        out.append({
            "source": SRC_MAIL, "source_event_id": f"summary|{day}", "severity": "정보", "category": "요약",
            "title": f"메일 중계 요약 {day}",
            "detail": f"{acc['since']} 이후 보냄 {acc['sent']}, 지연 {acc['deferred']}, 반송 {acc['bounced']}" +
                      (f", 큐 {queue}건" if queue is not None else ""),
            "asset": "mail-relay", "occurred_at": iso(at),
            "metrics": {"sent": acc["sent"], "deferred": acc["deferred"], "bounced": acc["bounced"], "queue": queue,
                        "bounce_rate_pct": round(acc["bounced"] / att * 100, 1) if att else 0.0, "since": acc["since"]},
            "sample": False})
    return out
