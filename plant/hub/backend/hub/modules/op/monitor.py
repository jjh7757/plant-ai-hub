"""모니터링 화면(H14)의 자료. `GET /api/v1/op/monitor` 하나로 준다(AI 02 4.6절).

- **상태판**: 수집기의 지금 상태(IF-AI-24)를 구역으로 묶는다. 백업은 IF-AI-21의 마지막 결과로 판정한다.
- **모르는 것을 정상이라고 하지 않는다**: 점검을 두 번 거르거나 수집기 소식이 끊기면 그 점검은 "수집 안 됨"이고 구역도 초록이 아니다.
  상·중이었던 것은 소식이 끊겨도 상·중으로 둔다(마지막으로 안 이상을 가리지 않는다).
- **시간대별 상태와 그래프**: 점검 이력(`op_check_log`, 14일). 점검이 없던 때는 정상도 0도 아니라 빈칸이다.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name
from plant_common.settings import env_int

from ..tl.route import is_suspect
from .drill import real
from .models import OpAlert, OpBackupRun, OpCheck, OpCheckLog, OpCheckReport

OK, LOW, MID, HIGH, STALE, NONE = "정상", "하", "중", "상", "수집 안 됨", "점검 없음"
RANK = {OK: 0, LOW: 1, STALE: 2, MID: 3, HIGH: 4}
SLACK_SEC = 300  # 점검 주기 두 번에 더하는 여유(보고 주기)
SILENT_MIN = 15  # 보고(5분마다)가 이만큼 없으면 수집기 소식이 끊긴 것이다
# 아침 점검 에이전트의 rules.toml [backup]과 같은 값이다. 한쪽을 바꾸면 같이 바꾼다
BACKUP_TARGETS = ("erp", "pms", "mes", "gw", "hub")
FULL_WITHIN_HOURS = 24
RESTORE_TEST_MAX_DAYS = 7
SYSTEM_LABELS = {"erp": "ERP", "pms": "PMS", "mes": "MES", "gw": "그룹웨어", "hub": "AI 허브", "mail-relay": "메일 SMTP"}


def _iso(v: datetime | None) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def _json(raw: str | None) -> dict:
    try:
        v = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _num(v) -> float | int | None:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ---------------------------------------------------------------- 상태판
# (키, 이름, 그 구역의 점검 ID인가)
AREAS = (
    ("services", "서비스", lambda c: c.startswith("svc:")),
    ("host", "서버", lambda c: c.startswith("host:")),
    ("disk", "디스크", lambda c: c.startswith("disk:")),
    ("db", "데이터베이스", lambda c: c.startswith("sql:")),
    ("mail", "메일 중계", lambda c: c.startswith("mail:")),
    ("firewall", "방화벽", lambda c: c.startswith("fw:")),
    ("mailauth", "메일 인증", lambda c: c.startswith("mailauth:")),
    ("remote", "원격 접속", lambda c: c.startswith("remote:")),
)


def check_json(c: OpCheck, now: datetime, silent: bool) -> dict:
    stale = silent or (now - c.checked_at).total_seconds() > 2 * c.every_sec + SLACK_SEC
    return {"check_id": c.check_id, "source": code_name(c.source), "category": c.category, "asset": c.asset, "level": c.level,
            "title": c.title, "since": _iso(c.since), "checked_at": _iso(c.checked_at), "stale": stale, "metrics": _json(c.metrics),
            "suspect": is_suspect(c.title) or is_suspect(c.asset)}


def _shown(c: dict) -> str:
    """그 점검을 무엇으로 볼 것인가."""
    return STALE if c["stale"] and RANK[c["level"]] < RANK[STALE] else c["level"]


def _fact(key: str, checks: list[dict]) -> str:
    """구역 칸의 한 줄 숫자."""
    if key == "services":
        return f"{sum(1 for c in checks if c['level'] == OK and not c['stale'])}/{len(checks)} 응답"
    if key == "host":
        top = [max(v) for k in ("cpu_pct", "mem_pct") if (v := [x for c in checks if (x := _num(c["metrics"].get(k))) is not None])]
        return f"서버 {len({c['asset'] for c in checks})}대" + (f", CPU·메모리 최대 {max(top):.0f}%" if top else "")
    if key == "disk":
        free = [(v, c["asset"]) for c in checks if (v := _num(c["metrics"].get("free_pct"))) is not None]
        return f"가장 적은 여유 {min(free)[0]}% ({min(free)[1]})" if free else ""
    if key == "db":
        used = [v for c in checks if (v := _num(c["metrics"].get("log_used_pct"))) is not None]
        n = len({c["asset"] for c in checks if c["metrics"].get("recovery")})
        return f"DB {n}개" + (f", 로그 최대 {max(used):.0f}%" if used else "") if n else ""
    if key == "mail":
        q = next((v for c in checks if (v := _num(c["metrics"].get("queue"))) is not None), None)
        return f"보낼 메일 {q}통 대기" if q is not None else ""
    if key == "backup":
        full = [c for c in checks if c["check_id"].endswith(":full")]
        return f"24시간 안 전체 백업 {sum(1 for c in full if c['level'] == OK)}/{len(full)}"
    return ""


def _area(key: str, label: str, checks: list[dict]) -> dict:
    if not checks:
        return {"key": key, "label": label, "level": NONE, "fact": "", "stale": 0, "checks": []}
    level = max((_shown(c) for c in checks), key=RANK.__getitem__)
    order = sorted(checks, key=lambda c: (-RANK[_shown(c)], c["check_id"]))
    return {"key": key, "label": label, "level": level, "fact": _fact(key, checks), "stale": sum(c["stale"] for c in checks),
            "checks": order}


def is_silent(received_at: datetime, now: datetime) -> bool:
    """수집기 보고가 `SILENT_MIN`분 넘게 없으면 소식이 끊긴 것이다. 모니터링 화면과 허브 감시 작업(`OP.WATCH`)이 같이 쓴다."""
    return (now - received_at).total_seconds() >= SILENT_MIN * 60


def silent_accounts(reports: list, now: datetime) -> set[str]:
    """소식이 끊긴 수집기 계정."""
    return {r.account_id for r in reports if is_silent(r.received_at, now)}


def backup_checks(s: Session, now: datetime) -> list[dict]:
    """마지막 백업 결과에서 만든 점검 줄. 백업 보고가 한 번도 없으면 빈 목록(점검 없음).
    모니터링 화면과 허브 감시 작업(`OP.WATCH`)이 같이 쓴다(단계 `상`이 실패·기한 초과다)."""
    rows = list(s.scalars(select(OpBackupRun).where(OpBackupRun.ended_at >= now - timedelta(days=35))
                          .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(3000)))
    if not rows:
        return []
    last: dict[tuple[str, str], OpBackupRun] = {}
    full_ok: dict[str, datetime] = {}
    for r in rows:
        kind = code_name(r.kind)
        last.setdefault((r.target, kind), r)
        if kind == "전체" and code_name(r.result) == "성공":
            full_ok.setdefault(r.target, r.ended_at)
    out = []

    def add(cid: str, level: str, title: str, asset: str | None, at: datetime | None, since: datetime | None = None, **metrics):
        out.append({"check_id": cid, "source": "백업", "category": "백업", "asset": asset, "level": level, "title": title,
                    "since": _iso(since), "checked_at": _iso(at), "stale": False, "metrics": metrics, "suspect": False})

    for (target, kind), r in last.items():
        res = code_name(r.result)
        if kind != "복구시험" and res in ("실패", "경고"):
            add(f"backup:{target}:{kind}", HIGH if res == "실패" else MID, f"{SYSTEM_LABELS.get(target, target)} {kind} 백업 {res}",
                target, r.ended_at, r.ended_at)
    for t in BACKUP_TARGETS:
        at, name = full_ok.get(t), SYSTEM_LABELS[t]
        if at is None or now - at > timedelta(hours=FULL_WITHIN_HOURS):
            add(f"backup:{t}:full", HIGH, f"{name} 전체 백업 {FULL_WITHIN_HOURS}시간 초과", t, at,
                at + timedelta(hours=FULL_WITHIN_HOURS) if at else None)
        else:
            add(f"backup:{t}:full", OK, f"{name} 전체 백업", t, at)
    tests = [r for (_, kind), r in last.items() if kind == "복구시험"]
    rt = max(tests, key=lambda r: (r.ended_at, r.run_seq), default=None)
    if rt is None:
        add("backup:restore", MID, "복구 시험 미실시", None, None)
    elif code_name(rt.result) == "실패":
        add("backup:restore", HIGH, "마지막 복구 시험 실패", rt.target, rt.ended_at, rt.ended_at)
    elif now - rt.ended_at > timedelta(days=RESTORE_TEST_MAX_DAYS + 1):
        add("backup:restore", MID, f"복구 시험 {(now - rt.ended_at).days}일 경과", rt.target, rt.ended_at,
            rt.ended_at + timedelta(days=RESTORE_TEST_MAX_DAYS))
    else:
        add("backup:restore", OK, "복구 시험", rt.target, rt.ended_at)
    return out


# ---------------------------------------------------------------- 시간대별 상태와 그래프
RANGES = (3, 12, 24, 72, 168, 336)  # 화면이 고르는 기간(시간)
KEEP_DAYS = 14
POINTS = 240  # 그래프 하나에 그리는 점의 수. 길면 묶는다


def keep_days(s: Session) -> int:
    return max(1, env_int("OP_CHECK_LOG_DAYS", KEEP_DAYS, session=s))


def _spans(rows: list, end: int) -> list[tuple[int, int, str]]:
    """점검 하나의 (시작, 끝, 단계). 한 실행의 결과는 다음 실행까지, 길어도 두 주기 + 여유까지만 유효하다. 그 뒤는 모르는 때(빈칸)다."""
    out = []
    for i, r in enumerate(rows):
        until = min(r.t + 2 * r.every_sec + SLACK_SEC, rows[i + 1].t if i + 1 < len(rows) else end, end)
        if until > r.t:
            out.append((r.t, until, r.level))
    return out


def _merge(per_check: list[list[tuple[int, int, str]]]) -> list[list]:
    """여러 점검을 한 줄로: 그때의 가장 나쁜 단계. 이어진 같은 단계는 합친다."""
    cuts = sorted({t for spans in per_check for a, b, _ in spans for t in (a, b)})
    pos = [0] * len(per_check)
    out: list[list] = []
    for a, b in zip(cuts, cuts[1:]):
        level = None
        for k, spans in enumerate(per_check):
            while pos[k] < len(spans) and spans[pos[k]][1] <= a:
                pos[k] += 1
            if pos[k] < len(spans) and spans[pos[k]][0] <= a and (level is None or RANK[spans[pos[k]][2]] > RANK[level]):
                level = spans[pos[k]][2]
        if level is None:
            continue
        if out and out[-1][1] == a and out[-1][2] == level:
            out[-1][1] = b
        else:
            out.append([a, b, level])
    return out


def _points(rows: list, key: str, bucket: int, how) -> list[list]:
    """[시각(초), 값]. 값이 없는 때는 점을 만들지 않는다(0으로 채우지 않는다)."""
    got: dict[int, list] = {}
    for r in rows:
        v = _num(r.vals.get(key))
        if v is not None:
            got.setdefault(r.t // bucket * bucket, []).append(v)
    return [[t, round(how(v), 1)] for t, v in sorted(got.items())]


def _mean(v: list) -> float:
    return sum(v) / len(v)


# (키, 점검 머리, [(숫자, 이름)], 묶는 법). 이름이 없으면 대상마다 선 하나다
SERIES = (
    ("latency", "svc:", (("elapsed_ms", None),), _mean),
    ("cpu", "host:", (("cpu_pct", None),), _mean),
    ("memory", "host:", (("mem_pct", None),), max),
    ("disk", "disk:", (("free_pct", None),), min),
    ("db", "sql:", (("log_used_pct", None),), max),
    ("mail", "mail:bounce", (("sent", "발송"), ("bounced", "반송")), sum),
    ("firewall", "fw:repeat", (("blocked_inside", "사내"), ("blocked_outside", "외부")), sum),
    ("remote", "remote:fail", (("failed", "실패"),), sum),
)


def history(s: Session, hours: int, now: datetime, alive: datetime | None = None) -> dict:
    """`alive`: 수집기를 믿을 수 있는 마지막 때. 소식이 끊기면 그 뒤를 비운다."""
    start = now - timedelta(hours=hours)
    end = int((now - start).total_seconds())
    known = min(end, int((alive - start).total_seconds())) if alive else end
    by_check: dict[str, list] = {}
    for at, cid, asset, level, every, vals in s.execute(
            select(OpCheckLog.at, OpCheckLog.check_id, OpCheckLog.asset, OpCheckLog.level, OpCheckLog.every_sec, OpCheckLog.vals)
            .where(OpCheckLog.at > start, OpCheckLog.at <= now, real(OpCheckLog)).order_by(OpCheckLog.at, OpCheckLog.log_seq)):
        by_check.setdefault(cid, []).append(SimpleNamespace(t=int((at - start).total_seconds()), asset=asset, level=level, every_sec=every,
                                                           vals=_json(vals)))
    known_names = list(SYSTEM_LABELS)
    ordered = sorted(by_check, key=lambda c: (known_names.index(a) if (a := by_check[c][-1].asset) in known_names else 99, c))
    rows = []
    for key, label, mine in AREAS:
        ids = [c for c in ordered if mine(c)]
        if key == "services":  # 서비스는 하나씩 본다
            rows += [{"key": c, "area": key, "label": _name(by_check[c][-1].asset or c), "spans": _merge([_spans(by_check[c], known)])} for c in ids]
        elif ids:
            rows.append({"key": key, "area": key, "label": label, "spans": _merge([_spans(by_check[c], known) for c in ids])})
    charts = {}
    for key, head, names, how in SERIES:
        ids = [c for c in ordered if c.startswith(head)]
        every = max((by_check[c][-1].every_sec for c in ids), default=0)
        bucket = max(every, hours * 3600 // POINTS)
        lines = []
        for c in ids:
            for num, name in names:
                pts = _points(by_check[c], num, bucket, how)
                if pts:
                    lines.append({"name": name or _name(by_check[c][-1].asset or c), "points": pts})
        charts[key] = {"bucket_sec": bucket, "lines": lines}
    return {"start": _iso(start), "end_sec": end, "rows": rows, "charts": charts}


def _name(asset: str) -> str:
    return SYSTEM_LABELS.get(asset, asset)


# ---------------------------------------------------------------- 화면 하나
def monitor_data(s: Session, hours: int) -> dict:
    from .monitor_map import build_map  # monitor_map이 이 모듈을 쓰므로 늦게 가져온다
    from .monitor_security import security_data

    now = clock.now()
    reports = list(s.scalars(select(OpCheckReport)))
    got = max((r.received_at for r in reports), default=None)
    silent = int((now - got).total_seconds() // 60) if got else None
    lost = silent_accounts(reports, now)
    rows = list(s.scalars(select(OpCheck)))
    checks = [check_json(c, now, c.account_id in lost) for c in rows]
    areas = [_area(k, label, [c for c in checks if mine(c["check_id"])]) for k, label, mine in AREAS]
    backup = backup_checks(s, now)
    areas.append(_area("backup", "백업", backup))
    opened = [{**c, "area": a["label"]} for a in areas for c in a["checks"] if c["level"] != OK]
    opened.sort(key=lambda c: c["since"] or "")
    opened.sort(key=lambda c: -RANK[c["level"]])
    recent = [{"alert_seq": a.alert_seq, "severity": code_name(a.severity), "source": code_name(a.source), "title": a.title,
               "occurred_at": _iso(a.occurred_at), "sample": bool(a.sample), "recovered": _json(a.metrics).get("level") == OK,
               "suspect": is_suspect(a.title)}
              for a in s.scalars(select(OpAlert).where(or_(OpAlert.category != "요약", OpAlert.category.is_(None)),
                                                       OpAlert.occurred_at >= now - timedelta(hours=24), real(OpAlert))
                                 .order_by(OpAlert.occurred_at.desc(), OpAlert.alert_seq.desc()).limit(30))]
    return {"as_of": _iso(now),
            "collector": {"state": "보고 없음" if got is None else "끊김" if is_silent(got, now) else "정상", "received_at": _iso(got),
                          "silent_min": silent},
            "areas": areas, "open": opened, "recent": recent, "hours": hours, "history": history(s, hours, now, got + timedelta(minutes=SILENT_MIN) if got else None),
            "map": build_map(checks + backup, min((c.every_sec for c in rows), default=None)),
            "security": security_data(s, checks, now)}


