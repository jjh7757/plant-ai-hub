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
import re
from collections import Counter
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
from ..op.models import RECORD_KEEP_HOURS
from . import peers
from .registry import SEVERITIES
from .route import KIND_FREE, KIND_IDENT, KIND_OPS, SENT, Shaper, active_rules, judge, reveal, sanitize_counts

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


LOG_ROW_LIMIT = 600


def ops_backups(ctx: ToolContext, args: dict) -> dict:
    from ..op.models import OpBackupRun

    since = _since(args)
    s = ctx.s
    in_window = or_(OpBackupRun.ended_at >= since, OpBackupRun.received_at >= since)
    log_kind = code("1042", "로그", session=s)
    # 로그 백업은 30분마다(5개 DB, 하루 약 240줄) 쌓여 한 상한으로 같이 자르면 전체·파일 백업 줄이 밀려난다("성공한 전체 백업 없음" 오경보).
    # 그래서 로그가 아닌 줄과 로그 줄에 각자 상한을 건다. 로그 상한은 하루치(약 240줄)를 넉넉히 덮는다.
    rows = list(s.scalars(select(OpBackupRun).where(in_window, OpBackupRun.kind != log_kind)
                          .order_by(OpBackupRun.received_at.desc()).limit(200)))
    rows += list(s.scalars(select(OpBackupRun).where(in_window, OpBackupRun.kind == log_kind)
                           .order_by(OpBackupRun.received_at.desc()).limit(LOG_ROW_LIMIT)))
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
# AI 12 5.3절(D3, `[lg.investigate] prior_cases`가 켜졌을 때만): 그 경보를 다룬 조사 건의 상태. 조사한 적 없는 경보에는 이 칸이 없다
INV_KINDS = {k: KIND_OPS for k in ("inv_seq", "inv_status", "inv_done_at", "inv_likelihood", "inv_verdict", "inv_actions", "inv_this")}
INV_STATUS = {"대기": "조사중", "조사중": "조사중", "완료": "완료", "실패": "실패"}


def _prior_cases(s: Session, seqs: list[int], scope: str) -> dict[int, dict]:
    """경보 번호 → 그 경보를 다룬 조사 건의 `inv_*` 칸. 결론 글은 싣지 않는다(가명 토큰이 조사마다 따로라 다른 사람을 가리킬 수 있고,
    모델이 쓴 글이 다음 모델의 입력이 되면 오답이 건너간다)."""
    from ..op.investigate import scope_of
    from ..op.models import OpAction, OpInvestigation, OpInvestigationAlert

    if not seqs:
        return {}
    pairs = s.execute(select(OpInvestigationAlert.alert_seq, OpInvestigation)
                      .join(OpInvestigation, OpInvestigation.inv_seq == OpInvestigationAlert.inv_seq)
                      .where(OpInvestigationAlert.alert_seq.in_(seqs))).all()
    acts: dict[int, list[str]] = {}
    for a in s.scalars(select(OpAction).where(OpAction.inv_seq.in_({v.inv_seq for _, v in pairs})).order_by(OpAction.requested_at, OpAction.action_seq)):
        acts.setdefault(a.inv_seq, []).append(f"{a.kind}:{a.op}:{a.state} {_iso(a.requested_at)}")
    out = {}
    for alert_seq, v in pairs:
        info: dict[str, Any] = {"inv_seq": v.inv_seq, "inv_status": INV_STATUS.get(v.status, v.status), "inv_this": scope_of(v) == scope,
                                "inv_actions": acts.get(v.inv_seq, [])}
        if v.done_at is not None:
            info["inv_done_at"] = _iso(v.done_at)
        try:
            causes = json.loads(v.causes) if v.causes else []
        except ValueError:
            causes = []
        if causes and isinstance(causes[0], dict) and causes[0].get("likelihood"):
            info["inv_likelihood"] = causes[0]["likelihood"]
        if v.verdict:
            info["inv_verdict"] = v.verdict
        out[alert_seq] = info
    return out


