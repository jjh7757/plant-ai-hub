"""02 9.2절 "다른 문서에 제공하는 처리": 본문을 쓴 조회 처리의 출력 모양, `@pending` 처리의 기본값 모양."""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import NotFound

from pms.pending import CALLS, PENDING
from pms.modules.pj import services as pj
from pms.modules.pj.models import (
    PjStatusHist, PjType, WbBaseline, WbBaselineTask, WbStage, WbTaskAssign,
)

from .pjkit import fake_service, no_service, project, task


def _bl(s, pjt_seq, no, kind, saved_by, **kw):
    b = WbBaseline(pjt_seq=pjt_seq, bl_no=no, bl_kind_cd=code("2008", kind, session=s), bl_name=kw.pop("name", kind),
                   saved_by=saved_by, saved_at=kw.pop("saved_at", datetime(2027, 1, 1)), task_count=kw.pop("task_count", 0), **kw)
    s.add(b)
    s.flush()
    return b


def _bltask(s, bl, key, disp, name, **kw):
    s.add(WbBaselineTask(bl_seq=bl.bl_seq, task_key=key, disp_id=disp, task_name=name, task_type_cd=code("2004", "TASK", session=s),
                         is_leaf=True, **kw))
    s.flush()


# ---------------------------------------------------------------- get_baseline / list_baselines (9.2)


def test_get_baseline_variants_and_empty(db, make_user):
    u = make_user("pjbl1", name="김저장")
    with db() as s:
        p = project(s, "TST-BL1")
        assert pj.get_baseline(s, pjt_seq=p.pjt_seq) == {"head": None, "tasks": []}
        b0 = _bl(s, p.pjt_seq, "BL00", "초기계획", u, name="초기계획", task_count=2, plan_from=date(2026, 3, 2), plan_to=date(2027, 9, 30))
        _bltask(s, b0, "k-b", 2, "나", plan_from=date(2026, 4, 1), plan_to=date(2026, 4, 10), plan_days=10, weight_days=10, erp_unit_no="U1")
        _bltask(s, b0, "k-a", 1, "가", plan_from=date(2026, 3, 2), plan_to=date(2026, 3, 31), plan_days=30, weight_days=30)
        b1 = _bl(s, p.pjt_seq, "BL01", "변경계획", u, name="변경계획1", reason_text="자재 지연", catchup_seq=7)
        _bltask(s, b1, "k-a", 1, "가", plan_days=40)
        p.current_bl_seq = None

        init = pj.get_baseline(s, pjt_seq=p.pjt_seq, which="초기")
        assert init["head"]["bl_no"] == "BL00" and init["head"]["bl_kind"] == "초기계획" and init["head"]["task_count"] == 2
        assert set(init["head"]) == {"bl_seq", "pjt_seq", "bl_no", "bl_kind_cd", "bl_kind", "bl_name", "description", "reason_cd",
                                     "reason_text", "catchup_seq", "saved_by", "saved_at", "act_dept_seq", "plan_from", "plan_to",
                                     "task_count", "snap_seq", "if_outbox_seq"}
        assert [t["task_key"] for t in init["tasks"]] == ["k-a", "k-b"]  # disp_id 순
        assert set(init["tasks"][0]) == {"task_key", "parent_key", "wbs_no", "disp_id", "task_name", "task_type_cd", "task_type",
                                         "task_flag_cd", "task_flag", "proc_cd", "proc", "stage_seq", "unit_seq", "erp_unit_no",
                                         "dept_seq", "is_milestone", "is_leaf", "plan_from", "plan_to", "plan_days", "weight_days"}
        assert init["tasks"][1]["erp_unit_no"] == "U1" and init["tasks"][0]["task_type"] == "TASK"

        # 현재 = current_bl_seq, 없으면 가장 최근(bl_no 큰 것)
        assert pj.get_baseline(s, pjt_seq=p.pjt_seq)["head"]["bl_no"] == "BL01"
        p.current_bl_seq = b0.bl_seq
        assert pj.get_baseline(s, pjt_seq=p.pjt_seq, which="현재")["head"]["bl_no"] == "BL00"
        by_no = pj.get_baseline(s, pjt_seq=p.pjt_seq, which="BL01")
        assert by_no["head"]["reason_text"] == "자재 지연" and by_no["head"]["catchup_seq"] == 7 and len(by_no["tasks"]) == 1
        assert pj.get_baseline(s, pjt_seq=p.pjt_seq, which="BL09") == {"head": None, "tasks": []}


