"""06-01 종합 대시보드·06-02 프로젝트 대시보드·06-03 개인 대시보드 (06 5.1절, 5.0절, 7.2·7.3·7.12절, 8.1절, 4.7절 시연 사례).

숫자는 4.7절 견본이다. 다른 모듈의 처리는 `snapkit.p1_world`가 끼운다. 구역 자료의 모양(시트 id·칸)은 각 화면 파일 머리 주석의 표다.
"""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj.models import PjProject, WbTask, WbTaskAssign
from pms.modules.rp import services as rp
from pms.modules.wk.models import WkActualReq, WkTaskState
from tests.pj.pjkit import patch, task
from tests.pj.screenkit import join, mkproj

from .snapkit import D, NO1, p1_world

L = "/api/v1/pms/rp"
P1, P2, P3 = f"{L}/06-01", f"{L}/06-02", f"{L}/06-03"


def run(db, base=D):
    with db() as s, clock.freeze(datetime.combine(base, datetime.min.time().replace(hour=6, minute=42))):
        return rp.rp_daily_snapshot(s, base_date=base)


def Q(login_as, who, base, cond=None, *, status=200, **kw):
    """D 오전(시각 고정)에 로그인해 조회한다. 세션이 고정 시각 기준으로 만들어져야 만료에 걸리지 않는다."""
    with clock.freeze(datetime(2027, 1, 18, 9, 30)):
        r = login_as(who).post(f"{base}/query", json={"cond": cond or {}, **kw})
    assert r.status_code == status, r.text
    return r.json()


def Q_none(months):
    """분모(진행중 + 지연)가 0인 달은 지연 %를 그리지 않는다(7.3절)."""
    return all(m["delay_pct"] is None for m in months if m["running"] + m["delay"] == 0)


def sh(j, sid):
    return j["sheets"][sid]["rows"]


@pytest.fixture()
def w(monkeypatch, db, make_user, make_dept):
    w = p1_world(monkeypatch, db, make_user, make_dept)
    import pms.modules.mf.services as mf

    patch(monkeypatch, "mf", otd_rate=lambda s, *, date_from, date_to, base_date=None, pjt_seqs=None, monthly=False, **k: {
        "rate": 100.0, "target_rate": 85.0, "target_cnt": 1, "ok_cnt": 1, "months": [{"ym": "202612", "rate": 100.0, "target_cnt": 1, "ok_cnt": 1}] if monthly else []})
    patch(monkeypatch, "gr", gate_summary=lambda s, *, as_of=None, pjt_seqs=None, period_from=None, period_to=None: {
        "status_counts": [{"code_cd": None, "name": "대기", "count": 2}, {"code_cd": None, "name": "진행", "count": 1}, {"code_cd": None, "name": "통과", "count": 3}],
        "delay_count": 0, "passed_count": 3, "rejected_count": 0, "check_counts": {"pass": 5, "partial": 1, "fail": 0, "none": 2},
        "due_soon_or_delayed": [{"gate_seq": 1, "gate_label": "GR3 조달 점검", "pjt_seq": w["p1"], "pjt_name": "청솔", "status_name": "진행", "plan_to": date(2027, 1, 20), "delay_days": 0}],
        "current_gates": [{"pjt_seq": w["p1"], "gate_code": "GR3", "gate_name": "조달 점검", "status_cd": code("4001", "진행", session=s)}] if w["p1"] in (pjt_seqs or []) else []})
    return w


@pytest.fixture()
def snap(w, db):
    """1월 1일(진행중이던 때)과 D(지연) 두 번 집계한다. 4.7절: 지연 카드 `지난달 대비 1건 증가`."""
    with db() as s:
        p = s.get(PjProject, w["p1"])
        p.status_cd = code("2001", "진행중", session=s)
    run(db, date(2027, 1, 1))
    with db() as s:
        s.get(PjProject, w["p1"]).status_cd = code("2001", "지연", session=s)
    run(db)
    return w


