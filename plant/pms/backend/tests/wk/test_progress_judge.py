"""03 7.4 진척률, 7.5 계획 진척률, 7.6·7.7 작업 판정, 7.8 프로젝트 지연(10%p), `wk_rejudge`, `wk_task_counts`, `wk_delay_tasks`.

손으로 검산한 숫자(`wkkit` 머리 주석의 모듈 행): 2027-01-08 계획 진척률 50.0, A가 40%일 때 실적 48.8.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from pms.modules.pj import services as pj
from pms.modules.pj.models import WbTask
from pms.modules.wk import judge, progress
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkOverrun, WkProjectDelay, WkTaskState

from tests.pj.pjkit import mk, root
from tests.pj.screenkit import mkproj
from .wkkit import D, NOW, baseline, build, fakes


def test_7_5_leaf_plan_rate_table():
    """# 03 7.5 말단 표: D<S 0, D≥F 100, 중간은 (D−S+1)÷d, 마일스톤은 D≥F이면 100."""
    f = progress.plan_rate_leaf
    s, e = date(2027, 1, 4), date(2027, 1, 17)
    assert f(date(2027, 1, 3), s, e) == 0
    assert f(date(2027, 1, 17), s, e) == 100 and f(date(2027, 2, 1), s, e) == 100
    assert f(date(2027, 1, 8), s, e) == Decimal(5) * 100 / 14
    assert f(date(2027, 1, 4), s, e) == Decimal(100) / 14  # 첫날도 1일로 센다
    assert f(date(2027, 1, 16), s, s, milestone=True) == 100 and f(date(2027, 1, 3), s, s, milestone=True) == 0
    assert f(date(2027, 1, 8), None, None) is None


def test_7_4_7_5_module_rows_weighted_by_plan_days(db, make_user):
    """# 03 7.4·7.5 요약 행 = 아래 모든 말단의 계획 기간 가중 평균(5,200 ÷ 104 = 50.0, 실적 40%면 48.8)."""
    pm = make_user("wkpg1pm", ["PM"])
    with db() as s:
        w = build(s, "WKPG-001", pm=pm)
        rows = wk.wk_plan_rates(s, pjt_seq=w.pjt, base_date=D, baseline="현재", task_keys=[w.mod.task_key, w.t3.task_key, w.t2.task_key])
        got = {r["task_key"]: r["plan_rate"] for r in rows}
        assert got[w.mod.task_key] == 50.0
        assert got[w.t3.task_key] == 33.3  # 19 ÷ 57
        assert got[w.t2.task_key] == 35.7  # 5 ÷ 14
        w.t3.done_rate = Decimal(40)
        s.flush()
        pj.recalc_summary(s, pjt_seq=w.pjt)
        s.refresh(w.mod)
        assert w.mod.done_rate == Decimal("48.8")  # 02가 같은 식으로 쓴 값(03 7.4)
        # 기본(task_keys 없음)은 PROJECT와 STAGE 행
        assert [r["task_key"] for r in wk.wk_plan_rates(s, pjt_seq=w.pjt, base_date=D)] == [w.root.task_key]
        # 기준선에 없는 작업은 None
        bl = baseline(s, w, "BL00")
        s.add(WbTask(task_key="9" * 36, pjt_seq=w.pjt, parent_seq=w.mod.task_seq, sort_no=9, depth=2, task_type_cd=code("2004", "TASK", session=s),
                     plan_from=date(2027, 1, 1), plan_to=date(2027, 1, 31), plan_days=31, weight_days=31, is_milestone=False, is_leaf=True))
        s.flush()
        r = wk.wk_plan_rates(s, pjt_seq=w.pjt, base_date=D, baseline="BL00", task_keys=["9" * 36, w.mod.task_key])
        assert r[0]["plan_rate"] is None and r[1]["plan_rate"] == 50.0


