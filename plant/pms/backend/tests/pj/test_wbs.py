"""02 7.1~7.3 상위 작업 재계산, 7.17 계획공수 (구조·번호는 test_edit.py)."""

from datetime import date, timedelta
from decimal import Decimal

from pms.modules.pj import services as pj
from pms.modules.pj.wbs import renumber, weekdays_between

from .pjkit import assign, by_name, mk, project, root


def _tree(s, p):
    r = root(s, p.pjt_seq)
    st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="제작")
    return r, st


def test_summary_weighted_average_matches_prototype_numbers(db):
    """# 02 7.3 완료율 = 하위 말단 전부의 Σ(완료율×기간) ÷ Σ기간. 전신 데모 숫자: 28·28·28·28·5일 중 28일 하나가 100% → 23.9."""
    with db() as s:
        p = project(s, "TST-SUM1")
        r, st = _tree(s, p)
        for i, (days, rate) in enumerate([(28, 100), (28, 0), (28, 0), (28, 0), (5, 0)]):
            mk(s, p.pjt_seq, f"작업{i}", st, frm=date(2027, 1, 1), to=date(2027, 1, days), rate=rate)
        assert pj.recalc_summary(s, pjt_seq=p.pjt_seq) >= 2
        assert st.done_rate == Decimal("23.9") and r.done_rate == Decimal("23.9")  # 28/117 = 23.93
        assert st.weight_days == 117 and r.weight_days == 117
        assert st.plan_from == date(2027, 1, 1) and st.plan_to == date(2027, 1, 28) and st.plan_days == 28


def test_summary_covers_all_leaves_not_just_direct_children(db):
    """# 02 7.3 바로 아래 자식만이 아니라 하위 말단 전부로 가중한다(STAGE > 모듈 > TASK 두 단계)."""
    with db() as s:
        p = project(s, "TST-SUM2")
        r, st = _tree(s, p)
        mod = mk(s, p.pjt_seq, "모듈", st, typ="모듈", unit_seq=1)
        mk(s, p.pjt_seq, "큰 작업", mod, frm=date(2027, 1, 1), to=date(2027, 1, 1) + timedelta(days=89), rate=0)       # 90일
        mk(s, p.pjt_seq, "작은 작업", st, frm=date(2027, 1, 1), to=date(2027, 1, 10), rate=100)    # 10일
        pj.recalc_summary(s, pjt_seq=p.pjt_seq)
        assert st.done_rate == Decimal("10.0")  # 말단 전부: 10/100. 직접 자식(모듈 0, 작은 작업 100)의 평균이면 50이 된다.
        assert mod.done_rate == Decimal("0.0")


def test_summary_rounds_half_up_and_zero_weight_uses_plain_average(db):
    """# 02 7.3 소수 첫째 자리 반올림(0.5 올림), Σ기간이 0이면 단순 평균."""
    with db() as s:
        p = project(s, "TST-SUM3")
        r, st = _tree(s, p)
        mk(s, p.pjt_seq, "하나", st, frm=date(2027, 1, 1), to=date(2027, 1, 1), rate=100)
        mk(s, p.pjt_seq, "열다섯", st, frm=date(2027, 1, 1), to=date(2027, 1, 15), rate=0)
        pj.recalc_summary(s, pjt_seq=p.pjt_seq)
        assert st.done_rate == Decimal("6.3")  # 100/16 = 6.25 → 6.3
        p2 = project(s, "TST-SUM4")
        r2, st2 = _tree(s, p2)
        mk(s, p2.pjt_seq, "마일스톤1", st2, frm=date(2027, 1, 1), to=date(2027, 1, 1), ms=True, rate=100)
        mk(s, p2.pjt_seq, "마일스톤2", st2, frm=date(2027, 1, 2), to=date(2027, 1, 2), ms=True, rate=0)
        pj.recalc_summary(s, pjt_seq=p2.pjt_seq)
        assert st2.weight_days == 0 and st2.done_rate == Decimal("50.0")


def test_summary_actual_dates(db):
    """# 02 7.3 실적시작 = 하위 말단 실적시작의 최소, 실적완료 = 모두 완료일 때만 실적완료의 최대."""
    with db() as s:
        p = project(s, "TST-SUM5")
        r, st = _tree(s, p)
        a = mk(s, p.pjt_seq, "가", st, frm=date(2027, 1, 1), to=date(2027, 1, 10), rate=100, act=(date(2027, 1, 3), date(2027, 1, 12)))
        b = mk(s, p.pjt_seq, "나", st, frm=date(2027, 1, 1), to=date(2027, 1, 10), rate=40, act=(date(2027, 1, 2), None))
        pj.recalc_summary(s, pjt_seq=p.pjt_seq)
        assert st.act_from == date(2027, 1, 2) and st.act_to is None
        b.done_rate, b.act_to = Decimal(100), date(2027, 1, 20)
        pj.recalc_summary(s, pjt_seq=p.pjt_seq)
        assert st.act_to == date(2027, 1, 20) and r.act_to == date(2027, 1, 20)
        assert a.act_from == date(2027, 1, 3)  # 말단은 건드리지 않는다


