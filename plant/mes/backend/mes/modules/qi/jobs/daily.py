"""`QI.DAILY` 검사 일일 판정(매일 05:15, 선행 `CL.CALIB.DAILY`, MES 05 7.18절, 4.5절)과 일일 알림의 대상 추출(7.19절 표).

## 단계 등록형 (정함)

`QI.DAILY`는 등록된 단계를 `order` 순으로 돈다. 검사 기록·부적합 에이전트는 자기 단계를 같은 작업에 더한다:

```python
from mes.modules.qi.jobs.daily import register_daily_step

register_daily_step(60, "부적합 결정 기한", fn)   # fn(ctx: JobContext) -> {"processed": n, "warnings": n, "detail": "…"} | None
```

같은 `order`를 다시 등록하면 바꾼다(같은 모듈의 다시 불러오기). 한 단계가 예외를 내면 작업 전체가 실패하고 되돌아간다.

| order | 단계 (7.18절 번호) | 이 파일 |
|---|---|---|
| 10 | 1. 검사원 자격 상태 판정(`cert_refresh_states`) | 등록함 |
| 20 | 2. 통지 기한이 지났는데 통지 기록이 없는 `qi_notice` 세기 | 등록함 |
| 30 | 3. 작업지시를 받은 지 1일이 지났는데 ITP가 확정 전인 생산계획 세기 | 등록함 |
| 40 | (정함) 확정 ITP의 포인트 실행 행 맞추기(`point_sync`) — 확정 뒤 받은 작업지시의 행 | 등록함 |
| 50 | 4. 예정 시작이 오늘 + 2일 안인 배분 작업지시 중 `hold_check`가 대기인 것 세기 | 등록함 |
| 60 | 5. 결정 기한 넘은 부적합·오래된 미결 부적합 | 부적합 에이전트가 등록 |

결과는 실행 기록(처리 수·경고 수·상세)에만 남긴다. 알림은 06:30 `NT.DAILY`가 아래 추출 처리로 뽑는다:
`QI-NOTICE-DUE`(`qi_ext_notice_due`), `QI-HOLD-WAIT`(`qi_ext_hold_wait`), `QI-CERT-SOON`(`qi_ext_cert`), `QI-ITP-MISSING`(`qi_ext_itp_missing`).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.db import current_session

from ...md.models import MdInspItem, MdItem
from ...nt.services import nt_extractor
from ...sy.job_services import JobContext, JobResult, job
from ...sy.services import env_int, user_of_worker
from ...wo.models import WoPlan, WoWorkorder
from .. import point_services as ps
from ..cert_services import cert_expire_date, cert_refresh_states
from ..common import already_alerted, cd, due_stage, group_users, leader_user, nm
from ..itp_services import first_wo_recv, itp_effective, itp_of_plan
from ..models import QiInspectorCert, QiItp, QiNotice, QiReq

Step = Callable[[JobContext], "dict | None"]
STEPS: dict[int, tuple[str, Step]] = {}


def register_daily_step(order: int, name: str, fn: Step) -> None:
    """`QI.DAILY`에 단계를 더한다(머리말). `fn(ctx)` → `{processed, warnings, errors, detail}`(모두 선택) 또는 None."""
    STEPS[int(order)] = (name, fn)


# ================================================================ 단계 본문 (부르기 쉬운 함수 — 시험·화면도 쓴다)


def overdue_notices(at: datetime, s: Session) -> list[QiNotice]:
    """통지 기한이 지났는데 통지 기록이 없는 통지(입회결과 `대기`, 열린 요청의 것)."""
    open_ = [cd("5506", n, s) for n in ("접수", "통지중", "검사중")]
    return list(s.scalars(select(QiNotice).join(QiReq, QiReq.req_seq == QiNotice.req_seq)
                          .where(QiNotice.notice_at.is_(None), QiNotice.outcome == cd("5508", "대기", s), QiNotice.due_at < at,
                                 QiReq.status.in_(open_)).order_by(QiNotice.due_at)))


def itp_missing_plans(base: date, s: Session) -> list[tuple[WoPlan, QiItp | None]]:
    """작업지시를 받은 지 1일이 지났는데(첫 작업지시 수신일 ≤ 기준일 − 1) 유효한 ITP가 없는 생산계획(7.18절 3, 7.1절)."""
    out = []
    for p in s.scalars(select(WoPlan).order_by(WoPlan.erp_plan_no)):
        first = first_wo_recv(p.plan_seq, s)
        if first is None or first.date() > base - timedelta(days=1):
            continue
        itp = itp_of_plan(p.plan_seq, s)
        if not itp_effective(itp, s):
            out.append((p, itp))
    return out


def hold_wait_wos(base: date, s: Session) -> list[tuple[WoWorkorder, dict]]:
    """예정 시작(배분)이 기준일 + 2일 안인 `배분` 작업지시 중 `hold_check`가 대기인 것(7.18절 4)."""
    out = []
    for w in s.scalars(select(WoWorkorder).where(WoWorkorder.status == cd("2501", "배분", s), WoWorkorder.plan_start.is_not(None),
                                                 WoWorkorder.plan_start <= base + timedelta(days=2)).order_by(WoWorkorder.plan_start)):
        r = ps.hold_check_impl(w.wo_seq, s)
        if r["waiting"]:
            out.append((w, r))
    return out


def _step_cert(ctx: JobContext) -> dict:
    r = cert_refresh_states(ctx.base_date, session=ctx.session)
    return {"processed": r["certs"], "warnings": r["expired"], "detail": f"자격 {r['certs']}건(바뀜 {r['changed']}, 만료임박 {r['soon']}, 만료 {r['expired']})"}


def _step_notice(ctx: JobContext) -> dict:
    n = overdue_notices(ctx.now, ctx.session)
    return {"processed": len(n), "warnings": len(n), "detail": f"통지 기한 지남 {len(n)}건"}


def _step_itp(ctx: JobContext) -> dict:
    rows = itp_missing_plans(ctx.base_date, ctx.session)
    return {"processed": len(rows), "warnings": len(rows), "detail": f"ITP 미확정 생산계획 {len(rows)}건"}


def _step_sync(ctx: JobContext) -> dict:
    s = ctx.session
    made = 0
    n = 0
    for itp in s.scalars(select(QiItp).where(QiItp.status == cd("5501", "확정", s))):
        n += 1
        made += ps.point_sync(itp.itp_seq, session=s)["created"]
    return {"processed": n, "detail": f"확정 ITP {n}건, 실행 행 {made}줄 더함"}


def _step_hold(ctx: JobContext) -> dict:
    rows = hold_wait_wos(ctx.base_date, ctx.session)
    return {"processed": len(rows), "warnings": len(rows), "detail": f"H 대기 예정 작업지시 {len(rows)}건"}


register_daily_step(10, "검사원 자격 상태", _step_cert)
register_daily_step(20, "통지 기한", _step_notice)
register_daily_step(30, "ITP 미확정 생산계획", _step_itp)
register_daily_step(40, "포인트 실행 행 맞추기", _step_sync)
register_daily_step(50, "H 대기 예정 작업지시", _step_hold)


@job("QI.DAILY", prereq=["CL.CALIB.DAILY"])
def qi_daily_job(ctx: JobContext) -> JobResult:
    processed = warnings = errors = 0
    details = []
    for order in sorted(STEPS):
        name, fn = STEPS[order]
        r = fn(ctx) or {}
        processed += int(r.get("processed") or 0)
        warnings += int(r.get("warnings") or 0)
        errors += int(r.get("errors") or 0)
        details.append(f"{name}: {r.get('detail') or '끝'}")
    return JobResult(processed=processed, warnings=warnings, errors=errors, detail="; ".join(details)[:1000])


# ================================================================ 일일 알림 대상 추출 (7.19절 표)


def _plan_target(plant_seq: int, table: str, seq: int, grade) -> dict:
    return {"plant_seq": plant_seq, "ref_table": table, "ref_seq": seq, "sec_grade": grade}


@nt_extractor("QI-NOTICE-DUE")
def qi_ext_notice_due(base_date):
    s = current_session()
    at = datetime(base_date.year, base_date.month, base_date.day, 23, 59, 59)
    out = []
    for n in overdue_notices(at, s):
        rq = s.get(QiReq, n.req_seq)
        w = s.get(WoWorkorder, rq.wo_seq)
        acc = user_of_worker(rq.accepted_by, session=s) if rq.accepted_by else None
        recips = list(dict.fromkeys(([("U", acc)] if acc else []) + group_users("QAMGR", rq.plant_seq, s)))
        if recips:
            out.append((recips, _plan_target(rq.plant_seq, "qi_req", rq.req_seq, w.sec_grade if w else None),
                        {"req_no": rq.req_no, "party": nm(n.insp_party, s), "point_kind": nm(n.point_kind, s), "due_at": f"{n.due_at:%m-%d %H:%M}"},
                        f"NOTICE:{n.notice_seq}", None, None))
    return out


@nt_extractor("QI-HOLD-WAIT")
def qi_ext_hold_wait(base_date):
    s = current_session()
    out = []
    for w, r in hold_wait_wos(base_date, s):
        p0 = (r.get("points") or [None])[0]
        recips = list(dict.fromkeys(group_users("PRODCTL", w.plant_seq, s) + leader_user(w.crew_seq, s) + group_users("QAMGR", w.plant_seq, s)))
        if recips:
            out.append((recips, _plan_target(w.plant_seq, "wo_workorder", w.wo_seq, w.sec_grade),
                        {"wo_no": w.erp_wo_no, "plan_start": w.plan_start.isoformat(), "act_name": p0["act_name"] if p0 else r["message"],
                         "party": p0["insp_party_name"] if p0 else "ITP"}, w.erp_wo_no, None, None))
    return out


@nt_extractor("QI-CERT-SOON")
def qi_ext_cert(base_date):
    """정지가 아닌 자격 중 기준일이 만료임박 구간(만료일 − `qi.cert_warn_days` 이후, 7일 전 이후) 안이거나 만료 뒤인 것 — **그 단계로 아직 알리지 않은 것만**
    (`common.due_stage`·`already_alerted`; 매일 작업이 하루 못 돌아도 놓치지 않고, 다음 날 또 내지 않는다). 수신자 = 본인(관리 화면 계정이 있으면)·품질책임자.
    dedup = 자격 키 + 만료일 + 단계(교정·갱신으로 만료일이 바뀌면 새 건)."""
    s = current_session()
    warn = env_int("qi.cert_warn_days", 30, session=s)
    stop = cd("5524", "정지", s)
    from ...md.models import MdWorker

    out = []
    for c in s.scalars(select(QiInspectorCert).where(QiInspectorCert.state != stop).order_by(QiInspectorCert.cert_seq)):
        end = cert_expire_date(c)
        st = due_stage(base_date, end, warn)
        if st is None:
            continue
        stage, state = st
        dedup = f"{c.cert_seq}:{end.isoformat()}:{stage}"
        if already_alerted("QI-CERT-SOON", dedup, s):
            continue
        wk = s.get(MdWorker, c.worker_seq)
        me = user_of_worker(c.worker_seq, session=s)
        plant = wk.plant_seq if wk is not None and hasattr(wk, "plant_seq") else None
        recips = list(dict.fromkeys(([("U", me)] if me else []) + group_users("QAMGR", plant, s)))
        if not recips:
            continue
        it = s.get(MdInspItem, c.insp_item_seq)
        out.append((recips, _plan_target(plant, "qi_inspector_cert", c.cert_seq, "사내"),
                    {"worker_name": wk.worker_name if wk else "", "method": it.insp_item_name if it else "", "level": nm(c.level, s),
                     "state": state, "expire_date": end.isoformat()}, dedup, "높음" if state == "만료" else None, None))
    return out


@nt_extractor("QI-ITP-MISSING")
def qi_ext_itp_missing(base_date):
    s = current_session()
    out = []
    for p, itp in itp_missing_plans(base_date, s):
        recips = list(dict.fromkeys(group_users("INSPECTOR", p.plant_seq, s) + group_users("QAMGR", p.plant_seq, s)))
        if not recips:
            continue
        item = s.get(MdItem, p.item_seq)
        out.append((recips, _plan_target(p.plant_seq, "wo_plan", p.plan_seq, p.sec_grade),
                    {"plan_no": p.erp_plan_no, "item_name": item.item_name if item else "", "status": nm(itp.status, s) if itp else "없음"},
                    p.erp_plan_no, None, None))
    return out