def test_7_5_two_plan_rates_current_vs_baseline(db, make_user):
    """# 03 7.5 현재 계획과 기준선의 두 계획 진척률. 4.6절처럼 변경 뒤 현재 계획의 값이 기준선과 달라진다."""
    pm = make_user("wkpg2pm", ["PM"])
    with db() as s:
        w = build(s, "WKPG-002", pm=pm)
        baseline(s, w, "BL00")
        w.t3.plan_to = date(2027, 2, 25)  # 변경계획: 용접이 10일 늘어남(57 → 67일)
        w.t3.plan_days = w.t3.weight_days = 67
        s.flush()
        d = date(2027, 1, 18)
        assert wk.wk_plan_rates(s, pjt_seq=w.pjt, base_date=d, baseline="BL00", task_keys=[w.t3.task_key])[0]["plan_rate"] == 50.9  # 29÷57
        assert wk.wk_plan_rates(s, pjt_seq=w.pjt, base_date=d, baseline="현재", task_keys=[w.t3.task_key])[0]["plan_rate"] == 43.3  # 29÷67 (03 7.5 견본)


def test_7_5_rate_series_plan_past_today_future(db, make_user):
    """# 03 7.5·9.2 진척률 추이: 계획은 미래도 계산, 실적은 지난 날 = 판정 줄, 오늘 = 지금 값, 미래 = None."""
    pm = make_user("wkpg3pm", ["PM"])
    with clock.freeze(NOW), db() as s:
        w = build(s, "WKPG-003", pm=pm)
        baseline(s, w, "BL00")
        s.add(WkProjectDelay(pjt_seq=w.pjt, base_date=date(2027, 1, 6), judge_cd=code("3120", "정상"), rate=Decimal("20.0")))
        s.flush()
        out = wk.wk_rate_series(s, pjt_seq=w.pjt, dates=[date(2027, 1, 7), D, date(2027, 3, 1)], baseline="BL00")
        assert [o["date"] for o in out] == [date(2027, 1, 7), D, date(2027, 3, 1)]
        assert out[0]["actual_rate"] == 20.0  # 그 날 이전 가장 늦은 줄
        assert out[1]["actual_rate"] == float(w.root.done_rate)  # 오늘
        assert out[2]["actual_rate"] is None and out[2]["plan_rate"] == 100.0
        est = wk.wk_rate_series(s, pjt_seq=w.pjt, dates=[D], baseline="예상")
        assert est[0]["plan_rate"] is not None


# ---------------------------------------------------------------- 7.6 상태, 7.7 작업상태


def test_7_6_status_rules_in_order():
    """# 03 7.6 말단 판정 순서: 완료 → 착수지연(계획시작 경과 + 실적시작 없음) → 완료지연 → 진행중 → 시작전. 4.6절 일수와 같다."""
    st = judge.leaf_state
    base = dict(plan_from=date(2027, 1, 4), plan_to=date(2027, 1, 17), plan_rate=Decimal(50), overrun_effective=False)
    r = st(date(2027, 1, 13), done_rate=0, act_from=None, **base)
    assert (r["status"], r["delay_type"], r["delay_days"], r["work"]) == ("지연", "착수지연", 9, "시작전")  # 4.6절 01-13
    r = st(date(2027, 1, 18), done_rate=0, act_from=None, **base)
    assert (r["status"], r["delay_type"], r["delay_days"]) == ("지연", "착수지연", 14)  # 계획완료가 지나도 착수지연, 일수는 계획시작부터
    r = st(date(2027, 1, 20), done_rate=40, act_from=date(2027, 1, 5), **base)
    assert (r["status"], r["delay_type"], r["delay_days"], r["work"]) == ("지연", "완료지연", 3, "지연진행")
    r = st(date(2027, 1, 10), done_rate=0, act_from=date(2027, 1, 10), **base)  # `작업시작`만 누른 0%도 진행중
    assert r["status"] == "진행중"
    assert st(date(2027, 1, 4), done_rate=0, act_from=None, **base)["status"] == "시작전"  # D = 계획시작은 아직 지연 아님
    assert st(date(2027, 3, 1), done_rate=100, act_from=date(2027, 1, 5), **base) == {"status": "완료", "work": "완료", "delay_type": None, "delay_days": 0}