def test_summary_only_ancestors_of_given_keys_and_changed_count(db):
    """# 02 7.3 `task_keys`를 주면 그 말단의 조상만 다시 센다. 값이 바뀐 요약 행 수를 돌려준다."""
    with db() as s:
        p = project(s, "TST-SUM6")
        r, st = _tree(s, p)
        st2 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="검사·시험")
        a = mk(s, p.pjt_seq, "가", st, frm=date(2027, 1, 1), to=date(2027, 1, 10), rate=50)
        b = mk(s, p.pjt_seq, "나", st2, frm=date(2027, 1, 1), to=date(2027, 1, 10), rate=50)
        assert pj.recalc_summary(s, pjt_seq=p.pjt_seq, task_keys=[a.task_key]) == 2  # st, r 만
        assert st.done_rate == Decimal("50.0") and st2.done_rate is not None and st2.weight_days is None
        assert pj.recalc_summary(s, pjt_seq=p.pjt_seq, task_keys=[a.task_key]) == 0  # 바뀐 것이 없다
        assert pj.recalc_summary(s, pjt_seq=p.pjt_seq) == 1  # 이제 st2만 바뀐다
        assert b.done_rate == 50


def test_plan_mh_formula_and_summary_sum(db):
    """# 02 7.17 말단 = Σ(단위%÷100) × 8 × 계획 기간 안 평일 수. 요약 = 하위 말단의 합. 마일스톤 0. 공휴일은 빼지 않는다."""
    with db() as s:
        p = project(s, "TST-MH1")
        r, st = _tree(s, p)
        # 2027-01-04(월) ~ 01-10(일): 평일 5
        a = mk(s, p.pjt_seq, "가", st, frm=date(2027, 1, 4), to=date(2027, 1, 10))
        b = mk(s, p.pjt_seq, "나", st, frm=date(2027, 1, 2), to=date(2027, 1, 3))  # 토·일 → 0
        m = mk(s, p.pjt_seq, "마일스톤", st, frm=date(2027, 1, 4), to=date(2027, 1, 4), ms=True)
        assign(s, a, 1, 100)
        assign(s, a, 2, 50, main=False)
        assign(s, b, 1, 100)
        assign(s, m, 1, 100)
        pj.recalc_summary(s, pjt_seq=p.pjt_seq)
        assert a.plan_mh == Decimal("60.0")  # (1.0 + 0.5) × 8 × 5
        assert b.plan_mh == Decimal("0.0") and m.plan_mh == Decimal("0.0")
        assert st.plan_mh == Decimal("60.0") and r.plan_mh == Decimal("60.0")


def test_weekdays_between():
    assert weekdays_between(date(2027, 1, 4), date(2027, 1, 10)) == 5
    assert weekdays_between(date(2027, 1, 1), date(2027, 1, 31)) == 21  # 2027-01: 금요일 시작, 평일 21일
    assert weekdays_between(date(2027, 1, 5), date(2027, 1, 4)) == 0 and weekdays_between(None, date(2027, 1, 4)) == 0


def test_renumber_ids_and_wbs_no(db):
    """# 02 7.1 ID는 PROJECT 1, 깊이 우선 순서. 작업순서는 STAGE `1`, 하위 `1.1`, PROJECT `0`. is_leaf·stage_seq도 다시 채운다."""
    with db() as s:
        p = project(s, "TST-NUM1")
        r, st = _tree(s, p)
        st2 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="검사·시험")
        mod = mk(s, p.pjt_seq, "모듈", st, typ="모듈", unit_seq=1)
        a = mk(s, p.pjt_seq, "가", mod, frm=date(2027, 1, 1), to=date(2027, 1, 2))
        b = mk(s, p.pjt_seq, "나", st, frm=date(2027, 1, 1), to=date(2027, 1, 2))
        c = mk(s, p.pjt_seq, "다", st2, frm=date(2027, 1, 1), to=date(2027, 1, 2))
        order = renumber(s, p.pjt_seq)
        assert [t.task_name for t in order] == ["시험 프로젝트", None, "모듈", "가", "나", None, "다"]
        assert [t.disp_id for t in order] == [1, 2, 3, 4, 5, 6, 7]
        assert [t.wbs_no for t in order] == ["0", "1", "1.1", "1.1.1", "1.2", "2", "2.1"]
        assert [t.depth for t in order] == [0, 1, 2, 3, 2, 1, 2]
        assert (r.is_leaf, st.is_leaf, mod.is_leaf, a.is_leaf, c.is_leaf) == (False, False, False, True, True)
        assert a.stage_seq == st.stage_seq and c.stage_seq == st2.stage_seq and by_name(s, p.pjt_seq)["나"].stage_seq == st.stage_seq
