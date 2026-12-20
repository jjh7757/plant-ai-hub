"""긴급경보 다시 알림(AI 23 2절). `OP.ALERT.NOTIFY`(1분마다)가 새 상 경보를 알린 뒤 이어서 부른다.

받은 지 `renotify_min`분이 지났는데 아직 아무도 읽지 않은 `긴급경보` 화면 알림을 같은 받는 곳(IT-OPS)에 다시 알린다.
화면 알림 한 줄(종류 `긴급경보(다시)`)과 메일 한 통이다. **새 표나 새 칸은 없다.** 몇 번째 다시 알림인지는 종류 `긴급경보(다시)` 알림의
본문 JSON `of`(원래 알림 번호)로 센다. 본문에는 `alert_seqs`·`n`(몇 번째)·`mailed`(메일을 보냈는지)도 있다.

멈추는 조건(하나라도 맞으면 더 알리지 않는다):
- 원래 알림이나 그 다시 알림 가운데 하나라도 읽음.
- 묶음의 경보가 모두 복구됨(같은 점검 ID의 더 나중 경보가 `metrics.level` = `정상`).
- 묶음의 경보가 모두 사람이 판정한 조사 건(`OpInvestigation.verdict`)에 들어 있음.
- 원래 알림이 24시간(`services.KEEP`)보다 오래됨.
원래 알림당 `renotify_max`번까지이고, 다시 알림 사이도 `renotify_min`분을 띄운다.

메일은 새 경보 메일과 시간당 한도(`OP_ALERT_MAIL_PER_HOUR`)를 같이 쓴다. 새 경보 메일이 먼저이고(새 경보가 아직 못 나갔으면 다시 알림 메일은 기다린다),
한도에 닿으면 화면 알림만 남기고 메일은 `mailed = false`로 두었다가 다음 차례에 보낸다. 그때도 멈추는 조건을 다시 본다.
한계: 읽음은 "알림을 열었다"일 뿐 조치했다는 뜻이 아니다. 받는 사람은 그대로 IT-OPS 그룹이다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.codes import code
from plant_common.settings import env_int

from ..au import services as au
from ..bf.services import SEND_FAIL, SEND_LOG, SEND_NONE, SEND_OK, SEND_PARTIAL, recipients
from ..sy.models import SyNotice
from ..sy.services import IT_OPS
from . import services as svc
from .models import OpAlert, OpAlertNotice, OpInvestigation, OpInvestigationAlert

KIND = "긴급경보"
KIND_AGAIN = "긴급경보(다시)"
PREFIX = "[다시 알림] "
DEFAULTS: dict[str, Any] = {"renotify": True, "renotify_min": 30, "renotify_max": 2}
BODY_ALERTS = 50  # 알림 본문에 싣는 경보 번호 수(`notify_high`와 같다)


class NotifyConfigError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"hub.toml [op.notify] 설정 오류: {message}")
        self.message = message


@dataclass(frozen=True)
class NotifyConfig:
    renotify: bool = True
    renotify_min: int = 30
    renotify_max: int = 2

    @property
    def on(self) -> bool:
        return self.renotify and self.renotify_max > 0


def parse(raw: Any) -> NotifyConfig:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise NotifyConfigError("[op.notify]는 표여야 합니다.")
    extra = set(raw) - set(DEFAULTS)
    if extra:
        raise NotifyConfigError(f"모르는 키: {', '.join(sorted(extra))}")
    r = {**DEFAULTS, **raw}
    if not isinstance(r["renotify"], bool):
        raise NotifyConfigError("renotify는 true 또는 false입니다.")
    m, x = r["renotify_min"], r["renotify_max"]
    if isinstance(m, bool) or not isinstance(m, int) or not 5 <= m <= 1440:
        raise NotifyConfigError("renotify_min은 5~1440 사이의 정수(분)입니다.")
    if isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 10:
        raise NotifyConfigError("renotify_max는 0~10 사이의 정수입니다(0이면 다시 알리지 않습니다).")
    return NotifyConfig(r["renotify"], m, x)


def from_settings(settings: Any) -> NotifyConfig:
    op = (getattr(settings, "toml", None) or {}).get("op")
    return parse(op.get("notify") if isinstance(op, dict) else None)


_override: NotifyConfig | None = None


def set_override(c: NotifyConfig | None) -> None:
    """시험용: 설정을 바꿔 끼운다(None이면 허브 설정으로 돌아간다)."""
    global _override
    _override = c


def current() -> NotifyConfig:
    from plant_common.system import cfg

    if _override is not None:
        return _override
    settings = cfg().extra.get("settings")
    cached = getattr(settings, "_op_notify_config", None)
    if isinstance(cached, NotifyConfig):
        return cached
    c = from_settings(settings)
    try:
        settings._op_notify_config = c
    except AttributeError:
        pass
    return c


def startup_check(settings: Any) -> NotifyConfig:
    """허브가 뜰 때 `[op.notify]`를 검사한다. 규칙에 맞지 않으면 `NotifyConfigError`(SystemExit)로 멈춘다."""
    c = from_settings(settings)
    try:
        settings._op_notify_config = c
    except AttributeError:
        pass
    return c


# ---------------------------------------------------------------- 판정
def _body(n: SyNotice) -> dict:
    try:
        v = json.loads(n.body or "{}")
    except ValueError:
        return {}
    return v if isinstance(v, dict) else {}


def _recovered(s: Session, a: OpAlert) -> bool:
    """같은 점검 ID의 더 나중 경보가 `정상`이면 복구(허브 감시·수집기 경보의 `metrics.level`, 22번 2.2절과 같은 칸)."""
    cid = a.source_event_id.rsplit("|", 2)[0]
    for (m,) in s.execute(select(OpAlert.metrics).where(OpAlert.alert_seq > a.alert_seq, OpAlert.source_event_id.startswith(cid + "|", autoescape=True))):
        try:
            if json.loads(m or "{}").get("level") == "정상":
                return True
        except ValueError:
            continue
    return False


def _settled(s: Session, seqs: list[int]) -> bool:
    """멈출 때가 됐는가: 묶음의 경보가 모두 복구됐거나, 모두 사람이 판정한 조사 건에 들어 있다."""
    alerts = list(s.scalars(select(OpAlert).where(OpAlert.alert_seq.in_(seqs))))
    if not alerts:
        return True  # 경보가 없어졌으면 다시 알릴 까닭이 없다
    judged = set(s.scalars(select(OpInvestigationAlert.alert_seq).join(OpInvestigation, OpInvestigation.inv_seq == OpInvestigationAlert.inv_seq)
                           .where(OpInvestigationAlert.alert_seq.in_(seqs), OpInvestigation.verdict.is_not(None))))
    return all(a.alert_seq in judged for a in alerts) or all(_recovered(s, a) for a in alerts)


def _mails_last_hour(s: Session, now: datetime) -> int:
    """새 경보 메일과 다시 알림 메일을 합친 지난 한 시간의 메일 수. 다시 알림 메일은 한 번에 한 통이라 본문의 `mailed_at`으로 센다."""
    since = now - timedelta(hours=1)
    again = set()
    for n in s.scalars(select(SyNotice).where(SyNotice.kind == KIND_AGAIN, SyNotice.created_at > since - timedelta(days=1))):
        at = _body(n).get("mailed_at")
        if isinstance(at, str) and datetime.fromisoformat(at) > since:
            again.add(at)
    return svc._mails_last_hour(s, now) + len(again)


def _new_waiting(s: Session, now: datetime) -> bool:
    """새 경보 메일이 아직 못 나간 것이 있는가(있으면 다시 알림 메일은 기다린다)."""
    return s.scalar(
        select(func.count()).select_from(OpAlert).outerjoin(OpAlertNotice, OpAlertNotice.alert_seq == OpAlert.alert_seq)
        .where(OpAlert.severity == code("1040", "상", session=s), OpAlert.sample.is_(False), OpAlert.received_at >= now - svc.KEEP,
               or_(OpAlertNotice.alert_seq.is_(None), OpAlertNotice.result.in_(svc.RETRY)))) > 0


def run(s: Session, c: NotifyConfig | None = None) -> dict:
    """다시 알릴 것을 찾아 화면 알림을 남기고 메일을 보낸다. {renotified, mailed, waiting}
    renotified: 이번에 만든 다시 알림(화면) 수, mailed: 이번에 메일에 실은 다시 알림 수, waiting: 메일을 아직 못 보낸 다시 알림 수."""
    c = c or current()
    now = clock.now()
    out = {"renotified": 0, "mailed": 0, "waiting": 0}
    if not c.on:
        return out
    firsts = list(s.scalars(select(SyNotice).where(SyNotice.kind == KIND, SyNotice.to_group_cd == IT_OPS, SyNotice.created_at >= now - svc.KEEP)
                            .order_by(SyNotice.notice_seq)))
    if not firsts:
        return out
    repeats: dict[int, list[SyNotice]] = {}
    for n in s.scalars(select(SyNotice).where(SyNotice.kind == KIND_AGAIN, SyNotice.created_at >= now - svc.KEEP).order_by(SyNotice.notice_seq)):
        of = _body(n).get("of")
        if isinstance(of, int) and not isinstance(of, bool):
            repeats.setdefault(of, []).append(n)

    made: list[tuple[SyNotice, SyNotice]] = []  # (원래 알림, 이번에 만든 다시 알림)
    unmailed: list[SyNotice] = []  # 메일을 아직 못 보낸 다시 알림(이전 차례 것 포함)
    for f in firsts:
        rs = repeats.get(f.notice_seq, [])
        if f.read_at is not None or any(r.read_at is not None for r in rs):
            continue
        seqs = [x for x in _body(f).get("alert_seqs", []) if isinstance(x, int) and not isinstance(x, bool)][:BODY_ALERTS]
        if not seqs or _settled(s, seqs):
            continue
        unmailed += [r for r in rs if not _body(r).get("mailed")]
        last = max([f.created_at] + [r.created_at for r in rs])
        if len(rs) >= c.renotify_max or (now - last).total_seconds() < c.renotify_min * 60:
            continue
        n = SyNotice(to_group_cd=IT_OPS, kind=KIND_AGAIN, title=(PREFIX + f.title)[:200], created_at=now,
                     body=json.dumps({"of": f.notice_seq, "alert_seqs": seqs, "n": len(rs) + 1, "mailed": False, "count": _body(f).get("count", len(seqs)),
                                      **{k: _body(f)[k] for k in ("roots", "affected") if k in _body(f)}},  # 원인 표시(AI 25 1절)도 그대로 잇는다
                                     ensure_ascii=False))
        s.add(n)
        made.append((f, n))
    if made:
        s.flush()
    out["renotified"] = len(made)
    pending = unmailed + [n for _, n in made]
    if not pending:
        return out
    if _new_waiting(s, now) or _mails_last_hour(s, now) >= max(1, env_int("OP_ALERT_MAIL_PER_HOUR", svc.PER_HOUR, session=s)):
        out["waiting"] = len(pending)  # 화면 알림만 남기고 메일은 다음 차례로 미룬다
        return out

    seqs = sorted({x for n in pending for x in _body(n).get("alert_seqs", [])}, reverse=True)
    alerts = list(s.scalars(select(OpAlert).where(OpAlert.alert_seq.in_(seqs)).order_by(OpAlert.alert_seq.desc())))
    if not alerts:
        return out
    subject, text = svc.compose(s, alerts)
    subject = (PREFIX + subject)[:200]
    n_max = max(_body(n).get("n", 1) for n in pending)
    text = f"아직 아무도 읽지 않은 긴급 경보 알림을 다시 알립니다({n_max}번째).\n\n" + text
    to = recipients(s)
    sent, errors = 0, []
    for emp_no, addr in to:
        try:
            mail.send(addr, subject, text)
            sent += 1
        except Exception as e:  # noqa: BLE001  한 사람의 실패가 나머지를 막지 않는다
            errors.append(f"{emp_no}: {type(e).__name__}"[:80])
    smtp = isinstance(mail.mailer(), mail.SmtpMailer)
    result = SEND_NONE if not to else SEND_FAIL if not sent else SEND_PARTIAL if errors else SEND_OK if smtp else SEND_LOG
    if not sent:
        out["waiting"] = len(pending)
        return out
    for n in pending:  # 같은 차례에 보낸 것은 `mailed_at`이 같다(한 통으로 센다)
        n.body = json.dumps({**_body(n), "mailed": True, "mailed_at": now.isoformat()}, ensure_ascii=False)
    au.record("경보발송", actor_kind=au.HUB, actor_id="OP.ALERT.NOTIFY", target=f"alert:{alerts[0].alert_seq}", result=result,
              detail={"alerts": [a.alert_seq for a in alerts[:50]], "count": len(alerts), "recipients": [e for e, _ in to], "sent": sent,
                      "relay": "smtp" if smtp else "log", "errors": errors[:5], "renotify": True,
                      "of": sorted({_body(n).get("of") for n in pending if _body(n).get("of") is not None})[:50]}, session=s)
    out["mailed"] = len(pending)
    return out