def test_list_baselines(db, make_user):
    u = make_user("pjbl2", name="박저장")
    with db() as s:
        p = project(s, "TST-BL2")
        other = project(s, "TST-BL3")
        _bl(s, p.pjt_seq, "BL01", "변경계획", u, name="변경계획1", reason_text="사유", catchup_seq=3, saved_at=datetime(2027, 2, 1))
        _bl(s, p.pjt_seq, "BL00", "초기계획", u, name="초기계획")
        _bl(s, other.pjt_seq, "BL00", "초기계획", u)
        rows = pj.list_baselines(s, pjt_seq=p.pjt_seq)
        assert [r["bl_no"] for r in rows] == ["BL00", "BL01"]
        assert set(rows[1]) == {"bl_seq", "bl_no", "bl_name", "bl_kind_cd", "bl_kind", "saved_at", "saved_by", "saved_by_name",
                                "reason_cd", "reason_text", "catchup_seq"}
        assert rows[1]["bl_name"] == "변경계획1" and rows[1]["bl_kind"] == "변경계획" and rows[1]["catchup_seq"] == 3
        assert rows[0]["saved_by"] == u and rows[0]["saved_by_name"] == "박저장"
        assert pj.list_baselines(s, pjt_seq=999999) == []


# ---------------------------------------------------------------- list_projects (9.2)


def test_list_projects_shape_and_filters(db, make_user, make_dept):
    pm = make_user("pjpm1", name="김피엠")
    pmo = make_user("pjpmo1", name="정피엠오")
    dept = make_dept("TSTD1", "사업관리본부")
    with db() as s:
        ptype_seq = s.scalar(select(PjType.type_seq).where(PjType.type_name == "HRSG 제작(납품기준)"))
        a = project(s, "TST-LP1", pjt_name="가 프로젝트", biz_unit_cd="BU-A", resp_dept_seq=dept, resp_dept_cd="TSTD1", pm_user_seq=pm,
                    pmo_user_seq=pmo, type_seq=ptype_seq, cust_cd="C1", cust_name="청솔에너지(주)", erp_plan_from=date(2026, 3, 2),
                    erp_plan_to=date(2027, 9, 30), fc_finish=date(2027, 10, 5), status_cd=code("2001", "지연", session=s))
        b = project(s, "TST-LP2", pjt_name="나 프로젝트", biz_unit_cd="BU-B", status_cd=code("2001", "진행중", session=s),
                    mgmt_status_cd=code("2002", "홀드", session=s))
        # PROJECT 행이 있으면 그 계획기간, STAGE 행이 있으면 현재 STAGE 이름
        root = task(s, a.pjt_seq, "청솔복합", typ="PROJECT", plan=(date(2026, 3, 2), date(2027, 11, 1)))
        stage_seq = s.scalar(select(WbStage.stage_seq).where(WbStage.stage_name == "조달"))
        st = task(s, a.pjt_seq, None, typ="STAGE", parent=root, stage_seq=stage_seq)
        a.current_stage_task_seq = st.task_seq

        rows = {r["erp_pjt_no"]: r for r in pj.list_projects(s)}
        ra, rb = rows["TST-LP1"], rows["TST-LP2"]
        assert set(ra) == {"pjt_seq", "pjt_guid", "erp_pjt_no", "pjt_name", "kind_cd", "kind", "type_seq", "type_name", "cust_cd",
                           "cust_name", "biz_unit_cd", "resp_dept_seq", "resp_dept_cd", "pm_user_seq", "pm_name", "pmo_user_seq",
                           "pmo_name", "mgmt_status_cd", "mgmt_status", "status_cd", "status", "current_stage_task_seq",
                           "current_stage", "plan_from", "plan_to", "fc_finish", "program_seq", "program_name", "sec_grade_cd",
                           "sec_grade"}
        assert (ra["pm_name"], ra["pmo_name"], ra["type_name"], ra["kind"], ra["status"], ra["sec_grade"]) == (
            "김피엠", "정피엠오", "HRSG 제작(납품기준)", "국내 수주", "지연", "사내")
        assert (ra["plan_from"], ra["plan_to"], ra["fc_finish"], ra["current_stage"]) == (
            date(2026, 3, 2), date(2027, 11, 1), date(2027, 10, 5), "조달")
        assert rb["mgmt_status"] == "홀드" and rb["pm_name"] is None and rb["current_stage"] is None
        # WBS가 없으면 ERP 계획기간
        project_c = project(s, "TST-LP3", erp_plan_from=date(2027, 1, 1), erp_plan_to=date(2027, 12, 31))
        c = {r["erp_pjt_no"]: r for r in pj.list_projects(s)}["TST-LP3"]
        assert (c["plan_from"], c["plan_to"]) == (date(2027, 1, 1), date(2027, 12, 31)) and project_c.pjt_seq == c["pjt_seq"]

        mine = lambda **kw: {r["erp_pjt_no"] for r in pj.list_projects(s, **kw)} & {"TST-LP1", "TST-LP2", "TST-LP3"}
        assert mine(biz_unit_cd="BU-A") == {"TST-LP1"}
        assert mine(dept_seq=dept) == {"TST-LP1"}
        assert mine(status="지연") == {"TST-LP1"} and mine(status=code("2001", "진행중", session=s)) == {"TST-LP2"}
        assert mine(user=pm) == {"TST-LP1", "TST-LP2", "TST-LP3"}  # 01 visible_projects 전에는 조회자로 거르지 않는다


