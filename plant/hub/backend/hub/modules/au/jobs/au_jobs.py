"""감사 예약 작업(AI 01 9절): `AU.ANCHOR` 매시 정각, `AU.VERIFY` 매일 00:20, `AU.BODY.PURGE` 매일 03:00."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from sqlalchemy import delete

from plant_common import clock
from plant_common.jobs import JobContext, JobResult, job

from .. import services as au
from ..models import AuLlmBody


@job("AU.ANCHOR")
def anchor(ctx: JobContext) -> JobResult:
    a = au.make_anchor(ctx.session)
    if a is None:
        return JobResult(processed=0, detail="감사 사건이 없어 앵커를 만들지 않았습니다.")
    return JobResult(processed=1, detail=f"앵커 {a.anchor_seq}: 사건 {a.last_event_seq}까지 {a.event_count}건")


@job("AU.VERIFY", lock_min=60)
def verify(ctx: JobContext) -> JobResult:
    """전날 00:00부터 지금까지를 검사한다(앞 줄 해시로 이전 구간과 잇는다). 앵커를 한 시간 넘게 가져가지 않았으면 경고."""
    start = datetime.combine(ctx.now.date() - timedelta(days=1), time(0, 0))
    r = au.verify_and_record(ctx.session, from_at=start)
    if not r.ok:
        return JobResult(processed=r.checked, errors=len(r.problems), result="실패",
                         detail="; ".join(f"{p['seq']}: {p['reason']}" for p in r.problems[:5]))
    return JobResult(processed=r.checked, warnings=len(r.warnings), detail="; ".join(r.warnings) or "통과")


@job("AU.BODY.PURGE")
def purge(ctx: JobContext) -> JobResult:
    """90일 지난 모델 호출 본문, 24시간 지난 자료 보관함·가명 대응표, 만료된 토큰·위임 토큰을 지운다(감사 사건은 지우지 않는다)."""
    from ...ag.models import AgDelegation, AgToken
    from ...tl.models import TlAlias, TlItem

    s = ctx.session
    now = clock.now()
    from ...lg.config import current as lg_config

    keep_days = int((ctx.params or {}).get("body_keep_days") or lg_config().body_keep_days)  # hub.toml lg.body_keep_days
    n = 0
    n += s.execute(delete(AuLlmBody).where(AuLlmBody.created_at < now - timedelta(days=keep_days))).rowcount or 0
    n += s.execute(delete(TlItem).where(TlItem.expires_at < now)).rowcount or 0
    n += s.execute(delete(TlAlias).where(TlAlias.expires_at < now)).rowcount or 0
    n += s.execute(delete(AgToken).where(AgToken.expires_at < now - timedelta(days=1))).rowcount or 0
    n += s.execute(delete(AgDelegation).where(AgDelegation.expires_at < now - timedelta(days=1))).rowcount or 0
    return JobResult(processed=n, detail=f"{n}건 삭제")
