"""도구 실행 (AI 01 4.1절). 결과는 모두 `route.Shaper`를 거쳐 `{items[], counts, refs[]}`로 나간다.

- `ops.summary`: IF-AI-01을 `hub-to-{sys}`로 부르고 네 시스템을 합친다. 한 시스템이 실패해도 나머지는 돌려주고
  `counts.errors`에 적는다. 구역의 건수 칸은 숫자만 남긴다(`sanitize_counts`), 목록 항목은 하나하나 판정한다.
- `account.status`: IF-AI-02. 대상·요청자 사번은 **위임 토큰의 사번**으로 채운다(인자에 사번이 없다).
- `ops.backups`·`ops.alerts`·`ops.history`·`hub.status`: 허브 자신의 표.
- `ticket.forward`: IT-OPS 화면 알림(`sy_notice`). 정해진 칸만 받는다.
- `llm.converse`: 여기서 실행하지 않는다. 에이전트 API가 게이트웨이(`lg/gateway.py`, 01 4.2절)로 보낸다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid
from plant_common.integration.ai_read import parse_time

from ...system import SYSTEMS
from ..ag.services import AgentAuth, Delegation
from . import peers
from .registry import SEVERITIES
from .route import KIND_FREE, KIND_IDENT, KIND_OPS, Shaper, sanitize_counts

GRADE_INTERNAL, ORIGIN_OWN = 2, 1


@dataclass
class ToolContext:
    s: Session
    auth: AgentAuth
    delegation: Delegation | None
    scope: str
    tool_cd: str


def _since(args: dict, default_hours: int = 24) -> datetime:
    t = parse_time(args.get("since"), "since") if args.get("since") else None
    return t or (clock.now() - timedelta(hours=default_hours))


def _result(sh: Shaper, items: list[dict], **extra: Any) -> dict:
    counts = sh.counts.as_dict()
    counts.update(extra)
    return {"tool": sh.tool_cd, "items": items, "counts": counts, "refs": list(sh.refs)}


def _peer_error(resp_or_exc: Any) -> dict:
    if isinstance(resp_or_exc, peers.PeerUnavailable):
        return {"status": None, "code": "account_unusable", "message": resp_or_exc.reason}
    body = resp_or_exc.body if isinstance(resp_or_exc.body, dict) else {}
    return {"status": resp_or_exc.status, "code": body.get("code") or ("connection_error" if resp_or_exc.status is None else "error"),
            "message": body.get("message") or resp_or_exc.error or ""}


# ---------------------------------------------------------------- ops.summary (IF-AI-01)


def ops_summary(ctx: ToolContext, args: dict) -> dict:
    systems = [args["system"]] if args.get("system") else list(SYSTEMS)
    params = {k: args[k] for k in ("since", "until") if args.get(k)}
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    items: list[dict] = []
    per_system: dict[str, Any] = {}
    errors: dict[str, Any] = {}
    for sys_ in systems:
        try:
            resp = peers.call(ctx.s, peers.read_account_id(sys_), "IF-AI-01", "GET", f"/if/v1/{sys_}/ai/ops-summary",
                              params=params or None)
        except peers.PeerUnavailable as e:
            errors[sys_] = _peer_error(e)
            continue
        if not resp.ok or not isinstance(resp.body, dict):
            errors[sys_] = _peer_error(resp)
            continue
        sections = resp.body.get("sections") or {}
        kinds_by_sec = resp.body.get("field_kinds") or {}
        sec_counts: dict[str, Any] = {}
        for sec_name, sec in sections.items():
            if not isinstance(sec, dict):
                continue
            fk = kinds_by_sec.get(sec_name) or {}
            sec_counts[sec_name] = sanitize_counts({k: v for k, v in sec.items() if not isinstance(v, list)})
            for list_name, rows in sec.items():
                if not isinstance(rows, list):
                    continue
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    v = sh.shape(row, fk, grade=row.get("grade"), origin=row.get("origin"), source_system=sys_,
                                 section=f"{sec_name}.{list_name}",
                                 extra={"system": sys_, "section": sec_name, "list": list_name})
                    if v is not None:
                        items.append(v)
        per_system[sys_] = {"window": sanitize_window(resp.body.get("window")), "sections": sec_counts}
    return _result(sh, items, systems=per_system, errors=errors)


def sanitize_window(w: Any) -> dict | None:
    if not isinstance(w, dict):
        return None
    return {k: w.get(k) for k in ("since", "until") if isinstance(w.get(k), str) and len(w.get(k)) <= 40}


# ---------------------------------------------------------------- account.status (IF-AI-02)


def account_status(ctx: ToolContext, args: dict) -> dict:
    assert ctx.delegation is not None  # 위임이 필요한 도구(호출 전에 확인한다)
    emp_no = ctx.delegation.emp_no  # 대상은 위임 토큰의 사번이다. 에이전트가 넣은 값은 쓰지 않는다
    sys_ = args["system"]
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    try:
        resp = peers.call(ctx.s, peers.read_account_id(sys_), "IF-AI-02", "GET", f"/if/v1/{sys_}/ai/accounts/{emp_no}",
                          params={"req_emp_no": emp_no}, if_key=f"{emp_no}:{emp_no}")
    except peers.PeerUnavailable as e:
        return _result(sh, [], errors={sys_: _peer_error(e)})
    if not resp.ok or not isinstance(resp.body, dict):
        return _result(sh, [], errors={sys_: _peer_error(resp)})
    body = resp.body
    fk = body.get("field_kinds") or {}
    item = {k: v for k, v in body.items() if k not in ("system", "as_of", "field_kinds")}
    if body.get("emp_no") == emp_no:
        sh.bind(body.get("user_id"), emp_no)  # 이 한 건은 요청자 본인의 것이다
    v = sh.shape(item, fk, grade=body.get("grade"), origin=body.get("origin"), source_system=sys_, section="account",
                 extra={"system": sys_})
    return _result(sh, [v] if v else [], errors={})


# ---------------------------------------------------------------- ops.backups (op_backup_run)

BACKUP_KINDS = {"run_id": KIND_OPS, "kind": KIND_OPS, "target": KIND_OPS, "started_at": KIND_OPS, "ended_at": KIND_OPS,
                "result": KIND_OPS, "size_bytes": KIND_OPS, "file_count": KIND_OPS, "location": KIND_OPS,
                "checks": KIND_OPS, "rto_sec": KIND_OPS, "anchor_count": KIND_OPS, "message": KIND_FREE}


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


def backup_row(r) -> dict:
    try:
        checks = json.loads(r.checks) if r.checks else None
    except ValueError:
        checks = None
    try:
        anchors = len(json.loads(r.anchors)) if r.anchors else None
    except ValueError:
        anchors = None
    return {"run_id": r.run_id, "kind": code_name(r.kind), "target": r.target, "started_at": _iso(r.started_at),
            "ended_at": _iso(r.ended_at), "result": code_name(r.result), "size_bytes": r.size_bytes,
            "file_count": r.file_count, "location": code_name(r.location) if r.location else None, "checks": checks,
            "rto_sec": r.rto_sec, "anchor_count": anchors, "message": r.message}


def ops_backups(ctx: ToolContext, args: dict) -> dict:
    from ..op.models import OpBackupRun

    since = _since(args)
    s = ctx.s
    rows = list(s.scalars(select(OpBackupRun).where(or_(OpBackupRun.ended_at >= since, OpBackupRun.received_at >= since))
                          .order_by(OpBackupRun.received_at.desc()).limit(200)))
    restore = code("1042", "복구시험", session=s)
    last_rt = s.scalars(select(OpBackupRun).where(OpBackupRun.kind == restore)
                        .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(1)).first()
    if last_rt is not None and all(r.run_seq != last_rt.run_seq for r in rows):
        rows.append(last_rt)
    sh = Shaper(s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    items = [v for r in rows if (v := sh.shape(backup_row(r), BACKUP_KINDS, grade=GRADE_INTERNAL, origin=ORIGIN_OWN,
                                                source_system="hub", section="backup")) is not None]
    return _result(sh, items, since=since.isoformat(),
                   last_restore_test=last_rt.run_id if last_rt is not None else None)


# ---------------------------------------------------------------- ops.alerts (op_alert)

ALERT_KINDS = {"alert_seq": KIND_OPS, "source": KIND_OPS, "source_event_id": KIND_OPS, "severity": KIND_OPS,
               "category": KIND_OPS, "title": KIND_FREE, "detail": KIND_FREE, "asset": KIND_OPS, "user": KIND_IDENT,
               "occurred_at": KIND_OPS, "metrics": KIND_OPS, "sample": KIND_OPS}


def ops_alerts(ctx: ToolContext, args: dict) -> dict:
    from ..op.models import OpAlert

    s = ctx.s
    since = _since(args)
    floor = args.get("min_severity") or "중"
    wanted = {code("1040", n, session=s) for n in SEVERITIES[: SEVERITIES.index(floor) + 1]}
    rows = s.scalars(select(OpAlert).where(OpAlert.severity.in_(wanted),
                                           or_(OpAlert.occurred_at >= since, OpAlert.received_at >= since))
                     .order_by(OpAlert.occurred_at.desc(), OpAlert.alert_seq.desc()).limit(200))
    sh = Shaper(s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    items = []
    for r in rows:
        try:
            metrics = json.loads(r.metrics) if r.metrics else None
        except ValueError:
            metrics = None
        row = {"alert_seq": r.alert_seq, "source": code_name(r.source), "source_event_id": r.source_event_id,
               "severity": code_name(r.severity), "category": r.category, "title": r.title, "detail": r.detail,
               "asset": r.asset, "user": r.user_ref, "occurred_at": _iso(r.occurred_at),
               "metrics": sanitize_counts(metrics) if isinstance(metrics, dict) else None, "sample": bool(r.sample)}
        v = sh.shape(row, ALERT_KINDS, grade=r.grade, origin=ORIGIN_OWN, source_system="hub", section="alert")
        if v is not None:
            items.append(v)
    return _result(sh, items, since=since.isoformat(), min_severity=floor)


# ---------------------------------------------------------------- ops.history (op_check_log)

HISTORY_KINDS = {k: KIND_OPS for k in ("check_id", "asset", "level_first", "level_last", "worst", "changes", "last_at", "every_sec", "stale", "values")}
HISTORY_MAX = timedelta(hours=48)
MAX_CHANGES = 20


def ops_history(ctx: ToolContext, args: dict) -> dict:
    """점검마다 한 줄. 점검 이력에는 숫자와 단계만 있다(주소·계정·제목은 남기지 않는다, op/interfaces/ops.py `LOG_KEYS`)."""
    from ..op.models import OpCheckLog
    from ..op.monitor import RANK, SLACK_SEC

    s, now = ctx.s, clock.now()
    since = parse_time(args["since"], "since")
    until = min(parse_time(args["until"], "until") if args.get("until") else now, now)
    if until <= since or until - since > HISTORY_MAX:
        raise Invalid("since~until은 0보다 길고 48시간 이하입니다.", code="invalid_args")
    by_check: dict[str, list] = {}
    for r in s.execute(select(OpCheckLog.at, OpCheckLog.check_id, OpCheckLog.asset, OpCheckLog.level, OpCheckLog.every_sec, OpCheckLog.vals)
                       .where(OpCheckLog.at >= since, OpCheckLog.at <= until).order_by(OpCheckLog.at, OpCheckLog.log_seq)):
        by_check.setdefault(r.check_id, []).append(r)
    sh = Shaper(s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    items = []
    for cid, rows in sorted(by_check.items()):
        changes = [{"at": _iso(b.at), "from": a.level, "to": b.level} for a, b in zip(rows, rows[1:]) if a.level != b.level]
        series: dict[str, list] = {}
        for r in rows:
            for k, v in (json.loads(r.vals) if r.vals else {}).items():
                series.setdefault(k, []).append(v)
        last = rows[-1]
        row = {"check_id": cid, "asset": last.asset, "level_first": rows[0].level, "level_last": last.level,
               "worst": max((r.level for r in rows), key=RANK.__getitem__), "changes": changes[-MAX_CHANGES:], "last_at": _iso(last.at),
               "every_sec": last.every_sec, "stale": (until - last.at).total_seconds() > 2 * last.every_sec + SLACK_SEC,
               "values": {k: {"first": v[0], "min": min(v), "max": max(v), "last": v[-1]} for k, v in series.items()}}
        v = sh.shape(row, HISTORY_KINDS, grade=GRADE_INTERNAL, origin=ORIGIN_OWN, source_system="hub", section="history")
        if v is not None:
            items.append(v)
    return _result(sh, items, since=_iso(since), until=_iso(until))


# ---------------------------------------------------------------- hub.status


def hub_status_data(s: Session) -> dict:
    from ..ag.models import AgAgent
    from ..au import services as au
    from ..au.models import AuAnchor, AuEvent
    from ..sy.models import SyJob, SyJobRun

    now = clock.now()
    since = now - timedelta(hours=24)
    failed = []
    for r, j in s.execute(select(SyJobRun, SyJob).join(SyJob, SyJob.job_seq == SyJobRun.job_seq)
                          .where(SyJobRun.started_at >= since, SyJobRun.hub_result == "실패")
                          .order_by(SyJobRun.started_at.desc()).limit(20)):
        failed.append({"job": j.task_name, "started_at": _iso(r.started_at)})
    last_anchor = s.scalars(select(AuAnchor).order_by(AuAnchor.anchor_seq.desc()).limit(1)).first()
    collected, collected_at = au.collected_upto(s)
    # 백업 서버가 가져간 앵커 개수(아침 점검 "앵커 수거 n개", 02 7.2절). 순번이 1부터 이어지지 않아도 맞게 센다
    collected_count = int(s.scalar(select(func.count()).select_from(AuAnchor).where(AuAnchor.anchor_seq <= collected)) or 0) \
        if collected else 0
    agg = {"tool_calls": 0, "sent": 0, "meta_only": 0, "excluded": 0, "suspect": 0, "refused": 0}
    for ev in s.scalars(select(AuEvent).where(AuEvent.event == "도구호출", AuEvent.at >= since)):
        agg["tool_calls"] += 1
        if ev.result != "성공":
            agg["refused"] += 1
            continue
        try:
            d = json.loads(ev.detail or "{}")
        except ValueError:
            continue
        for k in ("sent", "meta_only", "excluded", "suspect"):
            agg[k] += int(d.get(k) or 0)
    leak = int(s.scalar(select(func.count()).select_from(AuEvent).where(AuEvent.event == "글거름", AuEvent.at >= since)) or 0)
    suspended = [a.agent_cd for a in s.scalars(select(AgAgent).where(AgAgent.status == code("1030", "정지", session=s)))]
    from ..lg import gateway

    lg = gateway.status(s)
    sw, br, calls = lg["switch"], lg["breaker"], lg["calls_24h"]
    llm_agg = {"llm_sent": 0, "llm_meta_only": 0, "llm_excluded": 0, "llm_suspect": 0, "llm_filtered": 0,
               "llm_output_removed": 0}
    for ev in s.scalars(select(AuEvent).where(AuEvent.event == "LLM호출", AuEvent.at >= since, AuEvent.result == "성공")):
        try:
            d = json.loads(ev.detail or "{}")
        except ValueError:
            continue
        for k, dk in (("llm_sent", "sent"), ("llm_meta_only", "meta_only"), ("llm_excluded", "excluded"),
                      ("llm_suspect", "suspects"), ("llm_filtered", "filtered"), ("llm_output_removed", "output_removed")):
            llm_agg[k] += int(d.get(dk) or 0)
    anchor_uncollected = bool(last_anchor and collected < last_anchor.anchor_seq
                              and last_anchor.anchored_at < now - timedelta(hours=1))
    return {
        "as_of": now.isoformat(),
        "job_failures": failed,
        "job_failure_count": len(failed),
        "last_verify": au.last_verify(s),
        "last_anchor_seq": last_anchor.anchor_seq if last_anchor else None,
        "last_anchor_at": _iso(last_anchor.anchored_at) if last_anchor else None,
        "anchor_collected_upto": collected or None,
        "anchor_collected_at": _iso(collected_at),
        "anchor_collected_count": collected_count,
        "anchor_uncollected_over_1h": anchor_uncollected,
        "llm_enabled": sw["enabled"],
        # 누가 바꿨는지(사번)는 싣지 않는다: 이 칸은 모두 운영 칸이라 가명 토큰을 거치지 않는다
        "llm_switch": {"enabled": sw["enabled"], "file_enabled": sw["file_enabled"], "screen_enabled": sw["screen_enabled"],
                       "changed_at": sw["changed_at"]},
        "llm_breaker": br["state"],
        "llm_breaker_detail": {"provider": br["provider"], "changed_at": br["changed_at"], "open_until": br["open_until"]},
        "suspended_agents": suspended,
        "gateway_24h": {**agg, **llm_agg, "leak_suspect": leak, "quota_exhausted": calls["quota_exceeded"],
                        "llm_calls": calls["total"], "llm_ok": calls["ok"], "llm_provider_fail": calls["provider_fail"],
                        "llm_disabled": calls["disabled"], "llm_breaker_refused": calls["breaker_open"]},
    }


HUB_STATUS_KINDS = {k: KIND_OPS for k in (
    "as_of", "job_failures", "job_failure_count", "last_verify", "last_anchor_seq", "last_anchor_at",
    "anchor_collected_upto", "anchor_collected_at", "anchor_collected_count", "anchor_uncollected_over_1h", "llm_enabled", "llm_switch",
    "llm_breaker", "llm_breaker_detail", "suspended_agents", "gateway_24h")}


def hub_status(ctx: ToolContext, args: dict) -> dict:
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    v = sh.shape(hub_status_data(ctx.s), HUB_STATUS_KINDS, grade=GRADE_INTERNAL, origin=ORIGIN_OWN, source_system="hub",
                 section="hub")
    return _result(sh, [v] if v else [])


# ---------------------------------------------------------------- ticket.forward


def ticket_forward(ctx: ToolContext, args: dict) -> dict:
    from ..sy.models import SyNotice

    assert ctx.delegation is not None
    body = {"system": args["system"], "symptom_kind": args["symptom_kind"], "occurred_at": args.get("occurred_at")}
    n = SyNotice(to_group_cd="IT-OPS", kind="티켓", title=f"헬프데스크 이관: {args['system']} {args['symptom_kind']}",
                 body=json.dumps(body, ensure_ascii=False), conversation_seq=ctx.delegation.conversation_seq,
                 agent_cd=ctx.auth.agent_cd, from_emp_no=ctx.delegation.emp_no, created_at=clock.now())
    ctx.s.add(n)
    ctx.s.flush()
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    fk = {"notice_seq": KIND_OPS, "system": KIND_OPS, "symptom_kind": KIND_OPS, "occurred_at": KIND_OPS}
    v = sh.shape({"notice_seq": n.notice_seq, **body}, fk, grade=GRADE_INTERNAL, origin=ORIGIN_OWN, source_system="hub",
                 section="ticket")
    return _result(sh, [v] if v else [])


# `llm.converse`는 여기 없다: 에이전트 API가 게이트웨이(`lg/gateway.py`)로 보낸다(감사 사건도 `LLM호출`).
RUNNERS = {
    "ops.summary": ops_summary,
    "account.status": account_status,
    "ops.backups": ops_backups,
    "ops.alerts": ops_alerts,
    "ops.history": ops_history,
    "hub.status": hub_status,
    "ticket.forward": ticket_forward,
}