def test_list_projects_base_date_uses_status_history(db):
    with db() as s:
        p = project(s, "TST-LP4", status_cd=code("2001", "지연", session=s))
        s.add(PjStatusHist(pjt_seq=p.pjt_seq, changed_at=datetime(2027, 1, 1), ended_at=datetime(2027, 1, 10),
                           to_status_cd=code("2001", "진행중", session=s), mgmt_status_cd=code("2002", "진행", session=s),
                           reason_cd=code("2013", "판정 배치", session=s), by_user_seq=1))
        s.add(PjStatusHist(pjt_seq=p.pjt_seq, changed_at=datetime(2027, 1, 10), ended_at=None, from_status_cd=code("2001", "진행중", session=s),
                           to_status_cd=code("2001", "지연", session=s), mgmt_status_cd=code("2002", "진행", session=s),
                           reason_cd=code("2013", "판정 배치", session=s), by_user_seq=1))
        s.flush()
        with clock.freeze(datetime(2027, 1, 18, 9, 0)):
            get = lambda d, **kw: [r for r in pj.list_projects(s, base_date=d, **kw) if r["erp_pjt_no"] == "TST-LP4"]
            assert get(date(2027, 1, 5))[0]["status"] == "진행중"
            assert get(date(2027, 1, 12))[0]["status"] == "지연"
            assert get(date(2027, 1, 5), status="지연") == []
            assert get(date(2027, 1, 18))[0]["status"] == "지연"  # 오늘 = 지금 값
            assert get(date(2026, 12, 1))[0]["status"] == "지연"  # 이력이 없는 날은 지금 값


# ---------------------------------------------------------------- list_assignments (9.2)


def test_list_assignments(db, make_user, make_dept):
    d1 = make_dept("TSTA1")
    d2 = make_dept("TSTA2")
    u1 = make_user("pjas1", dept_seq=d1, name="이배정")
    u2 = make_user("pjas2", dept_seq=d2, name="최배정")
    with db() as s:
        p = project(s, "TST-AS1")
        q = project(s, "TST-AS2")
        t1 = task(s, p.pjt_seq, "용접", flag="주요", plan=(date(2027, 2, 1), date(2027, 2, 28)), disp_id=1, is_critical=True, unit_seq=11)
        t2 = task(s, p.pjt_seq, "검사", plan=(date(2027, 4, 1), date(2027, 4, 30)), disp_id=2)
        t3 = task(s, q.pjt_seq, "다른 프로젝트", plan=(date(2027, 2, 1), date(2027, 2, 2)), disp_id=1)
        for t, u, pct, main in ((t1, u1, 100, True), (t1, u2, 50, False), (t2, u1, 30, True), (t3, u1, 10, True)):
            s.add(WbTaskAssign(task_seq=t.task_seq, user_seq=u, unit_pct=pct, is_main=main))
        s.flush()

        rows = pj.list_assignments(s, pjt_seq=p.pjt_seq)
        assert [(r["disp_id"], r["user_name"], r["unit_pct"], r["is_main"]) for r in rows] == [
            (1, "이배정", 100, True), (1, "최배정", 50, False), (2, "이배정", 30, True)]
        assert set(rows[0]) == {"task_seq", "task_key", "pjt_seq", "disp_id", "task_name", "unit_seq", "task_flag_cd", "task_flag",
                                "plan_from", "plan_to", "is_critical", "user_seq", "user_name", "unit_pct", "is_main"}
        assert rows[0]["task_flag"] == "주요" and rows[0]["is_critical"] is True and rows[0]["unit_seq"] == 11
        assert rows[2]["task_flag"] is None and rows[2]["is_critical"] is False
        assert len(pj.list_assignments(s, user_seq=u1)) == 3
        assert {r["user_seq"] for r in pj.list_assignments(s, dept_seq=d2)} == {u2}
        # 기간이 겹치는 작업만
        feb = pj.list_assignments(s, pjt_seq=p.pjt_seq, date_from=date(2027, 2, 15), date_to=date(2027, 3, 15))
        assert {r["task_name"] for r in feb} == {"용접"}
        assert {r["task_name"] for r in pj.list_assignments(s, pjt_seq=p.pjt_seq, date_from=date(2027, 4, 15))} == {"검사"}
        assert {r["task_name"] for r in pj.list_assignments(s, pjt_seq=p.pjt_seq, date_to=date(2027, 2, 1))} == {"용접"}


