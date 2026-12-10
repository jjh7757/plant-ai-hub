"""06 7.8 배정현황(`assign.assignment_tree`)과 5.3 06-08 견본. 부서 > 사람 > 작업 트리, 배정 밖 공수, 미등록 사번, 미배정 묶음, 겹침, 조직 기준.

4.7절 견본(D = 2027-01-18, P1, 기간 2027-01, 호기 2호기, `진행중 작업만`):

| 부서 / 사람 / 작업 | 기간 | 시작 | 완료율 | 단위 | 실적공수(MH) | 작업 수 |
|---|---|---|---|---|---|---|
| 생산관리팀 (1) | | | | | 0 | 1 |
| └ 오세훈 | | 2027-01-04 | | | 0 | 1 / 지연 1 |
| └ 4.5.2 [2호기] 고압 모듈 조립 (헤더 취부) | 14 | 2027-01-04 | 0% | 100 | 0 | |
| 용접팀 (4) | | | | | 236 잠정 | 1 |
| └ 박서준 | | 2026-12-21 | | | 88 잠정 | 1 |
| └ 4.5.3 [2호기] 고압 모듈 용접 | 67 | 2026-12-21 | 40% | 100 | 88 잠정 | |
| 같은 팀 작업자 3명(각자 `배정 밖 공수` 한 줄) | | | | | 148 잠정 (= 50 + 50 + 48) | 0 |
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj.models import WbTask
from pms.modules.rp import assign
from pms.modules.rp import services as rp
from pms.modules.rp.models import EMPTY_TASK_KEY, RsLabor
from pms.modules.sy.models import SyUserHist, SyUser

from tests.pj.pjkit import assign as assign_task, mk, root
from tests.pj.screenkit import join, mkproj

from .rpkit import NOW

JAN = (date(2027, 1, 1), date(2027, 1, 31))


def add_labor(s, pjt, day, emp, mh, *, user=None, task=None, unit=None, dept=None, confirmed=False, key=None):
    s.add(RsLabor(pjt_seq=pjt, work_date=day, emp_no=emp, user_seq=user, task_key=(task.task_key if task else (key or EMPTY_TASK_KEY)),
                  task_seq=task.task_seq if task else None, erp_unit_no=None, unit_seq=unit, dept_cd="", dept_seq=dept, src_cd=code("6011", "MES 노무실적", session=s),
                  mh=Decimal(str(mh)), is_confirmed=confirmed, confirmed_at=NOW if confirmed else None, sent_at=NOW, received_at=NOW))
    s.flush()


@pytest.fixture()
def world(db, make_user, make_dept):
    from pms.modules.mf.models import MfUnit

    mgmt, weld = make_dept("ASMGT", "생산관리팀"), make_dept("ASWELD", "용접팀")
    u = dict(pm=make_user("aspm", ["PM"]), oh=make_user("as_oh", ["GENERAL"], dept_seq=mgmt, name="오세훈"),
             park=make_user("as_park", ["GENERAL"], dept_seq=weld, name="박서준"), w0=make_user("as_w0", ["GENERAL"], dept_seq=weld, name="작업자가"),
             w1=make_user("as_w1", ["GENERAL"], dept_seq=weld, name="작업자나"), w2=make_user("as_w2", ["GENERAL"], dept_seq=weld, name="작업자다"),
             mgmt=mgmt, weld=weld)
    with db() as s:
        p = mkproj(s, "ASGN-001", pm=u["pm"], name="청솔복합 2단계 HRSG 제작", with_root=False)
        r = root(s, p.pjt_seq, p.pjt_name)
        unit2 = MfUnit(pjt_seq=p.pjt_seq, erp_unit_no="ASGN-001-02", unit_name="2호기", sec_grade=code("1008", "사내", session=s), data_origin=code("1009", "자사", session=s))
        s.add(unit2)
        s.flush()
        asm = mk(s, p.pjt_seq, "[2호기] 고압 모듈 조립 (헤더 취부)", r, frm=date(2027, 1, 4), to=date(2027, 1, 17), unit_seq=unit2.unit_seq, wbs_no="4.5.2",
                 status_cd=code("3010", "지연", session=s), disp_id=2)
        wld = mk(s, p.pjt_seq, "[2호기] 고압 모듈 용접", r, frm=date(2026, 12, 21), to=date(2027, 2, 25), unit_seq=unit2.unit_seq, wbs_no="4.5.3", rate=40,
                 act=(date(2026, 12, 21), None), status_cd=code("3010", "진행중", session=s), disp_id=3, fc_to=date(2027, 3, 5))
        done = mk(s, p.pjt_seq, "[2호기] 가공품 검수", r, frm=date(2026, 12, 1), to=date(2027, 1, 10), unit_seq=unit2.unit_seq, wbs_no="4.5.1", rate=100,
                  status_cd=code("3010", "완료", session=s), disp_id=1)
        join(s, p, u["oh"], "팀원")
        for t, who in ((asm, u["oh"]), (wld, u["park"]), (done, u["park"])):
            assign_task(s, t, who, 100)
        # 4.7절 실적공수: 박서준 88(작업 4.5.3, 잠정), 나머지 148 = 50 + 50 + 48(작업 키 없음, 잠정)
        add_labor(s, p.pjt_seq, date(2027, 1, 12), "as_park", 88, user=u["park"], task=wld, unit=unit2.unit_seq, dept=weld)
        for who, emp, mh in ((u["w0"], "as_w0", 50), (u["w1"], "as_w1", 50), (u["w2"], "as_w2", 48)):
            add_labor(s, p.pjt_seq, date(2027, 1, 12), emp, mh, user=who, unit=unit2.unit_seq, dept=weld)
        u.update(pjt=p.pjt_seq, asm=asm.task_seq, wld=wld.task_seq, done=done.task_seq, unit2=unit2.unit_seq, root=r.task_seq)
    return u


def tree(db, uid, **kw):
    args = dict(pjt_seqs=None, date_from=JAN[0], date_to=JAN[1])
    args.update(kw)
    with db() as s:
        return assign.assignment_tree(s, viewer_user_seq=uid, **args)


def kinds(res):
    return [(r["level"], r["kind"], r["name"]) for r in res["rows"]]


def test_7_8_and_5_3_reproduces_the_06_08_sample(db, world):
    """# 06 7.8·5.3·4.7: 06-08 견본. 부서 > 사람 > 작업, 부서·사람의 실적공수 합과 작업 수(진행 중 / 지연), 작업 행의 기간·시작·완료율·단위·실적공수, 같은 팀 작업자의 `배정 밖 공수`."""
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], unit_seq=world["unit2"], only_open=True, with_unassigned=True)
    by_id = {r["row_id"]: r for r in res["rows"]}
    names = [(r["level"], r["kind"], r["name"]) for r in res["rows"]]
    assert names == [
        (0, "dept", "생산관리팀 (1명)"), (1, "person", "오세훈"), (2, "task", "4.5.2 [2호기] 고압 모듈 조립 (헤더 취부)"),
        (0, "dept", "용접팀 (4명)"), (1, "person", "박서준"), (2, "task", "4.5.3 [2호기] 고압 모듈 용접"),
        (1, "person", "작업자가"), (2, "outside", "배정 밖 공수"), (1, "person", "작업자나"), (2, "outside", "배정 밖 공수"),
        (1, "person", "작업자다"), (2, "outside", "배정 밖 공수")]
    dm, dw = by_id[f"D:{world['mgmt']}"], by_id[f"D:{world['weld']}"]
    assert (dm["mh"], dm["task_cnt"], dm["delay_cnt"], dm["mh_prov"]) == (0.0, 1, 1, False)
    assert (dw["mh"], dw["task_cnt"], dw["delay_cnt"], dw["mh_prov"]) == (236.0, 1, 0, True)  # 88 + 50 + 50 + 48, 잠정
    oh = by_id[f"U:{world['mgmt']}:{world['oh']}"]
    assert (oh["plan_from"], oh["mh"], oh["task_cnt"], oh["delay_cnt"]) == (date(2027, 1, 4), 0.0, 1, 1)
    park = by_id[f"U:{world['weld']}:{world['park']}"]
    assert (park["plan_from"], park["mh"], park["mh_prov"], park["task_cnt"], park["delay_cnt"]) == (date(2026, 12, 21), 88.0, True, 1, 0)
    t1 = by_id[f"T:{world['mgmt']}:{world['oh']}:{world['asm']}"]
    assert (t1["plan_days"], t1["plan_from"], t1["done_rate"], t1["unit_pct"], t1["mh"], t1["status"]) == (14, date(2027, 1, 4), 0.0, 100, 0.0, "지연")
    t2 = by_id[f"T:{world['weld']}:{world['park']}:{world['wld']}"]
    assert (t2["plan_days"], t2["plan_from"], t2["done_rate"], t2["unit_pct"], t2["mh"], t2["mh_prov"]) == (67, date(2026, 12, 21), 40.0, 100, 88.0, True)
    assert (t2["bar"]["fc_to"], t2["bar"]["act_from"], t2["bar"]["to"]) == ("2027-03-05", "2026-12-21", "2027-02-25")  # 예상완료가 계획완료보다 늦다 → 끝에 빗금
    outs = [r for r in res["rows"] if r["kind"] == "outside"]
    assert sorted(r["mh"] for r in outs) == [48.0, 50.0, 50.0] and all(r["mh_prov"] for r in outs) and sum(r["mh"] for r in outs) == 148.0
    assert res["mh_total"] == 236.0 and res["has_provisional"] is True and res["person_cnt"] == 5
    assert {r["pjt_seq"] for r in res["rows"] if r["kind"] == "task"} == {world["pjt"]}


