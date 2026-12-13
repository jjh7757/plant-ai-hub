"""화면용 읽기 API: 운영 자료(H09)와 모니터링(H14). IT-OPS(그리고 관리자 `hubadmin`)만.

| 주소 | 하는 일 |
|---|---|
| `GET /api/v1/op/backup-runs?days=7&kind=&target=` | 백업·복구 시험 결과(IF-AI-21, 최근 300), 대상별 마지막 전체 백업, 마지막 복구 시험 |
| `GET /api/v1/op/alerts?days=7&min_severity=하` | 운영 경보·점검(IF-AI-22, 최근 300). 견본 표시와 주입 의심 표시를 함께 준다 |
| `GET /api/v1/op/monitor?hours=24&auto=1` | 상태판·진행 중인 이상·최근 변화·시간대별 상태와 그래프(`monitor.py`). `auto=1`은 화면의 자동 갱신(세션을 늘리지 않는다) |

경보의 `title`·`detail`은 밖에서 온 자유글이다. 화면은 글로만 그리고(HTML로 해석하지 않는다), 의심 표시(01 4.4절 사전)를 붙인다.
"""

from __future__ import annotations

import json
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Invalid
from plant_common.web import Principal, SessionAuth

from ..sy.deps import require_groups
from ..sy.login import undo_access
from ..sy.services import IT_OPS
from .models import OpAlert, OpBackupRun
from .monitor import RANGES, monitor_data

SEVERITIES = ("상", "중", "하", "정보")


def _iso(v) -> str | None:
    return v.isoformat(timespec="seconds") if v else None


def _json(raw: str | None):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


def run_json(r: OpBackupRun) -> dict:
    from ..tl.tools import backup_row

    return {**backup_row(r), "run_seq": r.run_seq, "manifest_hash": r.manifest_hash, "received_at": _iso(r.received_at),
            "started_at": _iso(r.started_at), "ended_at": _iso(r.ended_at)}


def alert_json(a: OpAlert) -> dict:
    from ..tl.route import is_suspect

    return {"alert_seq": a.alert_seq, "source": code_name(a.source), "source_event_id": a.source_event_id,
            "severity": code_name(a.severity), "category": a.category, "title": a.title, "detail": a.detail,
            "asset": a.asset, "user": a.user_ref, "occurred_at": _iso(a.occurred_at), "metrics": _json(a.metrics),
            "grade": a.grade, "sample": bool(a.sample), "received_at": _iso(a.received_at),
            "suspect": is_suspect(a.title) or is_suspect(a.detail)}


def _days(days: int) -> int:
    if not 1 <= days <= 90:
        raise Invalid("days는 1~90입니다.")
    return days


def build_op_screen_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(tags=["op-screen"])
    itops = require_groups(sa, IT_OPS)

    @r.get("/api/v1/op/backup-runs", summary="백업·복구 시험 결과 (H09)")
    def backup_runs(days: int = Query(default=7), kind: str | None = Query(default=None),
                    target: str | None = Query(default=None), p: Principal = Depends(itops)):
        since = clock.now() - timedelta(days=_days(days))
        with database.session() as s:
            q = (select(OpBackupRun).where(or_(OpBackupRun.ended_at >= since, OpBackupRun.received_at >= since))
                 .order_by(OpBackupRun.received_at.desc(), OpBackupRun.run_seq.desc()).limit(300))
            if kind:
                try:
                    q = q.where(OpBackupRun.kind == code("1042", kind, session=s))
                except LookupError:
                    raise Invalid("모르는 백업 종류입니다.") from None
            if target:
                q = q.where(OpBackupRun.target == target)
            runs = [run_json(x) for x in s.scalars(q)]
            restore = code("1042", "복구시험", session=s)
            last_rt = s.scalars(select(OpBackupRun).where(OpBackupRun.kind == restore)
                                .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(1)).first()
            last_full: dict[str, dict] = {}
            try:
                full = code("1042", "전체", session=s)
            except LookupError:
                full = None
            if full is not None:
                for x in s.scalars(select(OpBackupRun).where(OpBackupRun.kind == full)
                                   .order_by(OpBackupRun.ended_at.desc(), OpBackupRun.run_seq.desc()).limit(200)):
                    last_full.setdefault(x.target, run_json(x))
            return {"since": _iso(since), "runs": runs, "last_restore_test": run_json(last_rt) if last_rt else None,
                    "last_full": last_full}

    @r.get("/api/v1/op/alerts", summary="운영 경보·점검 (H09)")
    def alerts(days: int = Query(default=7), min_severity: str = Query(default="정보"), p: Principal = Depends(itops)):
        if min_severity not in SEVERITIES:
            raise Invalid(f"min_severity는 {'·'.join(SEVERITIES)} 중 하나입니다.")
        since = clock.now() - timedelta(days=_days(days))
        with database.session() as s:
            wanted = {code("1040", n, session=s) for n in SEVERITIES[: SEVERITIES.index(min_severity) + 1]}
            rows = [alert_json(a) for a in s.scalars(
                select(OpAlert).where(OpAlert.severity.in_(wanted), or_(OpAlert.occurred_at >= since,
                                                                        OpAlert.received_at >= since))
                .order_by(OpAlert.occurred_at.desc(), OpAlert.alert_seq.desc()).limit(300))]
            counts = {sev: sum(1 for a in rows if a["severity"] == sev) for sev in SEVERITIES}
            return {"since": _iso(since), "alerts": rows, "counts": counts}

    @r.get("/api/v1/op/monitor", summary="모니터링 (H14)")
    def monitor(hours: int = Query(default=24), auto: bool = Query(default=False), p: Principal = Depends(itops)):
        if hours not in RANGES:
            raise Invalid(f"hours는 {'·'.join(map(str, RANGES))} 중 하나입니다.")
        with database.session() as s:
            if auto:
                undo_access(s, p)
            return monitor_data(s, hours)

    return r