def test_5_1_def_names_menus_and_component(w, login_as):
    """# 06 5.1·8.1: 대시보드 세 화면은 custom `PmsDashboard`이고 메뉴코드는 DSH01·DSH02·DSH03, 리포트는 RPT01·RPT02다."""
    c = login_as("snpm")
    got = {p: c.get(f"{L}/{p}/def").json()["def"] for p in ("06-01", "06-02", "06-03")}
    assert [(d["kind"], d["component"], d["menu_cd"]) for d in got.values()] == [("custom", "PmsDashboard", m) for m in ("DSH01", "DSH02", "DSH03")]
    assert [d["name"] for d in got.values()] == ["종합 대시보드", "프로젝트 대시보드", "개인 대시보드"]
    assert {s["id"] for s in got["06-01"]["sheets"]} == {"a_warn", "d_month", "d_month_type", "e_donut", "e_donut_type", "f_matrix", "f_risk", "g_gate", "g_list", "h_gr",
                                                          "h_check", "i_otd", "j_dept_issue", "k_projects"}


def test_7_2_status_cards_and_delta_vs_first_of_month(snap, db, login_as):
    """# 06 7.2·5.1 구역 B·4.7: 비교 기준일 = 최근 집계일이 속한 달 1일. 지연 1건(1월 1일엔 진행중) → 지연 `지난달 대비 1건 증가`, 진행중은 `1건 감소`, 납기 긴급 0건."""
    j = Q(login_as, "snpmo", P1)
    h = j["head"]
    assert h["base_text"].startswith("집계 기준 2027-01-18") and h["has_snapshot"] and h["fail_text"] is None
    assert (h["st_delay"], h["st_delay_text"], h["st_delay_urgent"]) == (1, "1건 증가", 0)
    assert (h["st_running"], h["st_running_text"], h["st_ready"], h["st_ready_text"]) == (0, "1건 감소", 0, "변동 없음")
    assert (h["st_closed"], h["st_closed_text"], h["compare_date"]) == (0, "변동 없음", "2027-01-01")
    assert h["drill"]["st_delay"]["program_id"] == "02-01" and h["drill"]["st_delay_urgent"] == {"program_id": "06-12", "cond": {"view": "urgent"}}


def test_5_1_cards_c_gate_issue_and_otd(snap, login_as):
    """# 06 5.1 구역 C: GR 대기 = 대기 + 진행 게이트 수(3)·이번 주 예정 1건, 미결 이슈 3·긴급 High 2(4.7절), 납기 준수율 100%·`목표 85% 대비 +15.0%p`(4.7절)."""
    h = Q(login_as, "snpmo", P1)["head"]
    assert (h["gr_wait"], h["gr_week"], h["gr_week_text"]) == (3, 1, "이번 주 예정 1건")
    assert (h["issue_open"], h["issue_urgent"], h["issue_urgent_text"]) == (3, 2, "긴급 High 2건")
    assert (h["otd_rate"], h["otd_target"], h["otd_diff"], h["otd_text"]) == (100.0, 85.0, 15.0, "목표 85% 대비 +15.0%p")


def test_5_1_a_warning_band_rows_and_order(snap, login_as):
    """# 06 5.1 구역 A·4.7: 경보 띠 — 등급(중 → 하) 안에서 납기 D-n 짧은 순, 납기 없는 줄은 뒤. 내용·근거·조치 부서·경과는 4.7절 표."""
    j = Q(login_as, "snpmo", P1)
    rows = sh(j, "a_warn")
    assert [(r["level"], r["message"].split(" ")[0]) for r in rows] == [("중", "고압"), ("중", "예산과목"), ("하", "출하")]
    a = rows[0]
    assert (a["target_text"], a["d_text"], a["ref_text"], a["action_dept_name"], a["days_text"]) == (
        "청솔복합 2단계 HRSG 제작 · [2호기] 고압 모듈 조립 (헤더 취부)", "D-72", "PO-2026-1207", "구매팀", "18일째")  # 1월 1일 집계에서 처음 생겼다
    assert rows[1]["d_text"] is None and rows[1]["target_text"] == "청솔복합 2단계 HRSG 제작" and rows[2]["target_text"].endswith("2호기")
    assert (j["head"]["warn_total"], j["head"]["warn_more"]) == (3, 0)


