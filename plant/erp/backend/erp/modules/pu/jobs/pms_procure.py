"""IF-PMS-08 자재 조달 현황 송신 예약 작업 `IF-PMS-08.PROCURE` (ERP 03 9.1절, 연동 계약 4.2절). 매일 02:30(seed `s632`).

- 확정된 프로젝트(완료·중단 포함)를 사업단위별로 `procurement_status_rows`(진행조회와 같은 함수)로 만들어 프로젝트마다 대기열 한 건을 쌓는다.
  본문과 연동 키는 `interfaces/pms_procure.py`. 매번 전체를 보낸다(차분이 아니다): PMS가 일 배치마다 프로젝트별 끝 표시의 행 수로 "ERP에서 없어진 행"을 가리기 때문이다.
- 지금 보낼 줄이 없는 프로젝트도 전에 보낸 적이 있으면 빈 배치(행 0)를 보낸다. 그래야 PMS가 없어진 행을 가린다.
- 같은 연동 키의 아직 보내지 않은 옛 건은 `enqueue`가 취소한다.
- `params.pjt_seq`를 주면 그 프로젝트만 다시 보낸다(수동 실행).
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.integration.outbox import enqueue
from plant_common.jobs import JobContext, JobResult, job

from ...ifm.models import IfOutbox
from ...pj.models import PjProject
from ..interfaces.pms_procure import IF_NO, build_payload, if_key
from ..services import procurement_status_rows


@job("IF-PMS-08.PROCURE")
def procure(ctx: JobContext) -> JobResult:
    s = ctx.session
    today = clock.today()
    batch_id = f"PU{today:%Y%m%d}-{ctx.run_seq}"
    only = ctx.params.get("pjt_seq")
    q = select(PjProject).where(PjProject.is_current == True, PjProject.is_confirmed == True)  # noqa: E712
    if only:
        q = q.where(PjProject.pjt_seq == int(only))
    projects = list(s.scalars(q.order_by(PjProject.pjt_no)))
    rows_of: dict[int, list[dict]] = defaultdict(list)
    for bu in sorted({p.biz_unit_seq for p in projects if p.biz_unit_seq is not None}):
        for r in procurement_status_rows(s, biz_unit_seq=bu, pjt_seq=int(only) if only else None, base_date=today):
            rows_of[r["pjt_seq"]].append(r)
    cancelled = code("1010", "취소", session=s)
    sent = 0
    n_proj = 0
    for p in projects:
        rows = rows_of.get(p.pjt_seq, [])
        if not rows:
            before = s.scalars(select(IfOutbox.outbox_seq).where(
                IfOutbox.if_no == IF_NO, IfOutbox.if_key == if_key(p.pjt_no), IfOutbox.state != cancelled).limit(1)).first()
            if before is None:
                continue
        grades = [r["sec_grade"] for r in rows if r["sec_grade"] is not None]
        enqueue(IF_NO, if_key(p.pjt_no), build_payload(s, p.pjt_seq, rows, batch_id), src=("pj_project", p.pjt_seq),
                sec_grade=max(grades) if grades else p.sec_grade, session=s, job_run_seq=ctx.run_seq)
        sent += len(rows)
        n_proj += 1
    return JobResult(processed=sent, detail=f"프로젝트 {n_proj}건, 행 {sent}건을 대기열에 쌓았습니다(배치 {batch_id}).")
