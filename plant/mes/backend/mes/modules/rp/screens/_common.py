"""06 현황 화면(06-12~06-15)이 함께 쓰는 도우미.

- 기준일이 **오늘 이후**이면 화면을 열 때 원본에서 계산하고(`calc_services`), **지난 날**이면 `RP.DAILY`가 만든 `rp_*_day`를 읽는다(7.17절 표).
  두 길이 같은 모양의 dict를 돌려주므로 화면 코드는 길을 가리지 않는다. 화면이 스스로 새로 고치지 않는다(사용자가 [조회]를 누른다).
- 데이터 권한(8.3절): 공장만 거른다(`need_read_plant`). 현황의 행은 등급으로 거르지 않는다(번호·상태·수뿐이다).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ...md.models import MdCrew, MdItem, MdProc, MdWorker
from ...md.screens._common import need_read_plant, need_write_plant, plant_cond, truth
from ...sy import services as _sy
from ...wo.models import WoPlan, WoWorkorder
from ...wo.screens._common import flag, to_date
from ..models import RpCrewDay, RpPlanDay, RpQiDay, RpUnitDay, RpWoDay

__all__ = ["need_read_plant", "need_write_plant", "plant_cond", "truth", "flag", "to_date", "base_day", "is_live", "calc_mode", "stored_wo_rows",
           "stored_crew_rows", "stored_plan_rows", "stored_unit_rows", "stored_qi_counts", "name_of"]


def base_day(cond: dict) -> date:
    return to_date(cond.get("base_date")) or clock.today()


def is_live(day: date) -> bool:
    """기준일이 오늘 이후이면 화면을 열 때 계산한다(지난 날은 집계를 읽는다)."""
    return day >= clock.today()


def calc_mode(live: bool, built_at: datetime | None) -> str:
    """머리의 `계산 방식`(5.12절)."""
    if live:
        return f"{clock.now():%H:%M} 조회 때 계산"
    return f"RP.DAILY 집계 {built_at:%Y-%m-%d %H:%M}" if built_at else "집계 없음(RP.DAILY가 아직 만들지 않았습니다)"


def name_of(s: Session, value: str | None) -> str | None:
    return _sy.code_name(value, session=s) if value else None


def _row(o) -> dict:
    return {c.name: getattr(o, c.name) for c in o.__table__.columns}


def stored_wo_rows(s: Session, plant_seq: int, day: date) -> list[dict]:
    """`rp_wo_day` → 계산 결과(`wo_rows`)와 같은 모양. 코드값은 이름으로, 늦음 이름·완료 일시는 작업지시에서 붙인다."""
    out = []
    for r in s.scalars(select(RpWoDay).where(RpWoDay.work_date == day, RpWoDay.plant_seq == plant_seq).order_by(RpWoDay.wo_seq)):
        d = _row(r)
        w = s.get(WoWorkorder, r.wo_seq)
        d.update(late_name=name_of(s, r.late_kind), erp_wo_no=w.erp_wo_no if w else None,
                 proc_done_at=w.proc_done_at if w else None, done_at=w.done_at if w else None, assign_blocked=False,
                 hold_points=[], hold_message="", last_result_at=None, assign_cnt=0, assign_lead="")
        out.append(d)
    return out


def stored_crew_rows(s: Session, plant_seq: int, day: date) -> list[dict]:
    return [_row(r) for r in s.scalars(select(RpCrewDay).where(RpCrewDay.work_date == day, RpCrewDay.plant_seq == plant_seq)
                                       .order_by(RpCrewDay.crew_seq))]


def stored_plan_rows(s: Session, plant_seq: int, day: date) -> list[dict]:
    out = []
    for r in s.scalars(select(RpPlanDay).where(RpPlanDay.work_date == day, RpPlanDay.plant_seq == plant_seq).order_by(RpPlanDay.plan_seq)):
        d = _row(r)
        p = s.get(WoPlan, r.plan_seq)
        d.update(erp_plan_no=p.erp_plan_no if p else None, pjt_no=p.pjt_no if p else "")
        out.append(d)
    return out


def stored_unit_rows(s: Session, plant_seq: int, day: date) -> list[dict]:
    return [_row(r) for r in s.scalars(select(RpUnitDay).where(RpUnitDay.work_date == day, RpUnitDay.plant_seq == plant_seq)
                                       .order_by(RpUnitDay.unit_no))]


def stored_qi_counts(s: Session, plant_seq: int, day: date) -> dict | None:
    r = s.get(RpQiDay, (day, plant_seq))
    return _row(r) if r else None


# 이름 모으기(화면 공통)
def crew_names(s: Session, crew_seqs: set[int]) -> dict[int, MdCrew]:
    return {c.crew_seq: c for c in s.scalars(select(MdCrew).where(MdCrew.crew_seq.in_(crew_seqs)))} if crew_seqs else {}


def worker_names(s: Session, seqs: set[int | None]) -> dict[int, str]:
    seqs = {x for x in seqs if x}
    return {w.worker_seq: w.worker_name for w in s.scalars(select(MdWorker).where(MdWorker.worker_seq.in_(seqs)))} if seqs else {}


def item_names(s: Session, seqs: set[int]) -> dict[int, str]:
    return {i.item_seq: i.item_name for i in s.scalars(select(MdItem).where(MdItem.item_seq.in_(seqs)))} if seqs else {}


def proc_map(s: Session) -> dict[int, MdProc]:
    return {p.proc_seq: p for p in s.scalars(select(MdProc))}
