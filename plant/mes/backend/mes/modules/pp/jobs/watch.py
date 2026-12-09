"""`PP.WATCH` 현장 감시 (MES 03 7.21절). 간격 1분.

- 무응답 관리자호출 상향(7.11절): 상태 `호출`이고 호출 뒤 `pp.call_escalate_min`(15분)이 지났고 아직 상향하지 않은 호출 → `PP-CALL-ESC`(생산관리, 반장).
- 긴 작업정지 알림(7.5절): 열린 정지 중 경과 ≥ `pp.stop_long_min`(60분)이고 아직 알리지 않은 것 → `PP-STOP-LONG`(반장, 작업반 POP 띠), `long_alerted`.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from ...nt.services import nt_put
from ...sy.job_services import JobContext, JobResult, job
from ...sy.services import code_name, env_int
from ...wo.services import wo_recipients
from ..call_services import call_escalate
from ..models import PpResult, PpStop

log = logging.getLogger("mes.pp")


def long_stops(s, now) -> int:
    limit = env_int("pp.stop_long_min", 60, session=s)
    n = 0
    for p in s.scalars(select(PpStop).where(PpStop.to_at.is_(None), PpStop.long_alerted == False,  # noqa: E712
                                            PpStop.from_at <= now - timedelta(minutes=limit))):
        r = s.get(PpResult, p.result_seq)
        p.long_alerted = True
        if r is None:
            continue
        try:
            nt_put("PP-STOP-LONG", wo_recipients(r.plant_seq, crews=(r.crew_seq,), leaders=(r.crew_seq,), session=s),
                   {"plant_seq": r.plant_seq, "ref_table": "pp_stop", "ref_seq": p.stop_seq, "sec_grade": r.sec_grade},
                   {"result_no": r.result_no, "stop_reason": code_name(p.stop_reason, session=s) or "",
                    "min": int((now - p.from_at).total_seconds() // 60)}, f"PP-STOP-LONG:{p.stop_seq}", session=s)
        except LookupError:
            log.warning("알림 규칙 PP-STOP-LONG이 없습니다")
        n += 1
    s.flush()
    return n


def run_watch(s, now) -> JobResult:
    esc = call_escalate(now, session=s)
    st = long_stops(s, now)
    return JobResult(processed=esc + st, detail=f"호출 상향 {esc}건, 긴 정지 {st}건")


@job("PP.WATCH")
def pp_watch(ctx: JobContext) -> JobResult:
    return run_watch(ctx.session, ctx.now)
