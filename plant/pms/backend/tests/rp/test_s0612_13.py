"""06-12 지연 프로젝트, 06-13 지연 작업 (06 5.4절, 7.11·7.12절, 8.1절, 4.7절 견본). 목록 화면: 정의·건수 배지·열·정렬·범위·`Over-run 2주 이상` 배지."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from pms.modules.pj.models import PjProject, WbTask, WbTaskAssign
from tests.pj.pjkit import patch, task
from tests.pj.screenkit import join

from .snapkit import D, NCR_NO, NO1
from .test_dash import Q, L, P1, snap, w, run  # noqa: F401  (픽스처와 도우미를 쓴다)

P12, P13 = f"{L}/06-12", f"{L}/06-13"


def rows(j, sheet="sheet1"):
    return j["sheets"][sheet]["rows"]


# ---------------------------------------------------------------- 06-12


def test_5_4_def_06_12_names_badges_and_columns(w, login_as):
    """# 06 5.4·8.1: 06-12 정의 — 메뉴 RPT01, 건수 배지 지연·조기 경보·납기 긴급·전체, 열 이름은 5.4절 표. 일반 사용자는 메뉴가 없다(403)."""
    d = login_as("snpm").get(f"{P12}/def").json()["def"]
    assert (d["name"], d["kind"], d["menu_cd"]) == ("지연 프로젝트", "조회", "RPT01")
    assert [b["label"] for b in d["badges"]] == ["지연", "조기 경보", "납기 긴급", "전체"]
    assert [f["label"] for f in d["cond"] if not f.get("hidden")] == ["사업부", "부서", "조직 기준", "PM", "기준일"]
    labels = [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")]
    assert labels[:3] == ["프로젝트", "프로젝트번호", "PM"] and "일정 차이(일)" in labels and "납기 위험" in labels and labels[-1] == "미결 이슈"


def test_5_4_delay_projects_tab_reproduces_the_4_7_row(snap, login_as):
    """# 06 5.4·7.11·4.7: `지연` 탭에 P1 한 줄 — 58.0 · 47.5 · -10.5%p, 일정 차이 42일, 지연 작업 2, Over-run 1(2주 이상 1), 가장 가까운 납기 2027-03-31 D-72, 납기 위험 중, NCR 1 · 이슈 3."""
    j = Q(login_as, "snpmo", P12)
    r = rows(j)[0]
    assert j["badges"] == {"delay": 1, "warn": 1, "urgent": 0, "all": 1}
    assert (r["pjt_name"], r["pjt_no"], r["pm_name"], r["dept_name"], r["gr_text"], r["status"]) == (
        "청솔복합 2단계 HRSG 제작", NO1, "snpm님", "사업관리본부 PM팀", "GR3 진행", "지연")
    assert (r["plan_rate"], r["act_rate"], r["gap_pp"], r["gap_red"], r["sched_gap_days"]) == (58.0, 47.5, -10.5, True, 42)
    assert (r["task_delay"], r["max_delay_days"], r["overrun_text"], r["catchup_text"]) == (2, 14, "1 (2주 이상 1)", "없음")
    assert (r["due_date"], r["d_text"], r["ew_level"], r["ncr_open"], r["issue_open"]) == ("2027-03-31", "D-72", "중", 1, 3)
    assert len(r["trend"]) == 8 and j["head"]["snap_date"] == "2027-01-18" and j["head"]["base_text"].startswith("집계 기준 2027-01-18")


def test_7_11_tabs_warn_is_not_limited_to_delayed_and_urgent_uses_due_judge(snap, db, login_as):
    """# 06 7.11: `조기 경보` 탭은 지연이 아니어도 발생중 경보가 있는 프로젝트를 보인다. `납기 긴급`은 위험·지연 호기가 있는 프로젝트만이다."""
    with db() as s:
        s.get(PjProject, snap["p1"]).status_cd = code("2001", "진행중", session=s)
    run(db, D + timedelta(days=1))
    j = Q(login_as, "snpmo", P12, {"base_date": "2027-01-19", "view": "warn"})
    assert [r["pjt_no"] for r in rows(j)] == [NO1] and j["badges"]["warn"] == 1
    assert rows(Q(login_as, "snpmo", P12, {"base_date": "2027-01-19", "view": "urgent"})) == []
    assert [r["pjt_no"] for r in rows(Q(login_as, "snpmo", P12, {"base_date": "2027-01-19", "view": "all"}))] == [NO1]


def test_5_4_base_date_uses_that_days_snapshot(snap, login_as):
    """# 06 5.4: 기준일을 고르면 그날 스냅샷으로 그린다. 집계가 없는 날은 그 날 이후 가장 가까운 스냅샷."""
    j = Q(login_as, "snpmo", P12, {"base_date": "2027-01-01", "view": "all"})
    assert j["head"]["snap_date"] == "2027-01-01" and [r["pjt_no"] for r in rows(j)] == [NO1]
    j = Q(login_as, "snpmo", P12, {"base_date": "2027-01-05", "view": "all"})
    assert j["head"]["snap_date"] == "2027-01-18"


def test_7_12_delay_projects_scope(snap, db, make_user, login_as):
    """# 06 7.12·8.1: 06-12는 볼 수 있는 프로젝트만. 참여 없는 PM은 빈 목록, 팀원인 PM은 본다. 일반 사용자는 메뉴가 없어 403."""
    make_user("snpm2", ["PM"])
    assert rows(Q(login_as, "snpm2", P12)) == []
    with db() as s:
        join(s, s.get(PjProject, snap["p1"]), make_user("snpm3", ["PM"]), "팀원")
    assert [r["pjt_no"] for r in rows(Q(login_as, "snpm3", P12))] == [NO1]
    make_user("sngen", ["GENERAL"])
    Q(login_as, "sngen", P12, status=403)


def test_5_0_delay_projects_excel_downloads_visible_rows(snap, login_as):
    """# 06 5.0·5.4: `엑셀 다운로드` — 목록 화면의 엑셀 주소가 열린다(대외비 아닌 프로젝트는 허용)."""
    with clock.freeze(datetime(2027, 1, 18, 9, 30)):
        r = login_as("snpmo").get(f"{P12}/excel")
    assert r.status_code == 200


# ---------------------------------------------------------------- 06-13


@pytest.fixture()
def tasks(w, db, monkeypatch):
    """4.7절 06-13의 세 작업을 실제 `wb_task`로 만들고 03 `wk_delay_tasks`는 그 키로 4.7절 값을 준다. 호출 인자는 `calls`에 쌓는다."""
    calls = []
    with db() as s:
        top = s.scalars(select(WbTask).where(WbTask.pjt_seq == w["p1"], WbTask.parent_seq.is_(None))).one()
        t36 = task(s, w["p1"], "[2호기] 가공품 입고 ◆", parent=top, plan=(date(2027, 1, 5), date(2027, 1, 5)), disp_id=3, unit_seq=2, proc="구매")
        t453 = task(s, w["p1"], "[2호기] 고압 모듈 용접", parent=top, plan=(date(2027, 1, 6), date(2027, 2, 20)), disp_id=4, unit_seq=2, proc="용접", wbs_no="4.5.3")
        s.add(WbTaskAssign(task_seq=t36.task_seq, user_seq=w["pm"], unit_pct=100, is_main=True))
        w.update(t36=t36.task_seq, t453=t453.task_seq, k36=t36.task_key, k453=t453.task_key)
    base = {r["task_key"]: r for r in __import__("tests.rp.snapkit", fromlist=["_delays"])._delays(w)}
    r452, r36, r453 = base[w["task_key"]], base["tk-3-6"], base["tk-4-5-3"]
    r36.update(task_seq=w["t36"], task_key=w["k36"])
    r453.update(task_seq=w["t453"], task_key=w["k453"])

    def delay_tasks(s, *, pjt_seq=None, user_seq=None, dept_seq=None, base_date=None):
        calls.append({"pjt_seq": pjt_seq, "user_seq": user_seq})
        return [dict(r) for r in (r452, r36, r453)] if pjt_seq == w["p1"] else []

    patch(monkeypatch, "wk", wk_delay_tasks=delay_tasks)
    patch(monkeypatch, "mf", task_blockers=lambda s, *, task_keys, include_children=False: {
        w["task_key"]: {"ncrs": [], "mats": [{"item_name": "고압 헤더 가공품", "days": 18}], "block_100": False},
        w["k453"]: {"ncrs": [{"ncr_no": NCR_NO}], "mats": [], "block_100": True}})
    w["calls"] = calls
    return w


def test_7_11_default_list_is_state_delay_only_and_badges_count_overrun_regardless_of_state(tasks, login_as):
    """# 06 7.11·5.4·4.7: 기본 목록은 상태 `지연`인 말단(4.5.2·3.6)만. 배지 지연 2 · 착수지연 2 · Over-run 2주 이상 1 · Catch-Up 없음 0 · 전체 3(4.7절)."""
    j = Q(login_as, "snpm", P13)
    assert j["badges"] == {"delay": 2, "start": 2, "ov2w": 1, "nocu": 0, "all": 3}
    got = {r["task_name"]: r for r in rows(j)}
    assert set(got) == {"[2호기] 고압 모듈 조립 (헤더 취부)", "[2호기] 가공품 입고 ◆"}
    a = got["[2호기] 고압 모듈 조립 (헤더 취부)"]
    assert (a["status"], a["delay_type"], a["delay_days"], a["overrun_text"], a["catchup_text"], a["cause_text"]) == (
        "지연", "착수지연", 14, None, "없음", "경고 자재 고압 헤더 가공품")
    assert (a["plan_from"], a["plan_to"], a["pjt_name"]) == ("2027-01-04", "2027-02-10", "청솔복합 2단계 HRSG 제작")


def test_7_11_overrun_badge_shows_non_delayed_task_with_overrun_and_catchup(tasks, login_as):
    """# 06 7.11·5.4·4.7: `Over-run 2주 이상` 배지를 누르면 상태가 지연이 아닌 4.5.3(진행중·지연진행, Over-run 21일 2027-01-12 계획반영, CU-001)이 나오고 Over-run은 빨강, 원인은 미결 NCR."""
    j = Q(login_as, "snpm", P13, {"view": "ov2w"})
    assert [r["task_name"] for r in rows(j)] == ["[2호기] 고압 모듈 용접"]
    r = rows(j)[0]
    assert (r["status"], r["work_status"], r["delay_days"], r["overrun_text"], r["overrun_red"], r["catchup_text"], r["cause_text"], r["disp_id"]) == (
        "진행중", "지연진행", None, "21일 (2027-01-12, 계획반영)", True, "CU-001 진행", f"NCR {NCR_NO}", "4.5.3")
    assert Q(login_as, "snpm", P13, {"view": "nocu"})["sheets"]["sheet1"]["rows"] == []


def test_5_4_sort_critical_first_then_delay_days_and_filters(tasks, db, login_as):
    """# 06 5.4: 정렬 크리티컬 → 지연 일수 큰 순(크리티컬 `●`). 조건 지연 구분·작업 종류·호기로 거른다."""
    with db() as s:
        s.get(WbTask, tasks["t36"]).is_critical = True
    r = rows(Q(login_as, "snpm", P13))
    assert [x["task_name"] for x in r] == ["[2호기] 가공품 입고 ◆", "[2호기] 고압 모듈 조립 (헤더 취부)"] and r[0]["critical_mark"] == "●" and r[1]["critical_mark"] == ""
    with db() as s:
        buy, weld = code("2006", "구매", session=s), code("2006", "용접", session=s)
    assert [x["task_name"] for x in rows(Q(login_as, "snpm", P13, {"proc_cd": buy}))] == ["[2호기] 가공품 입고 ◆"]
    assert rows(Q(login_as, "snpm", P13, {"proc_cd": weld})) == []  # 용접 작업(4.5.3)은 지연이 아니라 기본 목록에 없다
    assert [x["task_name"] for x in rows(Q(login_as, "snpm", P13, {"delay_type": "완료지연"}))] == []
    assert len(rows(Q(login_as, "snpm", P13, {"delay_type": "착수지연"}))) == 2
    assert [x["task_name"] for x in rows(Q(login_as, "snpm", P13, {"unit_seq": 2}))] == ["[2호기] 가공품 입고 ◆"]


def test_5_4_gate_task_shows_gate_delay_as_cause(tasks, db, login_as, monkeypatch):
    """# 06 5.4: 게이트 작업은 지연이어도 목록에 나오되 연결 칸에 `게이트 지연`을 보인다."""
    import pms.modules.wk.services as wk

    base = wk.wk_delay_tasks

    def gate(s, **k):
        out = base(s, **k)
        for r in out:
            if r["task_key"] == tasks["k36"]:
                r["is_gate"] = True
        return out

    patch(monkeypatch, "wk", wk_delay_tasks=gate)
    got = {r["task_name"]: r for r in rows(Q(login_as, "snpm", P13))}
    assert got["[2호기] 가공품 입고 ◆"]["cause_text"] == "게이트 지연"


def test_8_1_general_group_sees_own_tasks_only(tasks, db, make_user, login_as):
    """# 06 8.1·7.12: 일반(GENERAL) 그룹뿐인 팀원은 06-13에서 자기 작업만(03에 담당자 = 본인으로 묻는다). PM·PMO는 전체(담당자 조건 없음)."""
    me = make_user("sngen2", ["GENERAL"])
    with db() as s:
        join(s, s.get(PjProject, tasks["p1"]), me, "팀원")
    tasks["calls"].clear()
    Q(login_as, "sngen2", P13)
    assert tasks["calls"] and all(c["user_seq"] == me for c in tasks["calls"])
    tasks["calls"].clear()
    Q(login_as, "snpm", P13)
    assert all(c["user_seq"] is None for c in tasks["calls"])
    # 담당자 조건은 PM이 고를 수 있다
    tasks["calls"].clear()
    Q(login_as, "snpmo", P13, {"user_seq": me})
    assert all(c["user_seq"] == me for c in tasks["calls"])


def test_7_12_delay_tasks_hide_invisible_projects(tasks, make_user, login_as):
    """# 06 7.12: 볼 수 없는 프로젝트의 작업은 03에 묻지도 않는다(참여 없는 PM)."""
    make_user("snpm9", ["PM"])
    tasks["calls"].clear()
    assert rows(Q(login_as, "snpm9", P13)) == [] and tasks["calls"] == []
