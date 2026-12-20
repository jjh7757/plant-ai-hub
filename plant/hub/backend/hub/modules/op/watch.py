"""허브 감시(AI 22): 허브가 스스로 판정해 경보를 만든다. 예약 작업 `OP.WATCH`(5분마다)가 부른다.

네 가지를 본다. 수집기가 보고를 보내는지, 허브 예약 작업이 제때 도는지, 백업이 있고 성공했는지,
지정한 외부 업체 계정이 승인된 작업 없이 원격 접속했는지(AI 23 3절, 설정에서 계정을 적었을 때만).
여기에 지정한 서버의 설정 파일이 승인 없이 바뀌었는지(AI 24 1절, 서버를 적었을 때만)와 SQL Server에 있는데 백업 대상이 아닌 DB(AI 24 2절)를 더한다.
수집기 침묵과 백업 판정은 모니터링 화면과 같은 함수를 쓴다(`monitor.is_silent`·`monitor.backup_checks`).

- **상태가 바뀔 때만** 경보를 만든다. 정상 → 이상이면 심각도 `상` 한 건, 이상 → 정상이면 `정보`(복구) 한 건이다.
  직전 상태는 같은 점검 ID의 가장 나중 경보(`metrics.level`)에서 읽는다. 새 표는 없다.
- 점검 ID는 `hub:`로 시작한다(`hub:collector:<계정>`·`hub:job:<작업명>`·`hub:backup:<대상>:<종류>`). 출처 사건 ID는 수집기와 같은 `점검ID|단계|시각`이다.
- `상` 경보라서 `OP.ALERT.NOTIFY`가 IT-OPS에게 화면 알림과 메일을 바로 보낸다(수집기 경보와 같은 길).
  **조사 건은 열지 않는다**(`investigate._pending`이 `hub:` 출처를 뺀다). 규칙과 사람으로 충분한 칸이고 이 경보를 위한 조사 지침이 없다.
- 한계: 허브 전체나 작업 실행기(worker)가 멈추면 이 작업도 같이 멈추므로 잡지 못한다. 허브 바깥에서 허브를 지켜보는 것은 이 작업의 일이 아니다.
  수집기나 백업 보고가 한 번도 온 적 없으면 비교할 기준이 없어 아무것도 만들지 않는다(모니터링 화면은 "보고 없음"·"점검 없음"으로 보인다).
- 원격 접속(`remote`)은 사건형이다. 로그인 한 줄당 경보 한 건이고(출처 사건 ID `hub:remote:<계정>|상|<초>`), 복구는 없다. 직전 상태와 비교하지 않는다.
- 설정 변경(`change`)도 사건형이다. (서버, 파일, 기록 시각) 하나가 경보 한 건이고(출처 사건 ID `hub:change:<서버>/<파일>|상|<초>`), 복구는 없다.
  경보에 바뀐 줄 내용은 싣지 않는다(수집기가 가린 줄이라도 경보 메일로 퍼뜨리지 않는다).
- 백업 대상 누락(`backup-scope`)은 상태형이다. 점검 ID `hub:backup-scope:<DB>`가 `중`으로 바뀔 때 한 건, 풀리면 `정보` 한 건이다(`중` 경보는 IT-OPS 즉시 메일 없이 화면과 아침 점검에서 본다).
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
from . import works
from .models import OpAction, OpAlert, OpCheck, OpCheckReport, OpRecord
from .monitor import BACKUP_TARGETS, HIGH, MID, OK, SILENT_MIN, SYSTEM_LABELS, backup_checks, silent_accounts

PREFIX = "hub:"
CATEGORY = "허브 감시"
SOURCE = "기타"
JOB_TASK = "OP.WATCH"
GOOD = ("성공", "경고")  # 정상으로 센 작업 실행 결과(실패는 정상 실행이 아니다)
PERIOD_MIN = {"매일": 24 * 60, "매주": 7 * 24 * 60, "매월": 31 * 24 * 60}  # 간격 작업은 interval_min
DEFAULTS: dict[str, Any] = {"enabled": True, "collector": True, "jobs": True, "backups": True, "job_late_factor": 3, "job_grace_min": 5,
                         "remote_accounts": [], "remote_gateway": "remote", "remote_lookback_min": 60,
                         "change_hosts": [], "change_lookback_min": 60, "change_action_grace_min": 10, "backup_scope": True, "backup_ignore_dbs": []}
REMOTE_MAX = 20  # 한 번에 만드는 원격 접속 경보 수
REMOTE_ACCOUNT_MAX = 60  # 출처 사건 ID(100자) 안에 들어가도록
CHANGE_MAX = 20  # 한 번에 만드는 설정 변경 경보 수
CHANGE_ACTIONS = ("추가", "삭제", "수정")  # 컨테이너 시작·중지는 보지 않는다
APPROVED_KINDS = ("설정복구", "서비스재시작")  # 허브가 승인해 실행하는 조치 가운데 설정 파일을 바꿀 수 있는 것
SCOPE_SEEN_HOURS = 24  # 이 시간 안에 점검이 보인 DB만 센다
SCOPE_NAME_MAX = 60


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
    remote_accounts: tuple[str, ...] = ()  # 외부 업체 계정. 비어 있으면 원격 접속 판정은 돌지 않는다
    remote_gateway: str = "remote"
    remote_lookback_min: int = 60
    change_hosts: tuple[str, ...] = ()  # 설정 변경을 볼 서버. 비어 있으면 설정 변경 판정은 돌지 않는다
    change_lookback_min: int = 60
    change_action_grace_min: int = 10
    backup_scope: bool = True
    backup_ignore_dbs: tuple[str, ...] = ()  # 일부러 백업하지 않는 DB


def parse(raw: Any) -> WatchConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise WatchConfigError("[op.watch]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise WatchConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    for k in ("enabled", "collector", "jobs", "backups", "backup_scope"):
        if not isinstance(r[k], bool):
            raise WatchConfigError(f"{k}는 true 또는 false입니다.")
    f, g = r["job_late_factor"], r["job_grace_min"]
    if isinstance(f, bool) or not isinstance(f, (int, float)) or not 1.5 <= f <= 20:
        raise WatchConfigError("job_late_factor는 1.5~20 사이의 수입니다(주기의 몇 배를 넘으면 늦은 것으로 볼지).")
    if isinstance(g, bool) or not isinstance(g, int) or not 0 <= g <= 120:
        raise WatchConfigError("job_grace_min은 0~120 사이의 정수(분)입니다.")
    acc, gw, look = r["remote_accounts"], r["remote_gateway"], r["remote_lookback_min"]
    if (not isinstance(acc, list) or not all(isinstance(a, str) and a.strip() and len(a) <= REMOTE_ACCOUNT_MAX and "|" not in a for a in acc)
            or len({a.lower() for a in acc}) != len(acc)):
        raise WatchConfigError(f"remote_accounts는 겹치지 않는 계정 이름(글, {REMOTE_ACCOUNT_MAX}자 이내, | 없음)의 목록입니다. 비워 두면 판정은 돌지 않습니다.")
    if not isinstance(gw, str) or not gw.strip() or len(gw) > 100:
        raise WatchConfigError("remote_gateway는 게이트웨이 이름(기록의 host)입니다.")
    if isinstance(look, bool) or not isinstance(look, int) or not 5 <= look <= 1440:
        raise WatchConfigError("remote_lookback_min은 5~1440 사이의 정수(분)입니다.")
    ch, clook, grace = r["change_hosts"], r["change_lookback_min"], r["change_action_grace_min"]
    if (not isinstance(ch, list) or not all(isinstance(a, str) and a.strip() and len(a) <= REMOTE_ACCOUNT_MAX and not set("|/:") & set(a) for a in ch)
            or len({a.lower() for a in ch}) != len(ch)):
        raise WatchConfigError(f"change_hosts는 겹치지 않는 서버 이름(글, {REMOTE_ACCOUNT_MAX}자 이내, | / : 없음)의 목록입니다. 비워 두면 판정은 돌지 않습니다.")
    if isinstance(clook, bool) or not isinstance(clook, int) or not 5 <= clook <= 1440:
        raise WatchConfigError("change_lookback_min은 5~1440 사이의 정수(분)입니다.")
    if isinstance(grace, bool) or not isinstance(grace, int) or not 0 <= grace <= 120:
        raise WatchConfigError("change_action_grace_min은 0~120 사이의 정수(분)입니다.")
    ign = r["backup_ignore_dbs"]
    if (not isinstance(ign, list) or not all(isinstance(a, str) and a.strip() and len(a) <= SCOPE_NAME_MAX and ":" not in a and "|" not in a for a in ign)
            or len({a.lower() for a in ign}) != len(ign)):
        raise WatchConfigError(f"backup_ignore_dbs는 겹치지 않는 DB 이름(글, {SCOPE_NAME_MAX}자 이내, | : 없음)의 목록입니다. 비워 두면 백업 대상 밖의 DB는 모두 경보입니다.")
    return WatchConfig(r["enabled"], r["collector"], r["jobs"], r["backups"], float(f), g, tuple(acc), gw.strip(), look,
                       tuple(a.strip() for a in ch), clook, grace, r["backup_scope"], tuple(a.strip() for a in ign))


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
    level: str = HIGH  # 이상일 때의 단계. 대부분 상이고 백업 대상 누락만 중이다
    user_ref: str | None = None  # 경보의 사용자 칸(퇴직자 계정 대조는 사번. 이름은 싣지 않는다)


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


def remote_new(s: Session, now: datetime, c: WatchConfig) -> list[OpRecord]:
    """지난 `remote_lookback_min`분의 게이트웨이 로그인 성공 가운데, 지정한 계정이고 승인된 작업이 덮지 않으며 아직 경보로 만들지 않은 것.
    기록의 계정(`user_ref`)은 허브가 가명으로 바꾸지 않고 수집기가 보낸 원래 계정으로 저장한다(가명은 모델에 줄 때만 입힌다). 그래서 설정의 계정과 그대로(대소문자만 무시) 견준다."""
    if not c.remote_accounts:
        return []
    names = {a.lower(): a for a in c.remote_accounts}
    gw = c.remote_gateway.lower()
    rows = s.scalars(select(OpRecord).where(OpRecord.kind == "로그인", OpRecord.action == "성공", OpRecord.host == c.remote_gateway,
                                            OpRecord.at >= now - timedelta(minutes=c.remote_lookback_min), OpRecord.at <= now)
                     .order_by(OpRecord.at, OpRecord.record_seq))
    out = []
    for r in rows:
        if (r.user_ref or "").lower() not in names or (r.host or "").lower() != gw or works.covered_at(s, gw, r.at):
            continue
        out.append(r)
    if not out:
        return []
    sids = {_remote_sid(names[r.user_ref.lower()], r): r for r in out}
    have = set(s.scalars(select(OpAlert.source_event_id).where(OpAlert.source_event_id.in_(list(sids)))))
    seen, fresh = set(), []
    for sid, r in sids.items():
        if sid not in have and sid not in seen:
            seen.add(sid)
            fresh.append((sid, r))
    return fresh[:REMOTE_MAX]


def _remote_sid(account: str, r: OpRecord) -> str:
    return f"{PREFIX}remote:{account}|{HIGH}|{int(r.at.timestamp())}"


def remote_alerts(s: Session, now: datetime, c: WatchConfig) -> int:
    """승인된 작업 없는 외부 업체 계정의 원격 접속마다 `상` 경보 한 건. 같은 로그인은 한 번만(출처 사건 ID로 막는다)."""
    n = 0
    for sid, r in remote_new(s, now, c):
        acct = sid.split(":", 2)[2].rsplit("|", 2)[0]
        s.add(OpAlert(source=code("1041", SOURCE, session=s), source_event_id=sid, severity=code("1040", HIGH, session=s), category=CATEGORY,
                      title="승인된 작업 없이 외부 업체 계정이 원격 접속했습니다",
                      detail=(f"계정 {acct}이(가) {_hhmm(r.at)}에 원격 접속 게이트웨이({c.remote_gateway})로 로그인했습니다"
                              f"{f'(접속 주소 {r.src})' if r.src else ''}. 이 시각을 덮는 승인된 작업이 없습니다. "
                              "작업이 있었다면 등록·승인 상태를 확인하고, 아니면 이 접속을 침해로 보고 확인해 주십시오.")[:4000],
                      asset=c.remote_gateway, occurred_at=r.at, user_ref=acct,
                      metrics=json.dumps({"account": acct, "src": r.src, "gateway": c.remote_gateway, "logged_in_at": r.at.isoformat(timespec="seconds")},
                                         ensure_ascii=False),
                      grade=2, sample=False, account_id=None, received_at=now))
        n += 1
    if n:
        s.flush()
    return n


# ---------------------------------------------------------------- 승인 없는 설정 변경 (AI 24 1절)
@dataclass
class Change:
    host: str
    file: str
    at: datetime
    added: int = 0
    deleted: int = 0
    summary: bool = False  # 40줄을 넘어 수집기가 `수정` 요약 한 줄만 보낸 변경

    @property
    def sid(self) -> str:
        return f"{PREFIX}change:{self.host}/{self.file}|{HIGH}|{int(self.at.timestamp())}"


def _action_covers(a: OpAction, at: datetime, grace: timedelta) -> bool:
    """허브가 승인해 실행한 조치가 이 변경을 덮는가. 조치가 도는 동안(`started_at`~`done_at`)이거나 끝난 뒤 `grace` 안이다.
    `op_action`에는 대상 서버 칸이 없고 `target`이 서비스 이름(조치 서버의 서비스 이름 = 기록의 host)이라 그것으로 견준다."""
    if a.done_at is None:
        return False
    if a.started_at is not None and a.started_at <= at <= a.done_at:
        return True
    return timedelta(0) <= at - a.done_at <= grace


def change_new(s: Session, now: datetime, c: WatchConfig) -> list[Change]:
    """지난 `change_lookback_min`분의 설정 파일 변경 가운데, 지정한 서버이고 승인된 작업도 허브가 승인해 실행한 조치도 덮지 않으며
    아직 경보로 만들지 않은 것. 한 변경은 여러 줄로 오므로 (서버, 파일, 기록 시각)으로 묶는다."""
    if not c.change_hosts:
        return []
    names = {a.lower() for a in c.change_hosts}
    rows = s.scalars(select(OpRecord).where(OpRecord.kind == "변경", OpRecord.action.in_(CHANGE_ACTIONS),
                                            OpRecord.at >= now - timedelta(minutes=c.change_lookback_min), OpRecord.at <= now)
                     .order_by(OpRecord.at, OpRecord.record_seq))
    groups: dict[tuple[str, str, datetime], Change] = {}
    for r in rows:
        host, file = (r.host or "").lower(), r.service or ""
        if host not in names or not file or "|" in file:
            continue
        ch = groups.setdefault((host, file, r.at), Change(host, file, r.at))
        if r.action == "추가":
            ch.added += 1
        elif r.action == "삭제":
            ch.deleted += 1
        else:
            ch.summary = True
    if not groups:
        return []
    grace = timedelta(minutes=c.change_action_grace_min)
    acts = list(s.scalars(select(OpAction).where(OpAction.kind.in_(APPROVED_KINDS), OpAction.state == "성공", OpAction.done_at.is_not(None),
                                                 OpAction.done_at >= now - timedelta(minutes=c.change_lookback_min) - grace - timedelta(hours=1))))
    out = []
    for ch in groups.values():
        if len(ch.sid) > 100 or works.covered_at(s, ch.host, ch.at):
            continue
        if any(a.target.lower() == ch.host and _action_covers(a, ch.at, grace) for a in acts):
            continue
        out.append(ch)
    if not out:
        return []
    have = set(s.scalars(select(OpAlert.source_event_id).where(OpAlert.source_event_id.in_([ch.sid for ch in out]))))
    return [ch for ch in out if ch.sid not in have][:CHANGE_MAX]


def change_alerts(s: Session, now: datetime, c: WatchConfig) -> int:
    """승인된 작업도 허브가 승인해 실행한 조치도 없는 설정 파일 변경마다 `상` 경보 한 건. 같은 변경은 한 번만(출처 사건 ID로 막는다).
    바뀐 줄의 내용은 싣지 않는다."""
    n = 0
    for ch in change_new(s, now, c):
        lines = f"추가 {ch.added}줄, 삭제 {ch.deleted}줄" + (", 줄이 많아 수정 요약 한 줄" if ch.summary else "")
        s.add(OpAlert(source=code("1041", SOURCE, session=s), source_event_id=ch.sid, severity=code("1040", HIGH, session=s), category=CATEGORY,
                      title="승인된 작업 없이 설정 파일이 바뀌었습니다",
                      detail=(f"서버 {ch.host}의 설정 파일 {ch.file}이(가) {_hhmm(ch.at)}에 바뀌었습니다({lines}). 이 시각을 덮는 승인된 작업도, "
                              f"직전 {c.change_action_grace_min}분 안에 허브가 승인해 실행한 조치도 없습니다. 바뀐 내용은 이 경보에 싣지 않았습니다. "
                              "의도한 변경이면 작업 등록·승인 상태를 확인하고, 아니면 변경 기록에서 바뀐 줄을 보고 되돌릴지 정해 주십시오.")[:4000],
                      asset=ch.host, occurred_at=ch.at,
                      metrics=json.dumps({"host": ch.host, "file": ch.file, "added": ch.added, "deleted": ch.deleted, "summary": ch.summary,
                                          "changed_at": ch.at.isoformat(timespec="seconds")}, ensure_ascii=False),
                      grade=2, sample=False, account_id=None, received_at=now))
        n += 1
    if n:
        s.flush()
    return n


# ---------------------------------------------------------------- 백업 대상 누락 (AI 24 2절)
def scope_findings(s: Session, now: datetime, c: WatchConfig) -> list[Finding]:
    """지난 24시간 점검 `sql:<DB>:…`(`sql:conn` 제외)에 보인 DB 가운데 백업 대상에도 무시 목록에도 없는 것은 `중`.
    백업 서비스가 대상 이름을 그대로 DB 이름으로 쓰므로 `BACKUP_TARGETS`와 DB 이름을 바로 견준다."""
    if not c.backup_scope:
        return []
    known = {t.lower() for t in BACKUP_TARGETS} | {d.lower() for d in c.backup_ignore_dbs}
    seen: dict[str, str] = {}
    for cid in s.scalars(select(OpCheck.check_id).where(OpCheck.check_id.startswith("sql:", autoescape=True),
                                                        OpCheck.checked_at >= now - timedelta(hours=SCOPE_SEEN_HOURS))):
        parts = cid.split(":")
        if len(parts) >= 3 and parts[1] and parts[1] != "conn" and len(parts[1]) <= SCOPE_NAME_MAX:
            seen.setdefault(parts[1].lower(), parts[1])
    return [Finding(f"{PREFIX}backup-scope:{db}", low not in known, f"백업 대상이 아닌 DB가 있습니다: {db}",
                    f"DB {db}의 백업 대상 누락이 풀렸습니다 (복구)",
                    f"SQL Server에 DB {db}이(가) 있는데 백업 대상({', '.join(BACKUP_TARGETS)})에도 무시 목록(backup_ignore_dbs)에도 없습니다. "
                    "사고가 나면 되살릴 수 없습니다. 백업 대상에 넣을지, 일부러 백업하지 않는 DB라면 무시 목록에 넣을지 정해 주십시오.",
                    asset=db, metrics={"db": db}, level=MID)
            for low, db in sorted(seen.items())]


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


def _add(s: Session, f: Finding, bad: bool, prev_title: str | None, now: datetime, prev_level: str = HIGH) -> None:
    level = f.level if bad else OK
    title = f.title if bad else (f.ok_title or f"{prev_title or f.title} (복구)")
    sid = f"{f.check_id}|{level}|{int(now.timestamp())}"[:100]
    s.add(OpAlert(source=code("1041", SOURCE, session=s), source_event_id=sid, severity=code("1040", f.level if bad else "정보", session=s),
                  category=CATEGORY, title=title[:300], detail=(f.detail if bad else "이상이 풀렸습니다.")[:4000], asset=f.asset, occurred_at=now, user_ref=f.user_ref,
                  metrics=json.dumps({**(f.metrics or {}), "level": level, "previous_level": OK if bad else prev_level}, ensure_ascii=False),
                  grade=2, sample=False, account_id=None, received_at=now))


def run(s: Session, now: datetime | None = None, c: WatchConfig | None = None) -> dict:
    """한 번 본다. {checked, opened, recovered, skipped}. 경보는 상태가 바뀐 점검에만 만든다."""
    c = c or current()
    now = now or clock.now()
    if not c.enabled:
        return {"checked": 0, "opened": 0, "recovered": 0, "remote": 0, "change": 0, "skipped": True}
    found: list[Finding] = []
    if c.collector:
        found += collector_findings(s, now)
    if c.jobs:
        found += job_findings(s, now, c)
    if c.backups:
        found += backup_findings(s, now)
    found += scope_findings(s, now, c)
    prior = last_levels(s)
    opened = recovered = 0
    seen = set()
    for f in found:
        seen.add(f.check_id)
        before = prior.get(f.check_id, (OK, None))
        was_bad = before[0] != OK
        if f.bad and not was_bad:
            _add(s, f, True, before[1], now)
            opened += 1
        elif not f.bad and was_bad:
            _add(s, f, False, before[1], now, before[0])
            recovered += 1
    # 이상으로 남아 있는데 이번에 그 점검이 아예 없는 것(백업 줄이 사라짐, 수집기 계정 정리 등)은 이상이 풀린 것으로 본다.
    # 단, 꺼 둔 영역의 점검은 건드리지 않는다.
    on = {"collector": c.collector, "job": c.jobs, "backup": c.backups, "backup-scope": c.backup_scope}
    for cid, (level, title) in prior.items():
        area = cid.split(":", 2)[1] if cid.count(":") >= 2 else ""
        if level != OK and cid not in seen and on.get(area):
            _add(s, Finding(cid, False, title or cid, None, "", asset=None), False, title, now, level)
            recovered += 1
    remote = remote_alerts(s, now, c)
    change = change_alerts(s, now, c)
    s.flush()
    return {"checked": len(found), "opened": opened, "recovered": recovered, "remote": remote, "change": change, "skipped": False}
