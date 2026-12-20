"""허브 감시(AI 22): 허브가 스스로 판정해 경보를 만든다. 예약 작업 `OP.WATCH`(5분마다)가 부른다.

세 가지를 본다. 수집기가 보고를 보내는지, 허브 예약 작업이 제때 도는지, 백업이 있고 성공했는지.
수집기 침묵과 백업 판정은 모니터링 화면과 같은 함수를 쓴다(`monitor.is_silent`·`monitor.backup_checks`).

- **상태가 바뀔 때만** 경보를 만든다. 정상 → 이상이면 심각도 `상` 한 건, 이상 → 정상이면 `정보`(복구) 한 건이다.
  직전 상태는 같은 점검 ID의 가장 나중 경보(`metrics.level`)에서 읽는다. 새 표는 없다.
- 점검 ID는 `hub:`로 시작한다(`hub:collector:<계정>`·`hub:job:<작업명>`·`hub:backup:<대상>:<종류>`). 출처 사건 ID는 수집기와 같은 `점검ID|단계|시각`이다.
- `상` 경보라서 `OP.ALERT.NOTIFY`가 IT-OPS에게 화면 알림과 메일을 바로 보낸다(수집기 경보와 같은 길).
  **조사 건은 열지 않는다**(`investigate._pending`이 `hub:` 출처를 뺀다). 규칙과 사람으로 충분한 칸이고 이 경보를 위한 조사 지침이 없다.
- 한계: 허브 전체나 작업 실행기(worker)가 멈추면 이 작업도 같이 멈추므로 잡지 못한다. 허브 바깥에서 허브를 지켜보는 것은 이 작업의 일이 아니다.
  수집기나 백업 보고가 한 번도 온 적 없으면 비교할 기준이 없어 아무것도 만들지 않는다(모니터링 화면은 "보고 없음"·"점검 없음"으로 보인다).
- 임계값과 켜고 끄기는 `hub.toml`의 `[op.watch]`다(파일로만 바꾼다). 수집기 침묵 기준 `SILENT_MIN`(15분)은 화면과 같아야 하므로 설정으로 두지 않는다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ..sy.models import SyJob, SyJobRun
from .models import OpAlert, OpCheckReport
from .monitor import HIGH, OK, SILENT_MIN, SYSTEM_LABELS, backup_checks, silent_accounts

PREFIX = "hub:"
CATEGORY = "허브 감시"
SOURCE = "기타"
JOB_TASK = "OP.WATCH"
GOOD = ("성공", "경고")  # 정상으로 센 작업 실행 결과(실패는 정상 실행이 아니다)
PERIOD_MIN = {"매일": 24 * 60, "매주": 7 * 24 * 60, "매월": 31 * 24 * 60}  # 간격 작업은 interval_min
DEFAULTS: dict[str, Any] = {"enabled": True, "collector": True, "jobs": True, "backups": True, "job_late_factor": 3, "job_grace_min": 5}


class WatchConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [op.watch] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class WatchConfig:
    enabled: bool = True
    collector: bool = True
    jobs: bool = True
    backups: bool = True
    job_late_factor: float = 3
    job_grace_min: int = 5


def parse(raw: Any) -> WatchConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise WatchConfigError("[op.watch]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise WatchConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    for k in ("enabled", "collector", "jobs", "backups"):
        if not isinstance(r[k], bool):
            raise WatchConfigError(f"{k}는 true 또는 false입니다.")
    f, g = r["job_late_factor"], r["job_grace_min"]
    if isinstance(f, bool) or not isinstance(f, (int, float)) or not 1.5 <= f <= 20:
        raise WatchConfigError("job_late_factor는 1.5~20 사이의 수입니다(주기의 몇 배를 넘으면 늦은 것으로 볼지).")
    if isinstance(g, bool) or not isinstance(g, int) or not 0 <= g <= 120:
        raise WatchConfigError("job_grace_min은 0~120 사이의 정수(분)입니다.")
    return WatchConfig(r["enabled"], r["collector"], r["jobs"], r["backups"], float(f), g)


def from_settings(settings: Any) -> WatchConfig:
    op = (getattr(settings, "toml", None) or {}).get("op")
    return parse(op.get("watch") if isinstance(op, dict) else None)


_override: WatchConfig | None = None


def set_override(c: WatchConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> WatchConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_op_watch_config", None)
    if isinstance(cached, WatchConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._op_watch_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> WatchConfig:
    """허브가 뜰 때 `[op.watch]`를 검사한다. 규칙에 맞지 않으면 `WatchConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._op_watch_config = c
    except AttributeError:
        pass
    return c


# ---------------------------------------------------------------- 판정
@dataclass
class Finding:
    check_id: str  # `hub:...`
    bad: bool
    title: str  # 이상일 때의 제목
    ok_title: str | None  # 복구 제목. None이면 지난 경보 제목에 (복구)를 붙인다
    detail: str
    asset: str | None = None
    metrics: dict | None = None


def _hhmm(v: datetime | None) -> str:
    return v.strftime("%m-%d %H:%M") if v else "없음"


def collector_findings(s: Session, now: datetime) -> list[Finding]:
    reports = list(s.scalars(select(OpCheckReport)))
    lost = silent_accounts(reports, now)
    out = []
    for r in reports:
        mins = int((now - r.received_at).total_seconds() // 60)
        out.append(Finding(
            f"{PREFIX}collector:{r.account_id}", r.account_id in lost,
            f"운영 수집기({r.account_id}) 보고가 {mins}분째 없습니다",
            f"운영 수집기({r.account_id}) 보고가 다시 오고 있습니다 (복구)",
            f"마지막 보고는 {_hhmm(r.received_at)}입니다. 수집기는 5분마다 보고하며 {SILENT_MIN}분 넘게 없으면 소식이 끊긴 것으로 봅니다. "
            "그동안 서버·서비스 점검 결과를 모릅니다. 수집기와 수집기에서 허브로 오는 길을 확인해 주십시오.",
            asset=r.account_id, metrics={"silent_min": mins, "received_at": r.received_at.isoformat(timespec="seconds")}))
    return out


def _period(j: SyJob) -> int | None:
    kind = code_name(j.job_kind)
    if kind == "간격":
        return max(int(j.interval_min or 1), 1)
    return PERIOD_MIN.get(kind)


def job_findings(s: Session, now: datetime, c: WatchConfig) -> list[Finding]:
    """사용 중인 예약 작업 가운데 마지막으로 정상 실행된 때가 주기의 `job_late_factor`배(+여유)보다 오래된 것.
    한 번도 돈 적 없으면 만든 때부터 센다. 지금 도는 중(잠금이 살아 있음)이면 보지 않는다."""
    last = dict(s.execute(select(SyJobRun.job_seq, func.max(SyJobRun.ended_at))
                          .where(SyJobRun.hub_result.in_(GOOD), SyJobRun.ended_at.is_not(None)).group_by(SyJobRun.job_seq)).all())
    out = []
    for j in s.scalars(select(SyJob).where(SyJob.use_yn.is_(True), SyJob.task_name != JOB_TASK)):
        per = _period(j)
        ref = last.get(j.job_seq) or j.created_at
        if per is None or ref is None:
            continue
        running = j.locked_until is not None and j.locked_until > now
        late = not running and now - ref > timedelta(minutes=per * c.job_late_factor + c.job_grace_min)
        hours = int((now - ref).total_seconds() // 3600)
        out.append(Finding(
            f"{PREFIX}job:{j.task_name}", late,
            f"허브 예약 작업 {j.job_name}({j.task_name})이 제때 돌지 않았습니다",
            f"허브 예약 작업 {j.job_name}({j.task_name})이 다시 돌고 있습니다 (복구)",
            f"마지막 정상 실행은 {_hhmm(last.get(j.job_seq)) if j.job_seq in last else '없음(만든 때부터 셈)'}입니다. 주기는 {per}분이고 "
            f"{c.job_late_factor:g}배를 넘겼습니다. 작업 실행기(worker)가 도는지, 작업 실행 기록에서 실패 까닭을 확인해 주십시오.",
            asset=j.task_name, metrics={"period_min": per, "late_hours": hours}))
    return out


def backup_findings(s: Session, now: datetime) -> list[Finding]:
    """모니터링 화면과 같은 백업 판정(`monitor.backup_checks`)에서 단계 `상`(실패·기한 초과)인 줄."""
    out = []
    for c in backup_checks(s, now):
        if c["check_id"] == "backup:restore" and c["level"] != HIGH:
            continue  # 복구 시험이 오래된 것(중)은 경보로 만들지 않는다. 실패(상)만 본다
        asset = c["asset"]
        out.append(Finding(f"{PREFIX}{c['check_id']}", c["level"] == HIGH, c["title"], None,
                           (f"{SYSTEM_LABELS.get(asset, asset)}: " if asset else "") + c["title"]
                           + f". 마지막 기록은 {c['checked_at'] or '없음'}입니다. 백업 서버와 백업 작업을 확인해 주십시오.",
                           asset=asset, metrics={"backup_level": c["level"]}))
    return out


# ---------------------------------------------------------------- 상태 읽기·경보 만들기
def last_levels(s: Session) -> dict[str, tuple[str, str | None]]:
    """점검 ID → (가장 나중 경보의 단계, 그 제목). 허브 감시가 만든 경보만."""
    out: dict[str, tuple[str, str | None]] = {}
    for sid, metrics, title in s.execute(select(OpAlert.source_event_id, OpAlert.metrics, OpAlert.title)
                                         .where(OpAlert.source_event_id.startswith(PREFIX, autoescape=True), OpAlert.category == CATEGORY)
                                         .order_by(OpAlert.alert_seq)):
        try:
            level = json.loads(metrics or "{}").get("level") or OK
        except ValueError:
            level = OK
        out[sid.rsplit("|", 2)[0]] = (level, title)
    return out


def _add(s: Session, f: Finding, bad: bool, prev_title: str | None, now: datetime) -> None:
    level = HIGH if bad else OK
    title = f.title if bad else (f.ok_title or f"{prev_title or f.title} (복구)")
    sid = f"{f.check_id}|{level}|{int(now.timestamp())}"[:100]
    s.add(OpAlert(source=code("1041", SOURCE, session=s), source_event_id=sid, severity=code("1040", HIGH if bad else "정보", session=s),
                  category=CATEGORY, title=title[:300], detail=(f.detail if bad else "이상이 풀렸습니다.")[:4000], asset=f.asset, occurred_at=now,
                  metrics=json.dumps({**(f.metrics or {}), "level": level, "previous_level": OK if bad else HIGH}, ensure_ascii=False),
                  grade=2, sample=False, account_id=None, received_at=now))


def run(s: Session, now: datetime | None = None, c: WatchConfig | None = None) -> dict:
    """한 번 본다. {checked, opened, recovered, skipped}. 경보는 상태가 바뀐 점검에만 만든다."""
    c = c or current()
    now = now or clock.now()
    if not c.enabled:
        return {"checked": 0, "opened": 0, "recovered": 0, "skipped": True}
    found: list[Finding] = []
    if c.collector:
        found += collector_findings(s, now)
    if c.jobs:
        found += job_findings(s, now, c)
    if c.backups:
        found += backup_findings(s, now)
    prior = last_levels(s)
    opened = recovered = 0
    seen = set()
    for f in found:
        seen.add(f.check_id)
        before = prior.get(f.check_id, (OK, None))
        was_bad = before[0] == HIGH
        if f.bad and not was_bad:
            _add(s, f, True, before[1], now)
            opened += 1
        elif not f.bad and was_bad:
            _add(s, f, False, before[1], now)
            recovered += 1
    # 이상으로 남아 있는데 이번에 그 점검이 아예 없는 것(백업 줄이 사라짐, 수집기 계정 정리 등)은 이상이 풀린 것으로 본다.
    # 단, 꺼 둔 영역의 점검은 건드리지 않는다.
    on = {"collector": c.collector, "job": c.jobs, "backup": c.backups}
    for cid, (level, title) in prior.items():
        area = cid.split(":", 2)[1] if cid.count(":") >= 2 else ""
        if level == HIGH and cid not in seen and on.get(area):
            _add(s, Finding(cid, False, title or cid, None, "", asset=None), False, title, now)
            recovered += 1
    s.flush()
    return {"checked": len(found), "opened": opened, "recovered": recovered, "skipped": False}
