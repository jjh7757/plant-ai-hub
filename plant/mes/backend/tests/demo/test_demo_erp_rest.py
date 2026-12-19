"""ERP가 실제로 보내는 본문(`mes/demo_fixture/*.json`)과 시연 seed가 어긋나지 않는가.

두 시스템을 실제로 연결하면 ERP는 연동 대기열의 본문 전부와 기준정보 전체 동기화를 MES로 보낸다. MES 시연 seed가 "ERP에서 받았다"고 넣은 자료가
그 본문과 다르면 자료가 지워지거나 바뀌고, seed에 없는 기준정보를 기다리는 작업지시·자재출고가 보류된다. 이 시험은
(1) 시연 seed를 만든 DB에 ERP의 본문 전부를 한 번 더 받는 처리로 넣어 **뜻이 있는 차이(행 추가·값 변경·보류)가 없음**을 보이고,
(2) 새로 들어간 작업지시(실적이 없는 P2 0005·0006 등)가 화면·집계·예약 작업을 깨뜨리지 않음을 본다.
1호기(`202610240001`)·P2 `202610260001`~`0004`는 2026-12-11부터 `pp/seed/s897_demo_dec.py`가 받고 실적까지 만든다(그 seed의 머리말).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name

from mes.db import Base
from mes.demo_util import load_fixture, receive_master, receive_work, unfreeze
from mes.modules.ifm.models import IfOutbox
from mes.modules.md.models import MdCust, MdItem, MdItemProcWc, MdProc, MdWorker
from mes.modules.mt.models import MtIssue
from mes.modules.pp.models import PpResult
from mes.modules.sy.job_services import JobContext
from mes.modules.sy.models import SyCode
from mes.modules.wo.models import WoWorkorder

# 받을 때마다 달라지는 칸(요청 ID·수신 시각·감사 칸)과 수신 기록 표는 비교하지 않는다
SKIP_TABLES = ("if_log", "if_key_history", "sy_audit", "sy_change_log", "sy_data_change", "sy_api_log", "sy_job_run", "sy_login_log",
               "wo_recv_log", "mt_issue_log")
SKIP_COLS = {"updated_at", "updated_by", "if_request_id", "request_id", "erp_changed_at", "last_recv_at", "last_recv_changed_at",
             "synced_at", "recv_at", "if_changed_at", "received_at"}


def snapshot(s) -> dict:
    snap = {}
    for t in Base.metadata.sorted_tables:
        if t.name.startswith(SKIP_TABLES):
            continue
        pk = [c.name for c in t.primary_key.columns]
        cols = [c.name for c in t.columns if c.name not in SKIP_COLS]
        snap[t.name] = {tuple(r._mapping[k] for k in pk): tuple(r._mapping[c] for c in cols)
                        for r in s.execute(t.select())}
    return snap


def changes(before: dict, after: dict) -> list[str]:
    out = []
    for t, rows in after.items():
        old = before[t]
        for k in rows.keys() - old.keys():
            out.append(f"{t}: 새 행 {k}")
        for k in old.keys() - rows.keys():
            out.append(f"{t}: 지워진 행 {k}")
        for k in rows.keys() & old.keys():
            if rows[k] != old[k]:
                diff = [(i, a, b) for i, (a, b) in enumerate(zip(old[k], rows[k])) if a != b]
                out.append(f"{t}: 바뀐 행 {k} {diff[:3]}")
    return out


def test_receiving_erp_bodies_again_changes_nothing(demo):  # 두 시스템을 연결해 ERP의 보냄 건 전부와 전체 동기화를 받아도 MES 자료는 그대로
    master, work = load_fixture("erp_master"), load_fixture("erp_work")
    assert len(master) > 300 and {e["if_no"] for e in work} == {"IF-MES-02", "IF-MES-08", "IF-MES-09"}
    with demo() as s:
        before = snapshot(s)
        try:
            got = receive_master(s, master, "2026-12-18 15:00")
            receive_work(s, work, "2026-12-18 15:00")
            after = snapshot(s)
        finally:
            unfreeze()
        results = [r for rs in got.values() for r in rs]
        assert results and not [r for r in results if r.held or r.warnings or r.errors], "보류·경고·거절이 있습니다"
        assert changes(before, after) == []
        # 보류 건이 대기열에 남지 않는다(받음 방향의 보류 = 기준정보·작업지시를 기다리는 수신)
        held = s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.hold_reason.is_not(None)))
        assert held == 0
        s.rollback()


def test_erp_values_in_demo_master(demo):  # ERP가 보내는 값 그대로: 공정약명은 공정명, 공정품명·공정품번은 품목의 품명·품번이고, 호기순번은 호기품목에만 있다
    with demo() as s:
        procs = list(s.scalars(select(MdProc)))
        assert len(procs) == 9 and all(p.proc_abbr == p.proc_name for p in procs)
        ipwc = list(s.scalars(select(MdItemProcWc)))
        by_seq = {i.item_seq: i for i in s.scalars(select(MdItem))}
        assert len(ipwc) == 26 and all((x.proc_item_name, x.proc_item_no) == (by_seq[x.item_seq].item_name, by_seq[x.item_seq].item_no) for x in ipwc)
        it = {i.item_no: i for i in s.scalars(select(MdItem))}
        assert len(it) == 45
        assert it["HRS-260202-001-02-HPSH"].unit_order is None and it["HRS-260202-001-02"].unit_order == 2
        assert all((i.unit_order is not None) == (i.item_no.count("-") == 3 and i.pjt_item_kind is not None
                                                  and code_name(i.pjt_item_kind, session=s) == "호기품목") for i in it.values())
        assert it["HRS-260202-001-02-HPHD"].drawing_no == "D-HRS260202-HPHD-001"
        assert len(list(s.scalars(select(MdWorker)))) == 23 and len(list(s.scalars(select(MdCust)))) == 6  # 작업자 23 = ERP가 IF-MES-01로 보낸 사원(인사 담당 백다은 포함)
        assert s.scalar(select(func.count()).select_from(SyCode).where(SyCode.code_cd == "6012003")) == 1  # 취소


def test_erp_work_orders_and_issues_are_in_demo(demo):  # ERP의 작업지시 15건(2호기 8 + 1호기 1 + BLR 6)과 자재출고
    with demo() as s:
        wos = {w.erp_wo_no: w for w in s.scalars(select(WoWorkorder))}
        assert len(wos) == 15
        status = {no: code_name(w.status, session=s) for no, w in wos.items()}
        assert status["202610240001"] == "완료"  # 1호기. ERP는 완료 통지(순번 2)까지 보냈다
        assert [status[f"20261026000{n}"] for n in range(1, 7)] == ["완료", "완료", "완료", "진행", "접수", "접수"]
        assert status["202611160001"] == "완료" and status["202611160005"] == "배분"  # 앞선 시연 seed의 상태는 그대로
        outs = {(i.erp_out_no, i.erp_out_serl) for i in s.scalars(select(MtIssue))}
        assert {("202611040001", 1), ("202611040002", 1), ("202611040002", 2), ("202611090001", 1), ("202611170005", 1)} <= outs
        assert len(outs) == 14
        # 1호기·P2 실적은 `s897_demo_dec.py`가 만든다(1호기 8건, P2 0001~0003 각 1건, 0004 11건)
        n = {no: s.scalar(select(func.count()).select_from(PpResult).where(PpResult.wo_seq == wos[no].wo_seq))
             for no in ("202610240001", "202610260001", "202610260002", "202610260003", "202610260004", "202610260005")}
        assert n == {"202610240001": 8, "202610260001": 1, "202610260002": 1, "202610260003": 1, "202610260004": 11, "202610260005": 0}


def test_completed_wo_without_result_does_not_break_jobs(demo):  # 실적 없는 완료 작업지시가 진행 집계·일일 집계·검사 점검 단계를 깨뜨리지 않는다
    from mes.modules.qi.jobs.daily import STEPS as QI_STEPS
    from mes.modules.rp.jobs.daily import step_build
    from mes.modules.wo.query_services import GROUP_BASES, lookups_of, progress_groups, states_on

    with demo() as s:
        wos = list(s.scalars(select(WoWorkorder)))
        assert len(wos) == 15
        for day in (date(2026, 12, 17), date(2026, 12, 18)):  # 02-05 진행 현황 화면의 집계
            states = states_on(s, wos, day)
            lk = lookups_of(s, wos)
            for basis in GROUP_BASES:
                rows, total, _members = progress_groups(s, wos, states, basis, day, lk)
                assert total["n_total"] == len(states) and rows
        ctx = JobContext(session=s, job_seq=0, job_name="RP.DAILY", task_name="RP.DAILY", run_seq=0, run_kind="수동",
                         now=datetime(2026, 12, 18, 5, 30), base_date=date(2026, 12, 18))
        with clock.freeze(datetime(2026, 12, 18, 5, 30)):
            r = step_build(ctx, date(2026, 12, 17))
            assert not r.get("errors"), r
            for _order, (name, fn) in sorted(QI_STEPS.items()):
                out = fn(ctx)
                assert not (out or {}).get("errors"), (name, out)
        s.rollback()
