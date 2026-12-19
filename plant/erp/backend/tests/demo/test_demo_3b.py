"""시연 seed 3나: 2026년 12월 — 3호기 작업지시, MES에서 온 실적·검사·부적합, 재작업지시, 12월 출고·검사비 품의, 밤 작업, 시연 기준일(2026-12-18)의 화면
(시나리오 5·6절, 대조 문서 3.5·3.7절, `erp/demo/d85_unit3.py`·`d86_jan.py`).

시연 seed가 만든 그대로를 읽는다. 11월 숫자는 `test_demo_3a.py`가 지킨다(12월 거래는 모두 2026-12이라 11월 결산을 바꾸지 않는다).
화면 확인은 시계를 시연 기준일로 두고(`d_day` 픽스처) 그 사람으로 로그인해 화면 API로 읽는다.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from erp.demo import util
from erp.modules.co.models import CoPjtBudgetActual, CoPjtCost
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.lg.models import LgLot
from erp.modules.pd.models import PdPlan, PdProdIn, PdWorkcenter, PdWorkLabor, PdWorkorder, PdWorkResult
from erp.modules.pj.models import PjBudgetAcct, PjMatOut, PjMatOutRow, PjProject, PjUnit
from erp.modules.pu.models import PuAppro, PuApproRow
from erp.modules.qc.models import QcNcr, QcProcInsp
from erp.modules.sy.models import SyApprLink

P1, P2 = "HRS-260202-001", "BLR-260701-002"
D_DAY = datetime(2026, 12, 18, 9, 0)


@pytest.fixture(scope="module", autouse=True)
def d_day():
    """시연 기준일 2026-12-18 09:00."""
    clock.set_frozen(D_DAY)
    yield
    clock.set_frozen(None)


def _wo(s, no: str) -> PdWorkorder:
    return s.scalars(select(PdWorkorder).where(PdWorkorder.wo_no == no)).one()


def _outbox(s, if_no: str, key: str | None = None) -> list[IfOutbox]:
    q = select(IfOutbox).where(IfOutbox.if_no == if_no).order_by(IfOutbox.outbox_seq)
    if key:
        q = q.where(IfOutbox.if_key == key)
    return list(s.scalars(q))


def _unit(s, no: str) -> int:
    return s.scalars(select(PjUnit.unit_seq).where(PjUnit.unit_no == no)).one()


def _status(s, no: str) -> str:
    return code_name(_wo(s, no).status)


def _hhmm(t: datetime) -> str:
    return t.strftime("%m-%d %H:%M:%S")


# ================================================================ 3호기

def test_unit3_plan_and_workorders(demo_db):
    """12-06 3호기 생산계획 `202612060001`, 12-07 작업지시 `202612070001`·`0002`(MES 시연 seed의 3호기 행): WBS는 PMS 템플릿의 4.9.3."""
    with demo_db() as s:
        plan = s.scalars(select(PdPlan).where(PdPlan.plan_no == "202612060001")).one()
        assert (plan.plan_start, plan.plan_end, plan.due_date, plan.is_confirmed) == (date(2026, 12, 18), date(2027, 1, 5), date(2027, 1, 5), True)
        wcs = {w.wc_seq: w.wc_cd for w in s.scalars(select(PdWorkcenter))}
        key = util.wbs_key(P1, "4.9.3")
        rows = [(w.wo_no, w.step_no, wcs[w.wc_seq], w.work_date, w.due_date, w.wo_date, w.is_last_proc, w.wbs_key, w.unit_seq, code_name(w.status))
                for w in s.scalars(select(PdWorkorder).where(PdWorkorder.plan_seq == plan.plan_seq).order_by(PdWorkorder.wo_no))]
        u3 = _unit(s, f"{P1}-03")
        assert rows == [("202612070001", 10, "WC150", date(2026, 12, 18), date(2027, 1, 5), date(2026, 12, 7), False, key, u3, "작성"),
                        ("202612070002", 20, "WC170", date(2027, 1, 5), date(2027, 1, 5), date(2026, 12, 7), True, key, u3, "작성")]
        assert util.item_by_no(s, f"{P1}-03-HPSH").item_seq == _wo(s, "202612070001").item_seq
        for no in ("202612070001", "202612070002"):
            (ob,) = _outbox(s, "IF-MES-02", no)
            body = json.loads(ob.payload)
            assert (ob.created_at, code_name(ob.state)) == (datetime(2026, 12, 7, 9, 0), "성공")
            assert (body["wbs_key"], body["wbs_no"], body["wbs_name"], body["unit_no"], body["plan_no"], body["work_kind"]) == (
                key, "4.9.3", "[3호기] 고압 모듈 용접", f"{P1}-03", "202612060001", "6011001")


# ================================================================ MES 실적 (12월)

def test_mes_results_and_labor_in_january(demo_db):
    """MES 시연 seed의 번호·시각대로 받은 12월 실적: 0003 증발기 코일 용접, 0002 과열기 RT 공정완료, 0004 RT 촬영·판독(12-11, D 12-18 아침 RT 판독 장면의 촬영), 노무실적(IF-MES-04)."""
    with demo_db() as s:
        rs = {r.result_no: r for r in s.scalars(select(PdWorkResult).where(PdWorkResult.work_date >= date(2026, 12, 1)))}
        assert len(rs) == 25
        by_wo: dict[str, list[str]] = {}
        for r in rs.values():
            by_wo.setdefault(s.get(PdWorkorder, r.wo_seq).wo_no, []).append(r.result_no)
        assert sorted(by_wo) == ["202611160002", "202611160003", "202611160004"]
        assert by_wo["202611160002"] == ["WR202612080003"] and len(by_wo["202611160003"]) == 21
        assert sorted(by_wo["202611160004"]) == ["WR202612110002", "WR202612110006", "WR202612180001"]
        done = rs["WR202612160007"]
        assert (done.start_at, done.end_at, done.good_qty, done.is_proc_done, done.work_min) == (datetime(2026, 12, 16, 13, 0), datetime(2026, 12, 16, 17, 20), 1, True, 260)
        # 박서준·송지호의 노무실적(송지호는 17:00 퇴근)
        labs = {s.get(HrEmp, lb.emp_seq).emp_no: Decimal(str(lb.labor_hr)) for lb in s.scalars(select(PdWorkLabor).where(PdWorkLabor.result_seq == done.result_seq))}
        assert labs == {"190027": Decimal("4.33333"), "X250031": Decimal("4")}
        rt = rs["WR202612080003"]
        assert (rt.start_at, rt.end_at, rt.is_proc_done, s.get(HrEmp, rt.rep_emp_seq).emp_no) == (datetime(2026, 12, 8, 13, 10), datetime(2026, 12, 8, 15, 0), True, "210044")
        shoot = rs["WR202612110002"]
        assert s.get(HrEmp, shoot.rep_emp_seq).emp_no == "X260001" and Decimal(str(shoot.labor_hr)) == Decimal("3.5")
        assert s.scalar(select(func.count()).select_from(IfLog).where(IfLog.if_no == "IF-MES-03", IfLog.erp_result == "실패")) == 0


def test_workorder_states_after_january(demo_db):
    """2호기 0001·0002·0003 완료, 0004·0005 진행 전/중(0004는 RT 촬영 실적이 있어 양품 0), 재작업지시 `202612120001`, 3호기 2건."""
    with demo_db() as s:
        assert [_status(s, f"20261116000{i}") for i in range(1, 6)] == ["완료", "완료", "완료", "작성", "작성"]
        assert _wo(s, "202611160004").good_qty_sum == 0 and _wo(s, "202611160005").good_qty_sum == 0
        # 0002는 최종 공정이라 생산입고(12-08 15:11, 오세훈)가 되어야 완료된다. 입고 대상 공정검사 판정(VT·RT)은 MES가 보낸 검사 결과다
        res = s.scalars(select(PdWorkResult).where(PdWorkResult.result_no == "WR202612080003")).one()
        assert res.in_qty == 1 and code_name(res.in_status) == "입고완료"
        (pin,) = [p for p in s.scalars(select(PdProdIn)) if p.in_date == date(2026, 12, 8)]
        assert s.get(HrEmp, pin.in_emp_seq).emp_no == "170031" and pin.is_auto is False
        # 완료 통지(IF-MES-02 순번 2)가 MES가 받은 시각대로
        done = {no: _outbox(s, "IF-MES-02", no)[-1] for no in ("202611160002", "202611160003")}
        assert [(json.loads(o.payload)["status"], json.loads(o.payload)["seq_no"]) for o in done.values()] == [("완료", 2), ("완료", 2)]
        assert (done["202611160002"].created_at, done["202611160002"].done_at) == (datetime(2026, 12, 8, 15, 11, 40), datetime(2026, 12, 8, 15, 12, 0))
        assert (done["202611160003"].created_at, done["202611160003"].done_at) == (datetime(2026, 12, 16, 17, 20, 20), datetime(2026, 12, 16, 17, 22, 20))
        assert [_status(s, n) for n in ("202612070001", "202612070002", "202612120001")] == ["작성", "작성", "작성"]


def test_inspections_vt_rt_and_proc_master(demo_db):
    """MES가 보낸 검사: VT 자주검사(0001 `QI-2026-01568`, 0003 `QI-2026-00131`), RT `QI-2026-00087`(합격 48/0/0), `QI-2026-00118`(불합격 29/1/0)."""
    with demo_db() as s:
        got = {r.mes_insp_no: (r.insp_date, code_name(r.item_judge), r.result_value, s.get(PdWorkorder, r.wo_seq).wo_no)
               for r in s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no.in_(
                   ("QI-2026-01568", "QI-2026-00131", "QI-2026-00087", "QI-2026-00118"))))}
        assert got == {"QI-2026-01568": (date(2026, 11, 29), "합격", None, "202611160001"),
                       "QI-2026-00131": (date(2026, 12, 16), "합격", None, "202611160003"),
                       "QI-2026-00087": (date(2026, 12, 8), "합격", "48/0/0", "202611160002"),
                       "QI-2026-00118": (date(2026, 12, 11), "불합격", "29/1/0", "202611160004")}


# ================================================================ 부적합·재작업지시

def test_ncr_0031_and_rework_order(demo_db):
    with demo_db() as s:
        n = s.scalars(select(QcNcr).where(QcNcr.ncr_no == "NCR-2026-0031")).one()
        assert (code_name(n.disp_kind), code_name(n.status), n.disp_confirmed, n.repair_rev, n.found_insp_no, n.qty) == ("보수", "처리중", True, "R1", "QI-2026-00118", 1)
        assert (n.issue_date, n.target_desc, n.pjt_seq == s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_no == P1, PjProject.is_current == True)).one()) == (  # noqa: E712
            date(2026, 12, 11), "원주 용접부 HPEV-CW-017", True)
        assert n.unit_seq == _unit(s, f"{P1}-02") and _wo(s, "202611160003").wo_seq == n.wo_seq
        from erp.modules.qc.models import QcDefectCause, QcDefectType

        assert (s.get(QcDefectType, n.defect_type_seq).defect_type_cd, s.get(QcDefectCause, n.defect_cause_seq).defect_cause_cd) == ("DT03", "DC01")
        # 발견 검사 줄에 부적합이 이어져 있다
        assert {r.ncr_seq for r in s.scalars(select(QcProcInsp).where(QcProcInsp.mes_insp_no == "QI-2026-00118"))} == {n.ncr_seq}
        rw = _wo(s, "202612120001")
        assert (code_name(rw.work_kind), rw.orig_wo_seq, rw.ncr_seq, n.rework_wo_seq, rw.wo_date, rw.work_date, rw.step_no, rw.is_last_proc) == (
            "재작업", _wo(s, "202611160003").wo_seq, n.ncr_seq, rw.wo_seq, date(2026, 12, 12), date(2026, 12, 21), 10, False)
        assert (rw.unit_seq, rw.wbs_key, rw.item_seq) == (_wo(s, "202611160003").unit_seq, util.wbs_key(P1, "4.5.3"), _wo(s, "202611160003").item_seq)
        ob = _outbox(s, "IF-MES-08", "202612120001")
        assert len(ob) == 1 and (ob[0].created_at, ob[0].done_at, code_name(ob[0].state)) == (datetime(2026, 12, 12, 15, 1, 40), datetime(2026, 12, 12, 15, 2, 0), "성공")
        body = json.loads(ob[0].payload)
        assert (body["orig_wo_no"], body["ncr_no"], body["proc_cd"], body["wc_cd"], body["work_date"], body["wo_qty"]) == (
            "202611160003", "NCR-2026-0031", "P50", "WC150", "2026-12-21", "1")
        # 납기는 원작업지시의 납기(12-20)와 작업예정일(12-21) 중 늦은 날이다(04 5.4.8절)
        assert rw.due_date == date(2026, 12, 21) and body.get("due_date") == "2026-12-21"
        # NCR 두 순번(12-11 발행, 12-12 처리중) 수신과 PMS 품질 현황(IF-PMS-08)
        logs = list(s.scalars(select(IfLog).where(IfLog.if_no == "IF-MES-07", IfLog.if_key == "NCR-2026-0031").order_by(IfLog.log_seq)))
        assert [lg.started_at for lg in logs] == [datetime(2026, 12, 11, 11, 19, 5), datetime(2026, 12, 12, 14, 8, 5)] and n.mes_seq_no == 2
        qc08 = [o for o in _outbox(s, "IF-PMS-08") if o.if_key.startswith("QC:")]
        assert qc08 and all(code_name(o.state) == "성공" for o in qc08)
        assert any(o.created_at == datetime(2026, 12, 11, 23, 10) for o in qc08)  # 그날 밤 품질 현황(예약 작업)


# ================================================================ 12월 출고·검사비 품의·잠정 원가

def test_january_material_outs_and_if_mes_09(demo_db):
    with demo_db() as s:
        def lines(no):
            o = s.scalars(select(PjMatOut).where(PjMatOut.out_no == no)).one()
            rows = []
            for r in s.scalars(select(PjMatOutRow).where(PjMatOutRow.out_seq == o.out_seq).order_by(PjMatOutRow.serl)):
                lot = s.get(LgLot, r.lot_seq)
                rows.append((util.item_by_no(s, "CM-E7018-32").item_seq == r.item_seq, int(r.qty), lot.lot_no, r.unit_seq == _unit(s, f"{P1}-02"), r.wo_seq))
            return o, rows

        o15, r15 = lines("202612150003")
        assert o15.out_date == date(2026, 12, 15) and r15 == [(True, 20, "HW-7018-2612-031", True, None)]
        o14, r14 = lines("202612140001")
        assert o14.out_date == date(2026, 12, 14) and [x[1] for x in r14] == [1000, 1500, 3, 25]
        for no, at in (("202612140001", datetime(2026, 12, 14, 10, 30)), ("202612150003", datetime(2026, 12, 15, 10, 4))):
            (ob,) = _outbox(s, "IF-MES-09", no)
            assert (ob.created_at, code_name(ob.state)) == (at, "성공") and json.loads(ob.payload)["out_no"] == no


def test_rt_reinspection_appro_confirmed(demo_db):
    """12-12 RT 재검사 용역 품의 6,000,000원(검사비, 한결비파괴검사(주)): 이하늘 입력, 협조 김도윤·전결 노은정, 확정."""
    with demo_db() as s:
        a = s.scalars(select(PuAppro).where(PuAppro.appro_date == date(2026, 12, 12))).one()
        assert a.appro_no == "PUApproReq202612120001" and a.is_confirmed and code_name(a.appr_status) == "결재완료"
        assert (int(a.krw_amt_sum), int(a.krw_vat_sum)) == (6_000_000, 600_000)
        (row,) = s.scalars(select(PuApproRow).where(PuApproRow.appro_seq == a.appro_seq))
        assert s.get(PjBudgetAcct, row.budget_acct_seq).acct_name == "검사비" and row.unit_seq == _unit(s, f"{P1}-02")
        assert util.cust_by(s, "C00004").cust_seq == row.cust_seq
        link = s.scalars(select(SyApprLink).where(SyApprLink.erp_doc_no == a.appro_no)).one()
        assert (link.appr_doc_id, link.appr_doc_no, link.gw_draft_no, code_name(link.link_status), link.final_approver_emp_no) == (
            "GW20261212-000002", "PPR-2026-0032", "EX20261212-0002", "결재완료", "100009")
        gw04 = [o for o in _outbox(s, "IF-GW-04") if a.appro_no in (o.if_key or "") or a.appro_no in (o.payload or "")]
        assert len(gw04) == 1 and code_name(gw04[0].state) == "성공" and gw04[0].created_at == datetime(2026, 12, 12, 17, 42, 26)


def test_january_provisional_cost_31m_and_inspection_appro(demo_db):
    """2026-12 잠정(IF-PMS-07, 12-17 밤): 직접재료비 31,000,000(= 12월 출고 × 11월 결산 단가), 검사비 품의 6,000,000. 11월 확정은 그대로."""
    with demo_db() as s:
        p1 = s.scalars(select(PjProject.pjt_seq).where(PjProject.pjt_no == P1, PjProject.is_current == True)).one()  # noqa: E712
        names = {a.budget_acct_seq: a.acct_name for a in s.scalars(select(PjBudgetAcct))}
        prov: dict[str, int] = {}
        for c in s.scalars(select(CoPjtCost).where(CoPjtCost.yyyymm == "202612", CoPjtCost.is_provisional == True, CoPjtCost.pjt_seq == p1)):  # noqa: E712
            prov[names[c.budget_acct_seq]] = prov.get(names[c.budget_acct_seq], 0) + int(c.amt)  # 튜브(원자재)·용접봉(부자재)은 원가계정이 달라 두 행
        assert prov == {"직접재료비": 31_000_000}
        rows = {names[r.budget_acct_seq]: r for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == "202612", CoPjtBudgetActual.pjt_seq == p1))}
        assert (rows["직접재료비"].cost_amt, rows["직접재료비"].cost_cum, rows["직접재료비"].is_final) == (31_000_000, 794_086_000, False)
        # 검사비: 예산 150,000,000 = 2026-07-18 연간 단가계약 품의 150,000,000 + 12-12 재검사 품의 6,000,000 → 품의 누계 156,000,000(예산 초과 6,000,000)
        assert (rows["검사비"].budget_amt, rows["검사비"].appro_amt, rows["검사비"].appro_cum, rows["검사비"].cost_amt, rows["검사비"].cost_cum) == (
            150_000_000, 6_000_000, 156_000_000, 0, 50_000_000)
        dec = {names[r.budget_acct_seq]: r for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == "202611", CoPjtBudgetActual.pjt_seq == p1))}
        assert dec["직접재료비"].is_final and dec["직접재료비"].cost_amt == 53_086_000
        first, msg = [o for o in _outbox(s, "IF-PMS-07", f"{P1}:202612")]  # 12-12 밤(품의 확정 날)과 12-17 밤
        fb = json.loads(first.payload)
        assert first.created_at == datetime(2026, 12, 12, 23, 30) and fb["is_confirmed"] is False
        assert {r["acct_name"]: (r["cost_amt"], r["appro_amt"]) for r in fb["rows"] if r["cost_amt"] or r["appro_amt"]} == {"검사비": (0, 6_000_000)}
        body = json.loads(msg.payload)
        assert (fb["send_seq"], body["send_seq"]) == (11, 12)  # 보낼 때마다 송신 순번이 오른다(PMS는 더 큰 순번으로 덮어쓴다)
        assert body["is_confirmed"] is False and (msg.created_at, code_name(msg.state)) == (datetime(2026, 12, 17, 23, 30), "성공")
        amt = {r["acct_name"]: (r["cost_amt"], r["appro_amt"]) for r in body["rows"] if r["cost_amt"] or r["appro_amt"]}
        assert amt == {"직접재료비": (31_000_000, 0), "검사비": (0, 6_000_000)}
        # 본문에는 당월 품의(appro_amt)만 있고 누계 칸은 없다(PMS가 월을 더한다). 검사비 행: 예산 150,000,000 · 당월 품의 6,000,000
        insp = [r for r in body["rows"] if r["acct_name"] == "검사비"]
        assert [(r["budget_amt"], r["appro_amt"], r["cost_amt"]) for r in insp] == [(150_000_000, 6_000_000, 0)]
        (dec_msg,) = _outbox(s, "IF-PMS-07", f"{P1}:202611")  # 11월 확정 통지는 하나 그대로(12월 밤 작업이 덮지 않는다)
        assert json.loads(dec_msg.payload)["is_confirmed"] is True and dec_msg.created_at == datetime(2026, 12, 8, 10, 0)
        # 11월 확정 본문의 검사비 행: 예산 150,000,000, 당월 품의 0(150,000,000 품의는 7월이라 월 값이 아니다), 당월 원가 50,000,000
        dec_insp = [r for r in json.loads(dec_msg.payload)["rows"] if r["acct_name"] == "검사비"]
        assert [(r["budget_amt"], r["appro_amt"], r["cost_amt"]) for r in dec_insp] == [(150_000_000, 0, 50_000_000)]
        dec_row = {names[r.budget_acct_seq]: r for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == "202611", CoPjtBudgetActual.pjt_seq == p1))}["검사비"]
        assert (dec_row.appro_amt, dec_row.appro_cum, dec_row.cost_amt, dec_row.cost_cum) == (0, 150_000_000, 50_000_000, 50_000_000)


# ================================================================ PMS로 가는 것(IF-PMS-06·08·10)

def test_if_pms_06_progress_notices(demo_db):
    """2호기 고압 모듈 용접(WBS 4.5.3): 12-08 완료 2 / 전체 5, 12-16 완료 3 / 전체 5 · 재작업 1."""
    with demo_db() as s:
        key = util.wbs_key(P1, "4.5.3")
        rows = []
        for o in _outbox(s, "IF-PMS-06"):
            if o.created_at < datetime(2026, 12, 1) or not o.if_key.startswith(f"{P1}|{key}|"):
                continue
            row = json.loads(o.payload)["rows"][0]
            rows.append((o.created_at, row["wo_done"], row["wo_total"], row["wo_rework"], code_name(o.state)))
        assert all(r[4] == "성공" for r in rows)
        last_08 = [r for r in rows if r[0] < datetime(2026, 12, 9)][-1]
        assert last_08[1:4] == (2, 5, 0)
        assert [r[1:4] for r in rows if r[0] >= datetime(2026, 12, 12)][-1] == (3, 5, 1)
        assert any(r[0] == datetime(2026, 12, 8, 15, 11, 40) and r[1] == 2 for r in rows)  # 0002 생산입고로 완료되는 순간


def test_if_pms_08_10_nightly_jobs(demo_db):
    """밤 예약 작업(12-08·11·16·17): IF-PMS-08(품질·조달), 12-17 IF-PMS-10(2026-12 잠정 실적공수). 11월 공수는 12-04 공수마감 때 확정으로 갔다."""
    with demo_db() as s:
        nights = {o.created_at for o in _outbox(s, "IF-PMS-08") if o.created_at.hour == 23 and o.created_at >= datetime(2026, 12, 8)}
        assert nights == {datetime(2026, 12, 8, 23, 10), datetime(2026, 12, 11, 23, 10), datetime(2026, 12, 16, 23, 10), datetime(2026, 12, 17, 23, 10)}
        assert {o.if_key for o in _outbox(s, "IF-PMS-08") if o.created_at == datetime(2026, 12, 17, 23, 10)} == {f"QC:{P1}", f"MAT:{P1}", f"QC:{P2}"}  # P2: 11월 자주검사 셋(MES, 2026-12-11)
        labor = [(o.if_key, json.loads(o.payload)["is_confirmed"], o.created_at) for o in _outbox(s, "IF-PMS-10")]
        assert (f"{P1}:202611", True, datetime(2026, 12, 4, 14, 0)) in labor and (f"{P2}:202611", True, datetime(2026, 12, 4, 14, 0)) in labor
        jan = [(k, c, t) for k, c, t in labor if k.endswith(":202612")]
        assert jan == [(f"{P1}:202612", False, datetime(2026, 12, 17, 23, 30))]
        body = json.loads(_outbox(s, "IF-PMS-10", f"{P1}:202612")[0].payload)
        day16 = [r for r in body["rows"] if r["work_date"] == "2026-12-16"]
        assert {r["emp_no"] for r in day16} == {"190027", "X250031"} and all(r["task_key"] == util.wbs_key(P1, "4.5.3") for r in day16)


def test_no_pending_outbox_after_demo_3b(demo_db):
    """시연 seed가 쌓은 송신 건은 모두 과거에 나간 것(성공) 또는 대체(취소)다. 대기 0건, 연동 실패 0건."""
    with demo_db() as s:
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.state == code("1010", "대기", session=s))) == 0
        states = {code_name(st) for (st,) in s.execute(select(IfOutbox.state).distinct())}
        assert states == {"성공", "취소"}
        # done_at이 빈 두 건: 같은 키의 새 건으로 대체된 IF-MES-01, 동기 호출로 바로 성공한 IF-PMS-03(시연 1)
        blank = {(o.if_no, code_name(o.state)) for o in s.scalars(select(IfOutbox).where(IfOutbox.done_at.is_(None)))}
        assert blank == {("IF-MES-01", "취소"), ("IF-PMS-03", "성공")}
        assert s.scalar(select(func.count()).select_from(IfLog).where(IfLog.erp_result == "실패")) == 0



# ================================================================ 시연 기준일(2026-12-18)의 화면

def _rows(r, sheet: str | None = None) -> list[dict]:
    assert r.status_code == 200, r.text
    sheets = r.json()["sheets"]
    return sheets[sheet or next(iter(sheets))]["rows"]


def _acc(s) -> int:
    from erp.demo.slip_flow import ids

    return ids(s)["unit"]


def test_screen_workorders_as_oh(demo_login):
    """오세훈 작업지시조회: 2호기 5건(0001~0003 완료, 0004·0005)과 재작업지시 `202612120001`(원작업지시 0003), 3호기 2건."""
    c = demo_login("170031")
    r = c.post("/api/v1/pd/FrmWPDWorkOrderList/query", json={"cond": {"work_date_from": "2026-10-01", "work_date_to": "2027-11-30"}})
    rows = {x["wo_no"]: x for x in _rows(r) if x.get("wo_no")}
    unit2 = [(no, rows[no]["status_nm"], rows[no]["work_kind_nm"]) for no in sorted(rows) if rows[no]["pj_unit_no"] == f"{P1}-02"]
    assert unit2 == [("202611160001", "완료", "생산계획"), ("202611160002", "완료", "생산계획"), ("202611160003", "완료", "생산계획"),
                     ("202611160004", "작성", "생산계획"), ("202611160005", "작성", "생산계획"), ("202612120001", "작성", "재작업")]
    assert rows["202612120001"]["orig_wo_no"] == "202611160003" and rows["202612120001"]["work_date"] == "2026-12-21"
    unit3 = [rows[no] for no in ("202612070001", "202612070002")]
    assert [(x["pj_unit_no"], x["work_date"], x["wc_cd"], x["wbs_no"], x["status_nm"]) for x in unit3] == [
        (f"{P1}-03", "2026-12-18", "WC150", "4.9.3", "작성"), (f"{P1}-03", "2027-01-05", "WC170", "4.9.3", "작성")]
    assert all(x["wbs_name"] == "[3호기] 고압 모듈 용접" and x["mes_status_nm"] == rows["202611160001"]["mes_status_nm"] for x in unit3)


def test_screen_ncr_as_kang(demo_login):
    """강태민 부적합조회: `NCR-2026-0031` 보수 · 처리중 · 재작업지시번호 `202612120001`. 2호기의 미결 부적합은 이 한 건이다."""
    c = demo_login("090014")
    r = c.post("/api/v1/qc/FrmWQCNcrList/query", json={"cond": {}})
    rows = _rows(r)
    assert [x["ncr_no"] for x in rows] == ["NCR-2026-0031"]
    x = rows[0]
    assert (x["disp_kind_nm"], x["status_nm"], x["rework_wo_no"], x["disp_confirmed"], x["wo_no"], x["pj_unit_no"], x["defect_type_cd"],
            x["defect_cause_cd"], x["target_desc"], x["wbs_no"]) == ("보수", "처리중", "202612120001", True, "202611160003", f"{P1}-02", "DT03", "DC01",
                                                                 "원주 용접부 HPEV-CW-017", "4.5.3")


def test_screen_po_due_as_lee(demo_login, demo_db):
    """이하늘 구매납기정보: 발주 `PUPO202610200003` 납품예정일 2026-12-22(시연 2가 만든 것이 그대로)."""
    c = demo_login("200031")
    with demo_db() as s:
        biz = s.scalars(select(PuAppro.biz_unit_seq)).first()
    q = c.post("/api/v1/pu/FrmWPUPjtDue/query", json={"cond": {"biz_unit_seq": biz, "po_no": "PUPO202610200003"}})
    assert [(x["due_date"], x["chg_count"]) for x in _rows(q, "list")] == [("2026-12-22", 2), ("2026-12-22", 2)]


def test_screen_budget_actual_and_unit1_as_kim(demo_login):
    """김도윤 프로젝트예산대비실적현황: P1 2026-11 확정, 2026-12 잠정(직접재료비 원가 누계 794,086,000, 검사비 품의 누계 156,000,000 = 예산 150,000,000 초과 6,000,000). 1호기는 납품 완료."""
    c = demo_login("150012")
    tot = {}
    for ym in ("202611", "202612"):
        r = c.post("/api/v1/co/FrmWCOPjtBudgetActual/query", json={"cond": {"yyyymm": ym, "pjt_no": P1}})
        (row,) = [x for x in _rows(r, "sheet1") if x["pjt_no"] == P1]
        tot[ym] = (row["provisional_nm"], row["mat_budget"], row["mat_actual"], row["tot_budget"], row["tot_actual"])
    assert tot == {"202611": ("확정", 1_900_000_000, 763_086_000, 3_280_000_000, 847_286_000),
                   "202612": ("잠정", 1_900_000_000, 794_086_000, 3_280_000_000, 878_286_000)}
    detail = {}
    for ym in ("202611", "202612"):
        r = c.post("/api/v1/co/FrmWCOPjtBudgetActual/query", json={"cond": {"yyyymm": ym}, "key": {"pjt_seq": 1}})
        detail[ym] = {x["budget_acct_nm"]: (x["budget_amt"], x["appro_cum"], x["cost_cum"]) for x in _rows(r, "detail") if x.get("budget_acct_nm")}
    assert detail["202612"]["직접재료비"] == (1_800_000_000, 1_650_000_000, 794_086_000)
    assert detail["202612"]["검사비"] == (150_000_000, 156_000_000, 50_000_000) and detail["202611"]["검사비"] == (150_000_000, 150_000_000, 50_000_000)
    pj = c.post("/api/v1/pj/FrmWPJProject/query", json={"cond": {}, "key": {"pjt_seq": 1}})
    assert pj.status_code == 200, pj.text
    units = {x["unit_no"]: x for x in pj.json()["sheets"]["unit"]["rows"]}
    assert (units[f"{P1}-01"]["is_delivered"], units[f"{P1}-01"]["deliv_date"], units[f"{P1}-02"]["is_delivered"]) == (True, "2026-11-15", False)


def test_screen_cost_close_as_lim(demo_login, demo_db):
    """임수빈 제조원가마감: 2026-11 마감, 2026-12 미결산."""
    with demo_db() as s:
        acc = _acc(s)
    c = demo_login("090011")
    dec = {x["yyyymm"]: x for x in _rows(c.post("/api/v1/co/FrmWCOCostClose/query", json={"cond": {"acc_unit_seq": acc, "year": 2026}}), "months")}
    jan = {x["yyyymm"]: x for x in _rows(c.post("/api/v1/co/FrmWCOCostClose/query", json={"cond": {"acc_unit_seq": acc, "year": 2026}}), "months")}
    assert (dec["202611"]["run_status"], dec["202611"]["is_closed"], dec["202611"]["diff_amt"]) == ("마감", True, 0)
    assert (jan["202612"]["run_status"], jan["202612"]["is_closed"]) == ("미실행", False)


def test_screen_outbox_as_seo(demo_login):
    """서동민 연동대기열조회: 송신 건이 모두 성공이고 대기 0건. IF-MES-02·08·09, IF-PMS-06·07·08·09·10, IF-GW-04가 있다."""
    c = demo_login("120015")
    r = c.post("/api/v1/if/FrmWIFOutbox/query", json={"cond": {"created_from": "2025-12-01", "created_to": "2026-12-18"}})
    rows = _rows(r, "sheet1")
    assert {"IF-MES-02", "IF-MES-08", "IF-MES-09", "IF-PMS-06", "IF-PMS-07", "IF-PMS-08", "IF-PMS-09", "IF-PMS-10", "IF-GW-04"} <= {x["if_no"] for x in rows}
    assert {x["state_nm"] for x in rows} == {"성공", "취소"}
    assert not [x for x in rows if x["state_nm"] == "대기"]
    mine = {x["if_no"]: x for x in rows if x["if_key"] in ("202612120001", "202612150003")}
    assert (mine["IF-MES-08"]["state_nm"], mine["IF-MES-09"]["state_nm"]) == ("성공", "성공")


def test_project_permission_hides_p1_workorders(demo_login):
    """프로젝트 권한이 없는 사람(용접팀 임도현: P1 참여자가 아니다)은 생산 화면을 열어도 P1의 작업지시가 보이지 않는다."""
    c = demo_login("160022")
    r = c.post("/api/v1/pd/FrmWPDWorkOrderList/query", json={"cond": {"work_date_from": "2026-10-01", "work_date_to": "2027-11-30"}})
    assert _rows(r) == []
    oh = demo_login("170031").post("/api/v1/pd/FrmWPDWorkOrderList/query", json={"cond": {"work_date_from": "2026-10-01", "work_date_to": "2027-11-30"}})
    assert len(_rows(oh)) > 10


def test_workorders_show_mes_receipt(demo_db):
    """시연 seed가 보낸 것으로 닫은 작업지시 통지(IF-MES-02·08)는 원천 문서에도 반영돼 있다: 작업지시의 MES전송상태가 `수신확인`이다.
    (대기열만 `성공`이고 작업지시조회의 MES전송상태가 `미전송`으로 남으면 화면이 서로 어긋난다.)"""
    with demo_db() as s:
        states = {w.wo_no: code_name(w.mes_status) for w in s.scalars(select(PdWorkorder))}
        assert states and set(states.values()) == {"수신확인"}, {k: v for k, v in states.items() if v != "수신확인"}
        assert all(w.mes_sent_at is not None for w in s.scalars(select(PdWorkorder)))


def test_jan_results_follow_mes_values(demo_db):
    """MES가 보내는 값 그대로(원천 MES, `plant-mes` 161b681): 12-14 오전 실적은 정지 30분을 뺀 205분·3.41667, 12-16 오전은 238분·3.96667."""
    from decimal import Decimal

    with demo_db() as s:
        got = {r.result_no: (r.work_min, Decimal(str(r.labor_hr)).quantize(Decimal("0.00001")))
               for r in s.scalars(select(PdWorkResult).where(PdWorkResult.result_no.in_(("WR202612140002", "WR202612160003"))))}
        assert got == {"WR202612140002": (205, Decimal("3.41667")), "WR202612160003": (238, Decimal("3.96667"))}
