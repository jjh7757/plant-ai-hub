"""`SY.MD.CHECK` 기준정보 미수신 점검 (매일 05:00, MES 01 4.2·4.8절).

묶음마다 마지막 수신 시각을 보고 `if.md_missing_hours`(26시간)를 넘은 묶음(01-34의 상태 `지연`)이 있으면 알림 `IF-MD-MISSING`
(`SYSADMIN`, `PRODCTL`, 높음)을 낸다. 아침 배치의 첫 작업이다.
"""

from __future__ import annotations

from ...sy.job_services import JobContext, JobResult, job
from ...sy.services import group_members
from ..recv_status import late_bundles


@job("SY.MD.CHECK")
def md_check(ctx: JobContext) -> JobResult:
    s = ctx.session
    names = late_bundles(s, now=ctx.now)
    if not names:
        return JobResult(processed=0, detail="미수신 묶음 없음")
    from ...nt.services import nt_put

    users = list(dict.fromkeys(u for g in ("SYSADMIN", "PRODCTL") for u in group_members(g, session=s)))
    made = nt_put("IF-MD-MISSING", [("U", u) for u in users], {"ref_table": "if_log"}, {"names": ", ".join(names)},
                  f"IF-MD-MISSING:{ctx.base_date.isoformat()}", base_date=ctx.base_date, session=s)
    return JobResult(processed=len(names), warnings=len(names), detail=f"미수신 {', '.join(names)} (알림 {len(made)}건)")