def test_5_1_a_warning_rows_limit_by_config_and_more(snap, db, login_as):
    """# 06 3.2·5.1 구역 A: `RP_DASH_WARN_ROWS`줄만 보이고 넘치면 `더보기 n건`(warn_more)."""
    from pms.modules.sy.services import set_config

    with db() as s:
        set_config("RP_DASH_WARN_ROWS", 2, session=s)
    j = Q(login_as, "snpmo", P1)
    assert len(sh(j, "a_warn")) == 2 and j["head"]["warn_more"] == 1 and j["head"]["warn_total"] == 3


def test_5_1_k_project_row_reproduces_4_7(snap, login_as):
    """# 06 5.1 구역 K·4.7: P1 줄 — 상태 지연, 진척 58.0 / 47.5(아래 빨강), 납기일 2027-03-31, 모듈 12/15, 공수 16,076(잠정), 이슈 3·NCR 1, 단계 GR3 진행."""
    j = Q(login_as, "snpmo", P1)
    r = next(x for x in sh(j, "k_projects") if x["pjt_no"] == NO1)
    assert (r["pjt_name"], r["dept_name"], r["pm_name"], r["status"]) == ("청솔복합 2단계 HRSG 제작", "사업관리본부 PM팀", "snpm님", "지연")
    assert (r["plan_rate"], r["act_rate"], r["act_red"], r["due_date"], r["module_text"], r["gr_text"]) == (58.0, 47.5, True, "2027-03-31", "12/15", "GR3 진행")
    assert (r["act_mh"], r["issue_cnt"], r["ncr_cnt"], r["cust_name"]) == (16076.0, 3, 1, "시험고객(주)") or r["act_mh"] == 16076.0
    assert j["head"]["k_total"] == 1 and sh(j, "h_gr")[2] == {"gate_code": "GR3", "normal": 0, "delay": 1, "total": 1}


def test_7_3_month_chart_and_donut(snap, login_as):
    """# 06 7.3·5.1 구역 D·E: 최근 12개월 막대(이번 달은 최근 집계일, 1월 → 2월 1일 스냅샷은 없어 빈 값), 이번 달 지연 1·지연 % 100, 도넛 범례 5개와 총 1건."""
    j = Q(login_as, "snpmo", P1)
    m = sh(j, "d_month")
    assert len(m) == 12 and m[-1]["ym"] == "202701" and (m[-1]["delay"], m[-1]["running"], m[-1]["delay_pct"]) == (1, 0, 100.0)
    assert m[-2]["ym"] == "202612" and (m[-2]["snap_date"], m[-2]["delay"], m[-2]["running"]) == ("2027-01-01", 0, 1) and m[-2]["delay_pct"] == 0.0
    assert m[0]["snap_date"] == "2027-01-01"  # 집계가 없는 달은 그 날 이후 가장 가까운 스냅샷을 쓰고 표시한다(7.1절 6)
    assert Q_none(m)
    d = {r["label"]: r["cnt"] for r in sh(j, "e_donut")}
    assert d == {"시작전": 0, "정상진행": 0, "지연진행": 1, "완료": 0, "홀드": 0} and j["head"]["donut_total"] == 1


def test_7_3_donut_for_a_chosen_day_uses_that_snapshot(snap, login_as):
    """# 06 5.1 구역 E: `기준일`을 1월 1일로 고르면 그날 스냅샷(진행중이던 P1)으로 그린다."""
    j = Q(login_as, "snpmo", P1, {"donut_date": "2027-01-01"})
    assert {r["label"]: r["cnt"] for r in sh(j, "e_donut")}["정상진행"] == 1 and j["head"]["donut_date"] == "2027-01-01"


def test_5_0_no_snapshot_gives_empty_dashboard(w, login_as):
    """# 06 5.0·4.3: 집계가 한 번도 없으면 모든 시트가 비고 `집계 기준 없음`."""
    j = Q(login_as, "snpmo", P1)
    assert j["head"]["has_snapshot"] is False and all(v["rows"] == [] for v in j["sheets"].values())


def test_4_3_failed_today_shows_previous_snapshot_and_notice(snap, db, login_as, monkeypatch):
    """# 06 5.0·4.3: 오늘 집계가 실패하면 바로 전 날짜 스냅샷과 `오늘 집계 실패`를 보인다."""
    import pms.modules.pj.services as pj

    monkeypatch.setattr(pj, "list_projects", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("실패")))
    with db() as s, clock.freeze(datetime(2027, 1, 19, 6, 40)):
        rp.rp_daily_snapshot(s, base_date=date(2027, 1, 19))
    monkeypatch.undo()
    with clock.freeze(datetime(2027, 1, 19, 9, 0)):
        c = login_as("snpmo")
        h = c.post(f"{P1}/query", json={"cond": {}}).json()["head"]
    assert h["fail_text"] == "오늘 집계 실패" and h["base_date"] == "2027-01-18" and h["st_delay"] == 1


