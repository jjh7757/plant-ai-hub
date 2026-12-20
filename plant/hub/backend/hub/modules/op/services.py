"""상 경보 즉시 알림(AI 02 4.5절). 허브 작업자의 `OP.ALERT.NOTIFY`(1분 간격)가 부른다.

IF-AI-22로 받은 **심각도 상** 경보를 아침 점검까지 기다리지 않고 IT-OPS에게 알린다: 화면 알림(`sy_notice`)과 메일.

- 받는 처리(IF-AI-22)가 아니라 작업이 보낸다. 메일 서버가 느리거나 죽어도 경보 수신이 막히지 않고, 실패하면 다음 분에 다시 보낸다.
- 경보마다 한 번(`op_alert_notice`). 같은 분에 온 것은 메일 한 통으로 묶는다.
- 한 시간에 `OP_ALERT_MAIL_PER_HOUR`(6)통까지. 넘으면 기다렸다가 다음 메일에 모아 보낸다(화면 알림은 바로 남는다).
  경보가 쏟아질 때 메일함이 막혀 정작 중요한 것을 놓치지 않게 하려는 것이다.
- 견본 경보는 보내지 않는다. 받은 지 24시간이 지난 것도 보내지 않는다(그 사이 아침 점검이 알린다).
- 메일에는 **제목까지만** 싣고 내용(`detail`)은 허브 화면에서 보게 한다. 제목은 바깥에서 온 글일 수 있으므로:
  주입 의심(AI를 겨냥한 문구, 인터넷·메일 주소가 든 글)이면 출처만, 대외비(등급 3) 이상이면 분류만 싣는다. 줄바꿈과 제어 문자는 없앤다.
"""

from __future__ import annotations

import json
import unicodedata
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common.codes import code, code_name
from plant_common.settings import env_int

from ..au import services as au
from ..bf.services import SEND_FAIL, SEND_LOG, SEND_NONE, SEND_OK, SEND_PARTIAL, recipients
from ..sy.models import SyEmp, SyNotice
from ..sy.services import IT_OPS
from ..tl.route import is_suspect
from . import storm
from .models import OpAlert, OpAlertNotice

WAIT = "대기"
RETRY = (WAIT, SEND_FAIL, SEND_NONE)  # 아직 아무에게도 닿지 않은 것
SETTLED = "시드처리"  # 시연 서버 시드가 끝날 때 통지 없이 처리한 줄. RETRY에 없으므로 `notify_high`가 다시 보내지 않는다
KEEP = timedelta(hours=24)
PER_HOUR = 6
MAX_LINES = 10
MAX_ALERTS = 200  # 한 번에 다루는 경보 수
SECRET_GRADE = 3


def _plain(text: str | None, n: int) -> str:
    """한 줄로, 제어 문자 없이."""
    t = "".join(" " if unicodedata.category(c).startswith("C") else c for c in text or "")
    return " ".join(t.split())[:n]


def headline(a: OpAlert) -> str:
    source, category = code_name(a.source), _plain(a.category, 50) or "-"
    if is_suspect(a.title) or is_suspect(a.detail) or is_suspect(a.category):
        return f"[{source}] 주입 의심 문구가 든 경보(내용은 허브 화면에서만 봅니다)"
    if a.grade >= SECRET_GRADE:
        return f"[{source}] {category}(대외비 경보, 내용은 허브 화면에서만 봅니다)"
    return f"[{source}] {_plain(a.title, 200) or category}"


def _who(s: Session, ref: str | None) -> str | None:
    if not ref or is_suspect(ref):
        return None
    emp = s.get(SyEmp, ref) if len(ref) <= 20 else None
    return f"{emp.emp_name}({ref})" if emp is not None and emp.emp_name else _plain(ref, 50)


def _alert_lines(s: Session, i: int, a: OpAlert, note: str | None = None) -> list[str]:
    lines = [f"{i}. {headline(a)}"]
    facts = [f"발생 {a.occurred_at:%m-%d %H:%M}" if a.occurred_at else None]
    if a.grade < SECRET_GRADE:
        facts += [f"대상 {_plain(a.asset, 100)}" if a.asset and not is_suspect(a.asset) else None,
                  f"계정 {w}" if (w := _who(s, a.user_ref)) else None]
    lines.append("   " + " · ".join(x for x in facts if x))
    if note:
        lines.append(f"   앞서 알린 {note} 경보의 영향으로 보입니다.")
    return lines