def test_7_8_open_only_toggle_shows_done_tasks_without_counting_them(db, world):
    """# 06 7.8: 완료된 작업은 `진행중 작업만`을 끄면 보인다(작업 수에는 들지 않는다). 켜면 안 보인다."""
    on = tree(db, world["pm"], pjt_seqs=[world["pjt"]], only_open=True)
    off = tree(db, world["pm"], pjt_seqs=[world["pjt"]], only_open=False)
    assert "4.5.1 [2호기] 가공품 검수" not in [n for _, _, n in kinds(on)]
    assert "4.5.1 [2호기] 가공품 검수" in [n for _, _, n in kinds(off)]
    park = next(r for r in off["rows"] if r["kind"] == "person" and r["user_seq"] == world["park"])
    assert park["task_cnt"] == 1  # 완료된 작업은 센 대상이 아니다
    done_row = next(r for r in off["rows"] if r.get("task_seq") == world["done"])
    assert done_row["status"] == "완료" and done_row["done_rate"] == 100.0


def test_7_8_period_filters_tasks_that_overlap_and_labor_inside(db, world):
    """# 06 7.8·5.3: 기간과 계획 기간이 겹치는 작업만, 실적공수는 기간 안의 것만. 2027-02의 4.5.3만 걸리고 1월 공수는 없다."""
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], date_from=date(2027, 2, 1), date_to=date(2027, 2, 28))
    assert [n for _, k, n in kinds(res) if k == "task"] == ["4.5.3 [2호기] 고압 모듈 용접"]  # 4.5.2(~1/17)는 기간 밖
    assert res["mh_total"] == 0.0 and res["person_cnt"] == 1


