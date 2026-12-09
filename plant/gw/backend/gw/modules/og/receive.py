"""IF-GW-01 수신 현황 계산 (그룹웨어 01 4.2·4.7·5.12절). `SY.ORG.CHECK` 작업과 01-12 화면이 같이 쓴다.

- "마지막 수신" = 그 묶음의 받은 호출 기록(`if_log`, 연동키 `{묶음} {행 수}행`)에서 서명을 통과하고 200으로 답한 것의 가장 늦은 시작 시각.
  거절된 요청(401 등)과 같은 요청 ID를 다시 받아 돌려준 것은 세지 않는다.
- "마지막 매일 송신 수신" = 본문의 `batch_kind`가 `매일`·`전체`인 요청을 받은 시각. 사원 묶음은 본문을 요약만 남겨
  기록에서 읽을 수 없으므로 수신 때 `if_key_state`(연동 키 상태)에 `IF-GW-01 / {묶음}:매일` 행으로 남긴다(`note_batch`).
- 상태: `지연`(**세 묶음 가운데 가장 늦은 수신 시각**이 `og.missing_hours`를 넘었거나 한 번도 받은 적 없음) > `보류 있음` > `정상`.
  ERP의 매일 송신은 바뀐 묶음만 보내는 차분이라 묶음마다 판정하면 바뀐 것이 없는 묶음이 늘 지연으로 보인다. 바뀐 것이 하나도 없는 날에는 ERP가
  사업단위 묶음 주소로 빈 묶음 한 건(`rows: []`)을 보내므로(`plant/gw/연동-요청.md` 9번), 세 묶음 가운데 하나라도 받았으면 ERP 송신은 살아 있다.
  묶음 표의 `마지막 수신`은 묶음마다 그대로 보인다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code

from ..ifm.models import IfKeyState, IfLog, IfOutbox
from ..sy.services import env_int
from .models import OgBizUnit, OgDept, OgEmp
from .services import BUNDLE_NAMES

IF_NO = "IF-GW-01"
# 묶음 순서는 ERP가 보내는 순서(사업단위 → 부서 → 사원)다
BUNDLES = ["biz-units", "depts", "employees"]
DAILY_KINDS = ("매일", "전체")
DEFAULT_MISSING_HOURS = 26


def bundle_name(bundle: str) -> str:
    return BUNDLE_NAMES[bundle]


def missing_hours(s: Session) -> int:
    return env_int("og.missing_hours", DEFAULT_MISSING_HOURS, session=s)


def _ok_logs(s: Session, bundle: str):
    """그 묶음을 받은 성공 기록(서명 통과, 200)."""
    return (select(IfLog).where(IfLog.direction == code("1515", "받음", session=s), IfLog.if_no == IF_NO,
                                IfLog.if_key.like(f"{bundle} %"), IfLog.http_status == 200))


def last_received(s: Session, bundle: str) -> datetime | None:
    sub = _ok_logs(s, bundle).subquery()
    return s.scalar(select(func.max(sub.c.started_at)))


def latest_received(s: Session) -> datetime | None:
    """세 묶음 가운데 가장 늦은 수신 시각(받은 적 없으면 None). 미수신 판정과 01-12의 `지연` 상태가 쓰는 기준이다."""
    times = [t for t in (last_received(s, b) for b in BUNDLES) if t is not None]
    return max(times) if times else None


def note_batch(s: Session, bundle: str, batch_kind: str | None) -> None:
    """`매일`·`전체` 요청을 받은 시각을 남긴다(5.12절 "마지막 매일 송신 수신 일시"). 커밋하지 않는다."""
    if batch_kind not in DAILY_KINDS:
        return
    key, now = f"{bundle}:매일", clock.now()
    st = s.get(IfKeyState, (IF_NO, key))
    if st is None:
        st = IfKeyState(if_no=IF_NO, if_key=key, last_sent_seq=0, last_sent_ok_seq=0, updated_at=now)
        s.add(st)
    st.last_recv_changed_at, st.updated_at = now, now
    s.flush()


def last_daily(s: Session, bundle: str) -> datetime | None:
    st = s.get(IfKeyState, (IF_NO, f"{bundle}:매일"))
    return st.last_recv_changed_at if st is not None else None


def held_count(s: Session, bundle: str) -> int:
    """보류 중인 행 수. 보류 건의 연동 키는 `{묶음 이름} {키}`다(받는 처리가 그렇게 남긴다)."""
    return s.scalar(select(func.count()).select_from(IfOutbox).where(
        IfOutbox.direction == code("1515", "받음", session=s), IfOutbox.if_no == IF_NO,
        IfOutbox.state == code("1514", "보류", session=s), IfOutbox.if_key.like(f"{bundle_name(bundle)} %"))) or 0


def held_rows(s: Session, bundle: str) -> list[IfOutbox]:
    return list(s.scalars(select(IfOutbox).where(
        IfOutbox.direction == code("1515", "받음", session=s), IfOutbox.if_no == IF_NO,
        IfOutbox.state == code("1514", "보류", session=s), IfOutbox.if_key.like(f"{bundle_name(bundle)} %"))
        .order_by(IfOutbox.outbox_seq)))


def is_late(s: Session, last: datetime | None, now: datetime | None = None) -> bool:
    now = now or clock.now()
    return last is None or now - last > timedelta(hours=missing_hours(s))


@dataclass
class BundleStat:
    bundle: str
    name: str
    use_count: int
    total_count: int
    last_at: datetime | None
    last_daily_at: datetime | None
    today_applied: int
    today_skipped: int
    held: int
    warn_7d: int
    status: str


def _counts(s: Session, bundle: str) -> tuple[int, int]:
    model = {"biz-units": OgBizUnit, "depts": OgDept, "employees": OgEmp}[bundle]
    total = s.scalar(select(func.count()).select_from(model)) or 0
    if bundle == "employees":
        use = s.scalar(select(func.count()).select_from(OgEmp).where(
            OgEmp.erp_deleted.is_(False), OgEmp.work_status.in_([code("2003", "재직", session=s)]))) or 0
    else:
        use = s.scalar(select(func.count()).select_from(model).where(model.use_yn.is_(True), model.erp_deleted.is_(False))) or 0
    return use, total


def bundle_stats(s: Session) -> list[BundleStat]:
    now = clock.now()
    day0 = datetime.combine(now.date(), time(0))
    late = is_late(s, latest_received(s), now)  # 지연은 묶음마다가 아니라 세 묶음 가운데 가장 늦은 수신으로 본다
    out = []
    for b in BUNDLES:
        use, total = _counts(s, b)
        logs = _ok_logs(s, b).subquery()
        today = s.execute(select(func.coalesce(func.sum(logs.c.processed_count), 0),
                                 func.coalesce(func.sum(logs.c.skipped_count), 0)).where(logs.c.started_at >= day0)).one()
        warn = s.scalar(select(func.count()).select_from(logs).where(
            logs.c.started_at >= now - timedelta(days=7), logs.c.warn_detail.is_not(None), logs.c.warn_detail != "")) or 0
        last, held = last_received(s, b), held_count(s, b)
        status = "지연" if late else "보류 있음" if held else "정상"
        out.append(BundleStat(b, bundle_name(b), use, total, last, last_daily(s, b), int(today[0]), int(today[1]), held,
                              int(warn), status))
    return out
