"""시연 seed 1: 틀, 기준정보 보충, 프로젝트, WBS 수신, 실행예산과 결재 (시나리오 5절 2026-02 ~ 2026-12, 대조 문서 3.1~3.9절).

시연 seed(`erp.demo.run_all`)는 세션에 한 번만 돌고(`conftest.demo_template`) 이 모듈은 그 사본을 읽는다.
"""

from __future__ import annotations

import json
from datetime import date

from sqlalchemy import func, select

from plant_common.codes import code, code_name
from plant_common.integration import accounts

from erp import demo
from erp.demo import util
from erp.modules.da.models import DaCust, DaItem
from erp.modules.hr.models import HrEmp
from erp.modules.ifm.models import IfLog, IfOutbox
from erp.modules.pd.models import PdItemProcWc, PdItemRouting, PdRoutingType, PdWorkcenter
from erp.modules.pj.models import (
    PjAuth, PjBillCond, PjBudget, PjBudgetAcct, PjBudgetRow, PjContractItem, PjDelivItem, PjProject, PjSuperAuth, PjType, PjUnit,
    PjWbs,
)
from erp.modules.sy.models import SyApprLink, SyApprLinkEvent, SyConfirmAuth, SyUser

P1 = "HRS-260202-001"


def _p(s, no: str) -> PjProject:
    return s.scalars(select(PjProject).where(PjProject.pjt_no == no, PjProject.is_current == True)).one()  # noqa: E712


def _emp_no(s, emp_seq: int | None) -> str | None:
    return s.get(HrEmp, emp_seq).emp_no if emp_seq else None


# ---------------------------------------------------------------- 틀

def test_steps_are_ordered_and_named_like_files():
    mods = demo.discover()
    orders = [m.ORDER for m in mods]
    assert orders == sorted(orders) and len(set(orders)) == len(orders)
    assert all(m.__name__.split(".")[-1].startswith(f"d{m.ORDER:02d}_") for m in mods)


def test_no_pending_outbox_left(demo_db):
    """시연 seed가 만든 송신 건은 모두 과거에 이미 나간 것(`성공`·`취소`)이다: `erp worker`가 옛 통지를 다시 보내지 않는다."""
    with demo_db() as s:
        wait = code("1010", "대기", session=s)
        assert s.scalar(select(func.count()).select_from(IfOutbox).where(IfOutbox.state == wait)) == 0
        sent = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-02")).all()
        assert sent and all(o.payload and o.done_at and o.last_error is None for o in sent)


def test_util_helpers(demo_db):
    with demo_db() as s:
        import uuid

        assert util.wbs_key(P1, "4.5.3") == str(uuid.uuid5(uuid.NAMESPACE_URL, "plant-demo/HRS-260202-001/4.5.3"))  # 대조 문서 3.3절 규칙
        assert util.dt("2026-02-09 09:52").hour == 9 and util.dt("2026-02-09").minute == 0
        assert util.cust_by(s, "C00001").cust_name == "청솔에너지(주)"
        assert util.emp_by_no(s, "150012").emp_name == "김도윤"
        assert util.user_by_no(s, "admin").user_id == "admin"


def test_set_next_no(demo_db):
    """채번 현재값 맞추기: 줄일 수 없고, 맞춘 뒤 다음 번호가 그 값이다."""
    import pytest

    from plant_common.numbering import next_no

    with demo_db() as s:
        # (2026-10-20 발주 번호는 시연 2가 실제 발주로 채우므로 시연 seed가 쓰지 않는 날짜로 시험한다)
        util.set_next_no(s, "PU_PO", date(2024, 12, 2), 3)
        assert next_no("PU_PO", date(2024, 12, 2), session=s) == "PUPO202412020003"
        with pytest.raises(ValueError):
            util.set_next_no(s, "PU_PO", date(2024, 12, 2), 2)
        s.rollback()


# ---------------------------------------------------------------- 기준정보 보충