def ops_alerts(ctx: ToolContext, args: dict) -> dict:
    from ..lg import config as lgconfig
    from ..op import drill
    from ..op.models import OpAlert

    s = ctx.s
    since = _since(args)
    floor = args.get("min_severity") or "중"
    wanted = {code("1040", n, session=s) for n in SEVERITIES[: SEVERITIES.index(floor) + 1]}
    rows = s.scalars(select(OpAlert).where(OpAlert.severity.in_(wanted), drill.only_alerts(s, ctx.scope),
                                           or_(OpAlert.occurred_at >= since, OpAlert.received_at >= since))
                     .order_by(OpAlert.occurred_at.desc(), OpAlert.alert_seq.desc()).limit(200))
    sh = Shaper(s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    items = []
    rows = list(rows)
    prior = _prior_cases(s, [r.alert_seq for r in rows], ctx.scope) if lgconfig.current().investigate.prior_cases else None
    kinds = {**ALERT_KINDS, **INV_KINDS} if prior is not None else ALERT_KINDS
    for r in rows:
        try:
            metrics = json.loads(r.metrics) if r.metrics else None
        except ValueError:
            metrics = None
        row = {"alert_seq": r.alert_seq, "source": code_name(r.source), "source_event_id": r.source_event_id,
               "severity": code_name(r.severity), "category": r.category, "title": r.title, "detail": r.detail,
               "asset": r.asset, "user": r.user_ref, "occurred_at": _iso(r.occurred_at),
               "metrics": sanitize_counts(metrics) if isinstance(metrics, dict) else None, "sample": bool(r.sample)}
        if prior and r.alert_seq in prior:
            row |= prior[r.alert_seq]
        v = sh.shape(row, kinds, grade=r.grade, origin=ORIGIN_OWN, source_system="hub", section="alert")
        if v is not None:
            items.append(v)
    return _result(sh, items, since=since.isoformat(), min_severity=floor)


# ---------------------------------------------------------------- ops.history (op_check_log)

HISTORY_KINDS = {k: KIND_OPS for k in ("check_id", "asset", "level_first", "level_last", "worst", "changes", "last_at", "every_sec", "samples", "stale", "values")}
HISTORY_MAX = timedelta(hours=48)
MAX_CHANGES = 20


def ops_history(ctx: ToolContext, args: dict) -> dict:
    """점검마다 한 줄. 점검 이력에는 숫자와 단계만 있다(주소·계정·제목은 남기지 않는다, op/interfaces/ops.py `LOG_KEYS`)."""
    from ..op import drill
    from ..op.models import OpCheckLog
    from ..op.monitor import RANK, SLACK_SEC

    s, now = ctx.s, clock.now()
    since = parse_time(args["since"], "since")
    until = min(parse_time(args["until"], "until") if args.get("until") else now, now)
    if until <= since or until - since > HISTORY_MAX:
        raise Invalid("since~until은 0보다 길고 48시간 이하입니다.", code="invalid_args")
    by_check: dict[str, list] = {}
    for r in s.execute(select(OpCheckLog.at, OpCheckLog.check_id, OpCheckLog.asset, OpCheckLog.level, OpCheckLog.every_sec, OpCheckLog.vals)
                       .where(OpCheckLog.at >= since, OpCheckLog.at <= until, drill.only(s, ctx.scope, OpCheckLog)).order_by(OpCheckLog.at, OpCheckLog.log_seq)):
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
               "every_sec": last.every_sec, "samples": len(rows), "stale": (until - last.at).total_seconds() > 2 * last.every_sec + SLACK_SEC,
               "values": {k: {"first": v[0], "min": min(v), "max": max(v), "last": v[-1]} for k, v in series.items()}}
        v = sh.shape(row, HISTORY_KINDS, grade=GRADE_INTERNAL, origin=ORIGIN_OWN, source_system="hub", section="history")
        if v is not None:
            items.append(v)
    return _result(sh, items, since=_iso(since), until=_iso(until))


# ---------------------------------------------------------------- rec.* (op_record, AI 06 3절)