def test_7_7_work_status_rules():
    """# 03 7.7 작업상태: 완료율 < 계획 진척률이면 지연진행(허용폭 없음), 같으면 정상, 유효 Over-run이면 지연진행, 실적시작 없으면 시작전."""
    st = judge.leaf_state
    base = dict(plan_from=date(2026, 12, 21), plan_to=date(2027, 2, 15), act_from=date(2026, 12, 21))
    d = date(2027, 1, 13)
    assert st(d, done_rate=40, plan_rate=Decimal("42.1"), overrun_effective=False, **base)["work"] == "지연진행"  # 4.6절 01-13의 A
    assert st(d, done_rate=43, plan_rate=Decimal("42.1"), overrun_effective=False, **base)["work"] == "정상진행"
    assert st(d, done_rate=42, plan_rate=Decimal("42.0"), overrun_effective=False, **base)["work"] == "정상진행"  # 같으면 정상
    assert st(d, done_rate=60, plan_rate=Decimal("42.1"), overrun_effective=True, **base)["work"] == "지연진행"
    assert st(d, done_rate=60, plan_rate=Decimal("42.1"), overrun_effective=True, **{**base, "act_from": None})["work"] == "시작전"


def test_7_6_7_7_summary_rows():
    """# 03 7.6·7.7 요약 행 집계: 상태(모두 완료 → 완료, 지연 하나 → 지연, 진행중·완료 → 진행중) / 작업상태(지연진행 하나 → 지연진행, 완료+시작전만 → 정상진행)."""
    k = lambda s_, w_: {"status": s_, "work": w_}  # noqa: E731
    assert judge.summary_state([k("완료", "완료"), k("완료", "완료")]) == {"status": "완료", "work": "완료"}
    assert judge.summary_state([k("지연", "시작전"), k("진행중", "정상진행")]) == {"status": "지연", "work": "정상진행"}
    assert judge.summary_state([k("진행중", "지연진행"), k("완료", "완료")]) == {"status": "진행중", "work": "지연진행"}
    assert judge.summary_state([k("완료", "완료"), k("시작전", "시작전")]) == {"status": "진행중", "work": "정상진행"}
    assert judge.summary_state([k("시작전", "시작전")]) == {"status": "시작전", "work": "시작전"}
    assert judge.summary_state([]) == {"status": "시작전", "work": "시작전"}


# ---------------------------------------------------------------- wk_rejudge


def _state(s, task):
    row = s.get(WkTaskState, task.task_seq)
    return code_name(row.status_cd), code_name(row.work_status_cd), row


def test_rejudge_writes_states_applies_to_02_and_deletes_orphans(db, make_user, monkeypatch):
    """# 03 7.9 1·2, 9.2 `wk_rejudge`: 판정 줄 쓰기(말단·요약), 02 `apply_task_states`로 반영, 02에 없는 작업의 줄 삭제. 지연 이슈는 건드리지 않는다."""
    pm = make_user("wkrj1pm", ["PM"])
    fx = fakes(monkeypatch)
    with clock.freeze(NOW), db() as s:
        w = build(s, "WKRJ-001", pm=pm)
        baseline(s, w)
        s.add(WkTaskState(task_seq=987654, pjt_seq=w.pjt, task_key="x" * 36, status_cd=code("3010", "시작전", session=s),
                          work_status_cd=code("3020", "시작전", session=s)))  # 02에 없는 작업의 판정 줄
        s.flush()
        out = wk.wk_rejudge(s, pjt_seq=w.pjt)
        assert out["judge"] == "지연" and out["task_rows"] == 6 and out["state_changed"] >= 5 and out["applied_rows"] >= 5
        assert s.get(WkTaskState, 987654) is None
        # 4.5.1 완료, 4.5.2 착수지연 4일(01-08 − 01-04), 4.5.3 시작전(실적시작 없음, 계획시작 12-21 경과 → 착수지연 18일)
        assert _state(s, w.t1)[:2] == ("완료", "완료")
        a = _state(s, w.t2)
        assert a[:2] == ("지연", "시작전") and a[2].delay_days == 4 and code_name(a[2].delay_type_cd) == "착수지연" and a[2].delay_since == D
        b = _state(s, w.t3)
        assert b[2].delay_days == 18
        m = _state(s, w.mod)
        assert m[0] == "지연" and (m[2].leaf_total, m[2].leaf_done, m[2].leaf_delay) == (4, 1, 2)
        s.refresh(w.t2)
        assert w.t2.status_cd == code("3010", "지연") and w.t2.prog_status_cd == code("3020", "시작전")  # 02 칸에 반영됨
        assert fx.issue_create == []  # 지연 이슈는 배치만
        # 다시 돌리면 바뀐 것이 없다
        again = wk.wk_rejudge(s, pjt_seq=w.pjt)
        assert again["state_changed"] == 0 and again["applied_rows"] == 0
        assert _state(s, w.t2)[2].delay_since == D  # 지연이 이어지는 동안 시작일을 지킨다
        # 다음 날 다시 돌려도 delay_since는 그대로, 일수만 는다
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        with clock.freeze(datetime(2027, 1, 9, 9, 0)):
            wk.wk_rejudge(s, pjt_seq=w.pjt)
        row = s.get(WkTaskState, w.t2.task_seq)
        assert row.delay_days == 5 and row.delay_since == D


