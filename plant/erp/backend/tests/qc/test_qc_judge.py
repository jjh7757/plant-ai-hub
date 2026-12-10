"""ERP 04 7.6절 공정검사 최종 판정, 7.7절 생산입고·최종검사 합격의 차단 조건, 6.5절 검사의뢰 취소."""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, NotFound

from erp.modules.qc import services
from erp.modules.qc.models import QcInspReq, QcNcr, QcProcInsp

from .qckit import add_insp, add_ncr, make_plan, make_producible_item, make_workorders, proj_wos, require_all, sysc

P70_ITEMS = ("RT", "UT", "MT", "PT")


@pytest.fixture()
def env(admin, db):
    require_all(db, "P70")  # 필수 항목이 여럿인 공정의 판정 규칙을 본다(기준 seed는 RT만 필수)
    return proj_wos(admin, db, "TJ")


def judge(db, env, proc_cd):
    with db() as s:
        return services.proc_insp_final_judge(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"][proc_cd])


def test_final_judge_incomplete_pass_fail(admin, db, env):  # 7.6 필수 항목 모두 합격 = 합격, 하나라도 불합격 = 불합격, 결과가 없는 항목 = 미완료
    assert judge(db, env, "P50") == "미완료"  # VT 결과 없음
    add_insp(db, env, "P50", "VT", "합격", no="QI-J-001")
    assert judge(db, env, "P50") == "합격"
    for i, cd in enumerate(P70_ITEMS[:3]):
        add_insp(db, env, "P70", cd, "합격", no=f"QI-J-10{i}")
    assert judge(db, env, "P70") == "미완료"  # PT가 없다
    add_insp(db, env, "P70", "PT", "합격", no="QI-J-109")
    assert judge(db, env, "P70") == "합격"
    add_insp(db, env, "P70", "UT", "불합격", no="QI-J-110", rev="R1")  # 보수차수가 큰 쪽이 최근 결과
    assert judge(db, env, "P70") == "불합격"
    add_insp(db, env, "P70", "UT", "합격", no="QI-J-111", rev="R2")
    assert judge(db, env, "P70") == "합격"


def test_final_judge_latest_by_repair_rev_then_date(admin, db, env):  # 7.6 가장 최근 결과: 보수차수가 가장 큰 것, 같으면 검사일이 늦은 것
    add_insp(db, env, "P50", "VT", "불합격", no="QI-J-201", rev="R0", d=date(2027, 1, 5))
    assert judge(db, env, "P50") == "불합격"
    add_insp(db, env, "P50", "VT", "합격", no="QI-J-202", rev="R0", d=date(2027, 1, 9))  # 같은 보수차수, 검사일이 늦다
    assert judge(db, env, "P50") == "합격"
    add_insp(db, env, "P50", "VT", "불합격", no="QI-J-203", rev="R1", d=date(2027, 1, 6))  # 보수차수가 크면 검사일이 앞서도 최근이다
    assert judge(db, env, "P50") == "불합격"


def test_final_judge_pending_item_judge_is_incomplete(admin, db, env):  # 7.6 보류는 끝나지 않은 것 = 미완료
    add_insp(db, env, "P50", "VT", "보류", no="QI-J-301")
    assert judge(db, env, "P50") == "미완료"


def test_final_judge_needs_every_party_of_an_item(admin, db, env):  # 7.6 검사주체가 둘 이상이면 주체별 최근 결과가 모두 합격이어야 한다
    from erp.modules.qc.models import QcInspItem, QcProcInspItem

    with sysc(), db() as s:
        vt = s.scalars(select(QcInspItem).where(QcInspItem.insp_item_cd == "VT")).one()
        s.add(QcProcInspItem(proc_seq=env["proc"]["P50"], insp_item_seq=vt.insp_item_seq, insp_party=code("6032", "공인검사원", session=s),
                             witness_kind=code("6033", "H", session=s), is_required=True))
    add_insp(db, env, "P50", "VT", "합격", no="QI-J-401", party="자체")
    assert judge(db, env, "P50") == "미완료"  # 공인검사원 결과가 없다
    add_insp(db, env, "P50", "VT", "합격", no="QI-J-402", party="공인검사원")
    assert judge(db, env, "P50") == "합격"
    add_insp(db, env, "P50", "VT", "불합격", no="QI-J-403", party="공인검사원", rev="R1")
    assert judge(db, env, "P50") == "불합격"


def test_open_ncr_makes_proc_fail_even_when_results_pass(admin, db, env):  # 7.6 미결 부적합(작업지시가 그 공정의 것)이 있으면 합격이 아니고 불합격이다
    add_insp(db, env, "P50", "VT", "합격", no="QI-J-501")
    n = add_ncr(db, env, "NCR-J-501", proc_cd="P50", status="처리중")
    assert judge(db, env, "P50") == "불합격"
    with sysc(), db() as s:
        s.get(QcNcr, n).status = code("6036", "종결", session=s)
    assert judge(db, env, "P50") == "합격"  # 종결되면 풀린다


def test_found_inspection_of_other_proc_counts(admin, db, env):  # 7.6 발견 검사번호가 그 공정의 검사인 미결 부적합도 센다(결함을 만든 작업지시는 P50)
    for i, cd in enumerate(P70_ITEMS):
        add_insp(db, env, "P70", cd, "합격", no=f"QI-J-60{i}")
    assert judge(db, env, "P70") == "합격"
    add_ncr(db, env, "NCR-J-601", proc_cd="P50", status="발행", found="QI-J-600")  # P70의 검사에서 발견, 작업지시는 P50
    assert judge(db, env, "P70") == "불합격"
    assert judge(db, env, "P50") == "불합격"  # 작업지시가 P50이라 P50도 불합격


def test_final_judge_not_found(admin, db, env):  # 계획·공정이 없으면 404
    with db() as s:
        with pytest.raises(NotFound):
            services.proc_insp_final_judge(s, plan_seq=999999, proc_seq=env["proc"]["P50"])
        with pytest.raises(NotFound):
            services.proc_insp_final_judge(s, plan_seq=env["plan"]["plan_seq"], proc_seq=999999)


def test_blockers_standard_item_never_blocked(admin, db):  # 7.7 표준품은 1, 2를 보지 않는다
    item = make_producible_item(db, "TJ-STD")
    plan = make_plan(admin, db, item, "3")
    wos = make_workorders(admin, db, plan)
    with db() as s:
        b = services.open_ncr_blockers(s, wo_seq=wos[-1]["wo_seq"])
        assert (b.blocked, b.reasons, b.proc_judges, b.open_ncr_cnt) == (False, [], {}, 0)


def test_blockers_by_proc_judge_and_open_ncr(admin, db, env):  # 7.7 ① 공정검사 최종판정이 합격이 아님 ② 미결 부적합
    last = env["wo"]["P70"]["wo_seq"]
    with db() as s:
        b = services.open_ncr_blockers(s, wo_seq=last)
        assert b.blocked and b.open_ncr_cnt == 0 and b.proc_judges == {env["proc"]["P50"]: "미완료", env["proc"]["P70"]: "미완료"}
        assert len(b.reasons) == 2 and "P50" in b.reasons[0]
    add_insp(db, env, "P50", "VT", "합격", no="QI-B-001")
    for i, cd in enumerate(P70_ITEMS):
        add_insp(db, env, "P70", cd, "합격", no=f"QI-B-10{i}")
    with db() as s:
        b = services.open_ncr_blockers(s, wo_seq=last)
        assert (b.blocked, b.reasons, b.open_ncr_cnt) == (False, [], 0)
        assert b.proc_judges == {env["proc"]["P50"]: "합격", env["proc"]["P70"]: "합격"}
    add_ncr(db, env, "NCR-B-001", proc_cd="P50", status="재검사대기")
    with db() as s:
        b = services.open_ncr_blockers(s, wo_seq=last)
        assert b.blocked and b.open_ncr_cnt == 1 and any("NCR-B-001" in r for r in b.reasons)


def test_blockers_unknown_work_order(db):  # 404
    with db() as s:
        with pytest.raises(NotFound):
            services.open_ncr_blockers(s, wo_seq=999999)


def test_proc_insp_summary_counts(admin, db, env):  # 5.5.4 위 시트: 필수검사항목수·합격항목수·최근검사일
    add_insp(db, env, "P70", "RT", "합격", no="QI-S-001", d=date(2027, 1, 7))
    add_insp(db, env, "P70", "UT", "불합격", no="QI-S-002", d=date(2027, 1, 8))
    with db() as s:
        sm = services.proc_insp_summary(s, plan_seq=env["plan"]["plan_seq"], proc_seq=env["proc"]["P70"])
    assert sm == {"judge": "불합격", "required": 4, "passed": 1, "last_date": date(2027, 1, 8)}


# ---------------------------------------------------------------- 검사의뢰 취소 (6.5절)

def _req(db, **kw):
    from tests.lg.ledgerhelp import new_item

    with sysc(), db() as s:
        item = new_item(s, "TJ-REQ")
        seq = services.create_insp_req(s, insp_kind="최종검사", src_kind="PDRES", src_seq=kw.pop("src_seq", 770001), item_seq=item.item_seq,
                                       req_qty=Decimal(3), req_date=date(2027, 1, 5), biz_unit_seq=1)
        return seq


def test_cancel_insp_req_deletes_unstarted(db):  # 6.5 시작되지 않은 의뢰는 지우고 참
    seq = _req(db)
    with sysc(), db() as s:
        assert services.cancel_insp_req(s, src_kind="PDRES", src_seq=770001) is True
        assert s.get(QcInspReq, seq) is None
        assert services.cancel_insp_req(s, src_kind="PDRES", src_seq=770001) is False  # 의뢰가 없으면 거짓


def test_cancel_insp_req_refuses_started(db):  # 6.5 검사가 시작됐으면 Conflict
    seq = _req(db, src_seq=770002)
    with sysc(), db() as s:
        r = s.get(QcInspReq, seq)
        r.insp_qty = Decimal(1)
        r.insp_status = code("6030", "합격", session=s)
    with sysc(), db() as s:
        with pytest.raises(Conflict):
            services.cancel_insp_req(s, src_kind="PDRES", src_seq=770002)
        assert s.get(QcInspReq, seq) is not None


def test_cancel_insp_req_with_serl_for_delivery(db):  # PUDELV는 src_serl로 찾는다
    from tests.lg.ledgerhelp import new_item

    with sysc(), db() as s:
        item = new_item(s, "TJ-REQ2")
        a = services.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=770100, src_serl=1, item_seq=item.item_seq,
                                     req_qty=Decimal(1), req_date=date(2027, 1, 5), biz_unit_seq=1)
        b = services.create_insp_req(s, insp_kind="수입검사", src_kind="PUDELV", src_seq=770100, src_serl=2, item_seq=item.item_seq,
                                     req_qty=Decimal(1), req_date=date(2027, 1, 5), biz_unit_seq=1)
        assert services.cancel_insp_req(s, src_kind="PUDELV", src_seq=770100, src_serl=2) is True
        assert s.get(QcInspReq, b) is None and s.get(QcInspReq, a) is not None
        s.rollback()