def test_7_8_unit_filter_applies_to_tasks_and_labor(db, world):
    """# 06 5.3 호기 조건: 그 호기의 작업과 공수만. 1호기로 보면 아무것도 없다."""
    with db() as s:
        from pms.modules.mf.models import MfUnit

        u1 = MfUnit(pjt_seq=world["pjt"], erp_unit_no="ASGN-001-01", unit_name="1호기", sec_grade=code("1008", "사내", session=s), data_origin=code("1009", "자사", session=s))
        s.add(u1)
        s.flush()
        u1_seq = u1.unit_seq
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], unit_seq=u1_seq)
    assert res["rows"] == [] and res["mh_total"] == 0.0


def test_5_3_outside_labor_on_a_task_the_person_is_not_assigned_to(db, world):
    """# 06 5.3: 배정되지 않은 작업에 쓴 공수(작업 키가 PMS 작업인데 그 사람의 배정이 아니다)도 그 사람 아래 `배정 밖 공수` 한 줄이다. 배정된 작업이지만 필터로 안 보이는 작업의 공수는 사람 합계에만 든다."""
    with db() as s:
        add_labor(s, world["pjt"], date(2027, 1, 13), "as_oh", 5, user=world["oh"], task=s.get(WbTask, world["wld"]))  # 오세훈은 4.5.3에 배정되지 않았다
        add_labor(s, world["pjt"], date(2027, 1, 13), "as_park", 3, user=world["park"], task=s.get(WbTask, world["done"]))  # 박서준의 완료 작업(안 보임)
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], only_open=True)
    oh_out = next(r for r in res["rows"] if r["kind"] == "outside" and r["user_seq"] == world["oh"])
    assert oh_out["mh"] == 5.0
    park = next(r for r in res["rows"] if r["kind"] == "person" and r["user_seq"] == world["park"])
    assert park["mh"] == 91.0 and not any(r["kind"] == "outside" and r["user_seq"] == world["park"] for r in res["rows"])  # 88 + 3(완료 작업, 합계에만)


