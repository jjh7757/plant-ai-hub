"""시연 3가-3. 생산의뢰 → 주간생산계획(확정) → 작업지시생성 → IF-MES-02 (04 설계서 5.3절, 7.1~7.4절, 대조 문서 3.5절).

모두 생산관리팀 오세훈(`170031`)이 생산 화면(`FrmWPDSiteItem`·`FrmWPDReq`·`FrmWPDPlan`)으로 한다.

| 일시 | 일 | 번호 |
|---|---|---|
| 2026-10-20 09:00 | 김도윤(P2 PM)이 오세훈에게 P2 프로젝트권한(프로젝트권한등록) | |
| 2026-10-20 10:00 | 생산사업장별생산품목: 2호기 모듈 셋(HPSH·HPEV → CWELD, HPHD → HWELD), 1호기 고압 헤더 조립체(HWELD, 자동입고), P2 헤더(HEADER). 생산부서 용접팀 `D630` | |
| 2026-10-20 10:30 | P2 `BLR-260701-002`의 모듈 품목 `BLR-260701-002-01-HPHD`(고압 헤더 조립체) 등록, 공정흐름 HEADER와 공정별 워크센터 | |
| 2026-10-23 09:20 | 1호기 출하 전 마무리: 고압 헤더 조립체 보강 용접 의뢰·계획(WBS 4.1.3) | 계획 `202610230001` |
| 2026-10-24 09:00 | 1호기 작업지시생성 → IF-MES-02 | `202610240001` (WC150) |
| 2026-10-25 09:20 | P2 헤더 조립체 의뢰·계획 | 계획 `202610250001` |
| 2026-10-26 09:00 | P2 작업지시생성(HEADER 6공정) → IF-MES-02 | `202610260001` ~ `0006` |
| 2026-11-15 10:10 | 2호기 생산의뢰 3행(HPSH·HPEV·HPHD, 수량 1 EA, WBS 4.5.3) | 의뢰 `202611150001` |
| 2026-11-15 10:30 | 주간생산계획 3행 저장 → 일괄확정 | `202611150001` ~ `0003` |
| 2026-11-16 13:40 | 작업지시생성 → IF-MES-02 5건(13:42 MES 접수) | `202611160001` ~ `0005` |

1호기·P2의 작업지시는 11월 원가의 공수 배부 기준(06 7.4절: 용접WC 공수 1호기 : 2호기 : P2 = 3 : 2 : 5, 절단·조립WC는 P2)이 되는
실적을 받으려고 둔 것이다(시나리오에 번호가 없어 시연 3가가 정했다. MES 시연 seed에는 없는 작업지시다).
"""

from __future__ import annotations

from sqlalchemy import select

from ..modules.da.models import DaItemAsset, DaItemClass, DaUnit, DaWh
from ..modules.da.services import create_item
from ..modules.pd import plan_services as ps
from ..modules.pd.models import PdPlan, PdReq, PdRoutingType, PdWorkcenter, PdWorkorder
from . import util as u
from .d10_master import _require_rw

ORDER = 74

PROD = "170031"  # 오세훈(생산관리팀)
P1, P2 = "HRS-260202-001", "BLR-260701-002"
P2_ITEM = f"{P2}-01-HPHD"
HEADER_WC = [(10, "WC110"), (20, "WC120"), (30, "WC140"), (40, "WC150"), (50, "WC170"), (60, "WC160")]

# 2호기 (대조 문서 3.5절): (품번 꼬리, 계획시작 = 첫 공정 작업예정일, 계획완료 = 마지막 공정 작업예정일, 납기)
UNIT2 = [("HPSH", "2026-11-18", "2026-12-08", "2026-12-08"),
         ("HPEV", "2026-11-27", "2026-12-20", "2026-12-20"),
         ("HPHD", "2026-12-04", "2026-12-08", "2026-12-08")]


def _pjt(s, no: str):
    from .slip_flow import pjt_of

    return pjt_of(s, no)


def _unit(s, no: str) -> int:
    from .slip_flow import unit_of

    return unit_of(s, no).unit_seq


def _routing(s, cd: str) -> PdRoutingType:
    return s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == cd, PdRoutingType.routing_rev == "01")).one()


