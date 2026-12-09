"""예약 작업 `SY.LOG.PURGE` (매월 1일 03:00, 01 4.7절·7.16절): `sy_retention`의 보관 기간이 지난 기록을 지우고, 성공한 지 오래된 대기열 본문을 비운다.

지우는 대상은 `@purge`(`purge_services.purge`)로 등록된 테이블이다(01 소유는 `purge_services`, 03·04는 각자의 `registration.py`).
대상마다 지운 건수를 `sy_retention.last_purge_count`와 실행 기록 상세에 남긴다. 정리 안 함·파일 삭제 대상은 건드리지 않는다.
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..purge_services import run_purge


@job("SY.LOG.PURGE")
def log_purge(ctx: JobContext) -> JobResult:
    results = run_purge(ctx.session, ctx.now.date())
    done = [r for r in results if r.skipped is None]
    skipped = [r for r in results if r.skipped is not None]
    total = sum(r.count for r in done)
    parts = [f"{r.target} {r.count}" + (f"({', '.join(f'{t} {n}' for t, n in r.tables.items())})" if len(r.tables) > 1 else "") for r in done]
    detail = "지운 건수: " + (", ".join(parts) or "없음")
    if skipped:
        detail += " / 건너뜀: " + ", ".join(f"{r.target}({r.skipped})" for r in skipped)
    # 보관대상이 표에 없어 건너뛴 것은 등록 실수이므로 경고로 올린다
    warn = sum(1 for r in skipped if r.skipped.startswith("sy_retention"))
    return JobResult(processed=total, warnings=warn, detail=detail)
