"""예산 대비 실적의 두 단계와 IF-PMS-07 (ERP 06 7.9절, 6.19절, 9절; 연동 계약 4.2절 IF-PMS-07; PMS 06 6.2·7.5절).

- 품의 단계: 확정된 구매품의 행의 원화금액 − 중단된 행의 미발주 잔량 금액(03 7.8절과 같은 정의).
- 원가 단계: 결산 결과(`co_pjt_cost`)를 예산과목별로, 누계 = 앞 달 결산 + 당월.
- 일일 잠정: 당월 프로젝트출고 수량 × (전월 기말 단가, 없으면 최근 입고단가) + 승인된 직접 전표. 배부분은 없다. 결산 결과와 섞이지 않는다.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import JOBS, run_task_now

from erp.modules.co import budget_actual_services as bas
from erp.modules.co import close_engine as ce
from erp.modules.co.interfaces import pms_budget
from erp.modules.co.models import CoCostCenter, CoEnv, CoPjtBudgetActual, CoPjtBudgetSend, CoPjtCost, CoPjtStockPrice
from erp.modules.da.models import DaUnit
from erp.modules.pj.models import PjBudgetAcct
from erp.modules.pu.models import PuAppro, PuApproRow

from tests.co import closekit as ck
from tests.co.costkit import acc, biz_unit, budget, cost_acct, project, system_ctx
from tests.hr.orghelp import outbox_rows

YM = ck.YM


def _acct2(s) -> PjBudgetAcct:
    return s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_level == 2).order_by(PjBudgetAcct.sort_no, PjBudgetAcct.budget_acct_seq)).first()


def _appro(s, p, ba: int, krw: int, *, d: date = date(2026, 12, 5), confirmed: bool = True, stopped: tuple | None = None, no: str = "T-AP-1"):
    h = PuAppro(appro_no=no, doc_kind="PJT", appro_date=d, dept_seq=1, emp_seq=1, is_confirmed=confirmed, biz_unit_seq=biz_unit(s).biz_unit_seq)
    s.add(h)
    s.flush()
    qty, po = stopped or (Decimal(1), Decimal(1))
    s.add(PuApproRow(appro_seq=h.appro_seq, serl=1, item_seq=1, pu_unit=s.scalars(select(DaUnit.unit_seq)).first(), in_out_kind=ck._first_code(s, "5003"),
                     cust_seq=1, due_req_date=d, appro_qty=Decimal(qty), po_qty=Decimal(po), cur_code="KRW", krw_amt=krw, budget_acct_seq=ba,
                     progress=ck._first_code(s, "5006"), pjt_seq=p.pjt_seq, is_stopped=stopped is not None))
    s.flush()


def _cost(s, run_seq, ym, p, ba, amt, *, prov=False):
    s.add(CoPjtCost(run_seq=run_seq, yyyymm=ym, is_provisional=prov, pjt_seq=p.pjt_seq, budget_acct_seq=ba, cost_elem=code("8003", "경비"),
                    cost_acct_seq=cost_acct(s, "(제)지급수수료(제조)").cost_acct_seq, src_kind=code("8013", "직접전표"), amt=amt))
    s.flush()


def test_79_appro_stage_amounts(db):  # 7.9 품의 단계: 확정 품의만, 중단 행은 미발주 잔량 금액을 뺀다
    with system_ctx(), db() as s:
        p, _ = project(s, "TBA-AP")
        ba = _acct2(s).budget_acct_seq
        _appro(s, p, ba, 1000)
        _appro(s, p, ba, 1000, stopped=(Decimal(10), Decimal(4)), no="T-AP-2")  # 6/10 미발주 → 400만 남는다
        _appro(s, p, ba, 5000, confirmed=False, no="T-AP-3")
        _appro(s, p, ba, 700, d=date(2026, 11, 20), no="T-AP-4")  # 앞 달: 누계에만
        month, cum = bas.appro_amounts(s, {p.pjt_seq}, YM)
        assert month[(p.pjt_seq, ba)] == 1400 and cum[(p.pjt_seq, ba)] == 2100


def test_79_cost_stage_and_cumulative(db):  # 7.9 원가 단계: 결산 결과, 누계 = 앞 달 결산 + 당월. 예산은 확정 최종 차수, 구조에 없는 원가계정은 0
    with system_ctx(), db() as s:
        p, _ = project(s, "TBA-CS")
        a2 = _acct2(s)
        budget(s, p, 1, {a2.acct_name: 9000})
        prev = ck.prior_month(s)
        _cost(s, prev.run_seq, "202611", p, a2.budget_acct_seq, 300)
        run = ce.ensure_run(s, acc(s), YM)
        _cost(s, run.run_seq, YM, p, a2.budget_acct_seq, 200)
        _cost(s, run.run_seq, YM, p, None, 50)
        _cost(s, None, YM, p, a2.budget_acct_seq, 99999, prov=True)  # 잠정 행은 결산 값에 섞이지 않는다
        n = bas.fill_closing(s, run)
        rows = {r.budget_acct_seq: r for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == p.pjt_seq))}
        assert n >= 2 and (rows[a2.budget_acct_seq].cost_amt, rows[a2.budget_acct_seq].cost_cum) == (200, 500)
        assert rows[a2.budget_acct_seq].budget_amt == 9000 and rows[a2.budget_acct_seq].budget_rev == "01" and not rows[a2.budget_acct_seq].is_final
        assert rows[0].cost_cum == 50 and rows[0].budget_amt == 0  # 기타금액
        bas.fill_closing(s, run, final=True)
        assert all(r.is_final for r in s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == p.pjt_seq)))


@pytest.fixture()
def daily_case(db):
    with system_ctx(), db() as s:
        p, us = project(s, "TBA-DY")
        a2 = _acct2(s)
        budget(s, p, 1, {a2.acct_name: 5000})
        it = ck.mat_item(s, "TBA-ITEM")
        ck.ledger(s, "구매입고", it, 10, pjt=p.pjt_seq, unit=us[0].unit_seq, price=120, d=date(2026, 12, 2))
        ck.pj_out(s, it, 3, p.pjt_seq, us[0].unit_seq, d=date(2026, 12, 5))
        act = s.scalars(select(CoCostCenter).where(CoCostCenter.src_pjt_seq == p.pjt_seq)).one()
        ck.cost_slip(s, "T-DY-1", [("52500", 200, act.cc_seq, p.pjt_seq, None), ("50300", 777, ck.cc_by_code(s, "WC150").cc_seq, None, None)],
                     d=date(2026, 12, 8))
        s.commit()
        return {"p": p.pjt_seq, "pjt_no": p.pjt_no, "it": it.item_seq}


def _prov(s, pjt) -> dict:
    out = {}
    for r in s.scalars(select(CoPjtCost).where(CoPjtCost.pjt_seq == pjt, CoPjtCost.is_provisional.is_(True))):
        assert r.run_seq is None
        out[r.src_kind] = out.get(r.src_kind, 0) + int(r.amt)
    return out


def test_79_daily_provisional_last_in_price(db, daily_case):  # 전월 단가가 없으면 최근 입고단가, 직접 전표만(배부 원천인 코스트센터 비용은 빠진다)
    with system_ctx(), db() as s:
        sent, n, warns = bas.daily(s, date(2026, 12, 20))
        assert _prov(s, daily_case["p"]) == {code("8013", "자재출고"): 360, code("8013", "직접전표"): 200}
        rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == daily_case["p"])))
        assert sum(int(r.cost_amt) for r in rows) == 560 and not any(r.is_final for r in rows) and sent >= 1
        s.commit()
    msg = [o for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{daily_case['pjt_no']}:{YM}"][-1]["payload"]
    # 본문 키는 받는 쪽(PMS)이 정한 이름이다: 머리 `erp_pjt_no`·`send_seq`, 행마다 `pjt_no`·`ym`·`acct_cd`·`acct_sort_no`·`send_no`
    assert set(msg) == {"erp_pjt_no", "send_seq", "ym", "is_confirmed", "sec_grade", "data_origin", "rows"} and msg["is_confirmed"] is False
    assert set(msg["rows"][0]) == {"pjt_no", "ym", "acct_cd", "acct_name", "acct_sort_no", "group_cd", "group_name", "send_no", "budget_amt",
                                   "budget_degree", "appro_amt", "cost_amt", "is_confirmed"}
    assert all(r["pjt_no"] == msg["erp_pjt_no"] and r["ym"] == YM and r["send_no"] == msg["send_seq"] for r in msg["rows"])
    assert sum(r["cost_amt"] for r in msg["rows"]) == 560 and any(r["budget_amt"] == 5000 for r in msg["rows"])
    assert msg["sec_grade"] is None or isinstance(msg["sec_grade"], int)


def test_79_daily_uses_previous_month_price_and_resends(db, daily_case):  # 전월 기말 단가가 앞선다. 같은 키로 다시 보내면 순번이 늘고 옛 건은 취소
    with system_ctx(), db() as s:
        prev = ck.prior_month(s)
        s.add(CoPjtStockPrice(run_seq=prev.run_seq, item_seq=daily_case["it"], pool_pjt_seq=daily_case["p"], eval_method="프로젝트개별법",
                              is_qty_only=False, end_qty=Decimal(1), end_amt=100, unit_price=Decimal(100)))
        s.flush()
        bas.daily(s, date(2026, 12, 20))
        bas.daily(s, date(2026, 12, 21))
        assert _prov(s, daily_case["p"])[code("8013", "자재출고")] == 300  # 다시 돌려도 잠정 행이 겹치지 않는다
        s.commit()
    msgs = [o for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{daily_case['pjt_no']}:{YM}"]
    assert msgs[-1]["payload"]["send_seq"] == msgs[-2]["payload"]["send_seq"] + 1
    assert msgs[-2]["state"] == code("1010", "취소")


def test_79_daily_before_restart_month_is_confirmed(db, daily_case):
    """7.9 원가 재시작월보다 앞선 달은 결산이 없어 값이 더 바뀌지 않는다. 그 달의 예산 대비 실적은 확정으로 쓰고 IF-PMS-07도 확정으로 보낸다
    (잠정으로 남기면 PMS가 그 달을 "결산 전이라 바뀔 수 있는 달"로 계속 보인다). 재시작월부터는 결산 전까지 잠정이다."""
    from erp.modules.co.models import CoEnv

    with system_ctx(), db() as s:
        env = s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).one()
        old = env.env_value
        env.env_value = "202701"  # 2026-12는 재시작월보다 앞선 달이 된다
        s.flush()
        bas.daily(s, date(2026, 12, 20))
        rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == daily_case["p"])))
        assert rows and all(r.is_final for r in rows)
        s.commit()
    msg = [o for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{daily_case['pjt_no']}:{YM}"][-1]["payload"]
    assert msg["is_confirmed"] is True and all(r["is_confirmed"] for r in msg["rows"])
    with system_ctx(), db() as s:
        s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).one().env_value = YM  # 재시작월 = 그 달이면 잠정
        s.flush()
        bas.daily(s, date(2026, 12, 21))
        rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == daily_case["p"])))
        assert rows and not any(r.is_final for r in rows)
        s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).one().env_value = old
        s.commit()


def test_79_daily_does_not_overwrite_closed_results(db, daily_case):  # 결산 실행이 완료·마감인 달은 잠정값으로 덮지 않는다
    with system_ctx(), db() as s:
        run = ce.ensure_run(s, acc(s), YM)
        run.status = ce.status_code(s, "완료")
        s.flush()
        sent, n, _w = bas.daily(s, date(2026, 12, 20))
        assert (sent, n) == (0, 0) and _prov(s, daily_case["p"]) == {}


def test_79_job_registered_and_switch(db, daily_case):  # 예약 작업 IF-PMS-07.DAILY, 환경설정 자체 3이 꺼져 있으면 아무것도 하지 않는다
    assert "IF-PMS-07.DAILY" in JOBS
    with clock.freeze(datetime(2026, 12, 20, 23, 30)):
        run_task_now("IF-PMS-07.DAILY")
    with db() as s:
        assert _prov(s, daily_case["p"])
        s.get(CoEnv, (1, "DAILY_PROVISIONAL")).env_value = "0"
        s.execute(CoPjtCost.__table__.delete().where(CoPjtCost.is_provisional.is_(True)))
        s.commit()
    with clock.freeze(datetime(2026, 12, 21, 23, 30)):
        run_task_now("IF-PMS-07.DAILY")
    with db() as s:
        assert _prov(s, daily_case["p"]) == {}


def test_payload_etc_row(db):  # 예산구조에 없는 원가계정(과목 0)은 기타금액으로 싣는다 [자체]
    with system_ctx(), db() as s:
        p, _ = project(s, "TBA-ETC")
        s.add(CoPjtBudgetActual(yyyymm=YM, pjt_seq=p.pjt_seq, budget_acct_seq=0, budget_amt=0, appro_amt=0, appro_cum=0, cost_amt=10, cost_cum=10,
                                is_final=True))
        s.flush()
        assert pms_budget.send(s, p.pjt_seq, YM)
        rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.pjt_seq == p.pjt_seq)))
        body = pms_budget.build_payload(s, p.pjt_seq, YM, rows, 1)
        assert body["rows"] == [{"pjt_no": p.pjt_no, "ym": YM, "acct_cd": "0", "acct_name": "기타금액", "acct_sort_no": 999999, "group_cd": "0",
                                 "group_name": "기타금액", "send_no": 1, "budget_amt": 0,
                                 "budget_degree": None, "appro_amt": 0, "cost_amt": 10, "is_confirmed": True}]
        assert body["is_confirmed"] is True and rows[0].send_no == 1 and rows[0].sent_at is not None


def test_emptied_month_is_sent_once_as_empty_body(db):  # 그 달 행이 모두 없어지면 빈 본문을 한 번 보낸다(PMS에 옛 값이 남지 않게) [자체, PMS 요청]
    with system_ctx(), db() as s:
        p, _ = project(s, "TBA-EMPTY")
        assert not pms_budget.send(s, p.pjt_seq, YM)  # 보낸 적 없는 달의 빈 행은 보내지 않는다
        s.add(CoPjtBudgetActual(yyyymm=YM, pjt_seq=p.pjt_seq, budget_acct_seq=0, budget_amt=0, appro_amt=0, appro_cum=0, cost_amt=10, cost_cum=10))
        s.flush()
        assert pms_budget.send(s, p.pjt_seq, YM)
        assert pms_budget.emptied_projects(s, YM) == set()
        for r in list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.pjt_seq == p.pjt_seq))):
            s.delete(r)
        s.flush()
        assert pms_budget.emptied_projects(s, YM) == {p.pjt_seq}  # 행에서 프로젝트를 찾는 쪽(마감·마감취소)이 놓치지 않게
        assert pms_budget.send(s, p.pjt_seq, YM)  # 빈 본문 한 번
        log = s.get(CoPjtBudgetSend, (p.pjt_seq, YM))
        assert (log.send_no, log.row_cnt, log.is_final) == (2, 0, False)
        assert not pms_budget.send(s, p.pjt_seq, YM) and pms_budget.emptied_projects(s, YM) == set()  # 그 뒤에는 다시 보내지 않는다
        s.add(CoPjtBudgetActual(yyyymm=YM, pjt_seq=p.pjt_seq, budget_acct_seq=0, budget_amt=0, appro_amt=0, appro_cum=0, cost_amt=7, cost_cum=7))
        s.flush()
        assert pms_budget.send(s, p.pjt_seq, YM)  # 다시 생기면 순번이 이어진다(행이 지워져도 순번을 잊지 않는다)
        assert s.get(CoPjtBudgetSend, (p.pjt_seq, YM)).send_no == 3
        pjt_no = p.pjt_no
        s.commit()
    msgs = [o["payload"] for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{pjt_no}:{YM}"]
    empty = [m for m in msgs if m["send_seq"] == 2]
    assert empty and empty[0]["rows"] == [] and empty[0]["erp_pjt_no"] == pjt_no and empty[0]["ym"] == YM and empty[0]["is_confirmed"] is False


def test_79_postcheck_cancel_rewrites_month_as_provisional(db, daily_case):  # 7.9 결산 후 체크를 취소하면 그 달 행을 일일 잠정 계산으로 되돌리고 PMS로 다시 보낸다
    p = daily_case["p"]
    with clock.freeze(datetime(2026, 12, 20, 9, 0)), system_ctx(), db() as s:
        run = ce.ensure_run(s, acc(s), YM)
        _cost(s, run.run_seq, YM, type("P", (), {"pjt_seq": p}), _acct2(s).budget_acct_seq, 777)  # 결산 값
        bas.fill_closing(s, run)
        run.status = ce.status_code(s, "완료")
        s.flush()
        rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == p)))
        assert sum(int(r.cost_amt) for r in rows) == 777
        r = ce.cancel(s, acc_unit_seq=acc(s), yyyymm=YM, from_code="T2_4_1_POSTCHECK", user_seq=1)
        assert r["error"] is None
        rows = list(s.scalars(select(CoPjtBudgetActual).where(CoPjtBudgetActual.yyyymm == YM, CoPjtBudgetActual.pjt_seq == p)))
        assert sum(int(x.cost_amt) for x in rows) == 560 and not any(x.is_final for x in rows)  # 취소된 결산 값(777)이 남지 않는다
        assert _prov(s, p) == {code("8013", "자재출고"): 360, code("8013", "직접전표"): 200}
        s.commit()
    msg = [o for o in outbox_rows(db, "IF-PMS-07") if o["key"] == f"{daily_case['pjt_no']}:{YM}"][-1]["payload"]
    assert sum(x["cost_amt"] for x in msg["rows"]) == 560 and msg["is_confirmed"] is False
