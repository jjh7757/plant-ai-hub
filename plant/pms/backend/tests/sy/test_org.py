"""조직 계산 (01 7.3·7.7절, 9.5절 `dept_rollup`·`users_in_dept`): 부서 이력 조회, 후속 부서, 순환 방지, 통합 예시."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock

from pms.modules.sy import services as sv
from pms.modules.sy.models import SyDept, SyDeptHist, SyUser, SyUserHist
from pms.modules.sy.org import (
    DeptNode, dept_current, dept_name_at, dept_path_at, dept_rollup, dept_tree, path_text, users_in_dept, would_cycle,
)

from .test_org_sync import bu, dept, emp, sync

OPEN = date(9999, 12, 31)


def seq(s, cd):
    return s.scalars(select(SyDept.dept_seq).where(SyDept.dept_cd == cd)).one()


def names(path):
    return [n.dept_name for n in path]


def _build(db):
    """2026-12-10에 `TO6 생산본부 > TO63 용접팀`, `TO64 제관팀`을 만든다."""
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        sync(db, biz_units=[bu("TB1")], depts=[dept("TO6", "생산본부"), dept("TO63", "용접팀", up="TO6"), dept("TO64", "제관팀", up="TO6")])


# ---------------------------------------------------------------- dept_name_at / dept_path_at (7.7절)

def test_7_7_dept_name_at_reads_the_history_of_that_day(db):
    _build(db)
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, depts=[dept("TO63", "용접기술팀", up="TO6")])
    with db() as s:
        d = seq(s, "TO63")
        assert dept_name_at(s, d, date(2026, 12, 31)) == "용접팀" and dept_name_at(s, d, date(2027, 1, 4)) == "용접팀"
        assert dept_name_at(s, d, date(2027, 1, 5)) == "용접기술팀" and dept_name_at(s, d, date(2030, 1, 1)) == "용접기술팀"
        assert dept_name_at(s, d, date(1999, 1, 1)) == "용접팀"  # 첫 이력보다 이른 날은 가장 이른 이력
        assert dept_name_at(s, 999999, date(2027, 1, 1)) is None


def test_7_7_dept_without_history_falls_back_to_current_name(db, make_dept):
    d = make_dept("TO9", "이력 없는 부서")
    with db() as s:
        assert dept_name_at(s, d, date(2027, 1, 1)) == "이력 없는 부서"
        assert dept_path_at(s, d, date(2027, 1, 1)) == [DeptNode(d, "이력 없는 부서")]


def test_7_7_dept_path_at_uses_the_parent_of_that_day(db):
    _build(db)
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):  # 용접팀이 새 본부 아래로 옮겨 갔다
        sync(db, depts=[dept("TO7", "품질본부")])
        sync(db, depts=[dept("TO63", "용접팀", up="TO7")])
    with db() as s:
        d = seq(s, "TO63")
        assert names(dept_path_at(s, d, date(2026, 12, 20))) == ["생산본부", "용접팀"]
        assert names(dept_path_at(s, d, date(2027, 1, 5))) == ["품질본부", "용접팀"]
        assert path_text(dept_path_at(s, d, date(2026, 12, 20))) == "생산본부 > 용접팀"
        assert [n.dept_seq for n in dept_path_at(s, d, date(2026, 12, 20))] == [seq(s, "TO6"), d]
        assert names(dept_path_at(s, seq(s, "TO6"), date(2027, 1, 5))) == ["생산본부"]


def test_7_7_path_walk_stops_on_a_loop(db):
    _build(db)
    with db() as s:  # 저장 때 막지만 DB에 고리가 생겨도 끝난다
        a, b = seq(s, "TO6"), seq(s, "TO63")
        for h in s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == a)):
            h.up_dept_seq = b
        s.get(SyDept, a).up_dept_seq = b
        s.flush()
        assert len(dept_path_at(s, b, date(2026, 12, 20))) <= 2
        assert len(dept_rollup(s, b, "현재")) <= 2
        assert len(dept_tree(s, a)) >= 1


# ---------------------------------------------------------------- dept_current / dept_rollup / would_cycle

def test_7_7_dept_current_follows_successors_to_the_first_open_dept(db):
    _build(db)
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, depts=[dept("TO65", "제관용접팀", up="TO6"), dept("TO63", "용접팀", up="TO6", use=False), dept("TO64", "제관팀", up="TO6", use=False)])
    with db() as s:
        a, b, new = seq(s, "TO63"), seq(s, "TO64"), seq(s, "TO65")
        assert dept_current(s, a) == a and dept_current(s, new) == new  # 후속이 없으면 자기 자신
        s.get(SyDept, a).succ_dept_seq = new
        s.get(SyDept, b).succ_dept_seq = a  # 후속이 다시 종료되면 그 후속을 따라간다
        s.flush()
        assert dept_current(s, a) == new and dept_current(s, b) == new
        s.get(SyDept, new).use_yn = False  # 끝에 닿은 부서도 종료면 마지막으로 닿은 부서
        s.flush()
        assert dept_current(s, b) == new
        # 열려 있는 부서는 후속이 적혀 있어도 자기 자신
        s.get(SyDept, a).use_yn = True
        s.flush()
        assert dept_current(s, a) == a


def test_7_7_dept_current_survives_a_successor_loop(db):
    _build(db)
    with db() as s:
        a, b = seq(s, "TO63"), seq(s, "TO64")
        for x, y in ((a, b), (b, a)):
            d = s.get(SyDept, x)
            d.use_yn, d.succ_dept_seq = False, y
        s.flush()
        assert dept_current(s, a) in (a, b)


def test_7_7_would_cycle(db):
    _build(db)
    with db() as s:
        a, b, c = seq(s, "TO63"), seq(s, "TO64"), seq(s, "TO6")
        assert would_cycle(s, a, a) is True  # 자기 자신
        s.get(SyDept, b).succ_dept_seq = a
        s.flush()
        assert would_cycle(s, a, b) is True and would_cycle(s, a, c) is False and would_cycle(s, b, a) is False


def test_7_7_rollup_integration_example_welding_and_fabrication_merge(db):
    """7.7절 예: 2027년 1월 용접팀과 제관팀이 '제관용접팀'으로 통합된다."""
    _build(db)
    with db() as s:
        old = date(2026, 12, 20)
        welding = seq(s, "TO63")
        assert path_text(dept_rollup(s, welding, "당시", old)) == "생산본부 > 용접팀"
        assert path_text(dept_rollup(s, welding, "현재")) == "생산본부 > 용접팀"  # 아직 통합 전
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):  # ERP가 두 부서를 종료하고 새 부서를 보낸다
        sync(db, depts=[dept("TO63", "용접팀", up="TO6", use=False), dept("TO64", "제관팀", up="TO6", use=False),
                        dept("TO65", "제관용접팀", up="TO6")])
        with db() as s:  # 관리자가 두 옛 부서의 후속을 지정한다(01-05)
            new = seq(s, "TO65")
            for cd in ("TO63", "TO64"):
                s.scalars(select(SyDept).where(SyDept.dept_cd == cd)).one().succ_dept_seq = new
    with db() as s:
        welding, fab, new = seq(s, "TO63"), seq(s, "TO64"), seq(s, "TO65")
        old = date(2026, 12, 20)
        assert path_text(dept_rollup(s, welding, "당시", old)) == "생산본부 > 용접팀"      # 2026년 12월 실적은 당시 기준으로 옛 부서에
        assert path_text(dept_rollup(s, welding, "현재")) == "생산본부 > 제관용접팀"        # 현재 기준으로는 새 부서에
        assert path_text(dept_rollup(s, fab, "현재", old)) == "생산본부 > 제관용접팀"
        assert path_text(dept_rollup(s, fab, "당시 조직", old)) == "생산본부 > 제관팀"      # 화면의 기준 이름(`당시 조직`)도 받는다
        assert dept_rollup(s, new, "현재") == dept_rollup(s, new, "당시", date(2027, 2, 1))
        with pytest.raises(ValueError):
            dept_rollup(s, welding, "미래")
    # 9.5절 처리는 services에서도 불러 쓴다
    assert sv.dept_rollup is dept_rollup and sv.dept_tree is dept_tree and sv.users_in_dept is users_in_dept
    assert sv.dept_path_at is dept_path_at and sv.dept_name_at is dept_name_at and sv.dept_current is dept_current


# ---------------------------------------------------------------- dept_tree (7.3절)

def test_7_3_tree_has_self_children_closed_depts_and_merged_successors(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        sync(db, biz_units=[bu("TB1")], depts=[
            dept("TT1", "본부"), dept("TT11", "팀A", up="TT1"), dept("TT111", "파트", up="TT11"), dept("TT12", "팀B", up="TT1"),
            dept("TT2", "다른 본부"), dept("TT21", "다른 팀", up="TT2")])
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, depts=[dept("TT12", "팀B", up="TT1", use=False)])  # 종료 부서도 트리에 든다
    with db() as s:
        t1, t11, t111, t12, t2, t21 = (seq(s, c) for c in ("TT1", "TT11", "TT111", "TT12", "TT2", "TT21"))
        assert dept_tree(s, t1) == {t1, t11, t111, t12}
        assert dept_tree(s, t11) == {t11, t111} and dept_tree(s, t111) == {t111}
        assert dept_tree(s, t2) == {t2, t21}
        # 후속 부서가 지정된 종료 부서(와 그 하위)는 후속 부서의 트리에도 든다
        s.get(SyDept, t12).succ_dept_seq = t2
        s.flush()
        assert dept_tree(s, t2) == {t2, t21, t12}
        assert t12 not in dept_tree(s, t11) and t12 not in dept_tree(s, t21)  # 후속은 후속 부서(t2)의 트리에만
        # 후속이 하위 부서여도 그 트리에 든다. 후속이 지정되지 않은 종료 부서는 자기 트리에만
        s.get(SyDept, t12).succ_dept_seq = t21
        s.flush()
        assert t12 in dept_tree(s, t21) and t12 in dept_tree(s, t2)
        s.get(SyDept, t12).succ_dept_seq = None
        s.flush()
        assert t12 not in dept_tree(s, t2) and t12 in dept_tree(s, t1)
        # 열려 있는 부서에 후속이 적혀 있어도 따라가지 않는다
        s.get(SyDept, t11).succ_dept_seq = t2
        s.flush()
        assert t11 not in dept_tree(s, t2)


# ---------------------------------------------------------------- users_in_dept

def test_7_7_users_in_dept_by_history_and_sub_departments(db):
    with clock.freeze(datetime(2026, 12, 10, 9, 0)):
        sync(db, biz_units=[bu("TB1")], depts=[dept("TU1", "본부"), dept("TU11", "팀", up="TU1"), dept("TU2", "다른 본부")],
             emps=[emp("TU0001", dept_cd="TU1"), emp("TU0002", dept_cd="TU11"), emp("TU0003", dept_cd="TU11"), emp("TU0004", dept_cd="TU2")])
    with clock.freeze(datetime(2027, 1, 5, 9, 0)):
        sync(db, emps=[emp("TU0003", dept_cd="TU2")])  # TU0003이 다른 본부로 옮겼다
        sync(db, emps=[{"emp_no": "TU0004", "deleted": True, "changed_at": clock.now().isoformat()}])
    with db() as s:
        u = {x.emp_no: x.user_seq for x in s.scalars(select(SyUser).where(SyUser.emp_no.like("TU%")))}
        t1, t11, t2 = seq(s, "TU1"), seq(s, "TU11"), seq(s, "TU2")
        with clock.freeze(datetime(2027, 1, 6, 9, 0)):
            assert users_in_dept(s, t11) == [u["TU0002"]]
            assert users_in_dept(s, t1) == [u["TU0001"]]
            assert users_in_dept(s, t1, include_sub=True) == sorted([u["TU0001"], u["TU0002"]])
            assert users_in_dept(s, t2) == [u["TU0003"]]  # 삭제 표시된 TU0004는 뺀다
        d_old = date(2026, 12, 20)
        assert users_in_dept(s, t11, d=d_old) == sorted([u["TU0002"], u["TU0003"]])  # 그때는 TU0003이 팀에 있었다
        assert users_in_dept(s, t1, include_sub=True, d=d_old) == sorted([u["TU0001"], u["TU0002"], u["TU0003"]])
        assert users_in_dept(s, t2, d=d_old) == []  # 그때 있던 TU0004는 지금 삭제 표시라 뺀다
        # 소속 이력과 `dept_of`가 같은 값을 준다
        assert sv.dept_of(u["TU0003"], d_old, session=s) == t11 and sv.dept_of(u["TU0003"], date(2027, 1, 6), session=s) == t2
        assert len(s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u["TU0003"])).all()) == 2
