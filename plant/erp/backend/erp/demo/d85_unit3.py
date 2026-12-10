"""시연 3나-1. 3호기 생산계획 → 작업지시생성 → IF-MES-02 (04 설계서 5.3절, 7.1~7.4절, 대조 문서 3.5절, MES 시연 seed `wo/seed/s490_demo.py`의 3호기 행).

모두 생산관리팀 오세훈(`170031`)이 생산 화면으로 한다. 2호기와 같은 방식(`d74_production.py`의 `request`·`plan`·`create_wo`)이다.

| 일시 | 일 | 번호 |
|---|---|---|
| 2027-01-06 09:00 | 생산사업장별생산품목: 3호기 고압 과열기 코일(HPSH → CWELD, 생산부서 용접팀 `D630`) | |
| 2027-01-06 09:10 | 3호기 생산의뢰 1행(HPSH, 수량 1 EA, WBS 4.9.3 `[3호기] 고압 모듈 용접`) | 의뢰 `202701060001` |
| 2027-01-06 09:20 | 주간생산계획 1행 저장 → 일괄확정 | 계획 `202701060001` |
| 2027-01-07 09:00 | 작업지시생성 → IF-MES-02 2건 | `202701070001`(P50 WC150), `202701070002`(P70 WC170) |

MES 시연 seed의 3호기 행(품번 `HRS-260302-001-03-HPSH`, 공정흐름 CWELD, 작업예정일 0001 = 2027-01-18, 0002 = 2027-02-05, 납기 2027-02-05)을 그대로 따랐다.
MES seed는 3호기 WBS를 4.6.3으로 넣었지만 WBS의 원천은 PMS이고 PMS 템플릿에서 `[3호기] 고압 모듈 용접`은 4.9.3이다(대조 문서 4절 2번).
ERP는 PMS가 보낸 WBS(`pj_wbs`)에서 이름으로 찾아 그 작업 키를 쓴다.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from ..modules.da.models import DaWh
from ..modules.pj.models import PjWbs
from . import util as u
from .d74_production import P1, PROD, _routing, create_wo, plan, request

ORDER = 85

WBS_NAME = "[3호기] 고압 모듈 용접"
ITEM = f"{P1}-03-HPSH"
DATES = ("2027-01-18", "2027-02-05", "2027-02-05")  # 계획시작(= 0001 작업예정일), 계획완료(= 0002 작업예정일), 납기


def wbs_no(s) -> str:
    """ERP가 받은 WBS(`pj_wbs`)에서 3호기 고압 모듈 용접을 찾는다(PMS 템플릿에서는 4.9.3)."""
    from .slip_flow import pjt_of

    w = s.scalars(select(PjWbs).where(PjWbs.pjt_seq == pjt_of(s, P1).pjt_seq, PjWbs.wbs_name == WBS_NAME)).one()
    assert w.wbs_key == u.wbs_key(P1, w.wbs_order), (w.wbs_order, w.wbs_key)
    return w.wbs_order


def _site_item(s) -> None:
    from .d10_master import _require_rw

    it = u.item_by_no(s, ITEM)
    d630 = u.dept_by_cd(s, "D630").dept_seq
    wh = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-MAT")).one().wh_seq
    with u.as_user(s, PROD, "2027-01-06 09:00") as p:
        _require_rw(s, p, "FrmWPDSiteItem")
        u.screen_save(s, p, "FrmWPDSiteItem", sheets={"sheet1": [{
            "_state": "A", "item_seq": it.item_seq, "routing_seq": _routing(s, "CWELD").routing_seq, "prod_dept_seq": d630, "in_wh_seq": wh,
            "is_final_insp": False, "is_auto_in": False, "biz_unit_seq": p.biz_unit_seq}]})


def run(s) -> None:
    no = wbs_no(s)
    _site_item(s)
    req = request(s, "2027-01-06 09:10", [dict(pjt=P1, unit=f"{P1}-03", wbs=no, item_no=ITEM, due=DATES[2])])
    assert req.req_no == "202701060001", req.req_no
    plans = plan(s, "2027-01-06 09:20", req, [DATES])
    assert [x.plan_no for x in plans] == ["202701060001"], [x.plan_no for x in plans]
    wos = create_wo(s, "2027-01-07 09:00", plans)
    assert [w.wo_no for w in wos] == ["202701070001", "202701070002"], [w.wo_no for w in wos]
    u.mark_outbox_sent(s, delay=timedelta(minutes=2))
