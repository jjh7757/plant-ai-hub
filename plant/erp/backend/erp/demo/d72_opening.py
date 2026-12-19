"""시연 3가-2. 기초 잔액: 2026년 10월 원가 결산이 마감된 상태 (06 7.5~7.9절의 "전월" 값).

10월까지의 결산을 달마다 실제로 돌리지 않고, ERP 원가 결산을 2026-10부터 시작했다고 보고(원가 재시작월 202610) 그때까지의 누계를
10월 결산 결과로 이관한다. 화면·서비스로 할 수 있는 것은 그 처리로, 결산 결과 표만 직접 넣는다.

| 일시 | 사람 | 일 | 방법 |
|---|---|---|---|
| 2026-10-02 09:10 | admin(시스템관리자. 사용자그룹등록은 Administrator만 연다) | 임수빈·조현우(재무팀)를 사용자그룹 `원가`에 넣는다(06 8절: 원가 결산·마감 담당) | 사용자그룹등록 저장 |
| 2026-10-02 09:30 | 임수빈 | 환경설정(원가) 원가 재시작월 202512 → 202610 | 환경설정(원가) 저장 |
| 2026-10-31 17:00 | 임수빈 | 계정과목 `37500 이월이익잉여금`(자본) 등록 — 기초 잔액 전표의 상대 계정(seed 계정에 자본 계정이 없다) | 계정과목등록 저장 |
| 2026-10-31 17:10 | 조현우 | 기초 잔액 전표(전표유형 `기초잔액`): 차 재공품 710,000,000, 원재료 37,500,000, 부재료 206,000 / 대 이월이익잉여금 747,706,000 | 전표입력 저장 |
| 2026-10-31 17:20 | 임수빈 | 위 전표 승인 | 전표승인 [승인처리] |
| 2026-10-31 | 시스템 | 강판 `PL-SA516G70-P1` 기초재고 25 TON × 1,500,000 = 37,500,000(P1 재고, Lot `HB2609-P70-0087`): 1호기 16 TON, 2호기 5 TON, 호기 공통 4 TON | 04 수불 기록 처리(`record_ledger`, 기초재고) |
| 2026-10-31 | 시스템 | 1호기 용접재료 기초재고: `CM-ER70S2-24` 10 KG × 12,000 = 120,000(Lot `HW-70S2-2609-077`), `CM-E7018-32` 20 KG × 4,300 = 86,000(Lot `HW-7018-2609-052`), 모두 1호기 축 | 같은 처리. 11-04 1호기 보강 용접에 출고한다(`d76_matout.py`, 2026-12-11 반영) |
| 2026-10-31 | 시스템 | 10월 결산 결과(아래 표) | **직접 넣음** |

직접 넣은 표(10월 결산 실행 `co_close_run` 202610, 상태 `마감`):
- `co_close_step`: 단계 전부 완료(처리결과 "기초 잔액 이관").
- `co_unit_cost`: P1 호기별 기말재공 1호기 300,000,000 / 2호기 250,000,000 / 3호기 120,000,000 / 4호기 40,000,000(합 710,000,000, 06 7.7절의
  전월재공). 원가요소는 재료비로 둔다(06 7.9절 예의 원가 단계 누계가 직접재료비 710,000,000 + 11월 53,086,000 = 763,086,000이 되게. 11월에 1호기 용접재료 206,000이 더해졌다, 2026-12-11).
- `co_pjt_cost`: 같은 금액을 호기별 재료비(예산과목 직접재료비, 원천 자재출고)로. 11월 예산 대비 실적의 원가 누계가 여기서 이어진다.
- `co_pjt_stock_price`: 10월 말 수불 원장(구매입고 `d70_receipt.py` + 위 기초재고)의 풀별 수량·금액 그대로(06 7.1절의 11월 기초).
- `co_close`: 202610 프로젝트제조원가마감.
그 뒤 예산 대비 실적(10월, 확정)은 06의 집계 처리(`fill_closing`)로 채운다.

재무 잔액: 재공품 계정 잔액(710,000,000) = 10월 기말재공 합, 원재료·부재료 계정 잔액 = 10월 단가 풀 기말금액 합이 되게 했다
(11월 결산 후 데이터 체크 POST_WIP·POST_INV·POST_STOCK의 기초가 맞아야 한다).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from ..modules.co import close_engine as ce
from ..modules.co.budget_actual_services import fill_closing
from ..modules.co.models import CoClose, CoCloseStep, CoCostAcct, CoPjtCost, CoPjtStockPrice, CoUnitCost, CoEnv
from ..modules.da.models import DaWh
from ..modules.lg import services as lg
from ..modules.lg.models import LgStockLedger
from ..modules.pj.models import PjBudgetAcct, PjUnit
from ..modules.sy.models import SyUserGroup
from . import slip_flow as sf
from . import util as u

ORDER = 72

PJT_NO = "HRS-260202-001"
NOV = "202610"
WIP = {1: 300_000_000, 2: 250_000_000, 3: 120_000_000, 4: 40_000_000}  # 호기 순번 → 10월 말 기말재공
PLATE = ("PL-SA516G70-P1", Decimal(1_500_000), "HB2609-P70-0087", "P70-60871", "HBS-MTC-2609-0087")
# 강판 기초재고의 재고 축: (호기 순번|None, 수량). 호기에 출고하려면 그 호기 축의 재고가 있어야 한다(04 7.11절, 프로젝트자재대체는 2차)
PLATE_AXES = [(1, Decimal(16)), (2, Decimal(5)), (None, Decimal(4))]
# 1호기 용접재료 기초재고(1호기 축): (품번, 단가, LotNo, 용해번호, 성적서번호, 수량). 단가는 10월 구매입고 단가와 같아 풀 단가가 원 단위로 남는다.
# 1호기 보강 용접(작업지시 `202610240001`, MES 시연 seed가 원천인 용접 기록)에 11-04 출고한다(`d76_matout.py`). 2026-12-11 반영
CONS = [("CM-ER70S2-24", Decimal(12_000), "HW-70S2-2609-077", "S2-60977", "HBS-MTC-2609-077", Decimal(10)),
        ("CM-E7018-32", Decimal(4_300), "HW-7018-2609-052", "E7-09052", "HBS-MTC-2609-052", Decimal(20))]
ADMIN, LIM, CHO = "admin", "090011", "140019"  # 관리자 계정(서동민이 쓰는 Administrator), 임수빈, 조현우


def _cost_group(s) -> None:
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "원가")).one()
    with u.as_user(s, ADMIN, "2026-10-02 09:10") as p:
        rows = [{"_state": "A", "user_seq": u.user_by_no(s, who).user_seq} for who in (LIM, CHO)]
        u.screen_save(s, p, "FrmWSYUserGroup", head={"group_seq": g.group_seq}, sheets={"member": rows})


def _restart_month(s) -> None:
    e = s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).one()
    with u.as_user(s, LIM, "2026-10-02 09:30") as p:
        u.screen_save(s, p, "FrmWCOEnv", sheets={"env": [{"_state": "U", "env_key": e.env_key, "env_value": NOV,
                                                          "updated_at": e.updated_at}]})
    assert s.scalars(select(CoEnv).where(CoEnv.env_key == "COST_RESTART_YM")).one().env_value == NOV


def _equity_account(s) -> None:
    with u.as_user(s, LIM, "2026-10-31 17:00") as p:
        u.screen_save(s, p, "FrmWACAccount", sheets={"sheet1": [{
            "_state": "A", "acct_code": "37500", "acct_name": "이월이익잉여금", "acct_class": code("3009", "자본", session=s), "bal_side": "C",
            "is_postable": True, "use_yn": True, "sort_no": 375}]})


def _plate_opening(s) -> None:
    pjt = sf.pjt_of(s, PJT_NO)
    item_no, price, lot_no, heat, cert = PLATE
    units = {x.unit_order: x.unit_seq for x in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt.pjt_seq))}
    it = u.item_by_no(s, item_no)
    wh = s.scalars(select(DaWh).where(DaWh.wh_cd == "P1-MAT")).one()
    with u.as_user(s, CHO, "2026-10-31 17:05"):
        lot = lg.register_lot(s, item_seq=it.item_seq, lot_no=lot_no, src_kind="INIT", src_seq=1, src_serl=1, heat_no=heat, mill_cert_no=cert)
        for n, (order, qty) in enumerate(PLATE_AXES, start=1):
            lg.record_ledger(s, src_kind="INIT", src_seq=1, src_serl=n, io_kind="기초재고", io_date=date(2026, 10, 31), wh_seq=wh.wh_seq,
                             item_seq=it.item_seq, qty=qty, lot_seq=lot, pjt_seq=pjt.pjt_seq, unit_seq=units[order] if order else None,
                             unit_price=price, remark="원가 시작월 기초재고(강판, P1)")
        for n, (no, cprice, clot, cheat, ccert, cqty) in enumerate(CONS, start=1):
            ci = u.item_by_no(s, no)
            cl = lg.register_lot(s, item_seq=ci.item_seq, lot_no=clot, src_kind="INIT", src_seq=2, src_serl=n, heat_no=cheat, mill_cert_no=ccert)
            lg.record_ledger(s, src_kind="INIT", src_seq=2, src_serl=n, io_kind="기초재고", io_date=date(2026, 10, 31), wh_seq=wh.wh_seq,
                             item_seq=ci.item_seq, qty=cqty, lot_seq=cl, pjt_seq=pjt.pjt_seq, unit_seq=units[1], unit_price=cprice,
                             remark="원가 시작월 기초재고(1호기 용접재료, P1)")


def _opening_slip(s) -> None:
    wip = sum(WIP.values())
    plate = int(sum(q for _o, q in PLATE_AXES) * PLATE[1])
    cons = int(sum(price * qty for _n, price, _l, _h, _c, qty in CONS))
    slip = sf.enter(s, CHO, "2026-10-31 17:10", "2026-10-31", [
        sf.line(s, "16900", wip, 0, "원가 시작월 기초 재공품(HRS-260202-001 1~4호기)"),
        sf.line(s, "15300", plate, 0, "원가 시작월 기초 원재료(강판 SA-516 Gr.70 25 TON)"),
        sf.line(s, "16200", cons, 0, "원가 시작월 기초 부재료(1호기 용접재료 ER70S-2 10 KG·E7018 20 KG)"),
        sf.line(s, "37500", 0, wip + plate + cons, "기초 잔액 이관")], kind="기초잔액", remark="2026-10 원가 결산 시작 기초 잔액")
    sf.approve(s, LIM, "2026-10-31 17:20", slip)


def _pools(s) -> dict[tuple[int, int], list]:
    """10월 말까지의 수불 원장 → 풀(품목 × 프로젝트)별 [입고수량, 입고금액, 출고수량]."""
    out: dict[tuple[int, int], list] = defaultdict(lambda: [Decimal(0), 0, Decimal(0)])
    for r in s.scalars(select(LgStockLedger).where(LgStockLedger.ym <= NOV, LgStockLedger.is_valued.is_(True))):
        p = out[(r.item_seq, int(r.pjt_seq or 0))]
        if r.io_dir > 0:
            p[0] += Decimal(str(r.qty))
            p[1] += int(r.amount or 0)
        else:
            p[2] += Decimal(str(r.qty))
    return out


def _november_close(s) -> None:
    acc = sf.ids(s)["unit"]
    pjt = sf.pjt_of(s, PJT_NO)
    units = {x.unit_order: x.unit_seq for x in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == pjt.pjt_seq))}
    mat = code("8003", "재료비", session=s)
    ca = s.scalars(select(CoCostAcct).where(CoCostAcct.acct_seq == sf.acct(s, "50100").acct_seq)).one()
    ba = s.scalars(select(PjBudgetAcct).where(PjBudgetAcct.acct_name == "직접재료비", PjBudgetAcct.acct_level == 2)).one()
    with clock.freeze(u.dt("2026-11-04 18:00")):
        run = ce.ensure_run(s, acc, NOV)
        run.status, run.started_at, run.finished_at = ce.status_code(s, "마감"), u.dt("2026-11-04 09:00"), u.dt("2026-11-04 18:00")
        for st in s.scalars(select(CoCloseStep).where(CoCloseStep.run_seq == run.run_seq)):
            st.is_done, st.is_error, st.is_skipped, st.result_msg = True, False, False, "기초 잔액 이관(시연 seed)"
            st.start_time = st.end_time = run.finished_at
        for order, amt in WIP.items():
            s.add(CoUnitCost(run_seq=run.run_seq, yyyymm=NOV, pjt_seq=pjt.pjt_seq, unit_seq=units[order], cost_elem=mat, begin_wip=0,
                             direct_amt=amt, alloc_amt=0, cogs_rate=0, cogs_amt=0, end_wip=amt))
            s.add(CoPjtCost(run_seq=run.run_seq, yyyymm=NOV, is_provisional=False, pjt_seq=pjt.pjt_seq, unit_seq=units[order],
                            budget_acct_seq=ba.budget_acct_seq, cost_elem=mat, cost_acct_seq=ca.cost_acct_seq,
                            src_kind=code("8013", "자재출고", session=s), amt=amt))
        for (item, pool), (in_q, in_amt, out_q) in sorted(_pools(s).items()):
            end_q = in_q - out_q
            assert out_q == 0, "10월 말까지 출고가 없어야 합니다(기말금액 = 입고금액)"
            s.add(CoPjtStockPrice(run_seq=run.run_seq, item_seq=item, pool_pjt_seq=pool, eval_method="프로젝트개별법" if pool else "월총평균",
                                  is_qty_only=False, begin_qty=0, begin_amt=0, in_qty=in_q, in_amt=in_amt, trans_in_qty=0, trans_in_amt=0,
                                  prod_in_qty=0, out_qty=0, out_amt=0, other_out_qty=0, other_out_amt=0, trans_out_qty=0, trans_out_amt=0,
                                  unit_price=(Decimal(in_amt) / in_q).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), end_qty=end_q,
                                  end_amt=in_amt, rounding_amt=0))
        s.add(CoClose(acc_unit_seq=acc, yyyymm=NOV, close_kind=run.close_kind, is_closed=True, closed_at=run.finished_at,
                      closed_by=u.user_by_no(s, LIM).user_seq, diff_amt=0))
        s.flush()
        fill_closing(s, run, final=True)
    s.flush()


def run(s) -> None:
    _cost_group(s)
    _restart_month(s)
    _equity_account(s)
    _plate_opening(s)
    _opening_slip(s)
    _november_close(s)
