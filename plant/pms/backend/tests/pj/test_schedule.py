"""02 7.4 의존관계와 자동일정, 7.5 예상 일정, 7.6 크리티컬 패스와 납기 여유."""

from datetime import date, datetime

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj import schedule
from pms.modules.pj import services as pj
from pms.modules.pj.common import children_map, load_deps, load_tasks

from .pjkit import dep, mk, patch, project, root

D = date


def _chain(s, name):
    p = project(s, name)
    r = root(s, p.pjt_seq)
    st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="제작")
    return p, r, st


def _push(s, p, auto):
    return schedule.push_plan(s, load_tasks(s, p.pjt_seq), load_deps(s, p.pjt_seq), auto=auto)


def test_push_plan_fs_pushes_later_never_pulls_earlier(db):
    """# 02 7.4 FS: 후속 계획시작 ≥ 선행 계획완료 + 1 + 지연. 어긴 후속은 뒤로 민다(기간 유지). 여유가 있는 후속은 당기지 않는다. 지연은 음수 가능."""
    with db() as s:
        p, r, st = _chain(s, "TST-SCH1")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))
        b = mk(s, p.pjt_seq, "B", st, frm=D(2027, 1, 5), to=D(2027, 1, 9))      # 5일, 선행 A 때문에 밀려야 한다
        c = mk(s, p.pjt_seq, "C", st, frm=D(2027, 2, 1), to=D(2027, 2, 5))      # 여유가 많다: 당기지 않는다
        m = mk(s, p.pjt_seq, "M", st, frm=D(2027, 1, 1), to=D(2027, 1, 1), ms=True)
        dep(s, a, b)
        dep(s, b, c)
        dep(s, c, m, lag=-3)
        res = _push(s, p, auto=True)
        assert (b.plan_from, b.plan_to, b.plan_days) == (D(2027, 1, 11), D(2027, 1, 15), 5)
        assert (c.plan_from, c.plan_to) == (D(2027, 2, 1), D(2027, 2, 5))  # 그대로
        assert (m.plan_from, m.plan_to, m.plan_days) == (D(2027, 2, 3), D(2027, 2, 3), 0)  # 02-05 + 1 − 3
        assert set(res["moved"]) == {b.task_seq, m.task_seq} and res["violations"] == []
        assert _push(s, p, auto=True)["moved"] == []  # 다시 돌려도 변함 없다


def test_push_plan_without_auto_only_reports(db):
    """# 02 7.4 자동일정 미사용: 날짜를 움직이지 않고 식을 어긴 후속을 알린다."""
    with db() as s:
        p, r, st = _chain(s, "TST-SCH2")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))
        b = mk(s, p.pjt_seq, "B", st, frm=D(2027, 1, 5), to=D(2027, 1, 9))
        dep(s, a, b)
        res = _push(s, p, auto=False)
        assert b.plan_from == D(2027, 1, 5) and res["moved"] == []
        assert res["violations"] == [{"succ_seq": b.task_seq, "pred_seq": a.task_seq, "need": D(2027, 1, 11)}]


def test_push_plan_fills_blank_start_and_detects_cycle(db):
    """# 02 7.4 비어 있는 계획시작은 선행이 있으면 채운다(템플릿 생성). 순환은 위상 정렬에서 걸린다."""
    with db() as s:
        p, r, st = _chain(s, "TST-SCH3")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))
        b = mk(s, p.pjt_seq, "B", st, days=4)
        dep(s, a, b, lag=1)
        _push(s, p, auto=True)
        assert (b.plan_from, b.plan_to) == (D(2027, 1, 12), D(2027, 1, 15))
    nodes = [1, 2, 3]
    preds = {2: [(1, 0)], 3: [(2, 0)], 1: [(3, 0)]}
    assert sorted(schedule.find_cycle(nodes, preds)) == [1, 2, 3]
    assert schedule.find_cycle(nodes, {2: [(1, 0)], 3: [(2, 0)]}) == []