def test_5_3_unregistered_emp_group_at_the_bottom_and_totals_tie_out(db, world):
    """# 06 5.3: 사번을 PMS에서 못 찾은 공수는 맨 아래 `미등록 사번` 묶음이다. 부서 행의 합 + 미등록 사번 = 기간 안 `rs_labor` 합(프로젝트 합계와 맞춘다). 부서·이름 조건이 걸리면 뺀다."""
    with db() as s:
        add_labor(s, world["pjt"], date(2027, 1, 14), "ghost1", 7, confirmed=True)
        add_labor(s, world["pjt"], date(2027, 1, 15), "ghost2", 3)
        add_labor(s, world["pjt"], date(2027, 1, 20), "ghost1", 0)  # 취소는 세지 않는다
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], with_unassigned=True)
    tail = [(r["kind"], r["name"], r["mh"]) for r in res["rows"][-3:]]
    assert tail == [("unreg", "미등록 사번", 10.0), ("unreg_emp", "ghost1", 7.0), ("unreg_emp", "ghost2", 3.0)]
    depts = sum(r["mh"] for r in res["rows"] if r["kind"] == "dept")
    with db() as s:
        total = rp.rs_pjt_mh(s, pjt_seq=world["pjt"], base_date=date(2027, 2, 1))["mh_total"]
    assert depts + 10.0 == res["mh_total"] == total == 246.0
    assert not any(r["kind"] == "unreg" for r in tree(db, world["pm"], pjt_seqs=[world["pjt"]], name="박")["rows"])
    assert not any(r["kind"] == "unreg" for r in tree(db, world["pm"], pjt_seqs=[world["pjt"]], dept_seq=world["weld"])["rows"])


def test_5_3_unassigned_tasks_are_grouped_last_in_06_08_only(db, world):
    """# 06 5.3: 담당자가 없는 작업은 맨 아래 `미배정` 묶음에 모은다(06-08). 사람이 기준인 06-10(`with_unassigned` 끔)과 부서·이름 조건이 있을 때는 없다."""
    with db() as s:
        r = s.get(WbTask, world["root"])
        mk(s, world["pjt"], "[2호기] 도장", r, frm=date(2027, 1, 20), to=date(2027, 1, 30), wbs_no="4.6.1", disp_id=9)
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], with_unassigned=True)
    last = [(r["level"], r["kind"], r["name"]) for r in res["rows"][-2:]]
    assert last == [(0, "unassigned", "미배정 (1건)"), (1, "unassigned_task", "4.6.1 [2호기] 도장")]
    assert not any(r["kind"] == "unassigned" for r in tree(db, world["pm"], pjt_seqs=[world["pjt"]])["rows"])
    assert not any(r["kind"] == "unassigned" for r in tree(db, world["pm"], pjt_seqs=[world["pjt"]], with_unassigned=True, name="오")["rows"])


