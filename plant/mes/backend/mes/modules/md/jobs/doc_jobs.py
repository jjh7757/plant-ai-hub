"""`MD.DOC.EFFECTIVE` 문서 시행 (매일 00:05, MES 01 4.8절·7.10절).

시행일이 된 `승인` 개정(표준류·도면)을 `유효`로 올리고 앞 개정을 `폐지`한다. 처리는 `doc_services.doc_effective_due`다.
"""

from __future__ import annotations

from ...sy.job_services import JobContext, JobResult, job
from ..doc_services import doc_effective_due


@job("MD.DOC.EFFECTIVE")
def doc_effective(ctx: JobContext) -> JobResult:
    done = doc_effective_due(ctx.base_date, session=ctx.session)
    return JobResult(processed=len(done), detail=("시행: " + ", ".join(f"{k} {n}" for k, n in done)) if done else "시행할 개정 없음")
