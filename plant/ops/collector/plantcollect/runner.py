"""한 주기: 때가 된 점검을 돌리고 → 상태 변화를 사건으로 쌓고 → (07:00이 지났으면 요약을 쌓고) → 허브로 보낸다."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from . import summary, tracker
from .checks import disk, firewall, mail, mailauth, remote, services, sqlserver
from .config import Config
from .model import CheckResult, iso, now_kst, shift_to
from .sender import KeyMissing, SendReport, send_pending
from .state import State

log = logging.getLogger("plantcollect")

# 이름 → 주기(초). 서비스 5분, 디스크 1시간, SQL Server 1시간, 메일 중계·방화벽·메일 인증·원격 접속 15분(AI 02 4.4절)
INTERVALS = {"services": 300, "disk": 3600, "sql": 3600, "mail": 900, "fw": 900, "mailauth": 900, "remote": 900}
# 망 기록 점검 → 그 컨테이너 설정. 비어 있으면 건너뛴다
NET = {"fw": "fw_container", "mailauth": "mailauth_container", "remote": "remote_container"}
TICK_SEC = 30


@dataclass
class Hooks:
    """시험이 바꿔 끼우는 곳. 기본은 실제 점검이다."""

    services: Callable[[Config], list[CheckResult]] = services.check_services
    disk: Callable[[Config], list[CheckResult]] = disk.check_disks
    sql: Callable[[Config], list[CheckResult]] = sqlserver.check_sql
    mail: Callable[..., Any] = mail.check_mail
    fw: Callable[..., Any] = firewall.check_firewall
    mailauth: Callable[..., Any] = mailauth.check_mailauth
    remote: Callable[..., Any] = remote.check_remote
    client: Any = None  # IfClient. None이면 키 파일에서 만든다


@dataclass
class CycleReport:
    ran: list[str] = field(default_factory=list)
    new_events: list[dict[str, Any]] = field(default_factory=list)
    summary_events: list[dict[str, Any]] = field(default_factory=list)
    send: SendReport | None = None
    notes: list[str] = field(default_factory=list)


def _due(state: State, name: str, now: datetime) -> bool:
    last = state.last_run.get(name)
    return last is None or (now - datetime.fromisoformat(last).replace(tzinfo=now.tzinfo)).total_seconds() >= INTERVALS[name]


def _window(cur: str | None, now: datetime) -> tuple[datetime, datetime]:
    """지난 읽기 끝부터 지금까지. 처음이면 한 주기(15분) 전부터."""
    since = datetime.fromisoformat(cur).replace(tzinfo=now.tzinfo) if cur else now - timedelta(seconds=INTERVALS["mail"])
    return since, now


def run_cycle(cfg: Config, state: State, *, now: datetime | None = None, only: set[str] | None = None, force: bool = False,
              summary_now: bool = False, send: bool = True, hooks: Hooks | None = None) -> CycleReport:
    now = now or now_kst()
    at = shift_to(now, cfg.demo_today)  # 사건·요약에 찍는 시각(시연 날짜). 주기·메일 창은 실제 시계(now)
    h = hooks or Hooks()
    rep = CycleReport()
    for name in INTERVALS:
        if only is not None and name not in only:
            continue
        if not force and not _due(state, name, now):
            continue
        if name == "mail" and not cfg.mail_container:
            continue
        if name == "sql" and not cfg.mssql_host:
            continue
        if name in NET and not getattr(cfg, NET[name]):
            continue
        try:
            if name == "mail":
                since, until = _window(state.data.get("mail_cursor"), now)
                results, stats = h.mail(cfg, since, until)
                if stats is not None:  # 읽었을 때만 창을 앞으로 옮긴다(못 읽은 창은 다음에 다시 읽는다)
                    state.data["mail_cursor"] = iso(until)
                    acc = state.data["mail_acc"]
                    acc["since"] = acc["since"] or iso(shift_to(since, cfg.demo_today))  # 요약에 보이는 값
                    for k in ("sent", "deferred", "bounced"):
                        acc[k] += getattr(stats, k)
            elif name in NET:
                since, until = _window(state.data["net_cursor"].get(name), now)
                results, counts = getattr(h, name)(cfg, since, until)
                if counts is not None:
                    state.data["net_cursor"][name] = iso(until)
                    acc = state.data["net_acc"].setdefault(name, {"since": iso(shift_to(since, cfg.demo_today))})
                    for k, v in counts.items():
                        acc[k] = acc.get(k, 0) + v
            else:
                results = getattr(h, name)(cfg)
        except Exception as e:  # noqa: BLE001 - 점검 하나가 죽어도 나머지는 돈다
            rep.notes.append(f"{name} 점검 오류: {type(e).__name__}")
            log.exception("%s 점검 오류", name)
            continue
        rep.ran.append(name)
        state.last_run[name] = iso(now)
        rep.new_events += tracker.apply(state, results, at)
    due_summary = summary_now or (at.time() >= cfg.summary_at and state.data.get("last_summary") != at.date().isoformat())
    if due_summary:
        evs = summary.build(state, at)
        state.pending.extend(evs)
        rep.summary_events = evs
        state.data["last_summary"] = at.date().isoformat()
        acc = state.data["mail_acc"]
        acc.update(sent=0, deferred=0, bounced=0, since=None)
        state.data["net_acc"] = {}
    if send:
        try:
            rep.send = send_pending(cfg, state, h.client)
        except KeyMissing as e:
            rep.notes.append(str(e))
    return rep


def run_forever(cfg: Config, *, hooks: Hooks | None = None, sleep: Callable[[float], None] = time.sleep,
                stop: Callable[[], bool] = lambda: False) -> None:
    log.info("수집기 시작: 서비스 5분, 디스크 1시간, SQL Server 1시간, 메일 중계·방화벽·메일 인증·원격 접속 15분, 요약 %s", cfg.summary_at.strftime("%H:%M"))
    while not stop():
        state = State.load(cfg.state_path)
        rep = run_cycle(cfg, state, hooks=hooks)
        state.save()
        for ev in rep.new_events:
            log.info("상태 변화: [%s] %s %s", ev["severity"], ev["source"], ev["title"])
        for n in rep.notes:
            log.warning(n)
        sleep(TICK_SEC)