def test_customers_keep_codes_and_add_two(demo_db):
    with demo_db() as s:
        names = {c.cust_cd: c.cust_name for c in s.scalars(select(DaCust).order_by(DaCust.cust_cd))}
        assert [names[f"C{n:05d}"] for n in range(1, 9)] == [
            "청솔에너지(주)", "대성정밀(주)", "한빛강관(주)", "한결비파괴검사(주)", "누리검사기술(주)", "한울산업(주)", "다온비파괴검사(주)", "한빛상사"]
        daon = util.cust_by(s, "C00007")
        assert daon.biz_reg_no.startswith("99999") and code_name(daon.cust_class) == "검사용역"
        assert util.cust_by(s, "C00008").biz_reg_no.startswith("99999")


def test_external_people(demo_db):
    with demo_db() as s:
        gu, jung = util.emp_by_no(s, "X260001"), util.emp_by_no(s, "X260012")
        assert (gu.emp_name, gu.contract_from, gu.contract_to) == ("구태오", date(2026, 3, 1), date(2027, 2, 28))
        assert util.cust_by(s, gu.cust_seq and "C00004").cust_seq == gu.cust_seq
        assert util.dept_by_cd(s, "D720").dept_seq == gu.work_dept_seq == jung.work_dept_seq
        assert (jung.emp_name, jung.cust_seq) == ("정민규", util.cust_by(s, "C00007").cust_seq)
        assert code_name(jung.emp_kind) == "외부사원" and code_name(jung.employ_type) == "소속외근로자"
        assert (util.emp_by_no(s, "X250031").contract_from, util.emp_by_no(s, "X250031").contract_to) == (date(2025, 3, 1), date(2027, 2, 28))
        # 행을 만든 사람은 화면을 연 관리자
        assert s.get(SyUser, gu.created_by).user_id == "admin"


def test_items(demo_db):
    with demo_db() as s:
        tube = util.item_by_no(s, "RM-TB-213T22-3840")
        assert (tube.item_name, tube.spec, tube.material) == ("보일러 튜브", "SA-213 T22 Ø38.1×4.0t×12,000L", "SA-213 T22") and tube.is_lot
        assert util.item_by_no(s, "RM-TB-210A1-3832").spec.startswith("SA-210 Gr.A1")
        for no in ("CM-ER90SB3-24", "CM-ER70S2-24", "CM-E7018-32"):
            assert util.item_by_no(s, no).base_unit_seq == s.scalar(select(DaItem.base_unit_seq).where(DaItem.item_no == "CM-ER70S2-24"))
        a, b = util.item_by_no(s, "PH-HPHDR-A01"), util.item_by_no(s, "PH-HPHDR-B01")
        assert a.spec == b.spec == "SA-335 P91 가공" and a.created_by == util.user_by_no(s, "100009").user_seq
        assert util.item_by_no(s, "PL-SA516G70-P1") and util.item_by_no(s, "SP-PIPE-SUPPORT-01")
        # 기존 시연 품목은 그대로 있다(테스트가 쓴다)
        assert util.item_by_no(s, "TB-SA210A1-508") and util.item_by_no(s, "WR-ER70S2-24")


