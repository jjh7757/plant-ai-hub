"""`SY.SYNC.CHECK` 동기화 미수신 점검 (설계서 01 7.6절 끝)과 연동 감시 알림.

- 매일 08:00: 마지막 IF-PMS-01 성공(경고 포함) 수신 뒤 `01.sync.missing_hours`(26시간)가 지났으면 알림 `IF-SYNC-MISSING`을
  시스템 관리자 그룹(`SYSADMIN`)에 낸다. 한 번도 받지 못했으면 미수신으로 본다.
- 같은 작업이 전체 동기화에서 빠진 사용자도 한 번 알린다(`full_sync_absent`). ERP는 `kind: full`도 한 요청에 한 행씩 보내고 묶음의 끝 표시가 없어서
  요청 하나만 보고는 "전체 목록에 없는 사용자"를 판정할 수 없다. 수신 처리(`org_sync`)는 실려 온 사용자에 시각(`sy_user.full_seen_at`)만 적고,
  이 작업이 묶음이 지난 뒤(마지막 `full` 행이 온 지 1시간 뒤부터 `01.sync.missing_hours`까지) 그 묶음에 한 번도 오지 않은 사용자를 작업 기록 경고로 남긴다.
  묶음마다 한 번이다: 같은 묶음은 그 창을 지나면 다시 알리지 않는다. 사용자를 지우지는 않는다(설계서 01 7.6절).
- `IF-HOLD-AGED`·`IF-SYNC-MISSING`의 일일 대상 추출(`@nt_extractor`, 시드의 `extractor` 이름과 규칙 코드 양쪽으로 등록).
  두 경로(이 작업과 `NT.DAILY`)는 같은 중복 키를 써서 같은 날 알림이 두 번 생기지 않는다.
- `notify_if_failed(s, outbox_row)`: 공용 대기열이 건을 `실패`로 바꾼 뒤 알림 `IF-FAILED`를 내는 처리. 공용 `outbox.py`에는 모든 경로에 걸리는
  자리가 없고 경로마다 `outbound(..., on_response=…)`가 있으므로 `interfaces/`가 경로를 등록할 때 이 함수를 `on_response`로 단다(보고 참고).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import JobContext, JobResult, job

from ..models import IfLog, IfOutbox, SyUser
from ..notify import nt_extractor, nt_put
from ..services import config, group_members

SYNC_IF = "IF-PMS-01"
FULL_BUNDLE_SPAN = timedelta(hours=1)  # 전체 동기화 한 묶음의 길이로 보는 시간(ERP가 사원 수만큼의 요청을 몇 분 안에 쏟는다). 이 안에 온 `full` 행은 한 묶음이다


def last_sync_received(s: Session) -> datetime | None:
    """마지막으로 반영한(성공·경고) IF-PMS-01 수신의 시각."""
    ok = [code("1205", "성공", session=s), code("1205", "경고", session=s)]
    return s.scalar(select(func.max(IfLog.ended_at)).where(
        IfLog.if_no == SYNC_IF, IfLog.direction_cd == code("1202", "받음", session=s), IfLog.pms_result_cd.in_(ok)))


def sync_missing(s: Session, now: datetime | None = None) -> tuple[bool, int]:
    """(미수신인가, 기준 시간). 한 번도 못 받았어도 미수신이다."""
    hours = int(config("01.sync.missing_hours", 26, session=s) or 26)
    last = last_sync_received(s)
    return (last is None or (now or clock.now()) - last > timedelta(hours=hours)), hours


def full_sync_absent(s: Session, now: datetime | None = None) -> tuple[datetime | None, list[SyUser]]:
    """(마지막 전체 동기화 묶음의 끝 시각, 그 묶음에 오지 않은 PMS 사용자). 점검할 묶음이 없으면 `(None, [])`.

    점검 대상 묶음 = 마지막 `full` 행이 온 시각 T가 `FULL_BUNDLE_SPAN` 전보다 오래되고(묶음이 끝났다고 본다) `01.sync.missing_hours`보다는 새로운 것
    (그보다 오래된 묶음은 이미 알렸다). 그 묶음에 오지 않은 사용자 = 사번이 있고 지워지지 않았으며 `full_seen_at`이 T − `FULL_BUNDLE_SPAN`보다 이르거나 없는 사람."""
    now = now or clock.now()
    hours = int(config("01.sync.missing_hours", 26, session=s) or 26)
    last = s.scalar(select(func.max(SyUser.full_seen_at)))
    if last is None or now - last < FULL_BUNDLE_SPAN or now - last > timedelta(hours=hours):
        return None, []
    cut = last - FULL_BUNDLE_SPAN
    users = list(s.scalars(select(SyUser).where(SyUser.emp_no.is_not(None), SyUser.is_deleted == False,  # noqa: E712
                                                (SyUser.full_seen_at.is_(None)) | (SyUser.full_seen_at < cut)).order_by(SyUser.emp_no)))
    return last, users


def _missing_targets(s: Session, base: date) -> list[tuple]:
    missing, hours = sync_missing(s)
    if not missing:
        return []
    return [(group_members("SYSADMIN", session=s), {"ref_table": "if_log"}, {"hours": hours}, "sync-missing", None, None)]


@job("SY.SYNC.CHECK")
def sync_check(ctx: JobContext) -> JobResult:
    s = ctx.session
    missing, hours = sync_missing(s, ctx.now)
    last_full, absent = full_sync_absent(s, ctx.now)
    notes: list[str] = []
    made: list = []
    if missing:
        made = nt_put("IF-SYNC-MISSING", group_members("SYSADMIN", session=s), {"ref_table": "if_log"}, {"hours": hours},
                      dedup_key="sync-missing", base_date=ctx.now.date(), session=s)
        notes.append(f"사용자·조직 동기화(IF-PMS-01)를 {hours}시간 넘게 받지 못했습니다.")
    if absent:
        who = ", ".join(f"{u.user_name}({u.emp_no})" for u in absent[:10]) + (f" 외 {len(absent) - 10}명" if len(absent) > 10 else "")
        notes.append(f"전체 동기화({last_full:%Y-%m-%d %H:%M})에 오지 않은 PMS 사용자가 {len(absent)}명 있습니다(지우지 않았습니다): {who}")
    if not notes:
        return JobResult(processed=0, detail="동기화를 제때 받았습니다.")
    return JobResult(processed=len(made), warnings=len(notes), result="경고", detail=" ".join(notes))


@nt_extractor("IF-SYNC-MISSING")
@nt_extractor("if_sync_missing_targets")
def sync_missing_targets(base_date: date) -> list[tuple]:
    from plant_common.db.engine import current_session

    return _missing_targets(current_session(), base_date)


@nt_extractor("IF-HOLD-AGED")
@nt_extractor("if_hold_aged_targets")
def hold_aged_targets(base_date: date) -> list[tuple]:
    """하루를 넘겨 보류 중인 받은 건을 (인터페이스, 보류 사유)별로 묶어 시스템 관리자 그룹에 알린다(4.8절)."""
    from plant_common.db.engine import current_session

    s = current_session()
    cutoff = clock.now() - timedelta(days=1)
    rows = s.execute(
        select(IfOutbox.if_no, IfOutbox.hold_reason, func.count()).where(
            IfOutbox.direction_cd == code("1202", "받음", session=s), IfOutbox.state_cd == code("1203", "보류", session=s),
            IfOutbox.created_at < cutoff).group_by(IfOutbox.if_no, IfOutbox.hold_reason).order_by(IfOutbox.if_no)).all()
    if not rows:
        return []
    admins = group_members("SYSADMIN", session=s)
    return [(admins, {"ref_table": "if_outbox"}, {"if_no": if_no, "count": n, "hold_reason": reason or "수동"},
             f"{if_no}:{reason or '수동'}", None, None) for if_no, reason, n in rows]


def notify_if_failed(s: Session, row: IfOutbox) -> list[int]:
    """대기열 건이 최종 `실패`면 알림 `IF-FAILED`(시스템 관리자 그룹)를 낸다. 실패가 아니면 아무것도 하지 않는다."""
    if row.state_cd != code("1203", "실패", session=s):
        return []
    return nt_put("IF-FAILED", group_members("SYSADMIN", session=s), {"ref_table": "if_outbox", "ref_seq": row.outbox_seq},
                  {"if_no": row.if_no, "if_key": row.if_key, "try_count": row.try_count, "error": (row.last_error or "")[:200]},
                  dedup_key=f"outbox:{row.outbox_seq}", session=s)