REC_DEFAULT = timedelta(hours=6)
REC_SHOW, REC_SHOW_WIDE = 20, 60  # 보여 주는 가장 최근 건수(rec.processes·rec.sources는 넓게)
REC_GROUPS = 10
REC_SCAN = 2000  # contains로 찾을 때 글을 가려 대조하는 후보의 상한(조건에 맞는 가장 최근 것부터)
REC_GROUP_FETCH = 1000  # 묶음을 SQL로 셀 때 가져오는 원시 묶음 상한(계정 토큰으로 합치기 전)
REC_TOKEN = re.compile(r"P\d{3,}")
# 표시 항목의 칸 이름 → op_record 속성. 이 밖의 칸은 같은 이름이다
REC_ATTR = {"user": "user_ref", "text": "body", "values": "vals"}


def _ieq(col, v: str):
    return func.lower(col) == v.lower()


def _rec_span(args: dict, now: datetime) -> tuple[datetime, datetime]:
    """since·until은 보관 기간(48시간) 안이다. 없으면 최근 6시간. 보관 기간보다 이른 since는 그 끝으로 당긴다(몇 초 차이로 거절하지 않는다)."""
    floor = now - timedelta(hours=RECORD_KEEP_HOURS)
    until = min(parse_time(args["until"], "until") if args.get("until") else now, now)
    since = max(parse_time(args["since"], "since") if args.get("since") else until - REC_DEFAULT, floor)
    if until <= since:
        raise Invalid(f"until은 since보다 뒤이고 {_iso(floor)} 이후여야 합니다.", code="invalid_args")
    return since, until


def _rec_user(ctx: ToolContext, sh: Shaper, token: Any):
    """`user`는 이 실행에서 받은 가명 토큰(P001)만 받는다. 허브가 원값으로 되돌려, 같은 사람으로 묶이는 모든 원래 값(사번·메일·성명)을 찾는다."""
    from ..op.models import OpRecord as R

    orig = reveal(ctx.s, ctx.scope, token) if isinstance(token, str) and REC_TOKEN.fullmatch(token) else None
    if orig is None:
        raise Invalid("user는 이 실행에서 받은 가명 토큰(P001 꼴)만 받습니다.", code="invalid_args")
    sh.person_key(orig)  # 사람 사전을 읽어 둔다
    emp = sh._people.get(orig) or sh._people.get(orig.lower())
    if emp is None:  # 사번에 묶이지 않는 값은 원값 그대로 저장된다
        return R.user_ref == orig
    keys = [k for k, v in sh._people.items() if v == emp]
    return or_(R.user_ref.in_(keys), func.lower(R.user_ref).in_([k for k in keys if k == k.lower()]))


def _rec_group_defs(kind: str) -> list[tuple[str, Any, Any]]:
    """묶음 칸 (이름, SQL 식, 파이썬 값 꺼내기). 출발지·목적지는 이름이 있으면 이름, 없으면 주소로 묶는다."""
    from ..op.models import OpRecord as R

    def col(name, attr=None):
        a = attr or name
        return name, getattr(R, a), lambda r: getattr(r, a)

    src = ("src", func.coalesce(R.src_name, R.src), lambda r: r.src_name or r.src)
    dst = ("dst", func.coalesce(R.dst_name, R.dst), lambda r: r.dst_name or r.dst)
    return {"통신": [src, dst, col("port"), col("action")], "로그인": [col("user", "user_ref"), src, col("action")],
            "로그": [col("host"), col("service"), col("level")], "변경": [col("host"), col("service"), col("action")],
            "프로세스": [col("host"), col("user", "user_ref")], "반출": [col("user", "user_ref"), dst, col("action")],
            "용량": [col("host"), col("service"), col("level")]}[kind]