def _masters(s) -> None:
    """P2 프로젝트권한(오세훈), P2 모듈 품목과 공정흐름, 생산사업장별생산품목."""
    p2 = _pjt(s, P2)
    with u.as_user(s, "150012", "2026-10-20 09:00") as p:  # P2 PM 김도윤이 생산관리 담당에게 프로젝트권한(02 8.3절)
        u.screen_save(s, p, "FrmWPJAuth", head={"pjt_seq": p2.pjt_seq}, sheets={"auth": [
            {"_state": "A", "emp_seq": u.emp_by_no(s, PROD).emp_seq}]})
    asset = s.scalars(select(DaItemAsset).where(DaItemAsset.asset_name == "반제품")).one()
    klass = s.scalars(select(DaItemClass).where(DaItemClass.class_level == 3, DaItemClass.class_name == "사내제작 모듈")).one()
    ea = s.scalars(select(DaUnit).where(DaUnit.unit_cd == "EA")).one()
    with u.as_user(s, PROD, "2026-10-20 10:30") as p:
        _require_rw(s, p, "FrmWDAItem")
        create_item(s, asset_seq=asset.asset_seq, class_s_seq=klass.class_seq, item_name="[BLR 1호기] 고압 헤더 조립체", item_no=P2_ITEM,
                    spec=None, proc_type="사내제작", base_unit_seq=ea.unit_seq, item_status="사용", dom_imp="내자", vat_kind="일반과세율",
                    vat_type="과세", is_lot=True, pjt_seq=p2.pjt_seq, pjt_item_kind="재료자원품목", sec_grade=p2.sec_grade,
                    data_origin=p2.data_origin)
    it = u.item_by_no(s, P2_ITEM)
    hdr = _routing(s, "HEADER")
    wcs = {w.wc_cd: w.wc_seq for w in s.scalars(select(PdWorkcenter))}
    with u.as_user(s, PROD, "2026-10-20 10:40") as p:
        u.screen_save(s, p, "FrmWPDItemRouting", sheets={"sheet1": [
            {"_state": "A", "item_seq": it.item_seq, "routing_seq": hdr.routing_seq, "is_default": True}]})
        u.screen_save(s, p, "FrmWPDItemProcWc", head={"item_seq": it.item_seq, "routing_seq": hdr.routing_seq}, sheets={"sheet1": [
            {"_state": "A", "step_no": st, "wc_seq": wcs[wc], "is_default": True, "proc_item_name": it.item_name,
             "proc_item_no": it.item_no} for st, wc in HEADER_WC]})

    d630 = u.dept_by_cd(s, "D630").dept_seq
    wh_fg = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-FG")).one().wh_seq
    wh_mat = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-MAT")).one().wh_seq
    rows = []
    for tail, _a, _b, _c in UNIT2:
        no = f"{P1}-02-{tail}"
        rows.append({"_state": "A", "item_seq": u.item_by_no(s, no).item_seq, "routing_seq": _routing(s, "HWELD" if tail == "HPHD" else "CWELD").routing_seq,
                     "prod_dept_seq": d630, "in_wh_seq": wh_mat, "is_final_insp": False, "is_auto_in": False})
    rows.append({"_state": "A", "item_seq": u.item_by_no(s, f"{P1}-01-HPHD").item_seq, "routing_seq": _routing(s, "HWELD").routing_seq,
                 "prod_dept_seq": d630, "in_wh_seq": wh_fg, "is_final_insp": False, "is_auto_in": True})
    rows.append({"_state": "A", "item_seq": it.item_seq, "routing_seq": hdr.routing_seq, "prod_dept_seq": d630, "in_wh_seq": wh_mat,
                 "is_final_insp": False, "is_auto_in": False})
    with u.as_user(s, PROD, "2026-10-20 10:00") as p:
        for r in rows:
            r["biz_unit_seq"] = p.biz_unit_seq  # 화면에서는 조회조건의 생산사업장(P1)이 기본값으로 들어간다
        u.screen_save(s, p, "FrmWPDSiteItem", sheets={"sheet1": rows})


def request(s, at: str, lines: list[dict]) -> PdReq:
    """생산의뢰입력 저장. lines: {pjt, unit, wbs, item_no, due}."""
    rows = []
    for ln in lines:
        it = u.item_by_no(s, ln["item_no"])
        r = {"_state": "A", "pjt_seq": _pjt(s, ln["pjt"]).pjt_seq, "item_seq": it.item_seq, "unit_cd": it.base_unit_seq, "req_qty": 1,
             "due_date": ln["due"]}
        if ln.get("unit"):
            r["unit_seq"] = _unit(s, ln["unit"])
        if ln.get("wbs"):
            r["wbs_key"] = u.wbs_key(ln["pjt"], ln["wbs"])
        rows.append(r)
    with u.as_user(s, PROD, at) as p:
        head = {"biz_unit_seq": p.biz_unit_seq, "req_date": at[:10], "req_dept_seq": p.dept_seq, "req_emp_seq": p.emp_seq}
        res = u.screen_save(s, p, "FrmWPDReq", head=head, sheets={"items": rows})
    return s.get(PdReq, res["key"]["req_seq"])