def test_rejudge_skips_hold_and_ended_projects(db, make_user, monkeypatch):
    """# 03 7.6 끝: 홀드·종료 프로젝트는 판정하지 않는다(마지막 값을 둔다)."""
    pm = make_user("wkrj2pm", ["PM"])
    fakes(monkeypatch)
    with clock.freeze(NOW), db() as s:
        w = build(s, "WKRJ-002", pm=pm)
        w.p.mgmt_status_cd = code("2002", "홀드", session=s)
        s.flush()
        assert wk.wk_rejudge(s, pjt_seq=w.pjt)["task_rows"] == 0
        assert s.scalars(select(WkTaskState).where(WkTaskState.pjt_seq == w.pjt)).first() is None


# ---------------------------------------------------------------- 7.8 프로젝트 지연 판정 (10%p)


def _two_leaf_project(s, no, pm, y_rate):
    """X(10일, 01-01~01-10, 100%) + Y(10일, 01-11~01-20, y_rate%). 2027-01-18: 계획 (1000+800)÷20 = 90.0, 실적 (1000+10×y)÷20."""
    p = mkproj(s, no, pm=pm, status="진행중", with_root=False)
    r = root(s, p.pjt_seq, "루트")
    x = mk(s, p.pjt_seq, "X", r, frm=date(2027, 1, 1), to=date(2027, 1, 10), rate=100, act=(date(2027, 1, 1), date(2027, 1, 10)))
    y = mk(s, p.pjt_seq, "Y", r, frm=date(2027, 1, 11), to=date(2027, 1, 20), rate=y_rate, act=(date(2027, 1, 11), None))
    s.flush()
    pj.recalc_summary(s, pjt_seq=p.pjt_seq)
    return p, r, x, y


@pytest.mark.parametrize("y_rate, judge_name, gap", [(60, "지연", "10.0"), (62, "정상", "9.0"), (100, "선행", "-10.0"), (0, "지연", "40.0")])
def test_7_8_ten_percent_point_boundaries(db, make_user, monkeypatch, y_rate, judge_name, gap):
    """# 03 7.8 지연 = 차이 ≥ 10.0%p, 선행 = 차이 ≤ −10.0, 정상 = 그 밖. 계획 90.0 − 실적 (1000+10y)÷20."""
    pm = make_user(f"wk78pm{y_rate}", ["PM"])
    fakes(monkeypatch)
    with clock.freeze(datetime(2027, 1, 18, 6, 0)), db() as s:
        p, r, x, y = _two_leaf_project(s, f"WK78-{y_rate}", pm, y_rate)
        from tests.wk.wkkit import baseline as mk_bl

        class W:  # baseline()이 읽는 값만
            pjt = p.pjt_seq

        mk_bl(s, W)
        out = wk.wk_rejudge(s, pjt_seq=p.pjt_seq)
        assert out["judge"] == judge_name
        g = wk.wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=date(2027, 1, 18))
        assert g["base_plan_rate"] == 90.0 and g["baseline_no"] == "BL00" and g["gap_threshold"] == 10.0
        assert Decimal(str(g["gap"])) == Decimal(gap) and g["judge"] == judge_name