def test_module_items_and_routings(demo_db):
    with demo_db() as s:
        mods = s.scalars(select(DaItem).where(DaItem.item_no.like(f"{P1}-0_-HP%")).order_by(DaItem.item_no)).all()
        assert len(mods) == 16
        two = {m.item_no: m for m in mods if "-02-" in m.item_no}
        assert two[f"{P1}-02-HPSH"].item_name == "[2호기] 고압 과열기 코일"
        assert two[f"{P1}-02-HPEV"].item_name == "[2호기] 고압 증발기 코일"
        assert two[f"{P1}-02-HPHD"].item_name == "[2호기] 고압 헤더 조립체"
        assert two[f"{P1}-02-HPDR"].item_name == "[2호기] 고압 증기 드럼"
        assert two[f"{P1}-02-HPEV"].drawing_no == "D-HRS260202-HPEV-001" and two[f"{P1}-02-HPDR"].drawing_no is None
        assert code_name(two[f"{P1}-02-HPSH"].proc_type) == "사내제작" and code_name(two[f"{P1}-02-HPSH"].pjt_item_kind) == "재료자원품목"
        assert two[f"{P1}-02-HPSH"].pjt_seq == _p(s, P1).pjt_seq and two[f"{P1}-02-HPSH"].sec_grade == 3
        routing = {r.routing_seq: r for r in s.scalars(select(PdRoutingType))}
        wcs = {w.wc_seq: w.wc_cd for w in s.scalars(select(PdWorkcenter))}

        def flow(tail: str):
            it = util.item_by_no(s, f"{P1}-02-{tail}")
            irs = s.scalars(select(PdItemRouting).where(PdItemRouting.item_seq == it.item_seq)).all()
            steps = s.scalars(select(PdItemProcWc).where(PdItemProcWc.item_seq == it.item_seq).order_by(PdItemProcWc.step_no)).all()
            return [(routing[r.routing_seq].routing_cd, r.is_default) for r in irs], [(x.step_no, wcs[x.wc_seq], x.is_default) for x in steps]

        assert flow("HPSH") == ([("CWELD", True)], [(10, "WC150", True), (20, "WC170", True)])
        assert flow("HPEV") == ([("CWELD", True)], [(10, "WC150", True), (20, "WC170", True)])
        assert flow("HPHD") == ([("HWELD", True)], [(10, "WC150", True)])
        assert flow("HPDR") == ([], [])


# ---------------------------------------------------------------- 프로젝트

def test_p1_head_and_units(demo_db):
    with demo_db() as s:
        p = _p(s, P1)
        assert (p.pjt_name, p.rev, code_name(p.status_cd), p.sec_grade, p.data_origin) == ("청솔복합 2단계 HRSG 제작", "00", "확정", 3, 1)
        assert s.get(PjType, p.type_seq).type_name == "HRSG 제작(납품기준)"
        assert util.cust_by(s, "C00001").cust_seq == p.cust_seq
        assert (p.plan_from, p.plan_to, p.contract_from, p.contract_to) == (date(2026, 2, 2), date(2027, 8, 31), date(2026, 2, 2), date(2027, 11, 30))
        assert (_emp_no(s, p.resp_emp_seq), _emp_no(s, p.pm_emp_seq), util.dept_by_cd(s, "D310").dept_seq) == ("070002", "150012", p.resp_dept_seq)
        assert int(p.pjt_amt) == 4_000_000_000 and p.unit_count == 4 and code_name(p.sales_basis_cd) == "납품기준"
        units = s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq).order_by(PjUnit.unit_order)).all()
        assert [u_.unit_no for u_ in units] == [f"{P1}-0{n}" for n in range(1, 5)]
        assert [u_.unit_name for u_ in units] == [f"청솔복합 2단계 HRSG 제작 {n}호기" for n in range(1, 5)]
        assert [u_.deliv_plan_date for u_ in units] == [date(2026, 11, 15), date(2027, 2, 28), date(2027, 5, 31), date(2027, 8, 31)]
        # 호기 품목의 품번 = 호기번호(납품 품목)
        assert [util.item_by_no(s, u_.unit_no).item_seq for u_ in units] == [u_.item_seq for u_ in units]
        cs = s.scalars(select(PjContractItem).where(PjContractItem.pjt_seq == p.pjt_seq).order_by(PjContractItem.serl)).all()
        assert [int(c.amt) for c in cs] == [1_200_000_000, 1_200_000_000, 800_000_000, 800_000_000]
        ds = s.scalars(select(PjDelivItem).where(PjDelivItem.pjt_seq == p.pjt_seq).order_by(PjDelivItem.serl)).all()
        assert [d_.deliv_plan_date for d_ in ds] == [u_.deliv_plan_date for u_ in units]
        assert [int(d_.amt) for d_ in ds] == [int(c.amt) for c in cs]
        # 확정은 확정권한자(배성훈)가, 입력은 PM(김도윤)이 했다
        assert s.get(SyUser, p.confirmed_by).user_id == "070002" and s.get(SyUser, p.created_by).user_id == "150012"
        assert str(p.confirmed_at) == "2026-02-02 10:00:00"


