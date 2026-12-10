"""01이 추출을 맡는 일일 알림의 대상 추출 처리 (MES 01 7.12절 규칙 표의 일일 규칙).

`NT.DAILY`(`services.nt_daily`)가 부른다. 기준일은 배치가 도는 날이다.

| 규칙 | 대상 | 수신자 |
|---|---|---|
| `SY-TERM-EXPIRE` | 사용 중인 POP 단말 가운데 키가 기준일부터 30일 안에 만료되는 것. 단말마다 한 번만(이미 알린 만료일은 다시 알리지 않는다) | `SYSADMIN` |
| `SY-DOC-DENIED` | 기준일 전날 하루의 문서 열람 거부 건수(있을 때만) | `AUDIT` |
| `IF-HOLD-AGED` | `if.hold_aged_hours`(24시간)를 넘은 보류 수신 건수(있을 때만) | `SYSADMIN` |

`IF-MD-MISSING`은 즉시 규칙이다(05:00 `SY.MD.CHECK`가 `nt_put`을 부른다). `SY-TERM-UNKNOWN`·`SY-PIN-LOCKED` 같은 즉시 규칙의
`nt_put` 호출은 그 사건을 처리하는 코드(POP 단말 확인·PIN 처리)가 맡는다.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import func, select

from plant_common import clock

from ..ifm.models import IfOutbox
from ..sy.models import SyDocViewLog, SyPopTerminal
from ..sy.services import code, env_int, group_members
from .models import NtItem, NtRule
from .services import nt_extractor

TERM_EXPIRE_DAYS = 30


@nt_extractor("SY-TERM-EXPIRE")
def term_expire(base_date):
    s = _session()
    rule_seq = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "SY-TERM-EXPIRE"))
    admins = [("U", u) for u in group_members("SYSADMIN", session=s)]
    if not admins:
        return []
    until = datetime.combine(base_date + timedelta(days=TERM_EXPIRE_DAYS + 1), time.min)
    terms = s.scalars(select(SyPopTerminal).where(SyPopTerminal.status == code("1505", "사용", session=s),
                                                  SyPopTerminal.key_expires_at.is_not(None),
                                                  SyPopTerminal.key_expires_at < until).order_by(SyPopTerminal.term_no))
    out = []
    for t in terms:
        exp = t.key_expires_at.date()
        if exp < base_date:
            continue  # 이미 만료된 단말은 사용 중 상태에서 로그인이 막히므로 여기서 알리지 않는다
        key = f"term:{t.term_seq}:{exp.isoformat()}"
        if s.scalar(select(NtItem.item_seq).where(NtItem.rule_seq == rule_seq, NtItem.dedup_key == key).limit(1)):
            continue  # 단말마다 한 번만
        out.append((admins, {"plant_seq": t.plant_seq, "ref_table": "sy_pop_terminal", "ref_seq": t.term_seq,
                             "sec_grade": "사내"},
                    {"term_no": t.term_no, "term_name": t.term_name, "expires_on": exp.isoformat(),
                     "days": (exp - base_date).days}, key, None, None))
    return out


@nt_extractor("SY-DOC-DENIED")
def doc_denied(base_date):
    s = _session()
    day = datetime.combine(base_date - timedelta(days=1), time.min)
    n = s.scalar(select(func.count()).select_from(SyDocViewLog).where(
        SyDocViewLog.result == code("1513", "거부", session=s), SyDocViewLog.viewed_at >= day,
        SyDocViewLog.viewed_at < day + timedelta(days=1))) or 0
    audit = [("U", u) for u in group_members("AUDIT", session=s)]
    if not n or not audit:
        return []
    return [(audit, {"ref_table": "sy_doc_view_log", "sec_grade": "사내"},
             {"date": day.date().isoformat(), "count": int(n)}, f"denied:{day.date().isoformat()}", None, None)]


@nt_extractor("IF-HOLD-AGED")
def hold_aged(base_date):
    s = _session()
    hours = env_int("if.hold_aged_hours", 24, session=s)
    cutoff = clock.now() - timedelta(hours=hours)
    q = select(func.count(), func.min(IfOutbox.created_at)).where(
        IfOutbox.direction == code("1517", "받음", session=s), IfOutbox.state == code("1516", "보류", session=s),
        IfOutbox.created_at < cutoff)
    n, oldest = s.execute(q).one()
    admins = [("U", u) for u in group_members("SYSADMIN", session=s)]
    if not n or not admins:
        return []
    return [(admins, {"ref_table": "if_outbox", "sec_grade": "사내"},
             {"count": int(n), "hours": hours, "oldest": oldest.strftime("%Y-%m-%d %H:%M") if oldest else ""},
             f"hold-aged:{base_date.isoformat()}", None, None)]


def _session():
    from plant_common.db import current_session

    return current_session()