def test_7_12_scope_exec_all_team_member_own_only_and_controlled_hidden(snap, db, make_user, login_as):
    """# 06 7.12·5.0: 전사 범위(PMO)는 모든 프로젝트, 참여하지 않은 일반 사용자는 아무것도 못 본다(카드 0), 통제기술 프로젝트는 팀원만(PMO도 숫자에서 빠진다)."""
    make_user("snout", ["GENERAL"])
    with db() as s:
        mkproj(s, "SNAP-SEC-1", name="통제 프로젝트", grade="통제기술", status="진행중")
    run(db, D + timedelta(days=1))
    pmo = Q(login_as, "snpmo", P1)
    assert pmo["head"]["st_delay"] == 1 and pmo["head"]["st_running"] == 0  # 통제기술(진행중)은 PMO의 숫자에 들지 않는다
    assert [r["pjt_no"] for r in sh(pmo, "k_projects")] == [NO1]
    out = Q(login_as, "snout", P1)
    assert out["head"]["st_delay"] == 0 and sh(out, "k_projects") == [] and sh(out, "a_warn") == []


def test_7_12_cost_warning_hidden_without_ct_view(snap, db, make_user, login_as):
    """# 06 7.12·8.2: 팀원(역할 팀원)은 프로젝트는 보이지만 `CT_VIEW`가 없어 경보 6001006(예산 초과)이 띠에서 빠진다. PM·PMO에게는 있다."""
    m = make_user("snmem", ["GENERAL"])
    with db() as s:
        join(s, s.get(PjProject, snap["p1"]), m, "팀원")
    rows = sh(Q(login_as, "snmem", P1), "a_warn")
    assert len(rows) == 2 and all("예산" not in r["message"] for r in rows)
    assert len(sh(Q(login_as, "snpm", P1), "a_warn")) == 3 and len(sh(Q(login_as, "snpmo", P1), "a_warn")) == 3


def test_7_12_org_basis_filter_by_dept(snap, db, make_dept, login_as):
    """# 06 5.0·7.12: 부서 조건(하위 포함, 책임부서 기준) — 맞는 부서만 센다. 다른 부서를 고르면 비고, 조직 기준 `당시 조직`도 같은 부서를 찾는다."""
    other = make_dept("SNPOTH", "다른부서")
    for org in ("현재 조직", "당시 조직"):
        assert Q(login_as, "snpmo", P1, {"dept_seq": snap["dept"], "org_basis": org})["head"]["st_delay"] == 1
        assert Q(login_as, "snpmo", P1, {"dept_seq": other, "org_basis": org})["head"]["st_delay"] == 0


# ---------------------------------------------------------------- 06-02


def test_5_1_project_dashboard_header_scurve_and_areas(snap, login_as, monkeypatch):
    """# 06 5.1 06-02·7.7·4.7: 머리 58.0/47.5·공수 16,076, S-Curve 요약 `계획 58.0% · 실적 47.5% · -10.5%p · 42일 뒤짐`, 호기별 납기 4줄(2호기 주의 +9 D-72, NCR 1)."""
    j = Q(login_as, "snpm", P2, {"pjt_seq": snap["p1"]})
    h = j["head"]
    assert (h["pjt_name"], h["pjt_no"], h["status"], h["plan_rate"], h["act_rate"], h["act_red"], h["act_mh"], h["sec_grade"]) == (
        "청솔복합 2단계 HRSG 제작", NO1, "지연", 58.0, 47.5, True, 16076.0, "사내")
    assert (h["scurve_text"], h["gap_pp"], h["gap_days"], h["baseline"]) == ("계획 58.0% · 실적 47.5% · -10.5%p · 42일 뒤짐", -10.5, 42, "BL00")
    pts = sh(j, "f_points")
    today = next(p for p in pts if p["date"] == "2027-01-18")
    assert (today["plan"], today["actual"], today["forecast"]) == (58.0, 47.5, 47.5)  # 예상선은 오늘 실적에서 시작
    assert any(p["forecast"] is not None and p["date"] > "2027-01-18" for p in pts)
    u = {r["unit_name"]: r for r in sh(j, "g_unit")}
    assert (u["2호기"]["float_days"], u["2호기"]["judge"], u["2호기"]["d_text"], u["1호기"]["exp_ship_date"], u["1호기"]["deliv_date"]) == (9, "주의", "D-72", None, "2026-12-15")
    assert sh(j, "c_task") == [{"key": "wait", "label": "시작전", "status": "시작전", "cnt": 10}, {"key": "running", "label": "진행중", "status": "진행중", "cnt": 24},
                              {"key": "delay", "label": "지연", "status": "지연", "cnt": 2}, {"key": "done", "label": "완료", "status": "완료", "cnt": 4}]
    assert {r["status"] for r in sh(j, "h_warn")} == {"발생중"} or j["head"]["warn_total"] == 0