def test_p1_confirm_queued_if_pms_02(demo_db):
    with demo_db() as s:
        rows = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-02", IfOutbox.if_key == P1)).all()
        assert len(rows) == 1
        body = json.loads(rows[0].payload)
        assert body["pjt_no"] == P1 and body["cust"]["cust_cd"] == "C00001" and body["pm_emp_no"] == "150012"
        assert body["resp_emp_no"] == "070002" and body["resp_dept_cd"] == "D310"
        assert [x["unit_no"] for x in body["units"]] == [f"{P1}-0{n}" for n in range(1, 5)]
        assert [x["deliv_plan_date"] for x in body["units"]] == ["2026-11-15", "2027-02-28", "2027-05-31", "2027-08-31"]
        assert body["sec_grade"] == 3 and rows[0].sec_grade == 3
        assert code_name(rows[0].state) == "성공"


def test_project_permissions(demo_db):
    with demo_db() as s:
        p = _p(s, P1)
        auth = {_emp_no(s, a.emp_seq): a.grant_kind for a in s.scalars(select(PjAuth).where(PjAuth.pjt_seq == p.pjt_seq))}
        assert auth == {"150012": "자동", "070002": "자동", "080003": "수동", "160021": "수동", "200031": "수동", "170031": "수동",
                        "190027": "수동", "210044": "수동", "090014": "수동", "130027": "수동"}
        supers = {_emp_no(s, a.emp_seq) for a in s.scalars(select(PjSuperAuth))}
        assert supers == {"100009", "200031", "090011", "140019", "220018", "120015"}
        confirm = s.scalars(select(SyConfirmAuth).where(SyConfirmAuth.confirm_target == code("1020", "프로젝트", session=s))).all()
        assert [(s.get(SyUser, c.user_seq).user_id, c.can_confirm, c.can_cancel) for c in confirm] == [("070002", True, True)]


def test_p2_progress_project(demo_db):
    with demo_db() as s:
        p = _p(s, "BLR-260701-002")
        t = s.get(PjType, p.type_seq)
        assert (code_name(t.sales_basis_cd), code_name(t.cogs_point_cd)) == ("예산투입진행률", "매월")
        assert (p.pjt_name, code_name(p.status_cd), int(p.pjt_amt)) == ("발전용 보일러 1기 (진행률 매출 유형, 2차)", "확정", 4_000_000_000)
        bills = s.scalars(select(PjBillCond).where(PjBillCond.pjt_seq == p.pjt_seq)).all()
        assert sum(int(b.bill_rate) for b in bills) == 100 and sum(int(b.bill_amt) for b in bills) == 4_000_000_000


def test_dashboard_projects(demo_db):
    with demo_db() as s:
        rows = {p.pjt_no: p for p in s.scalars(select(PjProject).where(PjProject.is_current == True))}  # noqa: E712
        assert set(rows) == {P1, "BLR-260701-002", "HRS-261211-001", "HRS-260901-001", "HRS-250502-001"}
        today = date(2026, 12, 18)
        before, running, ended = rows["HRS-261211-001"], rows["HRS-260901-001"], rows["HRS-250502-001"]
        assert code_name(before.status_cd) == "확정" and before.plan_from > today
        assert code_name(running.status_cd) == "확정" and running.plan_from < today < running.plan_to
        assert code_name(ended.status_cd) == "완료" and ended.done_date == date(2026, 5, 15)
        # 완료처리는 IF-PMS-03을 바로 보냈다(가짜 상대): 계정에 가짜 키가 남지 않는다
        acct = accounts.send_account_for(s, "PMS")
        assert acct is None
        ev = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-03")).all()
        assert [json.loads(e.payload)["state"]["name"] for e in ev] == ["완료"]


