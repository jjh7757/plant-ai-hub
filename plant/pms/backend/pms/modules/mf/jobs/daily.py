"""예약 작업 `MF.DAILY` (PMS 05 7.10절): 매일 아침 02 `PJ.FORECAST` 뒤(01 4.9절). 진행 프로젝트마다 한 트랜잭션(세이브포인트).

| 순서 | 일 |
|---|---|
| 1·2 | 끝 표시로 없어진 자재 행 가리기는 IF-PMS-08 수신이 끝 표시를 받을 때 이미 한다(`mat_in.py`). 끝 표시가 안 온 날은 가리지 않고 받은 값으로 경고를 계산한다 |
| 3 | 조달 경고 계산과 열고 닫기(`mat_alert.compute`, 7.5절) |
| 4 | 02 `unit_forecast`를 읽어 미납품 호기의 납기 판정(`due.judge_project`, 7.6절) |
| 5 | 나빠진 호기에 MF-03 `nt_put`(PM·PMO). MF-02·MF-04는 09:00 `NT.DAILY`가 `jobs/extractors.py`로 뽑는다 |
| 6 | 한 프로젝트의 실패는 `errors`로 세고 나머지는 계속한다 |

앞 `PJ.FORECAST`가 실패해 02의 예상 일정이 어제 값이면 `unit_forecast`의 계산 시각(`forecast_at`)이 오늘이 아니다. 판정 칸에는 그 시각 칸이 없어(6.2절) 실행 기록의
`detail`과 `warnings`에 남긴다. 매개변수 `pjt_seq`(선택): 01-15 `지금 실행`에서 한 프로젝트만 다시 돌린다. 기준일은 실행 시각의 날짜다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.jobs import JobContext, JobResult, job
from plant_common.screen import F

from ...pj.models import PjProject
from ...sy.runner import declare_job_params
from .. import due, mat_alert
from . import extractors  # noqa: F401  MF-02·MF-04 대상 추출 등록(autodiscover가 jobs/ 를 불러온다)

declare_job_params("MF.DAILY", [F("pjt_seq", "프로젝트", "int")])


@job("MF.DAILY")
def run(ctx: JobContext) -> JobResult:
    s = ctx.session
    base = ctx.now.date()
    one = (ctx.params or {}).get("pjt_seq")
    q = select(PjProject).where(PjProject.mgmt_status_cd == code("2002", "진행", session=s)).order_by(PjProject.pjt_seq)
    if one:
        q = q.where(PjProject.pjt_seq == int(one))
    projects = list(s.scalars(q))
    errors = warnings = opened = closed = judged = changed = 0
    stale: list[str] = []
    for p in projects:
        try:
            with s.begin_nested():
                a = mat_alert.compute(s, pjt_seq=p.pjt_seq, base_date=base)
                j = due.judge_project(s, pjt_seq=p.pjt_seq, base_date=base)
            opened += a["opened"]
            closed += a["closed"]
            judged += j["judged"]
            changed += len(j["changed"])
            fa = j["forecast_at"]
            if j["judged"] and (fa is None or fa.date() < base):
                warnings += 1
                stale.append(f"{p.erp_pjt_no}: 예상 일정 계산 시각 {fa.isoformat(sep=' ') if fa else '없음'}")
        except Exception:  # noqa: BLE001  한 프로젝트의 실패가 나머지를 막지 않는다
            errors += 1
    detail = f"프로젝트 {len(projects)}건, 경고 열림 {opened}·닫힘 {closed}, 호기 판정 {judged}건(바뀜 {changed})"
    if stale:
        detail += "; 예상 일정이 오늘 값이 아님 → " + ", ".join(stale[:5])
    return JobResult(processed=len(projects), errors=errors, warnings=warnings, detail=detail[:500])