def compose(s: Session, alerts: list[OpAlert]) -> tuple[str, str]:
    """(메일 제목, 본문). 새것이 앞이다. `[op.storm]`이 켜져 있고 공용 기반 경보와 그에 기대는 경보가 함께 있으면
    공용 기반을 앞에 두고 나머지를 "영향으로 보이는 경보"로 따로 적는다(AI 25 1절)."""
    st = storm.classify(s, alerts)
    more = f" 외 {len(alerts) - 1}건" if len(alerts) > 1 else ""
    lines = [f"심각도 상 경보 {len(alerts)}건을 받았습니다.", ""]
    notes = st.notes if st else {}
    if st and st.grouped:
        taken = {a.alert_seq for a in st.roots + st.affected}
        groups = [("원인으로 보이는 공용 기반 경보", st.roots), (f"영향으로 보이는 경보 {len(st.affected)}건", st.affected),
                  ("그 밖의 경보", [a for a in alerts if a.alert_seq not in taken])]
    else:
        groups = [(None, alerts)]
    i = 0
    for label, group in groups:
        if label and group and i < MAX_LINES:
            lines.append(f"[{label}]")
        for a in group:
            if i >= MAX_LINES:
                break
            i += 1
            lines += _alert_lines(s, i, a, notes.get(a.alert_seq))
    if len(alerts) > MAX_LINES:
        lines.append(f"그 밖에 {len(alerts) - MAX_LINES}건")
    lines += ["", "자세한 내용은 허브의 '운영 자료'(H09) 화면에서 봅니다. 허브 주소는 즐겨찾기로 여십시오(이 메일에는 링크를 넣지 않습니다)."]
    subject = st.title(headline(st.roots[0]), len(alerts)) if st and st.grouped else f"{headline(alerts[0])}{more}"
    return f"[AI 허브 긴급] {subject}"[:200], "\n".join(lines) + "\n"


def _mails_last_hour(s: Session, now) -> int:
    """지난 한 시간에 보낸 메일 수. 한 통으로 묶인 경보는 `mailed_at`이 같다."""
    return s.scalar(select(func.count(func.distinct(OpAlertNotice.mailed_at))).where(OpAlertNotice.mailed_at > now - timedelta(hours=1))) or 0


def _unnoticed_high(s: Session, now):
    """통지 줄이 아직 없는, `notify_high`가 새로 알릴 상 경보 조회."""
    return (select(OpAlert).outerjoin(OpAlertNotice, OpAlertNotice.alert_seq == OpAlert.alert_seq)
            .where(OpAlert.severity == code("1040", "상", session=s), OpAlert.sample.is_(False), OpAlert.received_at >= now - KEEP,
                   OpAlertNotice.alert_seq.is_(None)).order_by(OpAlert.alert_seq))


def settle_high(s: Session, reason: str) -> dict:
    """통지 줄이 없는 상 경보에 `시드처리` 줄을 넣어 `notify_high`가 보내지 않게 한다(시연 서버 시드의 끝 단계).

    시드 중에는 상시 작업자가 없어 시드가 만든 경보(예: 시드가 실제로 멈췄다 살린 ERP)에 통지 줄이 없다. 그대로 두면 상시 작업자가
    뜨자마자 이미 복구된 경보를 메일로 보낸다. 이미 줄이 있는 경보(재시도 대상 포함)는 건드리지 않고, 화면 알림도 만들지 않는다.
    {settled, pending}: 처리한 수, 처리 뒤에도 통지 대기인 수."""
    now = clock.now()
    alerts = list(s.scalars(_unnoticed_high(s, now)))
    for a in alerts:
        s.add(OpAlertNotice(alert_seq=a.alert_seq, noticed_at=now, mailed_at=None, result=SETTLED))
    if alerts:
        s.flush()
        au.record("경보통지생략", actor_kind=au.HUB, actor_id="CLI op settle-alerts", target=f"alert:{alerts[0].alert_seq}", result=SETTLED,
                  detail={"alerts": [a.alert_seq for a in alerts[:200]], "count": len(alerts), "reason": reason[:100]}, session=s)
    pending = len(s.scalars(_unnoticed_high(s, now)).all()) + (
        s.scalar(select(func.count()).select_from(OpAlertNotice).join(OpAlert, OpAlert.alert_seq == OpAlertNotice.alert_seq)
                 .where(OpAlert.severity == code("1040", "상", session=s), OpAlert.sample.is_(False), OpAlert.received_at >= now - KEEP,
                        OpAlertNotice.result.in_(RETRY))) or 0)
    return {"settled": len(alerts), "pending": pending}


