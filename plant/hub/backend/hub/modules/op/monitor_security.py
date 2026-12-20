"""모니터링 화면의 "보안 점검" 탭 자료(AI 31). 지금 있는 점검과 경보를 보안 묶음으로 모아 보일 뿐이고, 새 판정은 만들지 않는다.

- 수집기 점검(`fw:`·`remote:`·`mailauth:`·`dlp:`·`cert:`)은 `monitor`의 지금 상태(오래됨 포함)를 그대로 쓴다.
- 허브 경보 가운데 상태형(`hub:retired:*`)은 점검 ID마다 가장 나중 경보의 단계로 본다(`watch.last_levels`).
  사건형(`hub:remote:*`·`hub:change:*`)은 상태가 없으므로 묶음 상태에 넣지 않고 최근 24시간 건수와 줄로만 보인다.
- **설정되지 않은 것은 정상으로 보이지 않게** `off` 줄로 적는다. 수집기 점검은 그 묶음의 점검이 하나도 없을 때,
  허브 판정은 `[op.watch]`의 `remote_accounts`·`change_hosts`가 빈 목록이거나 감시가 꺼졌을 때, `[op.accounts]`가 꺼졌을 때다.
- 경보는 실제 자료만 본다(`drill.real`, 모니터링이 쓰는 가르기와 같다).
- 계정 묶음에는 사번만 보인다(경보가 이름을 싣지 않는다, AI 26).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common.codes import code_name

from ..sy.models import SyJob, SyJobRun
from . import accounts, watch
from .drill import real
from .models import OpAlert, OpInvestigationAlert
from .monitor import HIGH, OK, RANK, STALE, _iso

OFF, NONE = "설정되지 않음", "점검 없음"
RECENT_HOURS = 24
EVENT_ROWS = 10  # 사건형 경보를 줄로 보이는 수
CHECK_ROWS = 40  # 묶음 하나에 보이는 점검 줄의 상한(나쁜 것부터)

# 이 탭이 보지 않는 것(AI 21 2.3절에서 "없음·해당 없음"인 것). 서버 상수 한 곳이다.
ABSENT = (
    {"label": "EDR·백신", "why": "연동하지 않기로 한 영역입니다."},
    {"label": "패치와 지원 종료 버전", "why": "대조하는 곳이 없습니다."},
    {"label": "AD 계정과 이벤트", "why": "수집기가 읽지 않습니다. Prometheus 규칙만 있습니다."},
    {"label": "이상 국가·이동 불가능 로그인", "why": "판정하지 않습니다."},
)

# (키, 이름, 수집기 점검 머리들, 허브 경보 머리들)
GROUPS = (
    ("fw", "침입 시도", ("fw:",), ()),
    ("remote", "원격 접속", ("remote:",), ("hub:remote:",)),
    ("mail", "메일", ("mailauth:",), ()),
    ("dlp", "자료 반출", ("dlp:",), ()),
    ("account", "계정", (), ("hub:retired:",)),
    ("change", "변경과 인증서", ("cert:",), ("hub:change:",)),
)
COLLECTOR_NAME = {"fw": "방화벽", "remote": "원격 접속 기록", "mail": "메일 인증", "dlp": "DLP", "change": "인증서"}


def _shown(c: dict) -> str:
    return STALE if c["stale"] and RANK[c["level"]] < RANK[STALE] else c["level"]


def _off(rid: str, kind: str, title: str) -> dict:
    return {"kind": kind, "id": rid, "level": OFF, "title": title, "at": None, "off": True}


def _job_row(s: Session, task: str, rid: str, title: str) -> dict:
    """허브가 스스로 판정하는 줄(사건이 없어도 판정이 도는지 보이게)의 마지막 정상 실행 시각."""
    at = s.scalar(select(func.max(SyJobRun.ended_at)).join(SyJob, SyJob.job_seq == SyJobRun.job_seq)
                  .where(SyJob.task_name == task, SyJobRun.hub_result.in_(watch.GOOD), SyJobRun.ended_at.is_not(None)))
    if at is None:
        return {"kind": "alert", "id": rid, "level": NONE, "title": f"{title}: 아직 한 번도 돌지 않았습니다", "at": None}
    return {"kind": "alert", "id": rid, "level": OK, "title": title, "at": _iso(at)}


def _inv_for_check(s: Session, cid: str) -> int | None:
    return s.scalar(select(OpInvestigationAlert.inv_seq).join(OpAlert, OpAlert.alert_seq == OpInvestigationAlert.alert_seq)
                    .where(OpAlert.source_event_id.startswith(f"{cid}|", autoescape=True), real(OpAlert)).order_by(OpAlert.alert_seq.desc()).limit(1))


def _level_of(metrics: str | None) -> str:
    try:
        return json.loads(metrics or "{}").get("level") or HIGH
    except ValueError:
        return HIGH


def security_data(s: Session, checks: list[dict], now: datetime) -> dict:
    """`{groups[{key, label, level, recent_24h, rows[]}], absent[]}`. `checks`는 `monitor.check_json`의 점검 모두."""
    wc, ac = watch.current(), accounts.current()
    heads = [h for _, _, c, a in GROUPS for h in (*c, *a)]
    since = now - timedelta(hours=RECENT_HOURS)
    recent = list(s.execute(select(OpAlert.alert_seq, OpAlert.source_event_id, OpAlert.title, OpAlert.occurred_at, OpAlert.metrics)
                            .where(or_(OpAlert.category != "요약", OpAlert.category.is_(None)), OpAlert.occurred_at >= since, real(OpAlert),
                                   or_(*[OpAlert.source_event_id.startswith(h, autoescape=True) for h in heads]))
                            .order_by(OpAlert.occurred_at.desc(), OpAlert.alert_seq.desc())))
    inv_of = {a: i for a, i in s.execute(select(OpInvestigationAlert.alert_seq, OpInvestigationAlert.inv_seq)
                                         .where(OpInvestigationAlert.alert_seq.in_([r.alert_seq for r in recent])))} if recent else {}
    levels = watch.last_levels(s)
    hub_on = wc.enabled
    out = []
    for key, label, c_heads, a_heads in GROUPS:
        mine = [c for c in checks if c["check_id"].startswith(c_heads)] if c_heads else []
        rows: list[dict] = []
        # 수집기 점검: 나쁜 것부터
        for c in sorted(mine, key=lambda c: (-RANK[_shown(c)], c["check_id"]))[:CHECK_ROWS]:
            row = {"kind": "check", "id": c["check_id"], "level": c["level"], "title": c["title"], "at": c["checked_at"], "stale": c["stale"]}
            if _shown(c) != OK and (inv := _inv_for_check(s, c["check_id"])) is not None:
                row["inv_seq"] = inv
            rows.append(row)
        if c_heads and not mine:
            rows.append(_off(c_heads[0].rstrip(":"), "check", f"{COLLECTOR_NAME[key]} 점검이 설정되지 않았습니다"))
        # 허브 판정
        events: list[dict] = []
        if key == "remote":
            if not wc.remote_accounts or not hub_on:
                rows.append(_off("hub:remote", "alert", "외부 업체 계정 접속 판정이 설정되지 않았습니다"))
            else:
                rows.append(_job_row(s, watch.JOB_TASK, "hub:remote", "외부 업체 계정 접속 판정"))
        elif key == "change":
            if not wc.change_hosts or not hub_on:
                rows.append(_off("hub:change", "alert", "설정 파일 변경 판정이 설정되지 않았습니다"))
            else:
                rows.append(_job_row(s, watch.JOB_TASK, "hub:change", "설정 파일 변경 판정"))
        elif key == "account":
            if not ac.enabled:
                rows.append(_off("hub:retired", "alert", "퇴직자 계정 대조가 설정되지 않았습니다"))
            else:
                rows.append(_job_row(s, "OP.ACCOUNTS", "hub:retired", "퇴직자 계정 대조"))
                for cid, (level, title) in sorted(levels.items()):
                    if not cid.startswith(accounts.PREFIX) or level == OK:
                        continue
                    last = s.execute(select(OpAlert.alert_seq, OpAlert.occurred_at).where(OpAlert.source_event_id.startswith(f"{cid}|", autoescape=True))
                                     .order_by(OpAlert.alert_seq.desc()).limit(1)).first()
                    row = {"kind": "alert", "id": cid, "level": level, "title": title or cid, "at": _iso(last.occurred_at) if last else None}
                    if last and (inv := s.scalar(select(OpInvestigationAlert.inv_seq).where(OpInvestigationAlert.alert_seq == last.alert_seq))) is not None:
                        row["inv_seq"] = inv
                    rows.append(row)
        # 묶음 상태: 점검이 낸 단계와 상태형 허브 경보 중 가장 나쁜 것. 사건형은 넣지 않는다
        live = [r for r in rows if not r.get("off")]
        ranked = [(STALE if r.get("stale") and RANK.get(r["level"], 0) < RANK[STALE] else r["level"]) for r in live]
        ranked = [x for x in ranked if x in RANK]
        level = OFF if not live else max(ranked, key=RANK.__getitem__) if ranked else NONE
        # 사건형 경보 줄과 건수
        count = 0
        for r in recent:
            sid = r.source_event_id
            if not sid.startswith((*c_heads, *a_heads)) or _level_of(r.metrics) == OK:  # 복구 경보는 세지 않는다
                continue
            count += 1
            if sid.startswith(("hub:remote:", "hub:change:")) and len(events) < EVENT_ROWS:
                e = {"kind": "alert", "id": sid, "level": HIGH, "title": r.title or sid, "at": _iso(r.occurred_at)}
                if (inv := inv_of.get(r.alert_seq)) is not None:
                    e["inv_seq"] = inv
                events.append(e)
        out.append({"key": key, "label": label, "level": level, "recent_24h": count, "rows": rows + events})
    return {"groups": out, "absent": [dict(a) for a in ABSENT]}