def test_7_8_overlap_marks_days_with_two_or_more_open_tasks(db, world):
    """# 06 7.8 겹침: 그 날에 걸린 완료 전 작업이 둘 이상인 날(단위를 더하지 않는 단순 겹침)을 사람 행에 구간으로 준다. 실적공수가 있는 날은 `mh_days`."""
    with db() as s:
        r = s.get(WbTask, world["root"])
        extra = mk(s, world["pjt"], "추가 작업", r, frm=date(2027, 1, 10), to=date(2027, 1, 20), wbs_no="9.9", disp_id=10)
        assign_task(s, extra, world["oh"], 50, main=True)  # 오세훈: 4.5.2(1/4~1/17)와 추가 작업(1/10~1/20)
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]])
    oh = next(r for r in res["rows"] if r["kind"] == "person" and r["user_seq"] == world["oh"])
    assert oh["overlaps"] == [["2027-01-10", "2027-01-17"]] and oh["task_cnt"] == 2
    assert sorted(oh["bars"]) == [["2027-01-04", "2027-01-17"], ["2027-01-10", "2027-01-20"]]
    park = next(r for r in res["rows"] if r["kind"] == "person" and r["user_seq"] == world["park"])
    assert park["overlaps"] == [] and park["mh_days"] == ["2027-01-12"]  # 4.5.3 하나뿐(완료 작업은 겹침에서 뺀다)
    assert assign.overlap_ranges([(date(2027, 1, 1), date(2027, 1, 5)), (date(2027, 1, 4), date(2027, 1, 8)), (date(2027, 1, 7), date(2027, 1, 9))],
                                 date(2027, 1, 1), date(2027, 1, 31)) == [["2027-01-04", "2027-01-05"], ["2027-01-07", "2027-01-08"]]


def test_5_3_one_task_with_several_assignees_makes_a_row_per_person(db, world):
    """# 06 5.3: 한 작업에 여러 사람이 배정되면 사람마다 한 줄씩 나온다."""
    with db() as s:
        assign_task(s, s.get(WbTask, world["asm"]), world["park"], 30, main=False)
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]])
    rows = [r for r in res["rows"] if r["kind"] == "task" and r["task_seq"] == world["asm"]]
    assert sorted((r["user_seq"], r["unit_pct"]) for r in rows) == sorted([(world["oh"], 100), (world["park"], 30)])


def test_5_3_dept_and_name_filters_and_dept_tree(db, world, make_dept):
    """# 06 5.3 조건: 부서(하위 포함)·이름 일부로 사람을 거른다. 하위 부서 사람도 든다."""
    from pms.modules.sy.models import SyDept

    sub = make_dept("ASSUB", "용접 1파트")
    with db() as s:
        s.get(SyDept, sub).up_dept_seq = world["weld"]
        u = s.get(SyUser, world["w2"])
        u.dept_seq = sub
        for h in s.scalars(select(SyUserHist).where(SyUserHist.user_seq == world["w2"])):
            h.dept_seq = sub
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]], dept_seq=world["weld"])
    people = {r["user_seq"] for r in res["rows"] if r["kind"] == "person"}
    assert people == {world["park"], world["w0"], world["w1"], world["w2"]}
    assert [n for _, k, n in kinds(res) if k == "dept"] == ["용접팀 (3명)", "용접 1파트 (1명)"] or [n for _, k, n in kinds(res) if k == "dept"] == ["용접 1파트 (1명)", "용접팀 (3명)"]
    named = tree(db, world["pm"], pjt_seqs=[world["pjt"]], name="서준")
    assert [r["user_seq"] for r in named["rows"] if r["kind"] == "person"] == [world["park"]]