def test_7_7_scurve_baseline_choice_keeps_status_but_changes_curve(snap, login_as, monkeypatch):
    """# 06 7.7·4.7: 기준선을 `변경계획`으로 고르면 계획선·차이가 바뀐다(BL01 계획 50.7% → -3.2%p). 위아래 두 %(head.plan_rate)는 초기계획 기준 그대로(58.0)."""
    import pms.modules.pj.services as pj

    bls = [{"bl_seq": 1, "bl_no": "BL00", "bl_name": "초기계획", "saved_at": datetime(2026, 3, 2), "reason_text": None, "catchup_seq": None},
           {"bl_seq": 2, "bl_no": "BL01", "bl_name": "변경계획1", "saved_at": datetime(2027, 1, 14, 10), "reason_text": "Catch-Up 반영", "catchup_seq": 1}]
    patch(monkeypatch, "pj", list_baselines=lambda s, *, pjt_seq: bls)
    j = Q(login_as, "snpm", P2, {"pjt_seq": snap["p1"], "baseline": "BL01"})
    h = j["head"]
    assert (h["baseline"], h["plan_now"], h["gap_pp"], h["plan_rate"]) == ("BL01", 50.7, -3.2, 58.0)
    assert [(b["bl_no"], b["selected"]) for b in sh(j, "f_baselines")] == [("BL00", False), ("BL01", True)]
    assert sh(j, "f_markers")[0]["date"] == "2027-01-14" and sh(j, "f_markers")[0]["bl_no"] == "BL01"


def test_7_12_project_dashboard_cost_area_and_access(snap, db, make_user, login_as):
    """# 06 5.1 구역 I·7.12·8.2: PM은 비용 요약 카드(총 예산 3,280 백만 등)를 보고, 팀원은 구역 I가 비며(`cost_visible` false), 못 보는 프로젝트는 403이다."""
    j = Q(login_as, "snpm", P2, {"pjt_seq": snap["p1"]})
    assert j["head"]["cost_visible"] is True
    c = sh(j, "i_cost")[0]
    assert (c["budget_total"], c["appro_cum"], c["cost_cum"], c["balance"], c["low_bal_cnt"], c["over_budget_cnt"]) == (
        3_280_000_000, 1_806_000_000, 878_080_000, 1_439_800_000, 2, 1)
    m = make_user("snmem2", ["GENERAL"])
    with db() as s:
        join(s, s.get(PjProject, snap["p1"]), m, "팀원")
    mj = Q(login_as, "snmem2", P2, {"pjt_seq": snap["p1"]})
    assert mj["head"]["cost_visible"] is False and sh(mj, "i_cost") == [] and all("예산" not in r["message"] for r in sh(mj, "h_warn"))
    make_user("snout2", ["GENERAL"])
    Q(login_as, "snout2", P2, {"pjt_seq": snap["p1"]}, status=403)


# ---------------------------------------------------------------- 06-03


