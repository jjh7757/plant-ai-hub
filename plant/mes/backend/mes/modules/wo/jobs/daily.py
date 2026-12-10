"""02의 매일 배치와 일일 알림 추출 — MES 02 4.6절, 7.11절(`WO.DAILY`), 7.10절(늦음), 7.12절(일일 규칙).

- `WO.DAILY`(매일 05:20, 선행 `WD.QUAL.DAILY`는 seed `sy_job.prereq_tasks`가 원본): 열린 작업지시(배분·진행)의 `용접사` 배정
  (배정·자격만료, 공정이 `wo.weld_proc_cds` 안)마다 7.8절 검사(계기 `매일재확인`, 확인한 사람 `SYSTEM`, `job_run_seq`)를 하고
  차단 → `자격만료`, 허용·경고 → `배정`. 알림은 여기서 넣지 않는다(06:30 `NT.DAILY`가 `WO-ASSIGN-QUAL`로 뽑는다). 한 사람의 오류는
  그 줄만 실패로 두고 다음으로 간다(저장점).
- 일일 규칙 셋의 대상 추출(`@nt_extractor`): `WO-NOT-DISPATCHED`, `WO-LATE`, `WO-ASSIGN-QUAL`. `NT.DAILY`가 부른다. 이 파일은 `jobs/`에 있어
  앱이 불러올 때 등록된다.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from sqlalchemy import select

from plant_common.db import current_session

from ...md.models import MdWorker
from ...nt.services import nt_extractor
from ...sy import services as _sy
from ...sy.job_services import JobContext, JobResult, job, purge
from ..dispatch_services import recheck_one
from ..models import WoAssign, WoAssignCheck, WoWorkorder
from ..services import is_weld_wo, status_cd, wo_late_of, wo_params, wo_recipients

log = logging.getLogger("mes.wo")

# 6.0절: 수신·배분·자격 확인 기록은 `wo.log_years`(년, 기본 10)가 지나면 `SY.LOG.PURGE`가 지운다(상태 이력 `wo_status_hist`는 작업지시와 함께 둔다)
purge("wo_recv_log", "received_at", "wo.log_years", default=10)
purge("wo_dispatch_log", "acted_at", "wo.log_years", default=10)
purge("wo_assign_check", "checked_at", "wo.log_years", default=10)


@job("WO.DAILY", prereq=["WD.QUAL.DAILY"])
def wo_daily(ctx: JobContext) -> JobResult:
    """7.11절. 실행 기록에 검사 인원·차단·경고·회복 수를 남긴다."""
    s = ctx.session
    try:
        sys_user = _sy.system_user("SYSTEM", session=s)
    except LookupError:
        sys_user = None
    welder = _sy.code("2506", "용접사", session=s)
    live = [_sy.code("2508", n, session=s) for n in ("배정", "자격만료")]
    opens = [status_cd(n, session=s) for n in ("배분", "진행")]
    q = (select(WoAssign, WoWorkorder).join(WoWorkorder, WoWorkorder.wo_seq == WoAssign.wo_seq)
         .where(WoAssign.role == welder, WoAssign.assign_status.in_(live), WoWorkorder.status.in_(opens))
         .order_by(WoWorkorder.erp_wo_no, WoAssign.assign_seq))
    people: set[int] = set()
    blocked = warned = recovered = errors = 0
    details: list[str] = []
    for a, w in list(s.execute(q)):
        if not is_weld_wo(w, session=s):
            continue
        try:
            with s.begin_nested():
                r = recheck_one(a, w, trigger="매일재확인", user_seq=sys_user, job_run_seq=ctx.run_seq, notify=False,
                                by_batch=True, s=s)
        except Exception as e:  # noqa: BLE001 — 한 사람의 오류는 그 줄만 실패
            errors += 1
            wk = s.get(MdWorker, a.worker_seq)
            details.append(f"{w.erp_wo_no} {wk.emp_no if wk else a.worker_seq}: {type(e).__name__}: {e}")
            log.warning("WO.DAILY 재검사 실패 %s", w.erp_wo_no, exc_info=True)
            continue
        if r["result"] is None:
            continue
        people.add(a.worker_seq)
        blocked += r["result"] == "차단"
        warned += r["result"] == "경고"
        recovered += bool(r["recovered"])
    detail = f"검사 {len(people)}명, 차단 {blocked}, 경고 {warned}, 회복 {recovered}"
    if details:
        detail += " / " + "; ".join(details)
    return JobResult(processed=len(people), warnings=warned + blocked, errors=errors, detail=detail[:2000])


# ================================================================ 일일 알림의 대상 추출 (7.12절)


def _target(w: WoWorkorder) -> dict:
    return {"plant_seq": w.plant_seq, "ref_table": "wo_workorder", "ref_seq": w.wo_seq, "sec_grade": w.sec_grade}


@nt_extractor("WO-NOT-DISPATCHED")
def wo_ext_not_dispatched(base_date: date) -> list[tuple]:
    """상태 `접수`이고 ERP 작업예정일 − `wo.dispatch_lead_days` ≤ 기준일. 수신자 생산관리. dedup_key = 작업지시번호."""
    s = current_session()
    lead = _sy.env_int("wo.dispatch_lead_days", 3, session=s)
    out = []
    for w in s.scalars(select(WoWorkorder).where(WoWorkorder.status == status_cd("접수", session=s),
                                                 WoWorkorder.erp_work_date <= base_date + timedelta(days=lead))
                       .order_by(WoWorkorder.erp_wo_no)):
        out.append((wo_recipients(w.plant_seq, groups=("PRODCTL",), session=s), _target(w), wo_params(w, session=s),
                    w.erp_wo_no, None, None))
    return out


@nt_extractor("WO-LATE")
def wo_ext_late(base_date: date) -> list[tuple]:
    """7.10절 늦음이 정상이 아닌 작업지시(배분·진행). 수신자 생산관리·반장. 7일 이상이면 중요도 높음. dedup_key = 작업지시번호 + 늦음구분."""
    s = current_session()
    out = []
    opens = [status_cd(n, session=s) for n in ("배분", "진행")]
    for w in s.scalars(select(WoWorkorder).where(WoWorkorder.status.in_(opens)).order_by(WoWorkorder.erp_wo_no)):
        late = wo_late_of(w.wo_seq, base_date, session=s)
        if not late or late["late_name"] == "정상":
            continue
        out.append((wo_recipients(w.plant_seq, groups=("PRODCTL",), leaders=(w.crew_seq,), session=s), _target(w),
                    wo_params(w, session=s, late_kind=late["late_name"], days=late["days"]),
                    f"{w.erp_wo_no}:{late['late_name']}", "높음" if late["days"] >= 7 else None, None))
    return out


@nt_extractor("WO-ASSIGN-QUAL")
def wo_ext_assign_qual(base_date: date) -> list[tuple]:
    """그날 `WO.DAILY`의 `매일재확인` 줄 중 결과 차단·경고. 수신자 반장·생산관리·용접관리. dedup_key = 작업지시번호 + 사번.
    한 사람의 여러 줄(프로세스·WPS)은 가장 나쁜 줄 하나로 묶는다."""
    s = current_session()
    trig = _sy.code("2511", "매일재확인", session=s)
    bad = {_sy.code("2507", n, session=s): n for n in ("경고", "차단")}
    start = datetime.combine(base_date, time(0))
    rows = s.scalars(select(WoAssignCheck).where(WoAssignCheck.trigger == trig, WoAssignCheck.result.in_(list(bad)),
                                                 WoAssignCheck.checked_at >= start,
                                                 WoAssignCheck.checked_at < start + timedelta(days=1))
                     .order_by(WoAssignCheck.check_seq))
    pick: dict[tuple[int, int], WoAssignCheck] = {}
    for c in rows:
        k = (c.wo_seq, c.worker_seq)
        if k not in pick or (bad[c.result] == "차단" and bad[pick[k].result] != "차단"):
            pick[k] = c
    out = []
    for (wo_seq, worker_seq), c in pick.items():
        w = s.get(WoWorkorder, wo_seq)
        wk = s.get(MdWorker, worker_seq)
        if w is None:
            continue
        out.append((wo_recipients(w.plant_seq, groups=("PRODCTL", "WELDENG"), leaders=(w.crew_seq,), session=s), _target(w),
                    wo_params(w, session=s, worker_name=wk.worker_name if wk else "", result=bad[c.result],
                              message=c.message),
                    f"{w.erp_wo_no}:{wk.emp_no if wk else worker_seq}", None, None))
    return out