# ---------------------------------------------------------------- unit_forecast (9.2)


def _ship(s, pjt_seq, unit, plan_to, fc_to, act_to=None, disp=1):
    return task(s, pjt_seq, f"출하 {unit}", proc="출하", plan=(plan_to, plan_to), disp_id=disp, is_milestone=True, unit_seq=unit,
                fc_to=fc_to, act_to=act_to, plan_days=0)


def test_unit_forecast_reads_saved_values(db, monkeypatch):
    with db() as s:
        p = project(s, "TST-UF1", forecast_at=datetime(2027, 1, 18, 6, 0))
        _ship(s, p.pjt_seq, 2, date(2027, 3, 31), date(2027, 4, 10), disp=2)
        _ship(s, p.pjt_seq, 1, date(2026, 12, 15), date(2026, 12, 20), act_to=date(2026, 12, 14), disp=1)
        task(s, p.pjt_seq, "공통 마일스톤", proc="출하", plan=(date(2027, 1, 1), date(2027, 1, 1)), is_milestone=True)  # 호기 없음: 제외
        task(s, p.pjt_seq, "일반 작업", proc="검사", plan=(date(2027, 1, 1), date(2027, 1, 2)), unit_seq=3)  # 마일스톤 아님: 제외
        fake_service(monkeypatch, "mf", list_units=lambda s, pjt_seq: [
            {"unit_seq": 1, "due_date": date(2026, 12, 15)}, {"unit_seq": 2, "due_date": date(2027, 3, 31)}])
        rows = pj.unit_forecast(s, pjt_seq=p.pjt_seq)
        assert [r["unit_seq"] for r in rows] == [1, 2]
        assert set(rows[0]) == {"unit_seq", "task_key", "plan_to", "fc_to", "is_done", "due_date", "due_float", "forecast_at"}
        # 1호기: 끝났으므로 예상완료 = 실적완료, 여유 = 납품예정일 − 실적완료
        assert (rows[0]["is_done"], rows[0]["fc_to"], rows[0]["due_float"]) == (True, date(2026, 12, 14), 1)
        # 2호기: 예상완료가 납품예정일보다 10일 늦다 → 여유 −10
        assert (rows[1]["is_done"], rows[1]["fc_to"], rows[1]["due_date"], rows[1]["due_float"]) == (
            False, date(2027, 4, 10), date(2027, 3, 31), -10)
        assert rows[1]["plan_to"] == date(2027, 3, 31) and rows[1]["forecast_at"] == datetime(2027, 1, 18, 6, 0)


def test_unit_forecast_without_05_or_due_date(db, monkeypatch):
    with db() as s:
        p = project(s, "TST-UF2")
        _ship(s, p.pjt_seq, 1, date(2027, 3, 31), date(2027, 4, 10))
        no_service(monkeypatch, "mf")
        r = pj.unit_forecast(s, pjt_seq=p.pjt_seq)[0]
        assert r["due_date"] is None and r["due_float"] is None and r["fc_to"] == date(2027, 4, 10)
        assert pj.unit_forecast(s, pjt_seq=project(s, "TST-UF3").pjt_seq) == []
        with pytest.raises(NotFound):
            pj.unit_forecast(s, pjt_seq=999999)


# ---------------------------------------------------------------- resolve_approver (9.2, 9.3 gate_of_task)