# ---------------------------------------------------------------- WBS 수신

def test_wbs_received_from_pms(demo_db):
    with demo_db() as s:
        p = _p(s, P1)
        rows = s.scalars(select(PjWbs).where(PjWbs.pjt_seq == p.pjt_seq)).all()
        assert len(rows) == 113 and {w.baseline_no for w in rows} == {"BL01"}
        by = {w.wbs_order: w for w in rows}
        assert all(w.wbs_key == util.wbs_key(P1, w.wbs_order) for w in rows)
        assert by["4.5"].wbs_name == "[2호기] 고압 모듈" and by["4.5"].task_type == "모듈"
        assert by["4.5.2"].wbs_name == "[2호기] 고압 모듈 조립 (헤더 취부)" and by["4.5.3"].wbs_name == "[2호기] 고압 모듈 용접"
        assert by["4.5.3"].parent_key == by["4.5"].wbs_key and by["4.5"].parent_key == by["4"].wbs_key
        assert (by["4.5.2"].plan_from, by["4.5.2"].plan_to) == (date(2026, 12, 4), date(2026, 12, 17))
        assert by["4.5.3"].plan_from == date(2026, 11, 21) and by["4.5.3"].task_flag == "주요"
        unit2 = s.scalars(select(PjUnit.unit_seq).where(PjUnit.unit_no == f"{P1}-02")).one()
        assert by["4.5.3"].unit_seq == unit2 and by["4.5.3"].unit_no_recv == f"{P1}-02"
        assert by["1"].wbs_name == "착수" and by["1"].parent_key is None and by["6"].wbs_name == "출하·납품"


def test_wbs_bl00_then_bl01_change_plan(demo_db):
    """BL00(2026-02-16)이 먼저 오고 BL01(2026-12-14 Catch-Up)이 덮어쓴다. 바뀐 작업은 2호기 용접·RT와 그 뒤의 수압시험~출하다."""
    with demo_db() as s:
        logs = s.scalars(select(IfLog).where(IfLog.if_no == "IF-PMS-04").order_by(IfLog.log_seq)).all()
        assert [json.loads(x.body)["baseline_no"] for x in logs] == ["BL00", "BL01"]
        assert [str(x.started_at)[:10] for x in logs] == ["2026-02-16", "2026-12-14"]
        assert all(x.erp_result in ("성공", "경고") for x in logs)
        by = {w.wbs_order: w for w in s.scalars(select(PjWbs).where(PjWbs.pjt_seq == _p(s, P1).pjt_seq))}
        assert by["4.5.3"].plan_to == date(2027, 1, 25)       # BL00은 2027-01-15
        assert (by["4.5.4"].plan_from, by["4.5.4"].plan_to) == (date(2027, 1, 31), date(2027, 2, 1))
        assert by["6.3"].plan_from == date(2027, 2, 25)      # [2호기] 출하: BL00은 2027-02-15(한 달 앞당긴 달력의 작업일로 PMS가 다시 계산했다. 원래 01-22 → 02-22)
        ch = json.loads(logs[1].body)["tasks"]
        assert len(ch) == 113
        # BL00 본문과 계획일을 대조하면 바뀐 것은 모듈 4.5와 그 하위 용접·RT, 뒤의 수압시험~출하다
        bl00 = {t["wbs_no"]: t for t in json.loads(logs[0].body)["tasks"]}
        changed = [t["wbs_no"] for t in ch if (t["plan_from"], t["plan_to"]) != (bl00[t["wbs_no"]]["plan_from"], bl00[t["wbs_no"]]["plan_to"])]
        assert changed == ["4.5", "4.5.3", "4.5.4", "5.4", "5.5", "5.6", "6.3", "6.4"]  # 6.4는 한 달 앞당긴 달력의 작업일로 다시 계산되어 같이 바뀐다