def _rec_groups(sh: Shaper, defs: list, raw: list[tuple[tuple, int]]) -> list[dict]:
    """묶음의 계정은 가명 토큰으로 바꾸고(같은 사람의 여러 원래 값은 한 묶음이 된다) 가장 많은 10개만 남긴다."""
    merged: Counter = Counter()
    for key, n in raw:
        merged[tuple(sh.alias("P", v) if d[0] == "user" and v is not None else v for d, v in zip(defs, key))] += n
    top = sorted(merged.items(), key=lambda kv: (-kv[1], str(kv[0])))[:REC_GROUPS]
    return [{**{d[0]: v for d, v in zip(defs, key) if v is not None}, "count": n} for key, n in top]


def _rec_fetch(ctx: ToolContext, sh: Shaper, kind: str, conds: list, cols: tuple[str, ...], extra: dict, *,
               contains: str | None = None, show: int = REC_SHOW) -> dict:
    """조건에 맞는 가장 최근 `show`건과 건수·시각 범위·묶음. `contains`는 가려진 글(`mask_free`)에서 찾는다."""
    from ..op.models import OpRecord as R

    s, defs = ctx.s, _rec_group_defs(kind)
    order = (R.at.desc(), R.record_seq.desc())
    if not contains:
        matched, first, last = s.execute(select(func.count(), func.min(R.at), func.max(R.at)).where(*conds)).one()
        rows = list(s.scalars(select(R).where(*conds).order_by(*order).limit(show)))
        gq = select(*[e.label(n) for n, e, _ in defs], func.count()).where(*conds).group_by(*[e for _, e, _ in defs]) \
            .order_by(func.count().desc()).limit(REC_GROUP_FETCH)
        raw = [(tuple(g[:-1]), g[-1]) for g in s.execute(gq)]
    else:
        # 원문에 대고 찾으면 가려진 값(성명·메일 등)을 알아내는 길이 된다. 후보를 조건으로 좁힌 뒤 에이전트가 보는 글과 같은 글에서만 찾는다
        if judge(GRADE_INTERNAL, ORIGIN_OWN, active_rules()).route != SENT:
            raise Invalid("이 자료의 글은 찾아볼 수 없습니다.", code="invalid_args")
        cands = list(s.scalars(select(R).where(*conds).order_by(*order).limit(REC_SCAN)))
        needle = contains.lower()
        hits = [r for r in cands if needle in (sh.mask_free(r.body) or "").lower()]
        matched, rows = len(hits), hits[:show]
        first, last = (min(r.at for r in hits), max(r.at for r in hits)) if hits else (None, None)
        extra = {**extra, "scanned": len(cands), "scan_capped": len(cands) >= REC_SCAN}
        raw = list(Counter(tuple(d[2](r) for d in defs) for r in hits).items())
    fk = {"at": KIND_OPS, "host": KIND_OPS, **{c: KIND_FREE if c in ("text", "values") else KIND_IDENT if c == "user" else KIND_OPS for c in cols}}
    items = []
    for r in rows:
        item = {"at": _iso(r.at), "host": r.host}
        for c in cols:
            v = getattr(r, REC_ATTR.get(c, c))
            if v not in (None, ""):
                item[c] = v
        v = sh.shape(item, fk, grade=GRADE_INTERNAL, origin=ORIGIN_OWN, source_system="hub", section="record")
        if v is not None:
            items.append(v)
    return _result(sh, items, matched=int(matched), shown=len(items), first_at=_iso(first), last_at=_iso(last),
                   groups=_rec_groups(sh, defs, raw), **extra)


def _rec_contains(args: dict) -> str | None:
    v = (args.get("contains") or "").strip()
    if len(v) > 60:
        raise Invalid("contains는 60자 이내입니다.", code="invalid_args")
    return v or None  # LIKE로 찾지 않으므로 %·_ 같은 문자는 그냥 글자다


def _rec_start(ctx: ToolContext, args: dict, kind: str):
    from ..op import drill
    from ..op.models import OpRecord as R

    since, until = _rec_span(args, clock.now())
    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    conds = [R.kind == kind, R.at >= since, R.at <= until, drill.only(ctx.s, ctx.scope, R)]
    return R, sh, conds, {"since": _iso(since), "until": _iso(until)}


