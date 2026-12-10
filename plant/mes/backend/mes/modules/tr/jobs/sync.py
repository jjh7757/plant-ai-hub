"""`TR.INDEX.SYNC`(간격 5분, MES 06 7.2절)와 `RP.DAILY`의 2단계 "색인 대조"(7.3·7.18절).

- `TR.INDEX.SYNC`: 원천 테이블마다 워터마크 뒤에 바뀐 행만 읽어 색인에 반영한다(본문은 `index_services.sync_once`). 워터마크 지연이 60분을 넘은
  원천이 있으면 `TR-INDEX-LAG`(시스템관리자)를 넣는다. 한 번에 다 못 읽은 원천이 있으면 이 실행에서 더 이어 읽는다(최대 `MAX_LOOPS`번).
- `RP.DAILY` 단계 20: 대상 호기(기준일에 원천이 바뀐 호기 ∪ 데이터북이 `조립중`·`개정중`인 호기)를 원본과 비교해 `tr_diff`에 남기고, 어긋난 호기를
  재색인한다. 대조는 경고로만 센다(`fail_as="warning"`, 7.18절 "경고로 남기고 다음 단계로"). 실행 기록의 `detail`은 `차이=n`(06-15가 읽는다).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from ...book.models import DbBook
from ...rp.jobs.daily import register_rp_step
from ...sy.job_services import JobContext, JobResult, job
from ...sy.services import code
from .. import index_services as ix

MAX_LOOPS = 10


@job("TR.INDEX.SYNC")
def tr_index_sync(ctx: JobContext) -> JobResult:
    s = ctx.session
    nodes = edges = voids = rows = errors = 0
    warns: list[str] = []
    lag: list[tuple[str, int]] = []
    for _ in range(MAX_LOOPS):
        r = ix.sync_once(s, job_run_seq=ctx.run_seq or None)
        nodes += r["nodes"]
        edges += r["edges"]
        voids += r["voids"]
        rows += r["rows"]
        errors += r["errors"]
        warns += r["warnings"]
        lag = r["lag"]
        if not r["truncated"]:
            break
    lag = ix.lag_check(s)  # 이 실행의 실패·미완료 + 저장된 지연 + 마지막 성공 이후 시간
    alerts = ix.lag_alert(s, lag) if lag else 0
    detail = f"읽은 행 {rows}, 마디 {nodes}, 간선 {edges}(무효 {voids}), 지연 알림 {alerts}"
    if warns:
        detail += " / " + "; ".join(warns)[:300]
    return JobResult(processed=rows, warnings=len(warns), errors=errors, detail=detail[:2000])


def _book_units(s) -> set[tuple[int, str]]:
    """데이터북이 `조립중`·`개정중`인 호기(7.3절 1번)."""
    sts = [code("6510", "조립중", session=s), code("6510", "개정중", session=s)]
    return {(b.plant_seq, b.unit_no) for b in s.scalars(select(DbBook).where(DbBook.status.in_(sts)))}


def step_index_check(ctx: JobContext, base_date: date) -> dict:
    r = ix.daily_check(s := ctx.session, base_date, job_run_seq=ctx.run_seq or None, extra_units=_book_units(s))
    detail = f"차이={r['found']} 해소={r['resolved']} 호기={r['units']} 재색인={r['reindexed']} 남은차이={r['open']}"
    lag = ix.lag_check(s)  # 증분 작업이 멈춰도 하루 한 번은 지연 알림이 나가게 한다(7.2절 7번)
    if ix.lag_alert(s, lag):
        detail += f" 지연알림={sum(1 for _, m in lag if m > 60)}"
    return {"processed": r["units"], "warnings": 1 if r["open"] else 0, "detail": detail}


register_rp_step(20, "색인 대조", step_index_check, fail_as="warning")