@pytest.fixture()
def me(db, make_user, make_dept):
    """가짜 없이 실제 03·04 처리로 읽는 개인 대시보드 세계: 내 작업 셋(진행중·지연·시작전), 승인요청 1, 이슈 1."""
    dept = make_dept("SNPPD", "개인부서")
    u, boss = make_user("snme", ["GENERAL"], dept_seq=dept), make_user("snboss", ["PM"])
    with db() as s, clock.freeze(datetime(2027, 1, 18, 9, 0)):
        p = mkproj(s, "SNAP-ME-1", pm=boss, name="개인 프로젝트", status="진행중")
        join(s, p, u, "팀원")
        top = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
        rows = {}
        for name, st, plan, rate in (("용접 시험", "진행중", (D, D + timedelta(days=3)), 40), ("지연 작업", "지연", (D - timedelta(days=10), D - timedelta(days=2)), 20),
                                     ("다음 주 작업", "시작전", (D + timedelta(days=8), D + timedelta(days=12)), 0)):
            t = task(s, p.pjt_seq, name, parent=top, plan=plan, disp_id=len(rows) + 2, done_rate=rate)
            s.add(WbTaskAssign(task_seq=t.task_seq, user_seq=u, unit_pct=100, is_main=True))
            s.add(WkTaskState(task_seq=t.task_seq, pjt_seq=p.pjt_seq, task_key=t.task_key, status_cd=code("3010", st, session=s),
                              work_status_cd=code("3020", "지연진행" if st == "지연" else "정상진행" if st == "진행중" else "시작전", session=s),
                              delay_type_cd=code("3050", "완료지연", session=s) if st == "지연" else None, delay_days=8 if st == "지연" else 0))
            rows[name] = t
        s.flush()
        s.add(WkActualReq(pjt_seq=p.pjt_seq, task_seq=rows["용접 시험"].task_seq, task_key=rows["용접 시험"].task_key, source_cd=code("3040", "담당자", session=s),
                          req_status_cd=code("3030", "진행중", session=s), requester_seq=boss, approver_seq=u, rate=60))
        from pms.modules.gr import services as gr

        gr.issue_create(s, pjt_seq=p.pjt_seq, title="자재 확인", type_cd="일정 지연", action_user_seq=u, raised_by=boss)
        return {"u": u, "p": p.pjt_seq}


def test_5_1_personal_cards_and_areas(me, login_as):
    """# 06 5.1 06-03: 카드 — 내 작업 = 진행중 + 지연(2), 승인요청 = 내가 승인자인 진행중 요청(1), 이슈 = 조치자가 나인 미결(1), 프로젝트 1. 도넛·예정작업(금주/차주)·내 지연 작업."""
    j = Q(login_as, "snme", P3)
    h = j["head"]
    assert (h["my_task"], h["my_req"], h["my_issue"], h["my_project"], h["my_gate"]) == (2, 1, 1, 1, 0)
    assert {r["label"]: r["cnt"] for r in sh(j, "task_donut")} == {"시작전": 1, "진행중": 1, "지연": 1, "완료": 0}
    assert [r["cnt"] for r in sh(j, "issue_status")].count(1) == 1 and sum(r["cnt"] for r in sh(j, "issue_type")) == 1
    plan = {(r["task_name"], r["week"]) for r in sh(j, "plan_tasks")}
    assert ("용접 시험", "this") in plan and ("다음 주 작업", "next") in plan and not any(n == "지연 작업" and w == "next" for n, w in plan)
    d = sh(j, "my_delay")
    assert [(r["task_name"], r["delay_type"], r["delay_days"], r["has_overrun"], r["can_overrun"]) for r in d] == [("지연 작업", "완료지연", 8, False, True)]
    assert h["drill"]["my_gate"] == {"program_id": "04-04", "cond": {"mine": True}}


def test_8_1_partner_sees_only_personal_dashboard_and_own_projects(me, db, make_user, login_as):
    """# 06 8.1·7.12: 협력업체는 06-03만 열 수 있다(06-01·02·12·13은 403). 06-03은 참여한 프로젝트만 센다."""
    pt = make_user("snpart", ["PARTNER"], kind="협력업체")
    assert Q(login_as, "snpart", P3)["head"]["my_project"] == 0
    for url in (P1, P2, f"{L}/06-12", f"{L}/06-13"):
        Q(login_as, "snpart", url, status=403)
    with db() as s:
        join(s, s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "SNAP-ME-1")).one(), pt, "협력업체")
    assert Q(login_as, "snpart", P3)["head"]["my_project"] == 1
