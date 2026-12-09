"""기준정보 수신 현황 계산 — 01-34(5.34절)와 예약 작업 `SY.MD.CHECK`(4.2절)가 함께 쓴다.

수신 현황은 따로 두지 않고 `if_log`(받음, IF-MES-01, 연동키 `{묶음} {n}행`)와 `if_outbox`(받음 보류, 주소)에서 읽는다.
- 마지막 수신 = 성공(HTTP 200)으로 받은 기록의 가장 늦은 시작 시각.
- 마지막 매일 송신 수신 = 위 중 본문에 `batch_kind: 매일`이 있는 것. 사원 묶음처럼 본문을 요약만 남긴 기록은 알 수 없다.
- 상태: `지연`(행이 한 번이라도 있는 묶음의 마지막 수신이 `if.md_missing_hours`를 넘음. 수신 기록이 없는 채 행만 있는 묶음 포함),
  `보류 있음`, `정상`. 행이 한 번도 없는 묶음(표준품 BOM 등)은 `지연`이 아니다.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock

from ..ifm.models import IfLog, IfOutbox
from ..ifm.services import dir_cd, env_int, state_cd
from ..sy.models import SyCode, SyCodeMajor
from .receive import BUNDLES, IF_NO

HELD_PREFIX = "기준정보 대기 "
ST_OK, ST_LATE, ST_HELD = "정상", "지연", "보류 있음"


def _counts(s: Session, b) -> tuple[int, int]:
    model = b.models[0]
    if model is SyCode:  # ERP가 주인인 대분류의 소분류만
        majors = select(SyCodeMajor.major_cd).where(SyCodeMajor.code_owner == "ERP")
        base = select(func.count()).select_from(SyCode).where(SyCode.major_cd.in_(majors))
        return (s.scalar(base.where(SyCode.use_yn == True)) or 0, s.scalar(base) or 0)  # noqa: E712
    total = s.scalar(select(func.count()).select_from(model)) or 0
    col = getattr(model, b.use_col) if b.use_col else model.erp_deleted
    cond = (col == True) if b.use_col else (col == False)  # noqa: E712
    return s.scalar(select(func.count()).select_from(model).where(cond)) or 0, total


def _logs(s: Session, kor: str):
    return (IfLog.if_no == IF_NO, IfLog.direction == dir_cd("받음"), IfLog.if_key.like(f"{kor} %행"))


def bundle_stats(s: Session, base_date: date | None = None, *, now: datetime | None = None) -> list[dict]:
    """묶음마다 한 행(17개, 1532 순서)."""
    base_date = base_date or clock.today()
    now = now or clock.now()
    day_lo = datetime.combine(base_date, time(0))
    day_hi = day_lo + timedelta(days=1)
    week_lo = day_hi - timedelta(days=7)
    hours = env_int("if.md_missing_hours", 26, session=s)
    held_state, recv = state_cd("보류"), dir_cd("받음")
    out = []
    for b in BUNDLES.values():
        use, total = _counts(s, b)
        conds = _logs(s, b.kor)
        ok = IfLog.http_status == 200
        last = s.scalar(select(func.max(IfLog.started_at)).where(*conds, ok))
        daily = None
        for lg in s.execute(select(IfLog.started_at, IfLog.body).where(*conds, ok, IfLog.body.contains('"batch_kind": "매일"'))
                            .order_by(IfLog.started_at.desc()).limit(1)):
            daily = lg[0]
        today = s.execute(select(func.coalesce(func.sum(IfLog.processed_count), 0), func.coalesce(func.sum(IfLog.skipped_count), 0))
                          .where(*conds, IfLog.started_at >= day_lo, IfLog.started_at < day_hi)).one()
        held = s.scalar(select(func.coalesce(func.sum(IfOutbox.held_rows), 0)).where(
            IfOutbox.direction == recv, IfOutbox.if_no == IF_NO, IfOutbox.state == held_state,
            IfOutbox.path == f"/if/v1/mes/master/{b.name}")) or 0
        warn7 = s.scalar(select(func.count()).select_from(IfLog).where(
            *conds, IfLog.warn_detail.is_not(None), IfLog.started_at >= week_lo, IfLog.started_at < day_hi)) or 0
        late = total > 0 and (last is None or now - last > timedelta(hours=hours))
        status = ST_LATE if late else (ST_HELD if held else ST_OK)
        out.append({"bundle_name": b.name, "bundle": b.kor, "use_count": use, "total_count": total, "last_recv_at": last,
                    "last_daily_at": daily, "today_processed": int(today[0]), "today_skipped": int(today[1]),
                    "held_rows": int(held), "warn_7d": warn7, "status": status})
    return out


def late_bundles(s: Session, *, now: datetime | None = None) -> list[str]:
    """`지연` 묶음의 이름(`SY.MD.CHECK`가 `IF-MD-MISSING`에 싣는다)."""
    return [r["bundle"] for r in bundle_stats(s, now=now) if r["status"] == ST_LATE]


def held_rows(s: Session, bundle_name: str) -> list[dict]:
    """고른 묶음의 보류 중 행(연동키, 보류사유, 기다리는 부모, 받은 일시)."""
    q = select(IfOutbox).where(IfOutbox.direction == dir_cd("받음"), IfOutbox.if_no == IF_NO,
                               IfOutbox.state == state_cd("보류"), IfOutbox.path == f"/if/v1/mes/master/{bundle_name}"
                               ).order_by(IfOutbox.outbox_seq.desc()).limit(500)
    out = []
    for o in s.scalars(q):
        reason = o.hold_reason or ""
        out.append({"outbox_seq": o.outbox_seq, "if_key": o.if_key, "hold_reason": reason,
                    "wait_parent": reason[len(HELD_PREFIX):] if reason.startswith(HELD_PREFIX) else reason,
                    "held_rows": o.held_rows, "created_at": o.created_at})
    return out


def recent_warnings(s: Session, kor: str, base_date: date | None = None) -> list[dict]:
    """고른 묶음의 최근 7일 경고(받은 기록의 업무경고, 한 줄에 하나)."""
    base_date = base_date or clock.today()
    hi = datetime.combine(base_date, time(0)) + timedelta(days=1)
    q = (select(IfLog).where(*_logs(s, kor), IfLog.warn_detail.is_not(None), IfLog.started_at >= hi - timedelta(days=7),
                             IfLog.started_at < hi).order_by(IfLog.started_at.desc()).limit(200))
    out = []
    for lg in s.scalars(q):
        for w in (lg.warn_detail or "").split("; "):
            out.append({"log_seq": lg.log_seq, "started_at": lg.started_at, "warn": w})
    return out
