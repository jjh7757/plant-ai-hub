"""06 현황 집계 계산(`calc_services`) — MES 06 7.17절(현황 계산)·7.18절 1단계. 시험 공장 TP1, 오늘 = 2027-01-19, 어제 = 2027-01-18(`conftest`)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select

from plant_common.codes import code

from mes.modules.cl.models import ClGauge
from mes.modules.rp import calc_services as calc
from mes.modules.rp.calc_services import Snap, crew_rows, plan_rows, qi_view, rp_build, unit_rows, wo_rows
from mes.modules.rp.models import RpCrewDay, RpPlanDay, RpQiDay, RpUnitDay, RpWoDay
from mes.modules.wo.services import wo_late_of

from ..pp.helpers import set_env
from .helpers import NOW, PAST, TODAY, joints, ncr, nde, plan, req, setup, wo


def _plan_row(s, tp1, p, day=TODAY):
    return next(r for r in plan_rows(Snap(s, tp1, day)) if r["plan_seq"] == p.plan_seq)


def test_progress_demo_five_workorders_40_to_60(db, make_plant):  # 06 7.17 생산계획 진행률, 10.2: WBS 4.5.3의 작업지시 5건 — 완료 2건 40% → 3건 60%
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        ws = [wo(s, p, f"TRP10000{i}", st, step=i * 10) for i, st in enumerate(["완료", "완료", "진행", "배분", "접수"], start=1)]
        # 재작업지시는 분자·분모에서 뺀다(02-05, IF-PMS-06). 완료된 재작업지시가 있어도 40%다
        wo(s, p, "TRP100009", "완료", rework_of=ws[0])
        r = _plan_row(s, ids.plant, p)
        assert (r["wo_total"], r["wo_done"], r["wo_rework"], r["progress_pct"]) == (5, 2, 1, Decimal("40.0"))
        u = unit_rows(Snap(s, ids.plant, TODAY))[0]
        assert (u["unit_no"], u["plan_cnt"], u["wo_total"], u["wo_done"], u["progress_pct"]) == ("T-RP-U1", 1, 5, 2, Decimal("40.0"))
        assert (u["wo_in_progress"], u["wo_dispatched"], u["wo_received"], u["wo_rework"]) == (1, 1, 1, 1)
        ws[2].status = code("2501", "완료", session=s)  # 진행 → 완료: 3건 60%
        s.flush()
        r = _plan_row(s, ids.plant, p)
        assert (r["wo_total"], r["wo_done"], r["progress_pct"]) == (5, 3, Decimal("60.0"))
        assert unit_rows(Snap(s, ids.plant, TODAY))[0]["progress_pct"] == Decimal("60.0")


def test_canceled_and_rework_are_out_of_denominator(db, make_plant):  # 06 7.17 진행률: 재작업지시·취소는 분모에서 뺀다(02-05와 같다)
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        a = wo(s, p, "TRP200001", "완료", step=10)
        wo(s, p, "TRP200002", "취소", step=20)
        wo(s, p, "TRP200003", "배분", step=30)
        wo(s, p, "TRP200004", "배분", rework_of=a)
        r = _plan_row(s, ids.plant, p)
        assert (r["wo_total"], r["wo_done"], r["wo_rework"], r["progress_pct"]) == (2, 1, 1, Decimal("50.0"))


def test_late_same_as_wo_late_of(db, make_plant):  # 06 7.17 늦음: 02 wo_late_of와 같은 구분·일수
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        a = wo(s, p, "TRP300001", "배분", start=date(2027, 1, 17), end=date(2027, 1, 21))  # 시작늦음 2일
        b = wo(s, p, "TRP300002", "진행", step=20, start=date(2027, 1, 15), end=date(2027, 1, 17))  # 종료늦음 2일
        c = wo(s, p, "TRP300003", "배분", step=30)  # 정상
        rows = {r["erp_wo_no"]: r for r in wo_rows(Snap(s, ids.plant, TODAY))}
        assert (rows["TRP300001"]["late_name"], rows["TRP300001"]["late_days"]) == ("시작늦음", 2)
        assert (rows["TRP300002"]["late_name"], rows["TRP300002"]["late_days"]) == ("종료늦음", 2)
        assert rows["TRP300003"]["late_name"] == "정상"
        for w in (a, b, c):
            lt = wo_late_of(w.wo_seq, TODAY, session=s)
            assert (rows[w.erp_wo_no]["late_kind"], rows[w.erp_wo_no]["late_days"]) == (lt["late_kind"], lt["days"])
        past = {r["erp_wo_no"]: r for r in wo_rows(Snap(s, ids.plant, PAST))}  # 지난 날: 그날 기준으로 센다
        assert (past["TRP300001"]["late_name"], past["TRP300001"]["late_days"]) == ("시작늦음", 1)


def test_wo_progress_weld_and_nde(db, make_plant):  # 06 7.17 작업지시 진행률: 용접 = 용접/전체, 비파괴검사 = 판정/대상, 공정완료·완료 = 100, 그 밖은 비운다
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        weld = wo(s, p, "TRP400001", "진행", step=10)
        ndew = wo(s, p, "TRP400002", "배분", proc="P70", step=20)
        other = wo(s, p, "TRP400003", "배분", proc="P90", step=30)
        done = wo(s, p, "TRP400004", "공정완료", proc="P60", step=40)
        js = joints(s, weld, ["용접", "취부", "합격"])
        nde(s, js[0], "합격")
        nde(s, js[1], "대기")
        nde(s, js[2], "불합격")
        rows = {r["erp_wo_no"]: r for r in wo_rows(Snap(s, ids.plant, TODAY))}
        w = rows["TRP400001"]  # 용접된 이음(용접·검사대기·합격·불합격·보수) 2/3
        assert (w["joint_welded"], w["joint_total"], w["progress_pct"]) == (2, 3, Decimal("66.7"))
        n = rows["TRP400002"]  # 판정(요구 상태가 대기가 아님) 2/3
        assert (n["nde_judged"], n["nde_target"], n["progress_pct"]) == (2, 3, Decimal("66.7"))
        o = rows["TRP400003"]  # 이음이 없는 공정은 진척을 셀 단위가 없다 → 이음·검사 칸이 비어 있다
        assert (o["joint_total"], o["nde_target"]) == (None, None)
        assert rows["TRP400004"]["progress_pct"] == Decimal("100.0")
        # 재작업지시는 보수 이음(wd_repair)으로 센다: 보수가 없으면 대상 0
        rw = wo(s, p, "TRP400005", "배분", rework_of=weld)
        assert next(r for r in wo_rows(Snap(s, ids.plant, TODAY)) if r["wo_seq"] == rw.wo_seq)["joint_total"] == 0
        # 계획 줄의 이음 진행: 용접 2/3, 판정(R0 합격·불합격) 2/3, 합격 1, 불합격 1
        pr = _plan_row(s, ids.plant, p)
        assert (pr["joint_total"], pr["joint_welded"], pr["joint_judged"], pr["joint_pass"], pr["joint_fail"]) == (3, 2, 2, 1, 1)


def _pass_fixture(s, tp1):
    p = plan(s, tp1)
    w = wo(s, p, "TRP500001", "진행")
    a, b, c, d, e = joints(s, w, ["합격", "합격", "불합격", "검사대기", "합격"])
    nde(s, a, "불합격")  # A: 첫 판정 불합격 → 보수 뒤 지금은 합격
    nde(s, b, "합격")
    nde(s, c, "불합격")
    nde(s, d, "대기")  # 판정 전 — 세지 않는다
    nde(s, e, "합격", judged=datetime(2026, 11, 1, 9, 0))  # 기간(기준일 − 30일) 밖
    return p


def test_pass_rate_basis_first_judgement(db, make_plant):  # 06 7.17 합격률 `첫판정`: 기간 안에 판정된 R0 요구로 이음 단위
    ids = setup(db, make_plant)
    with db() as s:
        _pass_fixture(s, ids.plant)
        c = qi_view(Snap(s, ids.plant, TODAY))["counts"]
        assert (c["joints_judged"], c["joints_pass"], c["joints_fail"], c["pass_rate"]) == (3, 1, 2, Decimal("33.3"))


def test_pass_rate_basis_final(db, make_plant):  # 06 7.17 합격률 `최종`: 이음의 지금 상태로 센다(A는 보수 뒤 합격)
    ids = setup(db, make_plant)
    set_env(db, "rp.pass_basis", "최종")
    with db() as s:
        _pass_fixture(s, ids.plant)
        v = qi_view(Snap(s, ids.plant, TODAY))
        c = v["counts"]
        assert v["basis"] == "최종" and (c["joints_judged"], c["joints_pass"], c["joints_fail"], c["pass_rate"]) == (3, 2, 1, Decimal("66.7"))
        g = v["rates"]  # 탭: 프로젝트·호기·품목·검사 방법별
        assert len(g) == 1 and (g[0]["method"] if "method" in g[0] else "RT") == "RT" and (g[0]["judged"], g[0]["pass"], g[0]["fail"]) == (3, 2, 1)
        assert g[0]["pass_rate"] == Decimal("66.7")


def test_open_ncr_counts(db, make_plant):  # 06 7.17 미결 부적합: 번호가 있고(초안 제외) 종결이 아닌 것 — 05 open_ncr와 같은 기준
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        w = wo(s, p, "TRP600001", "진행")
        ncr(s, p, w, "NCR-T-RP-1", status="발행", step="결정대기")
        ncr(s, p, w, "NCR-T-RP-2", status="처리중", step="보수중")
        ncr(s, p, w, "NCR-T-RP-3", status="재검사대기", step="재검사대기")
        ncr(s, p, w, "NCR-T-RP-4", status="종결", step="결정대기", closed_date=date(2027, 1, 15))
        ncr(s, p, w, None, status=None, step="초안", issue=None)  # 초안은 번호가 없다
        v = qi_view(Snap(s, ids.plant, TODAY))
        c = v["counts"]
        assert (c["ncr_issued"], c["ncr_in_process"], c["ncr_retest"]) == (1, 1, 1)
        assert sorted(n["ncr_no"] for n in v["ncrs"]) == ["NCR-T-RP-1", "NCR-T-RP-2", "NCR-T-RP-3"]
        assert _plan_row(s, ids.plant, p)["open_ncr"] == 3
        # 그날 이후에 종결된 부적합은 지난 날에는 미결이다(PAST = 01-18, 종결 01-19)
        ncr(s, p, w, "NCR-T-RP-5", status="종결", step="결정대기", closed_date=date(2027, 1, 19))
        past = qi_view(Snap(s, ids.plant, PAST))["counts"]
        assert (past["ncr_issued"], past["ncr_in_process"], past["ncr_retest"]) == (1, 2, 1)  # 05번은 처리중으로 센다


def test_qi_waiting_notice_hold_gauge(db, make_plant, hold_for):  # 06 7.17 검사 요청 대기·통지 기한 지남·H 대기·계측기
    ids = setup(db, make_plant)
    hold_for({"TRP700001", "TRP700003"})
    with db() as s:
        p = plan(s, ids.plant)
        a = wo(s, p, "TRP700001", "배분", start=date(2027, 1, 20))  # 기준일 + 2일 안
        b = wo(s, p, "TRP700002", "배분", step=20, start=date(2027, 1, 20))  # 대기 아님
        wo(s, p, "TRP700003", "배분", step=30, start=date(2027, 1, 30))  # 범위 밖(기준일 + 2일 넘음)
        req(s, p, a, "QR-T-RP-1", "요청")
        req(s, p, a, "QR-T-RP-2", "접수", notice_due=datetime(2027, 1, 19, 9, 0))  # 기한 지남
        req(s, p, b, "QR-T-RP-3", "완료")  # 대기가 아니다
        s.add(ClGauge(gauge_no="T-RP-G1", gauge_name="시험 계측기", gauge_kind=code("5525", "압력계", session=s), plant_seq=ids.plant,
                      range_min=Decimal("0"), range_max=Decimal("10"), unit_name="bar", cycle_months=12,
                      valid_state=code("5528", "미교정", session=s), status=code("5526", "사용", session=s)))
        s.flush()
        v = qi_view(Snap(s, ids.plant, TODAY))
        c = v["counts"]
        assert (c["req_waiting"], c["notice_overdue"], c["hold_wait_wo"], c["gauges_expired"], c["gauges_due"]) == (2, 1, 1, 1, 0)
        assert [r["req_no"] for r in v["waits"]] == ["QR-T-RP-1", "QR-T-RP-2"]
        assert [r["erp_wo_no"] for r in v["holds"]] == ["TRP700001"] and v["gauges"][0]["gauge_no"] == "T-RP-G1"
        # 프로젝트·호기 조건은 탭에만 건다(머리의 수는 공장 합계)
        v2 = qi_view(Snap(s, ids.plant, TODAY), filters={"unit_no": "없는호기"})
        assert v2["waits"] == [] and v2["holds"] == [] and v2["counts"]["req_waiting"] == 2


def test_crew_rows_counts_and_summary(db, make_plant, monkeypatch):  # 06 6.7 rp_crew_day: 배분·진행·공정완료(그날)·완료(그날)·늦음·중단 + 03 pp_day_summary
    ids = setup(db, make_plant)
    monkeypatch.setattr(calc, "pp_day_summary", lambda crew_seq, d, *, session=None: {
        "result_cnt": 4, "labor_hr": Decimal("7.5"), "stop_min": 20, "open_cnt": 1, "call_open_cnt": 2, "call_done_cnt": 3, "proc_done_cnt": 1})
    with db() as s:
        p = plan(s, ids.plant)
        wo(s, p, "TRP800001", "배분", start=date(2027, 1, 17))  # 시작늦음
        wo(s, p, "TRP800002", "진행", step=20, end=date(2027, 1, 17), is_stopped=True)  # 종료늦음·중단
        wo(s, p, "TRP800003", "공정완료", step=30, proc_done_at=datetime(2027, 1, 19, 8, 0))
        wo(s, p, "TRP800004", "완료", step=40, proc_done_at=datetime(2027, 1, 19, 7, 0), done_at=datetime(2027, 1, 19, 9, 0))
        wo(s, p, "TRP800005", "완료", step=50, done_at=datetime(2027, 1, 10, 9, 0))  # 오래전에 완료 — 대상이 아니다
        (r,) = [c for c in crew_rows(Snap(s, ids.plant, TODAY)) if c["crew_seq"] == ids.crew]
        assert (r["wo_dispatched"], r["wo_in_progress"], r["wo_proc_done_day"], r["wo_done_day"]) == (1, 1, 2, 1)  # 공정완료(그날)는 03·04번 둘
        assert (r["late_start"], r["late_end"], r["stopped"]) == (1, 1, 1)
        assert (r["result_cnt"], r["work_mh"], r["stop_min"], r["open_results"], r["calls_open"], r["calls_done"]) == (4, Decimal("7.5"), 20, 1, 2, 3)
        assert r["shift_text"]  # 01 shift_of로 그날 조업을 구한다


def _count(s, model, day, plant):
    return s.scalar(select(func.count()).select_from(model).where(model.work_date == day, model.plant_seq == plant))


def test_rp_build_writes_and_overwrites(db, make_plant):  # 06 7.18 1단계: 같은 기준일을 다시 만들면 그날 행을 지우고 다시 만든다
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        a = wo(s, p, "TRP900001", "완료", step=10, done_at=datetime(2027, 1, 18, 9, 0))
        wo(s, p, "TRP900002", "진행", step=20)
        r = rp_build(PAST, plant_seq=ids.plant, session=s)
        assert r["errors"] == [] and r["rows"]["plan"] == 1 and r["rows"]["unit"] == 1 and r["rows"]["qi"] == 1 and r["rows"]["wo"] == 2
        assert r["rows"]["crew"] >= 1
        pd = s.get(RpPlanDay, (PAST, p.plan_seq))
        assert (pd.wo_total, pd.wo_done, pd.progress_pct) == (2, 1, Decimal("50.0"))
        ud = s.get(RpUnitDay, (PAST, ids.plant, "T-RP-U1"))
        assert (ud.pjt_no, ud.plan_cnt, ud.wo_total, ud.wo_done) == ("T-RP-PJT", 1, 2, 1)
        assert s.get(RpQiDay, (PAST, ids.plant)) is not None
        cd = s.get(RpCrewDay, (PAST, ids.crew))
        assert (cd.wo_in_progress, cd.rebuilt) == (1, False) and cd.built_at == NOW
        wd = s.get(RpWoDay, (PAST, a.wo_seq))
        assert wd.status == "완료" and wd.progress_pct == Decimal("100.0")
        # 원본이 바뀐 뒤 다시 만들면 덮어쓴다(행이 늘지 않는다). 다시 집계 표시
        a.status = code("2501", "진행", session=s)
        s.flush()
        n_before = _count(s, RpWoDay, PAST, ids.plant)
        rp_build(PAST, plant_seq=ids.plant, session=s, rebuilt=True)
        s.expire_all()
        assert _count(s, RpWoDay, PAST, ids.plant) == n_before == 2
        assert s.get(RpPlanDay, (PAST, p.plan_seq)).wo_done == 0 and s.get(RpCrewDay, (PAST, ids.crew)).rebuilt is True
        assert s.get(RpWoDay, (PAST, a.wo_seq)).status == "진행"
        # 다른 날의 행은 건드리지 않는다
        rp_build(date(2027, 1, 17), plant_seq=ids.plant, session=s)
        rp_build(PAST, plant_seq=ids.plant, session=s)
        assert _count(s, RpPlanDay, PAST, ids.plant) == 1


def test_past_day_traces_status_from_history(db, make_plant):  # 06 7.18 1단계: 지난 상태는 02 wo_status_hist의 그날 끝 이력으로 되짚는다
    from ..wo.helpers import add_hist

    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        w = wo(s, p, "TRP950001", "완료", done_at=datetime(2027, 1, 19, 8, 0))
        add_hist(s, w, "수신작성", None, "접수", datetime(2027, 1, 15, 9, 0))
        add_hist(s, w, "시작", "배분", "진행", datetime(2027, 1, 16, 9, 0))
        add_hist(s, w, "수신완료", "진행", "완료", datetime(2027, 1, 19, 8, 0))  # 기준일(01-18) 다음 날 아침이다
        rp_build(PAST, plant_seq=ids.plant, session=s)
        assert s.get(RpWoDay, (PAST, w.wo_seq)).status == "진행"  # 지금은 완료지만 그날 끝에는 진행
        assert s.get(RpPlanDay, (PAST, p.plan_seq)).wo_done == 0
        rp_build(TODAY, plant_seq=ids.plant, session=s)  # 오늘 이후는 지금 상태
        assert s.get(RpPlanDay, (TODAY, p.plan_seq)).wo_done == 1