def test_resolve_approver(db, make_user, monkeypatch):
    pm = make_user("pjap_pm")
    boss = make_user("pjap_boss")
    with db() as s:
        p = project(s, "TST-AP1", pm_user_seq=pm)
        named = task(s, p.pjt_seq, "지정 승인자 작업", approver_user_seq=boss)
        plain = task(s, p.pjt_seq, "일반 작업")
        gate = task(s, p.pjt_seq, "착수 검토(GR1)", flag="Key")
        nopm = task(s, project(s, "TST-AP2").pjt_seq, "PM 없음")

        # 04가 아직 없으면 게이트로 보지 않는다
        no_service(monkeypatch, "gr")
        assert pj.resolve_approver(s, task_key=named.task_key) == {"user_seq": boss, "gate": False, "source": "지정"}
        assert pj.resolve_approver(s, task_key=plain.task_key) == {"user_seq": pm, "gate": False, "source": "PM"}
        assert pj.resolve_approver(s, task_key=nopm.task_key) == {"user_seq": None, "gate": False, "source": None}

        asked = []

        def gate_of_task(s, task_seq):
            asked.append(task_seq)
            return {"is_gate_task": task_seq == gate.task_seq, "gate": None}

        fake_service(monkeypatch, "gr", gate_of_task=gate_of_task)
        assert pj.resolve_approver(s, task_key=gate.task_key) == {"user_seq": None, "gate": True, "source": None}
        assert pj.resolve_approver(s, task_key=plain.task_key)["user_seq"] == pm
        assert asked == [gate.task_seq, plain.task_seq]
        with pytest.raises(NotFound):
            pj.resolve_approver(s, task_key="없는-키")


# ---------------------------------------------------------------- @pending: 본문이 없는 처리는 독스트링의 기본값 모양을 돌려준다


def test_pending_defaults_match_docstring_shapes(db):
    import datetime as dt

    with db() as s:
        r = pj.update_task_actual(s, task_key="k", act_from=None, act_to=None, done_rate=50, status_cd=None, prog_status_cd=None,
                                  source="승인", src_key=1, by_user_seq=1)
        assert r == {"updated_rows": 0, "project_done_rate": None, "current_stage": None, "project_status_cd": None,
                     "project_status": None}
        assert pj.apply_task_states(s, pjt_seq=1, states=[("k", None, None)]) == 0
        assert pj.recalc_summary(s, pjt_seq=1) == 0 and pj.recalc_summary(s, pjt_seq=1, task_keys=["k"]) == 0
        assert pj.recalc_forecast(s, pjt_seq=1) == {"changed_rows": 0, "project_fc_finish": None, "units": []}
        assert pj.recalc_forecast(s, pjt_seq=1, base_date=dt.date(2027, 1, 18))["units"] == []
        assert pj.judge_project_status(s, pjt_seq=1) == {"results": [], "changed_count": 0}
        assert pj.judge_project_status(s) == {"results": [], "changed_count": 0}
        d = pj.open_plan_draft(s, pjt_seq=1, catchup_seq=1, rows=[{"task_key": "k", "plan_from": None, "plan_to": None}],
                               requester_user_seq=1)
        assert d["ok"] is False and d["url"] is None and d["warnings"] == [] and {"error", "locked_by", "locked_since"} <= set(d)
        assert pj.insert_tasks(s, pjt_seq=1, parent_task_key="k", rows=[], requester_user_seq=1)["ok"] is False
        assert pj.plan_mh(s, pjt_seq=1) == {"total_mh": 0.0, "daily": None}
        assert pj.stage_cards(s, pjt_seq=1) == {"cards": [], "current_stage_task_seq": None}
        assert pj.key_task_table(s, pjt_seq=1, stage_seq=1) == {"stage_seq": None, "stage_name": None, "rows": []}
        assert pj.check_project_access(s, user_seq=1, pjt_seq=1, action="WB_EDIT") == {"allowed": False, "reason": "not_implemented"}


def test_pending_defaults_are_fresh_objects_and_counted(db):
    with db() as s:
        a = pj.recalc_forecast(s, pjt_seq=1)
        a["units"].append(1)
        assert pj.recalc_forecast(s, pjt_seq=1)["units"] == []  # 부를 때마다 새로 만든다
    name = "pms.modules.pj.services.recalc_forecast"
    assert name in PENDING and CALLS[name] >= 2


def test_provided_services_cover_9_2_table():
    names = {"update_task_actual", "apply_task_states", "recalc_summary", "recalc_forecast", "unit_forecast", "judge_project_status",
             "get_baseline", "list_baselines", "open_plan_draft", "resolve_approver", "check_project_access", "list_projects",
             "list_assignments", "plan_mh", "stage_cards", "key_task_table", "insert_tasks"}
    assert all(callable(getattr(pj, n)) for n in names)
    pending_names = {k.rsplit(".", 1)[1] for k in PENDING if k.startswith("pms.modules.pj.")}
    assert pending_names == {"update_task_actual", "apply_task_states", "recalc_summary", "recalc_forecast", "judge_project_status",
                             "open_plan_draft", "plan_mh", "stage_cards", "key_task_table", "check_project_access", "insert_tasks"}
