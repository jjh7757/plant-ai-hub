"""한 주기: 때가 된 점검을 돌리고 → 상태 변화를 사건으로 쌓고 → (07:00이 지났으면 요약을 쌓고) → 허브로 보낸다."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from . import records, summary, tracker
from .checks import cert, disk, dlp, firewall, host, mail, mailauth, mailprobe, remote, services, sqlserver
from .config import Config
from .model import CheckResult, iso, now_kst, shift_to
from .sender import KeyMissing, RecordsReport, SendReport, send_pending, send_records, send_status
from .state import State

log = logging.getLogger("plantcollect")

# 이름 → 주기(초). 서비스·서버 5분, 디스크 1시간, SQL Server 1시간, 메일 중계·방화벽·메일 인증·원격 접속·DLP 15분(AI 02 4.4절), 인증서 6시간(AI 24 3절: 만료 당일을 놓치지 않게), 메일 왕복 보내기 15분(AI 25 2.4절, 찾기는 따로 30초마다)
INTERVALS = {"services": 300, "host": 300, "disk": 3600, "sql": 3600, "mail": 900, "fw": 900, "mailauth": 900, "remote": 900, "dlp": 900, "cert": 21600, "mailprobe": 900}
# 망 기록 점검 → 그 컨테이너 설정. 비어 있으면 건너뛴다
NET = {"fw": "fw_container", "mailauth": "mailauth_container", "remote": "remote_container", "dlp": "dlp_container"}
DLP_WINDOW = timedelta(hours=1)  # DLP는 읽은 곳부터가 아니라 늘 최근 1시간을 본다(AI 07 4절). 그래서 읽기 커서와 요약 합계가 없다
DLP_PREFIX = ("dlp:send:", "dlp:volume:")  # 대상이 늘고 주는 점검. 정상으로 돌아오면 상태에서 지운다
TICK_SEC = 30
SEEN_SEC = 300  # 한 창에 담겨야 판정되는 것(로그인 실패 5회, 탐색 10곳, 메일 3통)을 위한 최소 창. 설계 AI 13 2.3절
STATUS_SEC = 300  # 지금 상태 보고(IF-AI-24) 주기. 바뀐 것이 있으면 기다리지 않는다
REC_SEC = 60  # 기록(IF-AI-25) 모으기 주기. 새 사건이 생긴 주기에는 기다리지 않는다
REC_PAUSE_MIN = 10  # 허브가 기록 인터페이스를 거절(403·404, 예전 판)하면 이만큼 쉰다
WHOLE = ("services", "disk")  # 결과가 늘 전체 목록인 점검. 빠진 대상은 설정에서 지운 것이다


@dataclass
class Hooks:
    """시험이 바꿔 끼우는 곳. 기본은 실제 점검이다."""

    services: Callable[[Config], list[CheckResult]] = services.check_services
    host: Callable[..., list[CheckResult]] = host.check_hosts
    disk: Callable[[Config], list[CheckResult]] = disk.check_disks
    sql: Callable[[Config], list[CheckResult]] = sqlserver.check_sql
    mail: Callable[..., Any] = mail.check_mail
    fw: Callable[..., Any] = firewall.check_firewall
    mailauth: Callable[..., Any] = mailauth.check_mailauth
    remote: Callable[..., Any] = remote.check_remote
    dlp: Callable[..., Any] = dlp.check_dlp
    cert: Callable[..., list[CheckResult]] = cert.check_certs
    mailprobe: Callable[..., list[CheckResult]] = mailprobe.check_mailprobe
    records: Callable[..., records.Batch] = records.collect
    client: Any = None  # IfClient. None이면 키 파일에서 만든다


@dataclass
class CycleReport:
    ran: list[str] = field(default_factory=list)
    new_events: list[dict[str, Any]] = field(default_factory=list)
    summary_events: list[dict[str, Any]] = field(default_factory=list)
    send: SendReport | None = None
    rec: records.Batch | None = None  # 이번 주기에 모은 기록(보내기 전)
    rec_send: RecordsReport | None = None
    status_error: str | None = None  # 지금 상태 보고(IF-AI-24)가 안 됐을 때
    notes: list[str] = field(default_factory=list)


def every(cfg: Config, name: str) -> int:
    """점검 주기(초). `PLANTCOLLECT_EVERY_SEC`이 있으면 모든 점검이 그 주기다."""
    if name == "mailprobe":  # 시험 메일을 보내는 간격. EVERY_SEC와 따로다(찾기만 _poll_sec 주기로 한다)
        return cfg.mail_probe_every_sec
    return cfg.every_sec or INTERVALS[name]


def _poll_sec(cfg: Config, name: str) -> int:
    """점검을 부르는 주기. 메일 왕복은 보내는 간격보다 자주 불러 닿았는지 찾는다."""
    return (cfg.every_sec or TICK_SEC) if name == "mailprobe" else every(cfg, name)


def wide(cfg: Config, name: str) -> bool:
    """주기가 한 창(5분)보다 짧은가. 그러면 창이 읽은 자리부터가 아니라 늘 최근 5분이다."""
    return every(cfg, name) < SEEN_SEC


def _due(cfg: Config, state: State, name: str, now: datetime) -> bool:
    last = state.last_run.get(name)
    return last is None or (now - datetime.fromisoformat(last).replace(tzinfo=now.tzinfo)).total_seconds() >= _poll_sec(cfg, name)


def enabled(cfg: Config, name: str) -> bool:
    """설정하지 않은 점검은 건너뛴다."""
    if name == "mail":
        return bool(cfg.mail_container)
    if name == "host":
        return bool(cfg.hosts)
    if name == "cert":
        return bool(cfg.certs)
    if name == "mailprobe":
        return cfg.mail_probe is not None
    if name == "sql":
        return bool(cfg.mssql_host)
    return name not in NET or bool(getattr(cfg, NET[name]))


def status_report(cfg: Config, state: State, now: datetime) -> dict[str, Any]:
    """IF-AI-24 본문: 점검마다 지금 단계. `age_sec`은 점검한 뒤 지난 시간이다(시각을 주고받으면 두 서버의 시계 차이가 섞인다)."""
    checks = []
    for cid, v in sorted(state.latest.items()):
        if not v.get("checked") or not enabled(cfg, v["group"]):
            continue
        age = (now - datetime.fromisoformat(v["checked"]).replace(tzinfo=now.tzinfo)).total_seconds()
        checks.append({"check_id": cid, "source": v["source"], "category": v["category"], "asset": v["asset"], "level": v["level"],
                       "title": v["title"][:300], "since": (state.levels.get(cid) or {}).get("since") if v["level"] != "정상" else None,
                       "age_sec": max(0, int(age)), "every_sec": every(cfg, v["group"]), "metrics": v["metrics"]})
    return {"checks": checks}


def _window(cur: str | None, now: datetime, floor: datetime | None = None, short: bool = False) -> tuple[datetime, datetime]:
    """지난 읽기 끝부터 지금까지. 처음이면 한 주기(15분) 전부터. `floor`(설정 IGNORE_BEFORE)가 있으면 그 전은 읽지 않는다.
    `short`(주기가 5분보다 짧다)면 적어도 최근 5분을 본다. 앞 창과 겹치지만 경보는 단계가 바뀔 때만 나간다."""
    since = datetime.fromisoformat(cur).replace(tzinfo=now.tzinfo) if cur else now - timedelta(seconds=INTERVALS["mail"])
    if short:
        since = min(since, now - timedelta(seconds=SEEN_SEC))
    return (max(since, floor) if floor else since), now


def run_cycle(cfg: Config, state: State, *, now: datetime | None = None, only: set[str] | None = None, force: bool = False,
              summary_now: bool = False, send: bool = True, hooks: Hooks | None = None) -> CycleReport:
    now = now or now_kst()
    at = shift_to(now, cfg.demo_today)  # 사건·요약에 찍는 시각(시연 날짜). 주기·메일 창은 실제 시계(now)
    h = hooks or Hooks()
    rep = CycleReport()
    dlp_read = False
    for name in INTERVALS:
        if only is not None and name not in only:
            continue
        if not force and not _due(cfg, state, name, now):
            continue
        if not enabled(cfg, name):
            continue
        try:
            if name == "mail":
                short = wide(cfg, name)
                since, until = _window(state.data.get("mail_cursor"), now, cfg.ignore_before, short)
                results, stats = h.mail(cfg, since, until)
                if stats is not None:  # 읽었을 때만 창을 앞으로 옮긴다(못 읽은 창은 다음에 다시 읽는다)
                    state.data["mail_cursor"] = iso(until)
                    acc = state.data["mail_acc"]
                    if short:  # 겹쳐 읽은 건수는 요약에 더하지 않는다(두 번 세게 된다)
                        stats = type(stats)()
                    acc["since"] = acc["since"] or iso(shift_to(since, cfg.demo_today))  # 요약에 보이는 값
                    for k in ("sent", "deferred", "bounced"):
                        acc[k] += getattr(stats, k)
            elif name == "host":
                results = h.host(cfg, state.data["host_prev"])
            elif name == "cert":
                results = h.cert(cfg)
            elif name == "mailprobe":
                results = h.mailprobe(cfg, state.data.setdefault("mailprobe", {}))
            elif name == "dlp":
                prev = {k for k, v in state.levels.items() if k.startswith(DLP_PREFIX) and v["level"] != "정상"}
                results, counts = h.dlp(cfg, max(now - DLP_WINDOW, cfg.ignore_before) if cfg.ignore_before else now - DLP_WINDOW, now, prev=prev)
                dlp_read = counts is not None
            elif name in NET:
                short = wide(cfg, name)
                since, until = _window(state.data["net_cursor"].get(name), now, cfg.ignore_before, short)
                results, counts = getattr(h, name)(cfg, since, until)
                if counts is not None:
                    state.data["net_cursor"][name] = iso(until)
                    if not short:  # 겹쳐 읽은 건수는 요약에 더하지 않는다(두 번 세게 된다)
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
        known = {r.check_id: (state.latest.get(r.check_id) or {}).get("checked") for r in results}
        rep.new_events += tracker.apply(state, results, at)
        for r in results:
            v = state.latest[r.check_id]
            # 실패했지만 아직 연속 횟수가 모자란 점검: 정상을 확인한 것이 아니므로 마지막으로 확인한 시각을 그대로 둔다(확인한 적이 없으면 보고하지 않는다)
            waiting = r.failed and v["level"] != r.level
            v.update(group=name, checked=known[r.check_id] if waiting else iso(now))
        if name == "dlp":  # 이번 창에 없는 점검은 정상으로 돌아왔다(위에서 복구 알림을 냈다). 읽지 못한 주기에는 그대로 둔다
            for cid in [k for k, v in state.levels.items() if k.startswith(DLP_PREFIX) and v["level"] == "정상"]:
                del state.levels[cid]
            live = {r.check_id for r in results}
            for cid in [k for k, v in state.latest.items() if v.get("group") == name and k.startswith(DLP_PREFIX)
                        and (v["level"] == "정상" or dlp_read and k not in live)]:
                del state.latest[cid]
        if name in WHOLE:
            for cid in [k for k, v in state.latest.items() if v.get("group") == name and k not in {r.check_id for r in results}]:
                del state.latest[cid]
        if name == "host":  # 응답이 없을 때는 CPU·메모리 결과가 빠진다. 설정에서 지운 서버만 지운다
            for cid in [k for k, v in state.latest.items() if v.get("group") == name and v["asset"] not in dict(cfg.hosts)]:
                del state.latest[cid]
        if name == "host":  # 설정에서 뺀 서비스 점검은 지금 상태에서 지운다(서버가 응답하지 않은 주기에는 서비스 결과가 빠지므로 설정으로 가린다)
            keep = {f"host:{n}:svc:{x}" for n, xs in cfg.host_services.items() for x in xs} | {f"host:{n}:svcs" for n in cfg.host_services}
            for cid in [k for k, v in state.latest.items() if v.get("group") == name and re.match(r"host:.+:svcs?(:|$)", k) and k not in keep]:
                del state.latest[cid]
        if name == "cert":  # 설정에서 지운 인증서만 지운다(읽지 못한 주기에는 날수 결과가 빠진다)
            for cid in [k for k, v in state.latest.items() if v.get("group") == name and v["asset"] not in {c.name for c in cfg.certs}]:
                del state.latest[cid]
    due_summary = summary_now or (at.time() >= cfg.summary_at and state.data.get("last_summary") != at.date().isoformat())
    if due_summary:
        evs = summary.build(state, at)
        state.pending.extend(evs)
        rep.summary_events = evs
        state.data["last_summary"] = at.date().isoformat()
        acc = state.data["mail_acc"]
        acc.update(sent=0, deferred=0, bounced=0, since=None)
        state.data["net_acc"] = {}
    if records.enabled(cfg) and (only is None or "records" in only) and _rec_due(state, now, force, bool(rep.new_events)):
        state.last_run["records"] = iso(now)
        try:
            rep.rec = h.records(cfg, state.data["rec"], now)
        except Exception as e:  # noqa: BLE001 - 기록 모으기의 오류가 경보를 막지 않는다
            rep.notes.append(f"기록 모으기 오류: {type(e).__name__}")
            log.exception("기록 모으기 오류")
    if send:
        if rep.rec is not None:
            _send_records(cfg, state, rep, h, now)  # 경보보다 먼저: 조사가 시작될 때 그 무렵의 기록이 허브에 있어야 한다
        try:
            rep.send = send_pending(cfg, state, h.client)
            last = state.data.get("last_status")
            if force or rep.new_events or last is None or not 0 <= (now - datetime.fromisoformat(last).replace(tzinfo=now.tzinfo)).total_seconds() < STATUS_SEC:
                r = send_status(cfg, status_report(cfg, state, now), h.client)
                # 쌓아 두지 않는다: 늦은 "지금 상태"는 쓸모가 없다. 연결 오류면 다음 주기(30초)에, 거절이면 5분 뒤에 새로 보낸다
                rep.status_error = None if r.ok else f"HTTP {r.status}" if r.status else (r.error or "연결 오류")
                if not r.retryable:
                    state.data["last_status"] = iso(now)
                    if not r.ok:
                        log.warning("지금 상태 보고(IF-AI-24)가 거절되었습니다: %s. 허브가 예전 판이면 모니터링 화면만 비고 경보는 그대로 갑니다", rep.status_error)
        except KeyMissing as e:
            rep.notes.append(str(e))
    return rep


def _rec_due(state: State, now: datetime, force: bool, urgent: bool) -> bool:
    pause = state.data.get("rec_pause")
    if pause and not force and now < datetime.fromisoformat(pause).replace(tzinfo=now.tzinfo):
        return False
    last = state.last_run.get("records")
    return force or urgent or last is None or (now - datetime.fromisoformat(last).replace(tzinfo=now.tzinfo)).total_seconds() >= REC_SEC


def _send_records(cfg: Config, state: State, rep: CycleReport, h: Hooks, now: datetime) -> None:
    """기록을 먼저 보낸다. 받았거나 거절돼서 소용없을 때만 커서를 옮긴다. 어떤 경우에도 경보 보내기는 이어진다."""
    batch = rep.rec
    try:
        r = send_records(cfg, batch.records, h.client)
    except KeyMissing:
        return  # 경보 보내기가 같은 안내를 남긴다
    except Exception as e:  # noqa: BLE001
        rep.notes.append(f"기록 보내기 오류: {type(e).__name__}")
        log.exception("기록 보내기 오류")
        return
    rep.rec_send = r
    if r.advance:
        state.data["rec"].update(batch.commit)
    if r.refused:
        state.data["rec_pause"] = iso(now + timedelta(minutes=REC_PAUSE_MIN))
        log.warning("기록 보내기(IF-AI-25)가 거절되었습니다: %s. 허브가 예전 판이면 조사 에이전트만 기록을 못 보고 경보는 그대로 갑니다(%d분 쉽니다)", r.error, REC_PAUSE_MIN)
    else:
        state.data["rec_pause"] = None
        if r.error and not r.retry_later:
            log.warning("기록 일부가 거절되었습니다: %s", r.error)


def run_forever(cfg: Config, *, hooks: Hooks | None = None, sleep: Callable[[float], None] = time.sleep,
                stop: Callable[[], bool] = lambda: False) -> None:
    log.info("수집기 시작: %s, 기록 %s, 요약 %s", f"모든 점검 {cfg.every_sec}초" if cfg.every_sec else
             "서비스·서버 5분, 디스크 1시간, SQL Server 1시간, 메일 중계·방화벽·메일 인증·원격 접속·DLP 15분, 인증서 6시간", "1분" if records.enabled(cfg) else "꺼짐", cfg.summary_at.strftime("%H:%M"))
    while not stop():
        state = State.load(cfg.state_path)
        rep = run_cycle(cfg, state, hooks=hooks)
        state.save()
        for ev in rep.new_events:
            log.info("상태 변화: [%s] %s %s", ev["severity"], ev["source"], ev["title"])
        for n in rep.notes + (rep.rec.notes if rep.rec else []):
            log.warning(n)
        sleep(min(TICK_SEC, cfg.every_sec or TICK_SEC))
