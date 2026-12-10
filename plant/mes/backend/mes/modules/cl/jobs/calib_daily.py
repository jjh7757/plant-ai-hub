"""`CL.CALIB.DAILY` 계측기 교정 판정 (매일 05:10, MES 05 7.16·7.18절)과 일일 알림 `CL-DUE`의 대상 추출 `cl_ext_due`.

- 작업은 알림을 직접 넣지 않는다. 유효상태를 판정해 바뀐 것만 쓰고, 알림은 06:30 `NT.DAILY`가 `cl_ext_due`로 뽑는다(7.18절).
- `cl_ext_due`(7.19절 표): 상태 `사용` 계측기 중 기준일이 ① 만료임박 구간(차기 교정일 − 경고 일수 이후, 7일 전 이후)이거나 ② 만료 뒤(차기 교정일 < 기준일)인 것 —
  **그 단계로 아직 알리지 않은 것만**(`qi.common.due_stage`·`already_alerted`). 정확히 그날이 아니라 구간으로 보므로 작업이 하루 못 돌아도 놓치지 않고, 다음 날 또 내지 않는다.
  dedup_key = 계측기번호 + 차기 교정일 + 단계(재교정으로 차기 교정일이 바뀌면 새 건). 수신자 = 그 공장의 품질책임자(`QAMGR`)·검사원(`INSPECTOR`)과 위치 워크센터 작업반의 반장.
  만료는 중요도 `높음`.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.db import current_session

from ...md.services import crew_leader, crews_of_wc
from ...nt.services import nt_extractor
from ...sy.job_services import JobContext, JobResult, job
from ...qi.common import already_alerted, due_stage
from ...sy.services import code, code_name, env_int, group_members
from .. import calib_services as cs
from ..models import ClGauge


@job("CL.CALIB.DAILY", prereq=["SY.MD.CHECK"])
def calib_daily_job(ctx: JobContext) -> JobResult:
    r = cs.calib_daily(ctx.base_date, session=ctx.session)
    detail = f"계측기 {r['gauges']}대, 바뀐 것 {r['changed']}건(만료임박 {r['to_soon']}, 만료 {r['to_expired']})"
    if r["expired_today"]:
        detail += "; 오늘 만료 " + ", ".join(f"{e['gauge_no']}(마지막 사용 {e['last_use'] or '없음'})" for e in r["expired_today"])
    return JobResult(processed=r["gauges"], warnings=r["to_expired"], detail=detail)


@nt_extractor("CL-DUE")
def cl_ext_due(base_date):
    s = current_session()
    warn = env_int("cl.warn_days", 30, session=s)
    out = []
    members: dict[int, list] = {}
    for g in s.scalars(select(ClGauge).where(ClGauge.status == code("5526", "사용", session=s), ClGauge.due_date.is_not(None))
                       .order_by(ClGauge.gauge_no)):
        last = cs.last_approved(g.gauge_seq, s)
        if last is None or code_name(last.judge, session=s) not in cs.PASS_JUDGES:
            continue  # 유효한 교정이 없는 계측기(미교정)는 교정 만료 알림이 아니다
        due = g.due_date
        st = due_stage(base_date, due, warn)
        if st is None:
            continue
        stage, state = st
        dedup = f"{g.gauge_no}:{due.isoformat()}:{stage}"
        if already_alerted("CL-DUE", dedup, s):
            continue
        if g.plant_seq not in members:
            members[g.plant_seq] = [("U", u) for grp in ("QAMGR", "INSPECTOR") for u in group_members(grp, g.plant_seq, session=s)]
        recips = list(members[g.plant_seq])
        for crew in (crews_of_wc(g.wc_seq, session=s) if g.wc_seq else []):
            lead = crew_leader(crew, session=s)
            if lead and lead.get("user_seq"):
                recips.append(("U", lead["user_seq"]))
        recips = list(dict.fromkeys(recips))
        if not recips:
            continue
        out.append((recips, {"plant_seq": g.plant_seq, "ref_table": "cl_gauge", "ref_seq": g.gauge_seq, "sec_grade": "사내"},
                    {"gauge_no": g.gauge_no, "gauge_name": g.gauge_name, "due_date": due.isoformat(), "state": state},
                    dedup, "높음" if state == "만료" else None, None))
    return out