def test_5_0_org_basis_then_uses_dept_at_period_start_current_uses_today(db, world):
    """# 06 5.3·5.0: 사람의 부서는 `현재 조직`이면 지금 부서, `당시 조직`이면 기간 시작일의 부서(01 `dept_of`). 2027-01-01에 용접팀 → 생산관리팀으로 옮긴 박서준을 2026-12로 보면 당시는 용접팀, 현재는 생산관리팀."""
    with db() as s:
        u = s.get(SyUser, world["park"])
        u.dept_seq = world["mgmt"]
        h = s.scalars(select(SyUserHist).where(SyUserHist.user_seq == world["park"])).one()
        h.valid_to = date(2026, 12, 31)
        s.add(SyUserHist(user_seq=world["park"], valid_from=date(2027, 1, 1), valid_to=date(9999, 12, 31), dept_seq=world["mgmt"], emp_status_cd=h.emp_status_cd,
                         emp_type_cd=h.emp_type_cd, cause="동기화"))
        add_labor(s, world["pjt"], date(2026, 12, 20), "as_park", 40, user=world["park"], task=s.get(WbTask, world["wld"]), confirmed=True)
    kw = dict(pjt_seqs=[world["pjt"]], date_from=date(2026, 12, 1), date_to=date(2026, 12, 31))
    then, now = tree(db, world["pm"], org_basis="당시 조직", **kw), tree(db, world["pm"], org_basis="현재 조직", **kw)
    park_then = next(r for r in then["rows"] if r["kind"] == "person" and r["user_seq"] == world["park"])
    park_now = next(r for r in now["rows"] if r["kind"] == "person" and r["user_seq"] == world["park"])
    assert park_then["dept_seq"] == world["weld"] and park_now["dept_seq"] == world["mgmt"]
    assert then["org_basis"] == "당시" and now["org_basis"] == "현재"
    with pytest.raises(Exception):
        tree(db, world["pm"], org_basis="내일 조직", **kw)


def test_7_12_assignment_tree_only_covers_visible_projects(db, world, make_user):
    """# 06 5.0·7.12: 보이는 프로젝트(01 `visible_projects`)의 배정만 나온다. 팀 구성원이 아닌 일반 사용자(참여 프로젝트 범위)가 부르면 이 프로젝트는 비어 있다. 전체(프로젝트 미지정)에서도 같다."""
    stranger = make_user("as_stranger", ["GENERAL"])
    assert tree(db, stranger, pjt_seqs=[world["pjt"]])["rows"] == [] and tree(db, stranger)["pjt_seqs"] == []
    assert tree(db, world["oh"])["pjt_seqs"] == [world["pjt"]]  # 팀 구성원은 본다
    assert tree(db, world["oh"])["rows"] != []


def test_5_3_person_badge_for_retired_or_on_leave(db, world):
    """# 06 5.3: 퇴직·휴직이면 사람 행에 배지."""
    with db() as s:
        s.get(SyUser, world["oh"]).emp_status_cd = code("1001", "휴직", session=s)
    res = tree(db, world["pm"], pjt_seqs=[world["pjt"]])
    badges = {r["user_seq"]: r["badge"] for r in res["rows"] if r["kind"] == "person"}
    assert badges[world["oh"]] == "휴직" and badges[world["park"]] is None


def test_5_3_default_period_is_this_month_and_plan_mh_stays_with_02(db, world):
    """# 06 5.3 기간 기본값(이번 달 1일 ~ 말일), 7.8 계획공수는 02 `plan_mh`를 그대로 쓴다(이 문서에서 다시 계산하지 않는다)."""
    assert assign.default_period(date(2027, 2, 14)) == (date(2027, 2, 1), date(2027, 2, 28))
    with clock.freeze(datetime(2027, 1, 18, 9, 0)):
        with db() as s:
            res = assign.assignment_tree(s, viewer_user_seq=world["pm"], pjt_seqs=[world["pjt"]])
    assert (res["date_from"], res["date_to"]) == (date(2027, 1, 1), date(2027, 1, 31)) and res["mh_total"] == 236.0
    assert not hasattr(assign, "plan_mh")
