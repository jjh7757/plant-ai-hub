"""예약 작업 `SY.ORG.CHECK` (매일 05:00, 그룹웨어 01 4.2절·4.7절·7.5절): 조직 미수신 점검.

묶음(사업단위·부서·사원)마다 마지막 수신 시각을 보고 `og.missing_hours`(26시간)를 넘었거나 받은 적이 없으면 `IF-ORG-MISSING`을
시스템관리자에게 낸다. ERP 송신 장애로 퇴사자 계정이 살아 있는 것을 막기 위한 점검이다.
(ERP의 매일 송신은 차분이라 바뀐 것이 없는 날은 아무것도 오지 않을 수 있다. 설계서가 정한 대로 그 경우도 미수신으로 본다.)
"""

from __future__ import annotations

from plant_common import clock
from plant_common.jobs import JobContext, JobResult, job

from gw.core import nt_put

from ...sy.services import group_members
from .. import receive


@job("SY.ORG.CHECK")
def org_check(ctx: JobContext) -> JobResult:
    s, now = ctx.session, clock.now()
    admins = [(u, "시스템관리자") for u in group_members("SYSADMIN", session=s)]
    late: list[str] = []
    for b in receive.BUNDLES:
        last = receive.last_received(s, b)
        if not receive.is_late(s, last, now):
            continue
        name = receive.bundle_name(b)
        # 알림 문구: "[조직 미수신] {since}부터 ERP 조직이 오지 않았습니다"
        since = f"{name} {last:%Y-%m-%d %H:%M}" if last else f"{name} 처음"
        late.append(f"{name}({'받은 적 없음' if last is None else f'{last:%Y-%m-%d %H:%M}'})")
        nt_put("IF-ORG-MISSING", admins, {"ref_table": "if_log", "ref_seq": None}, {"since": since},
               f"{b}:{now.date().isoformat()}", session=s)
    if late:
        return JobResult(processed=len(receive.BUNDLES), warnings=len(late),
                         detail=f"미수신 {len(late)}개 묶음 ({receive.missing_hours(s)}시간 초과): " + ", ".join(late))
    return JobResult(processed=len(receive.BUNDLES), detail="세 묶음 모두 정상")