def _both(a, b, v: str):
    return or_(_ieq(a, v), _ieq(b, v))  # 주소와 이름 둘 다 대조한다


def rec_flows(ctx: ToolContext, args: dict) -> dict:
    R, sh, conds, extra = _rec_start(ctx, args, "통신")
    if args.get("src"):
        conds.append(_both(R.src, R.src_name, args["src"]))
    if args.get("dst"):
        conds.append(_both(R.dst, R.dst_name, args["dst"]))
    if args.get("port") is not None:
        conds.append(R.port == args["port"])
    if args.get("action"):
        conds.append(R.action == args["action"])
    return _rec_fetch(ctx, sh, "통신", conds, ("src", "src_name", "dst", "dst_name", "port", "action", "service", "values"), extra)


def rec_logins(ctx: ToolContext, args: dict) -> dict:
    R, sh, conds, extra = _rec_start(ctx, args, "로그인")
    if args.get("host"):
        conds.append(_ieq(R.host, args["host"]))
    if args.get("user") is not None:
        conds.append(_rec_user(ctx, sh, args["user"]))
    if args.get("src"):
        conds.append(_both(R.src, R.src_name, args["src"]))
    if args.get("result"):
        conds.append(R.action == args["result"])
    return _rec_fetch(ctx, sh, "로그인", conds, ("user", "src", "src_name", "service", "action", "values"), extra)


def rec_logs(ctx: ToolContext, args: dict) -> dict:
    R, sh, conds, extra = _rec_start(ctx, args, "로그")
    if args.get("host"):
        conds.append(_ieq(R.host, args["host"]))
    if args.get("service"):
        conds.append(_ieq(R.service, args["service"]))
    if args.get("level"):
        conds.append(R.level == args["level"])
    return _rec_fetch(ctx, sh, "로그", conds, ("service", "level", "text", "values"), extra, contains=_rec_contains(args))


def rec_changes(ctx: ToolContext, args: dict) -> dict:
    R, sh, conds, extra = _rec_start(ctx, args, "변경")
    if args.get("host"):
        conds.append(_ieq(R.host, args["host"]))
    if args.get("service"):
        conds.append(_ieq(R.service, args["service"]))
    return _rec_fetch(ctx, sh, "변경", conds, ("service", "action", "user", "text", "values"), extra, contains=_rec_contains(args))


def rec_transfers(ctx: ToolContext, args: dict) -> dict:
    """반출 기록(메일 검사 판정, AI 07 4절). `user`는 가명 토큰이고, 묶음은 계정 토큰·받는 곳·처리다."""
    R, sh, conds, extra = _rec_start(ctx, args, "반출")
    if args.get("user") is not None:
        conds.append(_rec_user(ctx, sh, args["user"]))
    if args.get("src"):
        conds.append(_both(R.src, R.src_name, args["src"]))
    if args.get("dst"):
        conds.append(_both(R.dst, R.dst_name, args["dst"]))
    if args.get("action"):
        conds.append(R.action == args["action"])
    return _rec_fetch(ctx, sh, "반출", conds, ("user", "src", "src_name", "dst", "dst_name", "action", "service", "text", "values"), extra,
                      contains=_rec_contains(args))


def rec_space(ctx: ToolContext, args: dict) -> dict:
    """용량 기록(AI 11 3절): DB 로그 사용률과 비우지 못하는 이유, 끝나지 않은 작업, 폴더 크기. 묶음은 서버·종류·수준이다."""
    R, sh, conds, extra = _rec_start(ctx, args, "용량")
    if args.get("host"):
        conds.append(_ieq(R.host, args["host"]))
    if args.get("service"):
        conds.append(_ieq(R.service, args["service"]))
    if args.get("level"):
        conds.append(R.level == args["level"])
    return _rec_fetch(ctx, sh, "용량", conds, ("service", "level", "text", "values"), extra)