def test_forecast_not_started_chain_float_and_critical(db):
    """# 02 7.5·7.6 시작 전: 예상시작 = MAX(계획시작, 기준일, 선행 예상완료 + 1 + 지연). 여유 = LF − EF, 0 이하는 크리티컬."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC1")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 10))   # 10일, 기준일 이전 → 기준일에 시작
        b = mk(s, p.pjt_seq, "B", st, frm=D(2027, 1, 13), to=D(2027, 1, 17))  # 5일, 지연 2
        c = mk(s, p.pjt_seq, "C", st, frm=D(2027, 1, 18), to=D(2027, 1, 18), ms=True)
        d = mk(s, p.pjt_seq, "D", st, frm=D(2027, 1, 5), to=D(2027, 1, 7))    # 3일, 연결 없음
        dep(s, a, b, lag=2)
        dep(s, b, c)
        out = pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert (a.fc_from, a.fc_to) == (D(2027, 1, 5), D(2027, 1, 14))
        assert (b.fc_from, b.fc_to) == (D(2027, 1, 17), D(2027, 1, 21))   # 01-14 + 1 + 2
        assert (c.fc_from, c.fc_to) == (D(2027, 1, 22), D(2027, 1, 22))   # 마일스톤은 예상시작
        assert (d.fc_from, d.fc_to) == (D(2027, 1, 5), D(2027, 1, 7))
        assert [x.total_float for x in (a, b, c, d)] == [0, 0, 0, 15]    # 프로젝트 끝 01-22
        assert [bool(x.is_critical) for x in (a, b, c, d)] == [True, True, True, False]
        # 요약 행: 하위 예상의 최소·최대, 여유는 비운다
        assert (st.fc_from, st.fc_to, st.total_float, bool(st.is_critical)) == (D(2027, 1, 5), D(2027, 1, 22), None, False)
        assert p.fc_finish == D(2027, 1, 22) and p.forecast_at is not None and r.fc_to == D(2027, 1, 22)
        assert out["project_fc_finish"] == D(2027, 1, 22) and out["changed_rows"] == 6 and out["units"] == []
        assert pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))["changed_rows"] == 0  # 같은 입력이면 바뀐 행 없음


def test_forecast_before_start_equals_plan(db):
    """# 02 7.5 실적·Over-run이 없고 기준일이 계획시작 전이면 예상 = 계획."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC2")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 3, 1), to=D(2027, 3, 10))
        b = mk(s, p.pjt_seq, "B", st, frm=D(2027, 3, 11), to=D(2027, 3, 15))
        dep(s, a, b)
        pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert (a.fc_from, a.fc_to, b.fc_from, b.fc_to) == (D(2027, 3, 1), D(2027, 3, 10), D(2027, 3, 11), D(2027, 3, 15))


def test_forecast_in_progress_takes_max_and_overrun(db, monkeypatch):
    """# 02 7.5 진행 중: 예상완료 = MAX(계획완료, 실적시작 + 기간 − 1, 기준일, Over-run 예상완료). 후속은 FS + 지연대로 밀린다."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC3")
        a = mk(s, p.pjt_seq, "A 진행", st, frm=D(2027, 1, 1), to=D(2027, 1, 10), rate=30, act=(D(2027, 1, 2), None))
        b = mk(s, p.pjt_seq, "B 후속", st, frm=D(2027, 1, 11), to=D(2027, 1, 15))
        dep(s, a, b)
        # Over-run 없음: 실적시작 + 기간 − 1 = 01-11 이 이긴다
        pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert (a.fc_from, a.fc_to) == (D(2027, 1, 2), D(2027, 1, 11)) and (b.fc_from, b.fc_to) == (D(2027, 1, 12), D(2027, 1, 16))
        # 기준일이 더 늦으면 기준일
        pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 20))
        assert a.fc_to == D(2027, 1, 20)
        # 유효 Over-run
        patch(monkeypatch, "wk", wk_open_overruns=lambda s, pjt_seq, effective_only=True: [
            {"task_key": a.task_key, "overrun_days": 21, "expect_finish": D(2027, 1, 31)}])
        pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert a.fc_to == D(2027, 1, 31) and b.fc_from == D(2027, 2, 1) and b.fc_to == D(2027, 2, 5)


def test_forecast_overrun_on_not_started_adds_days_and_done_has_no_float(db, monkeypatch):
    """# 02 7.5 시작 전 + Over-run: 예상완료 = 예상시작 + 기간 − 1 + 추가 일수. # 02 7.6 완료된 작업은 여유를 비우고 크리티컬에서 뺀다."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC4")
        done = mk(s, p.pjt_seq, "끝남", st, frm=D(2026, 12, 1), to=D(2026, 12, 10), rate=100, act=(D(2026, 12, 2), D(2026, 12, 20)))
        x = mk(s, p.pjt_seq, "X", st, frm=D(2027, 1, 10), to=D(2027, 1, 14))
        dep(s, done, x)
        patch(monkeypatch, "wk", wk_open_overruns=lambda s, pjt_seq, effective_only=True: [
            {"task_key": x.task_key, "overrun_days": 3, "expect_finish": None}])
        pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert (done.fc_from, done.fc_to, done.total_float, bool(done.is_critical)) == (D(2026, 12, 2), D(2026, 12, 20), None, False)
        assert (x.fc_from, x.fc_to) == (D(2027, 1, 10), D(2027, 1, 17))  # 5일 + 3일


