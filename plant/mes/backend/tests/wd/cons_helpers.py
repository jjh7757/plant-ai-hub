"""04 용접재료(07·08·09, P04-06) 시험 도우미. 시험 번호는 시연(`MI202612170005`, `S2-70522`)과 겹치지 않게 `T-…`로 짓는다.

03의 식별표 발행 처리가 아직 만들어지는 중이라 `mt_idtag` 행을 직접 만든다(출고 통지 `mt_issue`와 함께).
"""

from __future__ import annotations

import itertools
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdItem, MdPlant
from mes.modules.mt.models import MtIdtag, MtIssue
from mes.modules.wd import cons_services as cs
from mes.modules.wd.models import WdConsumable, WdWelder

from ..wo.helpers import dispatch, make_plan, make_wo

NOW = datetime(2027, 1, 18, 9, 0, 0)
ITEM = "CM-ER70S2-24"  # 용접재료 ER70S-2 (md seed, 단위 KG)
ITEM2 = "CM-ER90SB3-24"
PJT, UNIT = "T-PJT", "T-U1"  # `make_plan` 기본값
_n = itertools.count(1)


def p1(s) -> MdPlant:
    return s.scalars(select(MdPlant).where(MdPlant.biz_unit_cd == "P1")).one()


def make_cons(s, item_no: str = ITEM, **kw) -> WdConsumable:
    """용접재료 기준(`wd_consumable`). 기본은 건조 필요(300°C 1시간, 노출 4시간, 재건조 1회)."""
    it = s.scalars(select(MdItem).where(MdItem.item_no == item_no)).one()
    values = dict(item_seq=it.item_seq, sfa_spec="SFA-5.18", aws_class="ER70S-2", f_no="6", a_no="1",
                  form=code("4511", "솔리드와이어", session=s), dia_mm=Decimal("2.4"), processes=code("4501", "GTAW", session=s),
                  brand="시험", dry_required=True, dry_temp_c=300, dry_hours=Decimal("1"), hold_oven_temp_c=150, quiver_temp_c=70,
                  exposure_hours=Decimal("4"), redry_max=1, use_yn=True)
    values.update(kw)
    c = WdConsumable(**values)
    s.add(c)
    s.flush()
    return c


def make_tag(s, item_no: str = ITEM, *, qty: str = "5", status: str = "대조완료", recv: str = "수령", pjt: str | None = PJT,
             unit: str | None = UNIT, plant_seq: int | None = None, heat: str = "T-S2-70522", lot: str = "T-LOT-W1") -> MtIdtag:
    n = next(_n)
    plant = plant_seq or p1(s).plant_seq
    it = s.scalars(select(MdItem).where(MdItem.item_no == item_no)).one()
    iss = MtIssue(plant_seq=plant, erp_out_no=f"TW{n:08d}", erp_out_serl=1, out_kind=code("3510", "출고", session=s), seq_no=1,
                  out_date=date(2027, 1, 18), item_seq=it.item_seq, lot_no=lot, heat_no=heat, mill_cert_no="T-MTC", qty=Decimal(qty),
                  unit_cd="KG", out_wh_cd="X", sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s),
                  file_count=0, recv_kind=code("3518", "원자재", session=s), recv_status=code("3509", recv, session=s),
                  first_recv_at=NOW, last_recv_at=NOW, if_request_id="TEST", pjt_no=pjt, unit_no=unit)
    s.add(iss)
    s.flush()
    t = MtIdtag(tag_no=f"T-MI{n:04d}", plant_seq=plant, issue_seq=iss.issue_seq, item_seq=it.item_seq, lot_no=lot, heat_no=heat,
                qty=Decimal(qty), unit_cd="KG", used_qty=Decimal("0"), remain_qty=Decimal(qty), status=code("3511", status, session=s),
                pjt_no=pjt, unit_no=unit, issued_by=0, issued_at=NOW, sec_grade=code("1511", "사내", session=s),
                data_origin=code("1512", "자사", session=s))
    s.add(t)
    s.flush()
    return t


def make_welder(s, worker_seq: int, stamp: str, status: str = "사용") -> WdWelder:
    w = WdWelder(worker_seq=worker_seq, stamp_no=stamp, status=code("4517", status, session=s), registered_at=date(2026, 1, 1),
                 stamp_assigned_by=0)
    s.add(w)
    s.flush()
    return w


def build(db, pop_worker, *, emp_no: str = "TW6101", stamp: str = "T-W1", dry: bool = True, qty: str = "5", cons_kw: dict | None = None,
          item_no: str = ITEM, tag_kw: dict | None = None, wo_no: str = "TW00000001", plan_no: str = "T-PLAN-W01") -> SimpleNamespace:
    """기준 + 식별표 + 용접사(작업반 `WC150-A` 명단) + 배분된 용접 작업지시. 필요한 키를 담아 돌려준다."""
    worker = pop_worker(emp_no, groups=("WORKER",), name="시험용접사")
    with db() as s:
        cons = make_cons(s, item_no, dry_required=dry, **(cons_kw or {}))
        tag = make_tag(s, item_no, qty=qty, **(tag_kw or {}))
        welder = make_welder(s, worker, stamp)
        plan = make_plan(s, plan_no, plant_seq=tag.plant_seq)
        wo = make_wo(s, plan, wo_no, "P50", "접수")
        dispatch(s, wo, status="배분")
        return SimpleNamespace(cons_seq=cons.cons_seq, tag_seq=tag.tag_seq, tag_no=tag.tag_no, worker=worker, welder_seq=welder.welder_seq,
                               wo_seq=wo.wo_seq, wo_no=wo_no, plant_seq=tag.plant_seq, crew_seq=wo.crew_seq, plan_seq=plan.plan_seq)


def dry_and_store(s, tag_seq: int, at: datetime = NOW, *, temp: int = 310, hours: float = 1.5, oven: str = "OV-151") -> None:
    """건조 한 번(끝남) + 보관 오븐 투입을 기록한다. 끝 시각 = `at`."""
    from datetime import timedelta

    cs.cons_dry_record(tag_seq, "건조", oven, temp, start_at=at - timedelta(hours=hours), end_at=at, now=at, session=s)
    cs.cons_dry_record(tag_seq, "보관투입", oven, 150, start_at=at, now=at, session=s)


def screen_post(c, program: str, path: str, body: dict | None = None):
    return c.post(f"/api/v1/mes/wd/{program}/{path}", json=body or {}, headers={"X-CSRF-Token": c.headers.get("X-CSRF-Token", "")})


def user_as(make_user, login_as, user_id: str, groups, *, plant: str = "P1", emp_no: str | None = None):
    """그룹 구성원(시연 공장 P1 읽기·쓰기)으로 로그인한 클라이언트. `c.worker_seq`·`c.user_seq`가 붙는다."""
    u = make_user(user_id, groups, plant=plant, emp_no=emp_no)
    c = login_as(user_id)
    c.worker_seq, c.user_seq = u.worker_seq, u.user_seq
    return c
