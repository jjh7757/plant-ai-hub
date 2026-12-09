"""`PP.OPEN.CLOSE` 열린 작업 자동 종료 (MES 03 7.21절, 7.9절, 7.3절 "재직이 끝난 사람"). 간격 10분.

1. 대상: 상태 `작업중` 실적. 각 실적의 조업 종료 시각을 01 `shift_of(작업반, 시작 시각)`으로 구한다.
2. 조업 안에서 시작했고 지금 ≥ 조업 종료 + `pp.auto_close_grace_min` → 종료 시각 = 조업 종료 시각으로 `pp_save_result('자동종료')`.
3. 조업외 시작이고 지금 ≥ 시작 + `pp.open_max_hours` → 종료 시각 = `last_activity_at`(시작과 같으면 시작 + 1분)으로 자동 종료.
4. 열린 작업자 행 중 01 `worker_active`가 거짓인 사람의 행은 실행 시각으로 닫는다. 그 실적에 남은 사람이 없으면 실적도 그 시각으로 자동 종료한다(정함).
5. 실적마다 따로 커밋한다. 한 실적의 오류는 되돌리고 실행 기록의 오류 건수·내용에 남긴 뒤 다음으로 간다.

자동 종료한 실적마다 `PP-AUTO-CLOSED`(반장, 작업반 POP 띠).
"""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import select

from ...md.services import shift_of, worker_active
from ...nt.services import nt_put
from ...sy.job_services import JobContext, JobResult, job, purge
from ...sy.services import code, env_int
from ...wo.models import WoWorkorder
from ...wo.services import wo_recipients
from .. import result_services as rs
from ..models import PpResult

log = logging.getLogger("mes.pp")

# 6.0절: 03의 기록 테이블은 `pp.log_years`(년, 기본 10)가 지나면 `SY.LOG.PURGE`가 지운다. 실적·투입·식별표·피스는 06 데이터북이 가리키므로 지우지 않는다.
purge("pp_event", "occurred_at", "pp.log_years", default=10)
purge("pp_result_hist", "occurred_at", "pp.log_years", default=10)


def _notify(s, r: PpResult, *, at=None, dedup: str | None = None) -> None:
    """`PP-AUTO-CLOSED`(반장, 작업반 POP 띠). `at`·`dedup`은 실적은 계속 열려 있고 재직이 끝난 사람의 행만 닫은 경우(7.3절)다."""
    wo = s.get(WoWorkorder, r.wo_seq)
    end_at = at or r.end_at
    try:
        nt_put("PP-AUTO-CLOSED", wo_recipients(r.plant_seq, crews=(r.crew_seq,), leaders=(r.crew_seq,), session=s),
               {"plant_seq": r.plant_seq, "ref_table": "pp_result", "ref_seq": r.result_seq, "sec_grade": r.sec_grade},
               {"result_no": r.result_no, "wo_no": wo.erp_wo_no if wo else "", "end_at": end_at.strftime("%m-%d %H:%M") if end_at else ""},
               dedup or f"PP-AUTO-CLOSED:{r.result_no}", session=s)
    except LookupError:
        log.warning("알림 규칙 PP-AUTO-CLOSED가 없습니다")


def due_end(s, r: PpResult, now) -> tuple[object | None, str]:
    """자동 종료할 실적이면 (종료 시각, 사유). 아니면 (None, "")."""
    if r.is_overtime:
        hours = env_int("pp.open_max_hours", 12, session=s)
        if now >= r.start_at + timedelta(hours=hours):
            end = r.last_activity_at if r.last_activity_at and r.last_activity_at > r.start_at else r.start_at + timedelta(minutes=1)
            return end, f"조업외 시작 {hours}시간 경과 — 마지막 기록 시각으로 자동 종료"
        return None, ""
    sh = shift_of(r.crew_seq, r.start_at, session=s)
    if sh.get("end_at") is None:
        return None, ""
    grace = env_int("pp.auto_close_grace_min", 60, session=s)
    if now >= sh["end_at"] + timedelta(minutes=grace):
        return sh["end_at"], f"조업 끝({sh['end_at']:%H:%M}) + {grace}분 자동 종료"
    return None, ""


def run_open_close(s, now) -> JobResult:
    a = rs.Actor(src_kind="배치")
    closed, errors, warns, notes = 0, 0, 0, []
    working = code("3501", "작업중", session=s)
    seqs = list(s.scalars(select(PpResult.result_seq).where(PpResult.status == working).order_by(PpResult.start_at)))
    for seq in seqs:
        try:
            r = s.get(PpResult, seq)
            if r is None or r.status != working:
                continue
            end, why = due_end(s, r, now)
            if end is None:  # 4. 재직이 끝난 사람의 열린 행
                gone = [x for x in rs.rows_of(s, r.result_seq) if x.to_at is None and not worker_active(x.worker_seq, now.date(), session=s)]
                if gone:
                    for x in gone:
                        x.to_at, x.leave_reason = now, "재직 종료(퇴직·휴직 수신)"
                    s.flush()
                    rs.r_event(s, "작업자빠짐", r, a, detail=", ".join(rs.worker_name(s, x.worker_seq) or "" for x in gone) + " 재직 종료")
                    # 7.3절: 재직이 끝난 사람의 행을 닫으면 반장에게 알린다(모두 빠져 자동 종료되면 아래 종료 알림이 그 알림이다)
                    if not [x for x in rs.rows_of(s, r.result_seq) if x.to_at is None]:
                        end, why = now, "작업자 모두 재직 종료"
                    else:
                        _notify(s, r, at=now, dedup=f"PP-AUTO-CLOSED:{r.result_no}:gone:{now:%Y%m%d%H%M%S}")
                        rep = [x for x in rs.rows_of(s, r.result_seq) if x.is_rep and x.to_at is None]
                        if not rep:
                            left = sorted([x for x in rs.rows_of(s, r.result_seq) if x.to_at is None], key=lambda y: (y.from_at, y.serl))
                            for x in rs.rows_of(s, r.result_seq):
                                x.is_rep = x is left[0]
                            r.rep_worker_seq = left[0].worker_seq
            if end is not None:
                w = rs.close_forced(s, r, end, "자동종료", why, a)
                warns += len(w)
                _notify(s, r)
                closed += 1
            s.commit()
        except Exception as e:  # noqa: BLE001  한 실적의 오류는 그 실적만 되돌린다
            s.rollback()
            errors += 1
            notes.append(f"{seq}: {type(e).__name__}: {e}"[:300])
            log.exception("자동 종료 실패: result_seq=%s", seq)
    return JobResult(processed=closed, warnings=warns, errors=errors, detail=f"자동 종료 {closed}건" + ("; " + " / ".join(notes) if notes else ""))


@job("PP.OPEN.CLOSE")
def pp_open_close(ctx: JobContext) -> JobResult:
    return run_open_close(ctx.session, ctx.now)