def test_forecast_unit_due_date_makes_earlier_unit_critical(db, monkeypatch):
    """# 02 7.6 호기 출하 마일스톤의 납품예정일을 뒤 계산의 기한으로 넣는다. 앞선 호기의 납기 위험이 마지막 호기에 가려지지 않는다.
    호기별 납기 여유 = 납품예정일 − 출하 마일스톤 예상완료(`unit_forecast`)."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC5")
        p1 = mk(s, p.pjt_seq, "제작1", st, frm=D(2027, 1, 5), to=D(2027, 1, 14), unit_seq=1)
        s1 = mk(s, p.pjt_seq, "출하1", st, frm=D(2027, 1, 15), to=D(2027, 1, 15), ms=True, proc="출하", unit_seq=1)
        p2 = mk(s, p.pjt_seq, "제작2", st, frm=D(2027, 1, 20), to=D(2027, 1, 29), unit_seq=2)
        s2 = mk(s, p.pjt_seq, "출하2", st, frm=D(2027, 1, 30), to=D(2027, 1, 30), ms=True, proc="출하", unit_seq=2)
        dep(s, p1, s1)
        dep(s, p2, s2)
        patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: [{"unit_seq": 1, "due_date": D(2027, 1, 12)},
                                                                   {"unit_seq": 2, "due_date": D(2027, 3, 31)}])
        out = pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert (s1.fc_to, s1.total_float, bool(s1.is_critical)) == (D(2027, 1, 15), -3, True)
        assert (p1.total_float, bool(p1.is_critical)) == (-3, True)                  # 호기 1 사슬 전체가 음수 여유
        assert (s2.fc_to, s2.total_float) == (D(2027, 1, 30), 0) and bool(s2.is_critical)   # 프로젝트 끝(기한 없음)
        u = {x["unit_seq"]: x for x in out["units"]}
        assert (u[1]["due_float"], u[1]["fc_to"], u[1]["task_key"]) == (-3, D(2027, 1, 15), s1.task_key)
        assert u[2]["due_float"] == 60 and u[2]["due_date"] == D(2027, 3, 31)
        assert [x["unit_seq"] for x in pj.unit_forecast(s, pjt_seq=p.pjt_seq)] == [1, 2]  # `unit_forecast`는 저장된 값을 읽는다


def test_forecast_skips_closed_projects(db):
    """# 02 7.5 프로젝트가 홀드·종료면 계산하지 않는다."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC6")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 3, 1), to=D(2027, 3, 10))
        p.mgmt_status_cd = code("2002", "홀드", session=s)
        out = pj.recalc_forecast(s, pjt_seq=p.pjt_seq, base_date=D(2027, 1, 5))
        assert out["changed_rows"] == 0 and a.fc_from is None and p.forecast_at is None


def test_forecast_uses_today_by_default(db):
    """# 02 9.2 기준일 기본은 `clock.today()`."""
    with db() as s:
        p, r, st = _chain(s, "TST-FC7")
        a = mk(s, p.pjt_seq, "A", st, frm=D(2027, 1, 1), to=D(2027, 1, 3))
        with clock.freeze(datetime(2027, 1, 18, 6, 0)):
            pj.recalc_forecast(s, pjt_seq=p.pjt_seq)
        assert a.fc_from == D(2027, 1, 18) and a.fc_to == D(2027, 1, 20) and p.forecast_at == datetime(2027, 1, 18, 6, 0)
