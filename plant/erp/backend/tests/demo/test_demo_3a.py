"""시연 seed 3가: 2026년 11월까지 — 기초 잔액, 입고, 생산·출고·납품, MES 실적, 11월 전표, 11월 원가 결산과 마감 (시나리오 5절, 06 7절).

시연 seed가 만든 그대로를 읽는다. 11월은 `erp reset`만으로 업무마감 5종 → 결산처리 전체 → 제조원가마감까지 끝나 있고,
06 7절의 계산 예와 1원까지 같은지 본다. 이 테스트의 값은 2026-12 거래(`test_demo_3b.py`)가 바꾸지 않는다.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from plant_common.codes import code, code_name

from erp.demo import util
from erp.modules.ac.constants import BIZ_ORDER, LOGISTICS
from erp.modules.ac.models import AcAccount, AcBizClose, AcSlip, AcSlipRow
from erp.modules.co import close_engine as ce
from erp.modules.da.models import DaItem
from erp.modules.co.models import CoClose, CoCloseRun, CoEnv, CoPjtBudgetActual, CoPjtCost, CoPjtStockPrice, CoUnitCost
from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.lg.models import LgLot, LgStockLedger
from erp.modules.pd.models import PdPlan, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult
from erp.modules.pj.models import PjMatOut, PjMatOutRow, PjProject, PjUnit, SlPjtInvoice, SlPjtTaxBill
from erp.modules.pu.models import PuInRow, PuPo, PuPoRow, PuSettle
from erp.modules.sy.models import SyUser, SyUserGroup, SyUserGroupMember

P1, P2 = "HRS-260202-001", "BLR-260701-002"
YM = "202611"


def _p(s, no: str) -> PjProject:
    return s.scalars(select(PjProject).where(PjProject.pjt_no == no, PjProject.is_current == True)).one()  # noqa: E712


def _units(s) -> dict[str, int]:
    return {u.unit_no: u.unit_seq for u in s.scalars(select(PjUnit))}


def _acc(s) -> int:
    from erp.demo.slip_flow import ids

    return ids(s)["unit"]


def _outbox(s, if_no: str, key: str | None = None) -> list[IfOutbox]:
    q = select(IfOutbox).where(IfOutbox.if_no == if_no).order_by(IfOutbox.outbox_seq)
    if key:
        q = q.where(IfOutbox.if_key == key)
    return list(s.scalars(q))


# ================================================================ 입고·기초 잔액

def test_receipts_inspection_and_settlement(demo_db):
    """10월 튜브·용접재료, 11월 강판 10 TON·서포트 60 EA: 납품 → 수입검사 합격 → 구매입고 → 정산 전표(자동승인). 헤더 가공품은 입고하지 않는다."""
    with demo_db() as s:
        got = sorted(((s.get(LgLot, r.lot_seq).lot_no if r.lot_seq else None, int(r.in_qty), int(r.krw_amt), code_name(r.settle_status))
                      for r in s.scalars(select(PuInRow))), key=str)
        assert got == sorted([("HW-B3-2610-118", 100, 3_800_000, "정산"), ("HW-70S2-2611-205", 300, 3_600_000, "정산"),
                              ("HW-7018-2612-031", 400, 1_720_000, "정산"), ("HB2611-T22-0391", 1800, 29_250_000, "정산"),
                              ("HB2611-A1-0457", 2400, 22_800_000, "정산"), ("HB2612-P70-0118", 10, 16_100_000, "정산"),
                              (None, 60, 12_000_000, "정산")], key=str)
        lots = {lt.lot_no: lt for lt in s.scalars(select(LgLot))}
        assert (lots["HB2611-T22-0391"].heat_no, lots["HB2611-A1-0457"].heat_no) == ("5B1934K", "6A2107K")
        settles = list(s.scalars(select(PuSettle).order_by(PuSettle.acc_date)))
        assert [(st.acc_date, s.get(AcSlip, st.slip_seq).is_approved) for st in settles] == [(date(2026, 10, 31), True), (date(2026, 11, 27), True)]
        hdr = s.scalars(select(PuPo).where(PuPo.po_no == "PUPO202610200003")).one()
        assert all(r.delv_qty == 0 and r.in_qty == 0 for r in s.scalars(select(PuPoRow).where(PuPoRow.po_seq == hdr.po_seq)))


def test_opening_balance_november_closed(demo_db):
    """기초: 원가 재시작월 202610, 10월 결산 실행 마감(기말재공 710,000,000), 재공품·원재료 기초 잔액 전표, 원가 그룹 구성원."""
    with demo_db() as s:
        acc = _acc(s)
        assert s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).one().env_value == "202610"
        nov = ce.get_run(s, acc, "202610")
        assert ce.run_status(s, nov) == "마감" and s.get(CoClose, (acc, "202610", nov.close_kind)).is_closed
        u = _units(s)
        wip = {r.unit_seq: int(r.end_wip) for r in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == nov.run_seq))}
        assert wip == {u[f"{P1}-01"]: 300_000_000, u[f"{P1}-02"]: 250_000_000, u[f"{P1}-03"]: 120_000_000, u[f"{P1}-04"]: 40_000_000}
        plate = s.get(CoPjtStockPrice, (nov.run_seq, util.item_by_no(s, "PL-SA516G70-P1").item_seq, _p(s, P1).pjt_seq))
        assert (plate.end_qty, plate.end_amt, plate.unit_price) == (25, 37_500_000, Decimal(1_500_000))
        op = s.scalars(select(AcSlip).where(AcSlip.acct_date == date(2026, 10, 31), AcSlip.origin_kind.is_(None))).one()
        assert op.is_approved and op.dr_total == 747_706_000
        g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "원가")).one()
        members = {s.get(SyUser, m.user_seq).user_id for m in s.scalars(select(SyUserGroupMember).where(SyUserGroupMember.group_seq == g.group_seq))}
        assert {"090011", "140019"} <= members


# ================================================================ 생산·출고·MES

WO_TABLE = [  # 대조 문서 3.5절
    ("202611160001", "202611150001", "HPSH", 10, "WC150", date(2026, 11, 18), date(2026, 12, 8)),
    ("202611160002", "202611150001", "HPSH", 20, "WC170", date(2026, 12, 8), date(2026, 12, 8)),
    ("202611160003", "202611150002", "HPEV", 10, "WC150", date(2026, 11, 27), date(2026, 12, 20)),
    ("202611160004", "202611150002", "HPEV", 20, "WC170", date(2026, 12, 20), date(2026, 12, 20)),
    ("202611160005", "202611150003", "HPHD", 10, "WC150", date(2026, 12, 4), date(2026, 12, 8)),
]


def test_plans_and_workorders_and_if_mes_02(demo_db):
    with demo_db() as s:
        wcs = {w.wc_seq: w.wc_cd for w in s.scalars(select(PdWorkcenter))}
        plans = {p.plan_seq: p.plan_no for p in s.scalars(select(PdPlan))}
        key = util.wbs_key(P1, "4.5.3")
        for wo_no, plan_no, tail, step, wc, work, due in WO_TABLE:
            w = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == wo_no)).one()
            assert (plans[w.plan_seq], util.item_by_no(s, f"{P1}-02-{tail}").item_seq == w.item_seq, w.step_no, wcs[w.wc_seq], w.work_date,
                    w.due_date, w.wbs_key, w.wo_date) == (plan_no, True, step, wc, work, due, key, date(2026, 11, 16)), wo_no
            assert w.prod_dept_seq == util.dept_by_cd(s, "D630").dept_seq and w.unit_seq == _units(s)[f"{P1}-02"]
            sent = _outbox(s, "IF-MES-02", wo_no)
            assert sent[0].created_at == datetime(2026, 11, 16, 13, 40) and code_name(sent[0].state) == "성공"
            assert json.loads(sent[0].payload)["wbs_key"] == key
        w1 = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == "202611160001")).one()
        w3 = s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == "202611160003")).one()
        assert code_name(w1.status) == "완료"  # 11월 말: 0001 완료, 0003은 11-30 착수(2026-12-16에 완료되는 것은 test_demo_3b.py)
        done = _outbox(s, "IF-MES-02", "202611160001")[-1]
        assert json.loads(done.payload)["seq_no"] == 2 and done.created_at.strftime("%Y-%m-%d %H:%M") == "2026-11-29 16:42"
        first3 = s.scalars(select(PdWorkResult).where(PdWorkResult.wo_seq == w3.wo_seq).order_by(PdWorkResult.work_date)).first()
        assert (first3.result_no, first3.work_date) == ("WR202611300001", date(2026, 11, 30))


def test_material_issues_and_if_mes_09_05(demo_db):
    with demo_db() as s:
        def rows_of(no):
            o = s.scalars(select(PjMatOut).where(PjMatOut.out_no == no)).one()
            out = []
            for r in s.scalars(select(PjMatOutRow).where(PjMatOutRow.out_seq == o.out_seq).order_by(PjMatOutRow.serl)):
                wo = s.get(PdWorkorder, r.wo_seq).wo_no if r.wo_seq else None
                lot = s.get(LgLot, r.lot_seq) if r.lot_seq else None
                out.append((wo, s.get(DaItem, r.item_seq).item_no, int(r.qty),
                            lot.lot_no if lot else None, lot.heat_no if lot else None))
            return o, out

        o17, r17 = rows_of("202611170006")
        assert o17.out_date == date(2026, 11, 17) and r17 == [("202611160001", "CM-ER90SB3-24", 5, "HW-B3-2610-118", "B3-61182"),
                                                              ("202611160003", "CM-ER70S2-24", 10, "HW-70S2-2611-205", "S2-70522")]
        o18, r18 = rows_of("202611180004")
        assert o18.out_date == date(2026, 11, 18) and r18 == [("202611160001", "RM-TB-213T22-3840", 360, "HB2611-T22-0391", "5B1934K"),
                                                              ("202611160003", "RM-TB-210A1-3832", 480, "HB2611-A1-0457", "6A2107K")]
        assert s.scalars(select(PjMatOut).where(PjMatOut.out_no == "202611170005")).one() is not None
        for no in ("202611170006", "202611180004"):
            (ob,) = _outbox(s, "IF-MES-09", no)
            assert code_name(ob.state) == "성공" and json.loads(ob.payload)["out_no"] == no
        lots = {lt.lot_no: lt for lt in s.scalars(select(LgLot))}
        assert (lots["HB2611-A1-0457"].mes_tag_no, lots["HB2611-A1-0457"].mes_verify_result, lots["HB2611-A1-0457"].heat_checked) == (
            "MI202611180003", "일치", True)


def test_mes_labor_gives_3_2_5_on_welding_wc(demo_db):
    """06 7.4절 2단계: 11월 용접WC 공수 1호기 : 2호기 : P2 = 3 : 2 : 5(정확히, 115.8 : 77.2 : 193.0시간). 절단·조립WC의 11월 공수는 P2뿐.
    모두 MES가 보낸 노무실적(사람마다 정수 분)이다(2026-12-11 반영, 전에는 2호기 76.84994시간에 1호기·P2를 ERP seed가 맞춰 지었다)."""
    with demo_db() as s:
        u = _units(s)
        wcs = {w.wc_cd: w.wc_seq for w in s.scalars(select(PdWorkcenter))}
        tot: dict[tuple, Decimal] = {}
        for lab in s.scalars(select(PdWorkLabor).where(PdWorkLabor.work_date >= date(2026, 11, 1), PdWorkLabor.work_date <= date(2026, 11, 30))):
            k = (lab.wc_seq, lab.unit_seq)
            tot[k] = tot.get(k, Decimal(0)) + Decimal(str(lab.labor_hr))
        w150 = {unit: v for (wc, unit), v in tot.items() if wc == wcs["WC150"]}
        a, b, c = w150[u[f"{P1}-01"]], w150[u[f"{P1}-02"]], w150[u[f"{P2}-01"]]
        assert (a, b, c) == (Decimal("115.8"), Decimal("77.2"), Decimal("193")) and len(w150) == 3
        assert a == b * Decimal("1.5") and c == b * Decimal("2.5")
        assert all(Decimal(str(lab.labor_hr)) * 60 == lab.work_min for lab in s.scalars(select(PdWorkLabor).where(
            PdWorkLabor.work_date >= date(2026, 11, 1), PdWorkLabor.work_date <= date(2026, 11, 17))))  # 1호기·P2는 3의 배수 분(끝수 없음)
        for wc in ("WC110", "WC140"):
            assert {unit for (w, unit) in tot if w == wcs[wc]} == {u[f"{P2}-01"]}


# ================================================================ 1호기 납품, 11월 전표

def test_unit1_delivery_tax_bill_and_if_pms_09(demo_db):
    with demo_db() as s:
        u1 = s.get(PjUnit, _units(s)[f"{P1}-01"])
        assert u1.is_delivered and u1.deliv_date == date(2026, 11, 15)
        inv = s.scalars(select(SlPjtInvoice).where(SlPjtInvoice.inv_date == date(2026, 11, 15))).one()
        assert inv.is_shipped and inv.inv_no.startswith("20261115")
        bill = s.scalars(select(SlPjtTaxBill).where(SlPjtTaxBill.bill_date == date(2026, 11, 15))).one()
        assert (int(bill.krw_sales_amt), int(bill.krw_vat_amt)) == (1_200_000_000, 120_000_000) and bill.slip_seq
        sl = s.get(AcSlip, bill.slip_seq)
        assert sl.is_approved and sl.dr_total == 1_320_000_000
        rev = [r for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq)) if s.get(AcAccount, r.acct_seq).acct_code == "40100"]
        assert [(int(r.cr_amt), r.unit_seq) for r in rev] == [(1_200_000_000, u1.unit_seq)]
        (pms,) = _outbox(s, "IF-PMS-09")
        assert code_name(pms.state) == "성공" and pms.if_key.startswith(inv.inv_no)


DEC_SLIPS = [  # (회계일, 차변 계정 → 금액)
    (date(2026, 11, 18), {"51200": 1_200_000}), (date(2026, 11, 22), {"52500": 50_000_000, "13500": 5_000_000}),
    (date(2026, 11, 24), {"50300": 60_000_000}), (date(2026, 11, 26), {"53300": 127_000_000, "13500": 12_700_000}),
    (date(2026, 11, 30), {"51600": 8_000_000}), (date(2026, 11, 30), {"51800": 6_000_000}),
]


def test_december_cost_slips_approved_by_gw(demo_db):
    with demo_db() as s:
        gen = list(s.scalars(select(AcSlip).where(AcSlip.acct_date >= date(2026, 11, 1), AcSlip.acct_date <= date(2026, 11, 30),
                                                  AcSlip.origin_kind.is_(None)).order_by(AcSlip.slip_no)))
        got = []
        for sl in gen:
            dr: dict[str, int] = {}
            for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl.slip_seq)):
                if r.dr_amt:
                    cd = s.get(AcAccount, r.acct_seq).acct_code
                    dr[cd] = dr.get(cd, 0) + int(r.dr_amt)
            got.append((sl.acct_date, dr))
            assert sl.is_approved and code_name(sl.appr_status) == "결재완료", sl.slip_no
        assert got == DEC_SLIPS


def test_sales_close_state(demo_db):
    """2026-12-05 업무마감이 모두 마감됐고, 11월 결산 실행이 마감이다(시연 seed가 11월을 마감까지 끝낸다)."""
    with demo_db() as s:
        acc = _acc(s)
        rows = {r.biz_kind: r.is_closed for r in s.scalars(select(AcBizClose).where(AcBizClose.yyyymm == YM))}
        assert rows == {k: True for k in BIZ_ORDER if k != LOGISTICS}, rows  # 물류(수불)마감은 결산의 수불마감 단계가 한다(저장하지 않는다)
        assert ce.run_status(s, ce.get_run(s, acc, YM)) == "마감"


# ================================================================ 11월 결산 (06 7.5·7.6·7.7·7.9절)

@pytest.fixture(scope="module")
def dec_closed(demo_db):
    """11월 결산이 마감된 이 모듈의 DB(시연 seed 그대로)."""
    return demo_db


def _unit_tot(s, run, pjt, unit) -> dict:
    out = {"begin": 0, "direct": 0, "alloc": 0, "cogs": 0, "end": 0}
    for r in s.scalars(select(CoUnitCost).where(CoUnitCost.run_seq == run.run_seq, CoUnitCost.pjt_seq == pjt, CoUnitCost.unit_seq == unit)):
        for k, f in (("begin", "begin_wip"), ("direct", "direct_amt"), ("alloc", "alloc_amt"), ("cogs", "cogs_amt"), ("end", "end_wip")):
            out[k] += int(getattr(r, f) or 0)
    return out


def test_dec_run_closed_and_postcheck_clean(dec_closed):
    from erp.modules.co import check_services as chk

    with dec_closed() as s:
        acc = _acc(s)
        run = ce.get_run(s, acc, YM)
        assert ce.run_status(s, run) == "마감" and s.get(CoClose, (acc, YM, run.close_kind)).is_closed
        post = chk.run_checks(s, acc, YM, chk.POST)
        assert [r["check_code"] for r in post if r["result"] == "오류"] == [] and len(post) == 10
        pre = chk.run_checks(s, acc, YM, chk.PRE)
        assert [r["check_code"] for r in pre if r["result"] == "오류"] == []


def test_dec_project_cost_75(dec_closed):
    """P1 당월 원가 137,286,000: 호기·원가요소별(호기배부 전)과 예산과목별."""
    with dec_closed() as s:
        run = ce.get_run(s, _acc(s), YM)
        p1 = _p(s, P1).pjt_seq
        u = _units(s)
        hb = code("8013", "호기배부", session=s)
        got: dict[tuple, int] = {}
        for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run.run_seq, CoPjtCost.pjt_seq == p1, CoPjtCost.src_kind != hb)):
            k = ({u[f"{P1}-01"]: 1, u[f"{P1}-02"]: 2}.get(r.unit_seq, 0), code_name(r.cost_elem))
            got[k] = got.get(k, 0) + int(r.amt)
        assert got == {(1, "재료비"): 24_708_857, (1, "노무비"): 13_800_000, (1, "경비"): 4_200_000,
                       (2, "재료비"): 18_377_143, (2, "노무비"): 9_200_000, (2, "경비"): 2_800_000,
                       (0, "재료비"): 10_000_000, (0, "노무비"): 3_000_000, (0, "경비"): 51_200_000}
        from erp.modules.pj.models import PjBudgetAcct

        names = {a.budget_acct_seq: a.acct_name for a in s.scalars(select(PjBudgetAcct))}
        by_ba: dict[str, int] = {}
        for r in s.scalars(select(CoPjtCost).where(CoPjtCost.run_seq == run.run_seq, CoPjtCost.pjt_seq == p1)):
            by_ba[names.get(r.budget_acct_seq, "기타")] = by_ba.get(names.get(r.budget_acct_seq, "기타"), 0) + int(r.amt)
        assert by_ba == {"직접재료비": 53_086_000, "직접노무비": 26_000_000, "검사비": 50_000_000, "여비교통비": 1_200_000, "기타경비": 7_000_000}
        assert sum(by_ba.values()) == 137_286_000


def test_dec_unit_alloc_cogs_and_wip_76_77(dec_closed):
    with dec_closed() as s:
        run = ce.get_run(s, _acc(s), YM)
        p1, p2 = _p(s, P1).pjt_seq, _p(s, P2).pjt_seq
        u = _units(s)
        t = [_unit_tot(s, run, p1, u[f"{P1}-0{n}"]) for n in (1, 2, 3, 4)]
        assert [x["begin"] for x in t] == [300_000_000, 250_000_000, 120_000_000, 40_000_000]
        assert [x["direct"] for x in t] == [42_708_857, 30_377_143, 0, 0]
        assert [x["alloc"] for x in t] == [19_260_000, 19_260_000, 12_840_000, 12_840_000]
        assert [x["cogs"] for x in t] == [361_968_857, 0, 0, 0]
        assert [x["end"] for x in t] == [0, 299_637_143, 132_840_000, 52_840_000] and sum(x["end"] for x in t) == 485_317_143
        alloc = {code_name(r.cost_elem): int(r.alloc_amt) for r in s.scalars(select(CoUnitCost).where(
            CoUnitCost.run_seq == run.run_seq, CoUnitCost.pjt_seq == p1, CoUnitCost.unit_seq == u[f"{P1}-01"]))}
        assert alloc == {"재료비": 3_000_000, "노무비": 900_000, "경비": 15_360_000}
        p2t = [_unit_tot(s, run, p2, r.unit_seq) for r in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p2))]
        assert sum(x["direct"] + x["alloc"] for x in p2t) == 168_000_000 and sum(x["cogs"] for x in p2t) == 168_000_000
        assert sum(x["end"] for x in p2t) == 0
        plate = s.get(CoPjtStockPrice, (run.run_seq, util.item_by_no(s, "PL-SA516G70-P1").item_seq, p1))
        assert (plate.unit_price, plate.out_amt, plate.end_qty, plate.end_amt) == (Decimal("1531428.5714"), 32_160_000, 14, 21_440_000)


def test_dec_close_slips(dec_closed):
    """결산 전표 3종(승인): 재료비대체 53,086,000, 프로젝트원가전표(P1 재공품 137,286,000 + P2 168,000,000), 매출원가(P1 1호기 361,968,857)."""
    from erp.modules.co.models import CoSlipAcct

    with dec_closed() as s:
        run = ce.get_run(s, _acc(s), YM)
        p1 = _p(s, P1).pjt_seq
        sl = {x.origin_seq % 10: x for x in s.scalars(select(AcSlip).where(AcSlip.origin_kind == "COCLOSE", AcSlip.close_run_seq == run.run_seq))}
        assert sorted(sl) == [1, 2, 3] and all(x.is_approved and x.acct_date == date(2026, 11, 30) for x in sl.values())
        assert sl[1].dr_total == 53_086_000
        wip = s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == "프로젝트 재공품계정")).first().acct_seq
        cogs = s.scalars(select(CoSlipAcct).where(CoSlipAcct.item_code == "프로젝트 매출원가계정")).first().acct_seq
        p1_wip = sum(int(r.dr_amt or 0) for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl[2].slip_seq, AcSlipRow.acct_seq == wip,
                                                                                   AcSlipRow.pjt_seq == p1)))
        assert p1_wip == 137_286_000 and sl[2].dr_total == 137_286_000 + 168_000_000
        p1_cogs = [(int(r.dr_amt), r.unit_seq) for r in s.scalars(select(AcSlipRow).where(AcSlipRow.slip_seq == sl[3].slip_seq,
                                                                                        AcSlipRow.acct_seq == cogs, AcSlipRow.pjt_seq == p1))]
        assert p1_cogs == [(361_968_857, _units(s)[f"{P1}-01"])]


def test_dec_budget_actual_and_if_pms_07(dec_closed):
    """7.9절: P1 직접재료비 품의 누계 1,650,000,000 · 원가 누계 763,086,000(확정). IF-PMS-07 확정 본문에 11월 금액."""
    from erp.modules.pj.models import PjBudgetAcct

    with dec_closed() as s:
        p1 = _p(s, P1)
        names = {a.budget_acct_seq: a.acct_name for a in s.scalars(select(PjBudgetAcct))}
        rows = {names[r.budget_acct_seq]: r for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM,
                                                                                               CoPjtBudgetActual.pjt_seq == p1.pjt_seq))}
        d = rows["직접재료비"]
        assert (d.appro_cum, d.cost_amt, d.cost_cum, d.is_final) == (1_650_000_000, 53_086_000, 763_086_000, True)
        (msg,) = [o for o in _outbox(s, "IF-PMS-07", f"{P1}:{YM}")]
        body = json.loads(msg.payload)
        assert body["is_confirmed"] is True and code_name(msg.state) == "성공"
        amt = {r["acct_name"]: r["cost_amt"] for r in body["rows"] if r["cost_amt"]}
        assert amt == {"직접재료비": 53_086_000, "직접노무비": 26_000_000, "검사비": 50_000_000, "여비교통비": 1_200_000, "기타경비": 7_000_000}


def test_dec_screens_as_cost_team(dec_closed, demo_login):
    """시연 기준일의 원가 화면(임수빈): 프로젝트별원가조회, 프로젝트재공현황, 제조원가마감, 결산데이터체크조회(결산 후)."""
    with dec_closed() as s:
        acc = _acc(s)
    c = demo_login("090011")
    cl = c.post("/api/v1/co/FrmWCOPjtCostList/query", json={"cond": {"acc_unit_seq": acc, "ym_from": YM, "ym_to": YM}})
    assert cl.status_code == 200, cl.text
    rows = {r["pjt_no"]: r for r in cl.json()["sheets"][next(iter(cl.json()["sheets"]))]["rows"] if r.get("pjt_no")}
    assert (rows[P1]["input_amt"], rows[P1]["cogs_amt"], rows[P1]["end_wip"]) == (137_286_000, 361_968_857, 485_317_143)
    assert (rows[P2]["input_amt"], rows[P2]["cogs_amt"], rows[P2]["end_wip"]) == (168_000_000, 168_000_000, 0)
    wp = c.post("/api/v1/co/FrmWCOPjtWipList/query", json={"cond": {"acc_unit_seq": acc, "yyyymm": YM}})
    assert wp.status_code == 200, wp.text
    tot = wp.json()["sheets"][next(iter(wp.json()["sheets"]))]["total"]
    assert tot["end_wip"] == 485_317_143 and tot.get("balanced") is True
    cc = c.post("/api/v1/co/FrmWCOCostClose/query", json={"cond": {"acc_unit_seq": acc, "year": 2026}})
    assert cc.status_code == 200, cc.text
    dec = next(r for r in cc.json()["sheets"]["months"]["rows"] if r["yyyymm"] == YM)
    assert dec["run_status"] == "마감" and dec["is_closed"] and dec["diff_amt"] == 0
    ck = c.post("/api/v1/co/FrmWCOCloseCheckList/query", json={"cond": {"acc_unit_seq": acc, "yyyymm": YM, "check_kind": "결산 후"}})
    assert ck.status_code == 200, ck.text
    assert [r["check_code"] for r in ck.json()["sheets"]["list"]["rows"] if r["result"] == "오류"] == []
    # 호기별 원가(프로젝트장비호기별원가배부): P1 공통 64,200,000을 계약금액비율로, 1호기 납품
    with dec_closed() as s:
        p1 = _p(s, P1).pjt_seq
    ua = c.post("/api/v1/co/FrmWCOUnitAlloc/query", json={"cond": {"acc_unit_seq": acc, "yyyymm": YM, "pjt_seq": p1}})
    assert ua.status_code == 200, ua.text
    prow = next(r for r in ua.json()["sheets"]["pjt"]["rows"] if r.get("pjt_no") == P1)
    assert (prow["common_amt"], prow["alloc_amt"], prow["diff_amt"], prow["deliv_cnt"]) == (64_200_000, 64_200_000, 0, 1)
    ua2 = c.post("/api/v1/co/FrmWCOUnitAlloc/query", json={"cond": {"acc_unit_seq": acc, "yyyymm": YM, "pjt_seq": p1}, "key": {"pjt_seq": p1}})
    units = {r["unit_no"]: r for r in ua2.json()["sheets"]["units"]["rows"] if r.get("unit_no")}
    assert [units[f"{P1}-0{n}"]["alloc_sum"] for n in (1, 2, 3, 4)] == [19_260_000, 19_260_000, 12_840_000, 12_840_000]
    assert units[f"{P1}-01"]["deliv_date"] == "2026-11-15"
    # 결산 전표 화면(프로젝트원가결산전표처리): 매출원가 내역의 P1 1호기 361,968,857
    cs_ = c.post("/api/v1/co/FrmWCOCloseSlip/query", json={"cond": {"acc_unit_seq": acc, "yyyymm": YM, "slip_kind": "프로젝트매출원가"}})
    assert cs_.status_code == 200, cs_.text
    p1rows = [r for r in cs_.json()["sheets"]["rows"]["rows"] if r.get("pjt_no") == P1]
    assert sum(int(r["dr_amt"] or 0) for r in p1rows) == 361_968_857 and all(r.get("slip_row_no") for r in p1rows)


def test_no_pending_outbox_after_demo_3a(dec_closed):
    with dec_closed() as s:
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.state == code("1010", "대기", session=s))) == 0
        assert s.scalar(select(func.count()).select_from(IfLog).where(IfLog.if_no.in_(("IF-MES-03", "IF-MES-04")),
                                                                      IfLog.erp_result == "실패")) == 0
        _ = (LgStockLedger, CoCloseRun)


def test_monthly_cost_bodies_sum_to_cumulative(demo_db):
    """IF-PMS-07은 달마다 그 달의 값을 싣고 PMS가 더해 누계를 만든다. 2026-02부터 달마다 나간 본문을 더하면 ERP의 누계와 같다
    (P1: 직접재료비 품의 1,650,000,000, 검사비 품의 150,000,000 — 2026-11까지. 원가는 직접재료비 763,086,000, 검사비 50,000,000)."""
    import json

    from erp.modules.ifm.models import IfOutbox

    with demo_db() as s:
        rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-07", IfOutbox.if_key.like(f"{P1}:%")).order_by(IfOutbox.if_key)))
        by_ym = {}
        for r in rows:
            if code_name(r.state) == "성공":
                by_ym[r.if_key.split(":")[1]] = json.loads(r.payload)  # 같은 달은 뒤에 보낸 것이 남는다(대기열 순서 = 키 순서 안에서 생성 순서)
        assert [ym for ym in sorted(by_ym) if ym <= "202611"] == ["202602", "202603", "202604", "202605", "202606", "202607", "202608", "202609",
                                                                  "202610", "202611"]
        appro, cost = {}, {}
        for ym, body in by_ym.items():
            if ym > "202611":
                continue
            assert body["is_confirmed"] is True, ym  # 재시작월(202610) 이전 달은 결산이 없어 확정으로 나간다. 10·11월은 결산 확정
            for x in body["rows"]:
                appro[x["acct_name"]] = appro.get(x["acct_name"], 0) + x["appro_amt"]
                cost[x["acct_name"]] = cost.get(x["acct_name"], 0) + x["cost_amt"]
        assert (appro["직접재료비"], appro["검사비"]) == (1_650_000_000, 150_000_000)
        assert (cost["직접재료비"], cost["검사비"]) == (763_086_000, 50_000_000)
        send_nos = [b["send_seq"] for _ym, b in sorted(by_ym.items())]
        assert send_nos == sorted(send_nos) and len(set(send_nos)) == len(send_nos)  # 달 순서대로 늘어나는 송신 순번