def test_7_8_uses_initial_baseline_not_current_and_unknown_without_baseline(db, make_user, monkeypatch):
    """# 03 7.8 판정은 초기계획(BL00) 기준(현재 계획 값은 보조), 기준선이 없으면 판정 불가. `wk.project_delay_baseline`을 바꾸면 최근 변경계획."""
    from pms.modules.sy.services import set_config

    pm = make_user("wk78bpm", ["PM"])
    fakes(monkeypatch)
    with clock.freeze(datetime(2027, 1, 18, 6, 0)), db() as s:
        p, r, x, y = _two_leaf_project(s, "WK78-BL", pm, 60)
        assert wk.wk_rejudge(s, pjt_seq=p.pjt_seq)["judge"] == "판정 불가"

        class W:
            pjt = p.pjt_seq

        baseline(s, W, "BL00")
        y.plan_to = date(2027, 1, 30)  # 변경계획: Y가 20일로 늘어남
        y.plan_days = y.weight_days = 20
        s.flush()
        baseline(s, W, "BL01", "변경계획")
        wk.wk_rejudge(s, pjt_seq=p.pjt_seq)
        g = wk.wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=date(2027, 1, 18))
        assert g["baseline_no"] == "BL00" and g["base_plan_rate"] == 90.0 and g["cur_bl_no"] == "BL01"
        assert g["cur_plan_rate"] == 60.0  # (100×10 + 40×20) ÷ 30 — 현재 계획 기준은 참고값
        assert g["judge"] == "지연"
        set_config("wk.project_delay_baseline", "최근 변경계획", session=s)
        wk.wk_rejudge(s, pjt_seq=p.pjt_seq)
        g = wk.wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=date(2027, 1, 18))
        assert g["baseline_no"] == "BL01" and g["base_plan_rate"] == 60.0


def test_7_8_to_delay_flag_only_on_the_day_it_turns_to_delay(db, make_user, monkeypatch):
    """# 03 7.8 정상·선행 → 지연으로 바뀐 날만 `to_delay_yn`(지연이 이어지는 동안은 다시 켜지 않는다). `judge_since`는 그 날."""
    pm = make_user("wk78tpm", ["PM"])
    fakes(monkeypatch)
    with db() as s:
        p, r, x, y = _two_leaf_project(s, "WK78-TD", pm, 100)

        class W:
            pjt = p.pjt_seq

        baseline(s, W, "BL00")
        with clock.freeze(datetime(2027, 1, 12, 6, 0)):
            wk.wk_rejudge(s, pjt_seq=p.pjt_seq)  # 계획 (1000+ 20×10... ) 실적이 앞서 정상 또는 선행
        y.done_rate, y.act_to = Decimal(0), None
        s.flush()
        pj.recalc_summary(s, pjt_seq=p.pjt_seq)
        with clock.freeze(datetime(2027, 1, 18, 6, 0)):
            wk.wk_rejudge(s, pjt_seq=p.pjt_seq)
            first = wk.wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=date(2027, 1, 18))
        assert first["judge"] == "지연" and first["to_delay_yn"] is True and first["judge_since"] == date(2027, 1, 18)
        with clock.freeze(datetime(2027, 1, 19, 6, 0)):
            wk.wk_rejudge(s, pjt_seq=p.pjt_seq)
            second = wk.wk_project_delay_get(s, pjt_seq=p.pjt_seq, base_date=date(2027, 1, 19))
        assert second["judge"] == "지연" and second["to_delay_yn"] is False and second["judge_since"] == date(2027, 1, 18)


def test_7_8_counts_in_project_delay_row(db, make_user, monkeypatch):
    """# 03 6.4·7.9 5 지연 작업 건수(상태 지연·착수지연·지연진행)와 열린 Over-run 건수·2주 이상 건수."""
    pm = make_user("wk78cpm", ["PM"])
    fakes(monkeypatch)
    with clock.freeze(NOW), db() as s:
        w = build(s, "WK78-CNT", pm=pm)
        for task, days in ((w.t2, 21), (w.t3, 5)):
            s.add(WkOverrun(pjt_seq=w.pjt, task_seq=task.task_seq, task_key=task.task_key, reg_by=pm, reg_at=NOW, plan_finish=date(2027, 2, 15),
                            overrun_days=days, expect_finish=date(2027, 3, 8), cause_cd=code("3060", "자재 입고 지연", session=s),
                            status_cd=code("3070", "등록", session=s)))
        s.flush()
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        g = wk.wk_project_delay_get(s, pjt_seq=w.pjt, base_date=D)
        assert (g["delay_task_cnt"], g["start_delay_cnt"], g["open_overrun_cnt"], g["overrun_2w_cnt"]) == (2, 2, 2, 1)