def plan(s, at: str, req: PdReq, dates: list[tuple[str, str, str]]) -> list[PdPlan]:
    """의뢰 행을 주간생산계획으로 가져와(Jump 값) 시작·완료·납기를 넣어 저장하고 일괄확정한다. dates: 행마다 (시작, 완료, 납기)."""
    n = len(dates)
    with u.as_user(s, PROD, at) as p:
        init = ps.init_from_requests(s, p, [(req.req_seq, i) for i in range(1, n + 1)])
        rows = []
        for r, (start, end, due) in zip(init["sheets"]["sheet1"], dates):
            row = {k: r[k] for k in ("_state", "src_kind", "req_seq", "req_serl", "biz_unit_seq", "item_seq", "routing_seq", "prod_dept_seq",
                                     "plan_qty", "pjt_seq", "unit_seq", "wbs_key") if k in r}
            row.update(plan_start=start, plan_end=end, due_date=due)
            rows.append(row)
        before = set(s.scalars(select(PdPlan.plan_seq)))
        u.screen_save(s, p, "FrmWPDPlan", sheets={"sheet1": rows})
        plans = sorted((x for x in s.scalars(select(PdPlan)) if x.plan_seq not in before), key=lambda x: x.plan_no)
        u.screen_action(s, p, "FrmWPDPlan", "confirm", rows=[{"plan_seq": x.plan_seq} for x in plans])
    return plans


def create_wo(s, at: str, plans: list[PdPlan]) -> list[PdWorkorder]:
    with u.as_user(s, PROD, at) as p:
        u.screen_action(s, p, "FrmWPDPlan", "create_wo", rows=[{"plan_seq": x.plan_seq} for x in plans])
    return list(s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq.in_([x.plan_seq for x in plans])).order_by(PdWorkorder.wo_no)))


def run(s) -> None:
    from datetime import timedelta

    _masters(s)
    # 1호기 출하 전 마무리(고압 헤더 조립체 보강 용접)
    r1 = request(s, "2026-10-23 09:10", [dict(pjt=P1, unit=f"{P1}-01", wbs="4.1.3", item_no=f"{P1}-01-HPHD", due="2026-11-11")])
    p1 = plan(s, "2026-10-23 09:20", r1, [("2026-10-25", "2026-11-10", "2026-11-11")])
    w1 = create_wo(s, "2026-10-24 09:00", p1)
    assert [w.wo_no for w in w1] == ["202610240001"], [w.wo_no for w in w1]
    u.mark_outbox_sent(s, delay=timedelta(minutes=2))
    # P2 헤더 조립체
    r2 = request(s, "2026-10-25 09:10", [dict(pjt=P2, unit=f"{P2}-01", item_no=P2_ITEM, due="2026-12-29")])
    p2 = plan(s, "2026-10-25 09:20", r2, [("2026-10-31", "2026-12-29", "2026-12-29")])
    w2 = create_wo(s, "2026-10-26 09:00", p2)
    assert [w.wo_no for w in w2] == [f"20261026000{i}" for i in range(1, 7)], [w.wo_no for w in w2]
    u.mark_outbox_sent(s, delay=timedelta(minutes=2))
    # 2호기 고압 모듈 용접(WBS 4.5.3)
    r3 = request(s, "2026-11-15 10:10", [dict(pjt=P1, unit=f"{P1}-02", wbs="4.5.3", item_no=f"{P1}-02-{t}", due=due) for t, _a, _b, due in UNIT2])
    p3 = plan(s, "2026-11-15 10:30", r3, [(a, b, c) for _t, a, b, c in UNIT2])
    assert [x.plan_no for x in p3] == ["202611150001", "202611150002", "202611150003"], [x.plan_no for x in p3]
    w3 = create_wo(s, "2026-11-16 13:40", p3)
    assert [w.wo_no for w in w3] == [f"20261116000{i}" for i in range(1, 6)], [w.wo_no for w in w3]
    u.mark_outbox_sent(s, delay=timedelta(minutes=2))