def notify_high(s: Session) -> dict:
    """알릴 상 경보를 찾아 화면 알림을 남기고 메일을 보낸다. {new, mailed, result, waiting}"""
    now = clock.now()
    rows = s.execute(
        select(OpAlert, OpAlertNotice).outerjoin(OpAlertNotice, OpAlertNotice.alert_seq == OpAlert.alert_seq)
        .where(OpAlert.severity == code("1040", "상", session=s), OpAlert.sample.is_(False), OpAlert.received_at >= now - KEEP,
               or_(OpAlertNotice.alert_seq.is_(None), OpAlertNotice.result.in_(RETRY)))
        .order_by(OpAlert.alert_seq.desc()).limit(MAX_ALERTS)).all()
    if not rows:
        return {"new": 0, "mailed": 0, "result": None, "waiting": 0}
    alerts = [a for a, _ in rows]
    new = [a for a, n in rows if n is None]
    notices = [n for _, n in rows if n is not None]
    if new:
        for a in new:
            n = OpAlertNotice(alert_seq=a.alert_seq, noticed_at=now, result=WAIT)
            s.add(n)
            notices.append(n)
        more = f" 외 {len(new) - 1}건" if len(new) > 1 else ""
        st = storm.classify(s, new)
        title = st.title(headline(st.roots[0]), len(new)) if st and st.grouped else f"{headline(new[0])}{more}"
        s.add(SyNotice(to_group_cd=IT_OPS, kind="긴급경보", title=title[:200], created_at=now,
                       body=json.dumps({"alert_seqs": [a.alert_seq for a in new[:50]], "count": len(new), **(st.body_keys() if st else {})},
                                       ensure_ascii=False)))
        s.flush()
    if _mails_last_hour(s, now) >= max(1, env_int("OP_ALERT_MAIL_PER_HOUR", PER_HOUR, session=s)):
        return {"new": len(new), "mailed": 0, "result": WAIT, "waiting": len(alerts)}

    subject, body = compose(s, alerts)
    to = recipients(s)
    sent, errors = 0, []
    for emp_no, addr in to:
        try:
            mail.send(addr, subject, body)
            sent += 1
        except Exception as e:  # noqa: BLE001  한 사람의 실패가 나머지를 막지 않는다
            errors.append(f"{emp_no}: {type(e).__name__}"[:80])
    smtp = isinstance(mail.mailer(), mail.SmtpMailer)
    result = (SEND_NONE if not to else SEND_FAIL if not sent else SEND_PARTIAL if errors else SEND_OK if smtp else SEND_LOG)
    again = all(n.result == result for n in notices)  # 같은 까닭으로 또 못 보냄: 감사 기록을 분마다 쌓지 않는다
    for n in notices:
        n.result = result
        if sent:
            n.mailed_at = now
    if sent or not again:
        au.record("경보발송", actor_kind=au.HUB, actor_id="OP.ALERT.NOTIFY", target=f"alert:{alerts[0].alert_seq}", result=result,
                  detail={"alerts": [a.alert_seq for a in alerts[:50]], "count": len(alerts), "recipients": [e for e, _ in to], "sent": sent,
                          "relay": "smtp" if smtp else "log", "errors": errors[:5]}, session=s)
    return {"new": len(new), "mailed": len(alerts) if sent else 0, "result": result, "waiting": 0 if sent else len(alerts)}