# ---------------------------------------------------------------- wk_task_counts, wk_delay_tasks


def test_task_counts_by_project_and_user(db, make_user, monkeypatch):
    """# 03 9.2 `wk_task_counts`: 말단만, 프로젝트 또는 담당자(`wb_task_assign`)로. 키 = leaf_total·todo_cnt·doing_cnt·delay_cnt·done_cnt·slow_cnt."""
    pm, mem, other = make_user("wktc1pm", ["PM"]), make_user("wktc1m", ["GENERAL"]), make_user("wktc1o", ["GENERAL"])
    fakes(monkeypatch)
    with clock.freeze(NOW), db() as s:
        w = build(s, "WKTC-001", pm=pm, member=mem)
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        c = wk.wk_task_counts(s, pjt_seq=w.pjt)
        assert set(c) == {"leaf_total", "todo_cnt", "doing_cnt", "delay_cnt", "done_cnt", "slow_cnt"} and c["leaf_total"] == 4
        assert c["done_cnt"] == 1 and c["delay_cnt"] == 2 and c["todo_cnt"] == 1
        assert wk.wk_task_counts(s, user_seq=mem)["leaf_total"] == 4
        assert wk.wk_task_counts(s, user_seq=other)["leaf_total"] == 0
        assert wk.wk_task_counts(s, pjt_seq=99999)["leaf_total"] == 0


def test_delay_tasks_includes_open_overrun_tasks_that_are_not_delayed(db, make_user, monkeypatch):
    """# 03 9.2 `wk_delay_tasks`: 지연 작업 + 지연이 아니어도 열린 Over-run이 있는 작업(06-13). `is_delayed`로 구분. 담당자·부서 조건은 `wb_task_assign`."""
    pm, mem = make_user("wkdt1pm", ["PM"]), make_user("wkdt1m", ["GENERAL"])
    fakes(monkeypatch)
    with clock.freeze(NOW), db() as s:
        w = build(s, "WKDT-001", pm=pm, member=mem)
        # 4.5.4는 계획 전이라 정상(시작전)이지만 Over-run(계획반영)이 있다
        s.add(WkOverrun(pjt_seq=w.pjt, task_seq=w.t4.task_seq, task_key=w.t4.task_key, reg_by=mem, reg_at=NOW, plan_finish=date(2027, 2, 22),
                        overrun_days=21, expect_finish=date(2027, 3, 15), cause_cd=code("3060", "자재 입고 지연", session=s),
                        status_cd=code("3070", "계획반영", session=s)))
        s.flush()
        wk.wk_rejudge(s, pjt_seq=w.pjt)
        rows = {r["task_key"]: r for r in wk.wk_delay_tasks(s, pjt_seq=w.pjt)}
        assert set(rows) == {w.t2.task_key, w.t3.task_key, w.t4.task_key}  # 완료·시작전 정상인 4.5.1은 없다
        r4 = rows[w.t4.task_key]
        assert r4["is_delayed"] is False and r4["overrun"]["days"] == 21 and r4["overrun"]["status"] == "계획반영" and r4["overrun_effective_yn"] is False
        r2 = rows[w.t2.task_key]
        assert r2["is_delayed"] and r2["delay_type"] == "착수지연" and r2["delay_days"] == 4 and r2["status"] == "지연" and r2["overrun"] is None
        assert set(r2) >= {"task_seq", "task_key", "pjt_seq", "status_cd", "status", "work_status_cd", "work_status", "delay_type", "delay_days",
                           "overrun", "catchup", "issue_seq", "is_delayed", "is_gate"}
        assert {r["task_key"] for r in wk.wk_delay_tasks(s, user_seq=mem)} == set(rows)
        assert wk.wk_delay_tasks(s, user_seq=pm) == []
        assert {r["task_key"] for r in wk.wk_delay_tasks(s, pjt_seq=w.pjt, dept_seq=-1)} == set()
