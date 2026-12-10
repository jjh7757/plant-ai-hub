"""예약 작업 `SY.ATTACH.PURGE` (매월 1일 03:30, 01 4.7절·7.11절): 보존 기한이 지난 **삭제 표시** 파일의 저장소 파일을 지운다.

삭제 표시가 없는 파일과 보존 기한이 아직 안 된(또는 비어 있는) 묶음은 건드리지 않는다. 행은 남기고 저장소 키만 비운다.
"""

from __future__ import annotations

from plant_common.jobs import JobContext, JobResult, job

from ..attach_services import attach_purge_due


@job("SY.ATTACH.PURGE")
def attach_purge(ctx: JobContext) -> JobResult:
    st = attach_purge_due(today=ctx.now.date(), session=ctx.session)
    if st.skipped:
        return JobResult(warnings=1, detail=f"건너뜀: {st.skipped}")
    detail = f"지운 파일 {st.purged}"
    if st.missing:
        detail += f", 저장소에 이미 없던 파일 {st.missing}"
    if st.kept_shared:
        detail += f", 다른 행이 같은 파일을 써서 파일은 둔 것 {st.kept_shared}"
    return JobResult(processed=st.purged, warnings=st.missing + st.kept_shared, detail=detail)