# ---------------------------------------------------------------- 실행예산과 결재 문서 A

BUDGET = {"직접재료비": 1_800_000_000, "간접재료비": 100_000_000, "직접노무비": 480_000_000, "간접노무비": 100_000_000,
          "여비교통비": 100_000_000, "운반비": 100_000_000, "검사비": 150_000_000, "기타경비": 100_000_000,
          "외주가공비": 300_000_000, "외주용역비": 50_000_000}


def test_budget_document_a(demo_db):
    with demo_db() as s:
        b = s.scalars(select(PjBudget).where(PjBudget.pjt_seq == _p(s, P1).pjt_seq)).one()
        assert (b.budget_no, b.rev, int(b.total_amt), int(b.contract_amt)) == ("202602090001", 0, 3_280_000_000, 4_000_000_000)
        assert b.is_confirmed and code_name(b.status_cd) == "확정" and code_name(b.appr_status) == "결재완료"
        assert b.appr_doc_id == "GW20260209-000001" and b.appr_round == 1
        assert str(b.write_date) == "2026-02-09" and s.get(SyUser, b.created_by).user_id == "150012"
        names = {a.budget_acct_seq: a.acct_name for a in s.scalars(select(PjBudgetAcct))}
        rows = {names[r.budget_acct_seq]: int(r.req_amt) for r in s.scalars(select(PjBudgetRow).where(PjBudgetRow.budget_seq == b.budget_seq))}
        assert rows == BUDGET and sum(rows.values()) == 3_280_000_000
        # 확정자는 최종 결재자 강태호
        assert s.get(SyUser, b.confirmed_by).user_id == "050001" and str(b.confirmed_at) == "2026-02-12 14:00:04"


def test_budget_approval_history(demo_db):
    with demo_db() as s:
        link = s.scalars(select(SyApprLink).where(SyApprLink.erp_doc_no == "202602090001")).one()
        assert (link.gw_draft_no, link.appr_doc_id, link.appr_doc_no, link.appr_round) == ("EX20260209-0001", "GW20260209-000001", "PBG-2026-0004", 1)
        assert code_name(link.link_status) == "결재완료" and link.confirm_result == "성공"
        assert (link.drafter_emp_no, link.final_approver_emp_no, link.final_actor_emp_no) == ("150012", "050001", "050001")
        ev = s.scalars(select(SyApprLinkEvent).where(SyApprLinkEvent.link_seq == link.link_seq).order_by(SyApprLinkEvent.event_serl)).all()
        assert [(e.event_kind, e.actor_emp_no, str(e.event_at)) for e in ev] == [
            ("상신", "150012", "2026-02-09 10:00:05"), ("승인", "080003", "2026-02-10 09:30:00"), ("협조", "090011", "2026-02-10 16:20:00"),
            ("승인", "070002", "2026-02-11 11:00:00"), ("승인", "050001", "2026-02-12 14:00:00"), ("완료", "050001", "2026-02-12 14:00:00")]
        # 14:01 IF-GW-04 확정성공
        rep = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-04", IfOutbox.if_key == "GW20260209-000001")).all()
        assert len(rep) == 1 and code_name(rep[0].state) == "성공" and str(rep[0].done_at) == "2026-02-12 14:01:01"
        body = json.loads(rep[0].payload)
        assert (body["reply_kind"], body["erp_status"], body["erp_doc_no"], body["confirmer_emp_no"]) == ("확정성공", "결재완료", "202602090001", "050001")
        assert body["result"]["budget_no"] == "202602090001"
        # 연동 기록: IF-GW-02(상신 요청)는 보냄, IF-GW-03은 받음 6건
        recv = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-03", IfLog.if_key.like("GW20260209-000001%"))).all()
        assert len(recv) == 6 and all(x.account_id == "gw-to-erp" for x in recv)
        assert s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-02")).first() is not None


# ---------------------------------------------------------------- 화면으로 보는 값 (시나리오 6절 중 ERP 것)

