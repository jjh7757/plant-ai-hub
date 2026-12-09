"""IF-PMS-08 품질 현황 송신 예약 작업 `IF-PMS-08.QC.DAILY` (ERP 04 9.1절, 연동 계약 4.2절). 매일 02:40(seed `s671`).

- 검사 결과나 부적합이 한 줄이라도 있는 프로젝트마다 대기열 한 건(연동 키 `QC:{프로젝트번호}`)을 쌓는다. 본문은 그 프로젝트의 전체 품질 현황이고
  부적합·불합격 수신 때 쌓은 즉시 건과 같은 모양이다(`interfaces/pms_quality.py`). 같은 연동 키의 아직 보내지 않은 옛 건은 `enqueue`가 취소한다.
- `params.pjt_seq`를 주면 그 프로젝트만 다시 보낸다(수동 실행).
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..interfaces.pms_quality import enqueue_quality, project_seqs_with_quality


@job("IF-PMS-08.QC.DAILY")
def quality_daily(ctx: JobContext) -> JobResult:
    s = ctx.session
    only = ctx.params.get("pjt_seq")
    seqs = [int(only)] if only else project_seqs_with_quality(s)
    n = sum(1 for p in seqs if enqueue_quality(s, p, job_run_seq=ctx.run_seq))
    return JobResult(processed=n, detail=f"프로젝트 {n}건의 품질 현황을 대기열에 쌓았습니다.")
