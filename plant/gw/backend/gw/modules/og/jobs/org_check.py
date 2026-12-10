"""예약 작업 `SY.ORG.CHECK` (매일 05:00, 그룹웨어 01 4.2절·4.7절·7.5절): 조직 미수신 점검.

**세 묶음(사업단위·부서·사원) 가운데 가장 늦은 수신 시각**이 `og.missing_hours`(26시간)를 넘었거나 한 번도 받은 적이 없으면 `IF-ORG-MISSING`을
시스템관리자에게 한 장 낸다. ERP 송신 장애로 퇴사자 계정이 살아 있는 것을 막기 위한 점검이다.
ERP가 차분으로 보낸다(`plant/gw/연동-요청.md` 9번): 매일 송신은 바뀐 묶음만 보내고, 바뀐 것이 하나도 없는 날에는 사업단위 묶음 주소로 빈 묶음 한 건
(`rows: []`)을 보낸다. 그래서 묶음마다 판정하지 않고 가장 늦은 수신 시각 하나로 본다. 01-12의 묶음별 상태 `지연`도 같은 기준이다.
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
    last = receive.latest_received(s)
    if not receive.is_late(s, last, now):
        return JobResult(processed=len(receive.BUNDLES), detail=f"정상 (마지막 수신 {last:%Y-%m-%d %H:%M})")
    admins = [(u, "시스템관리자") for u in group_members("SYSADMIN", session=s)]
    # 알림 문구: "[조직 미수신] {since}부터 ERP 조직이 오지 않았습니다"
    since = f"{last:%Y-%m-%d %H:%M}" if last else "처음"
    nt_put("IF-ORG-MISSING", admins, {"ref_table": "if_log", "ref_seq": None}, {"since": since}, f"org:{now.date().isoformat()}", session=s)
    seen = f"마지막 수신 {last:%Y-%m-%d %H:%M}" if last else "받은 적 없음"
    return JobResult(processed=len(receive.BUNDLES), warnings=1, detail=f"미수신 ({receive.missing_hours(s)}시간 초과): {seen}")