def rec_processes(ctx: ToolContext, args: dict) -> dict:
    """그 서버에서 가장 최근에 본 목록(같은 `at`의 묶음)만."""
    from ..op import drill
    from ..op.models import OpRecord as R

    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    conds = [R.kind == "프로세스", _ieq(R.host, args["host"]), R.at >= clock.now() - timedelta(hours=RECORD_KEEP_HOURS),
             drill.only(ctx.s, ctx.scope, R)]
    seen = ctx.s.scalar(select(func.max(R.at)).where(*conds))
    if seen is None:
        return _result(sh, [], matched=0, shown=0, first_at=None, last_at=None, groups=[], seen_at=None)
    return _rec_fetch(ctx, sh, "프로세스", [*conds, R.at == seen], ("user", "service", "text", "values"), {"seen_at": _iso(seen)},
                      show=REC_SHOW_WIDE)


def rec_sources(ctx: ToolContext, args: dict) -> dict:
    """서버와 기록 종류마다 건수와 마지막 시각(기록이 없는 것과 아무 일도 없던 것을 가른다)."""
    from ..op import drill
    from ..op.models import OpRecord as R

    sh = Shaper(ctx.s, scope=ctx.scope, agent_cd=ctx.auth.agent_cd, tool_cd=ctx.tool_cd)
    floor = clock.now() - timedelta(hours=RECORD_KEEP_HOURS)
    rows = ctx.s.execute(select(R.host, R.kind, func.count(), func.max(R.at), func.min(R.at))
                         .where(R.at >= floor, drill.only(ctx.s, ctx.scope, R))
                         .group_by(R.host, R.kind).order_by(R.host, R.kind)).all()
    fk = {k: KIND_OPS for k in ("host", "kind", "count", "last_at")}
    items = []
    for host, kind, n, last, _first in rows[:REC_SHOW_WIDE]:
        v = sh.shape({"host": host, "kind": kind, "count": int(n), "last_at": _iso(last)}, fk, grade=GRADE_INTERNAL, origin=ORIGIN_OWN,
                     source_system="hub", section="record_source")
        if v is not None:
            items.append(v)
    return _result(sh, items, matched=len(rows), shown=len(items), first_at=_iso(min((r[4] for r in rows), default=None)),
                   last_at=_iso(max((r[3] for r in rows), default=None)), groups=[])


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


# ---------------------------------------------------------------- sys.* (시스템 그래프, AI 10 6절). 구현은 `sg/tools.py`


def _sys(name: str):
    def run(ctx: ToolContext, args: dict) -> dict:
        from ..sg import tools as sg_tools

        return sg_tools.RUNNERS[name](ctx, args)

    run.__name__ = name.replace(".", "_")
    return run


def _kb(ctx: ToolContext, args: dict) -> dict:
    """지식 검색(AI 16 4.2절). 구현은 `kb/tools.py`."""
    from ..kb import tools as kb_tools

    return kb_tools.run(ctx, args)


def _kb_related(ctx: ToolContext, args: dict) -> dict:
    """지식 검색 2단계(AI 16 5.5절). 구현은 `kb/related.py`."""
    from ..kb import related as kb_related

    return kb_related.run(ctx, args)


# `llm.converse`는 여기 없다: 에이전트 API가 게이트웨이(`lg/gateway.py`)로 보낸다(감사 사건도 `LLM호출`).
RUNNERS = {
    "ops.summary": ops_summary,
    "account.status": account_status,
    "ops.backups": ops_backups,
    "ops.alerts": ops_alerts,
    "ops.history": ops_history,
    "hub.status": hub_status,
    "ticket.forward": ticket_forward,
    "rec.flows": rec_flows,
    "rec.logins": rec_logins,
    "rec.logs": rec_logs,
    "rec.changes": rec_changes,
    "rec.processes": rec_processes,
    "rec.transfers": rec_transfers,
    "rec.space": rec_space,
    "rec.sources": rec_sources,
    **{n: _sys(n) for n in ("sys.map", "sys.host", "sys.reach", "sys.where")},
    "kb.search": _kb,
    "kb.related": _kb_related,
}