def test_screen_project_as_kim(demo_login):
    c = demo_login("150012")
    r = c.post("/api/v1/pj/FrmWPJProject/query", json={"cond": {"pjt_no": P1}})
    assert r.status_code == 200, r.text
    j = r.json()
    h = j["head"]
    assert (h["pjt_no"], h["pjt_name"], h["status_cd_nm"], h["cust_nm"], h["rev"]) == (P1, "청솔복합 2단계 HRSG 제작", "확정", "청솔에너지(주)", "00")
    assert h["pm_emp_nm"] == "김도윤" and h["resp_emp_nm"] == "배성훈" and h["is_confirmed"] is True
    units = j["sheets"]["unit"]["rows"]
    assert [(u_["unit_no"], u_["deliv_plan_date"]) for u_ in units] == [
        (f"{P1}-01", "2026-11-15"), (f"{P1}-02", "2027-02-28"), (f"{P1}-03", "2027-05-31"), (f"{P1}-04", "2027-08-31")]
    assert [x["amt"] for x in j["sheets"]["contract"]["rows"]] == ["1200000000", "1200000000", "800000000", "800000000"]
    assert [x["status_cd_nm"] for x in j["sheets"]["history"]["rows"]][-1] == "확정"


def test_screen_budget_and_appr_status_as_kim(demo_login, demo_db):
    c = demo_login("150012")
    with demo_db() as s:
        pjt_seq = _p(s, P1).pjt_seq
        budget_seq = s.scalars(select(PjBudget.budget_seq).where(PjBudget.pjt_seq == pjt_seq)).one()
    r = c.post("/api/v1/pj/FrmWPJBudget/query", json={"cond": {}, "key": {"pjt_seq": pjt_seq}})
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["head"]["budget_no"], j["head"]["appr_status_nm"], j["head"]["is_confirmed"]) == ("202602090001", "결재완료", True)
    assert j["head"]["total_amt"] == 3280000000 and len(j["sheets"]["rows"]["rows"]) == 10
    assert {x["budget_acct_nm"]: x["req_amt"] for x in j["sheets"]["rows"]["rows"]}["외주가공비"] == 300000000
    st = c.get(f"/api/v1/sy/appr/PjtBudget/{budget_seq}/status")
    assert st.status_code == 200, st.text
    sj = st.json()
    assert (sj["head"]["status"], sj["head"]["appr_doc_no"], sj["head"]["round"]) == ("결재완료", "PBG-2026-0004", 1)
    assert [x["status"] for x in sj["steps"]] == ["상신", "승인", "협조", "승인", "승인", "완료"]


def test_screen_permissions_follow_project_rights(demo_login):
    # 프로젝트권한이 있는 사람(정민아)과 슈퍼 권한자(노은정)는 열 수 있다. 권한이 없는 사람(황지민은 재무 슈퍼, 윤가영은 아니다)은 못 연다.
    for who in ("080003", "100009"):
        r = demo_login(who).post("/api/v1/pj/FrmWPJProject/query", json={"cond": {"pjt_no": P1}})
        assert r.status_code == 200 and r.json()["head"]["pjt_no"] == P1, (who, r.text)
    r = demo_login("110008").post("/api/v1/pj/FrmWPJProject/query", json={"cond": {"pjt_no": P1}})
    assert r.status_code == 403


def test_screen_project_list_counts_for_dashboard(demo_login):
    """프로젝트조회(`FrmWPJProjectList`)에서 PM(김도윤)은 자기가 권한을 가진 프로젝트 다섯을 모두 본다."""
    r = demo_login("150012").post("/api/v1/pj/FrmWPJProjectList/query", json={"cond": {}})
    assert r.status_code == 200, r.text
    rows = r.json()["sheets"]["sheet1"]["rows"]
    got = {x["pjt_no"]: x for x in rows}
    assert {P1, "BLR-260701-002", "HRS-261211-001", "HRS-260901-001", "HRS-250502-001"} <= set(got)
