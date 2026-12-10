"""02 9.2 화면 부품(STAGE 카드·주요/Key 표)·계획공수·계획 변경안 열기·접근 입구·예약 작업, 7.14 비교 출력."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.jobs import JobContext

from pms.modules.pj import draft, edit, lock, snapshot
from pms.modules.pj import services as pj
from pms.modules.pj.jobs import forecast as job_forecast, status as job_status
from pms.modules.pj.models import PjTeam
from pms.modules.pj.wbs import get_wbs

from .pjkit import assign, by_name, edit_project, mk, patch, project, root, srow, team, tree_rows, trow

D = date


def test_stage_cards_phases_dates_late_and_gate_badge(db, monkeypatch):
    """# 02 5.2 구역 2 끝난 STAGE는 완료일, 진행 STAGE는 계획일·예상일, 예상일이 늦으면 늦은 일수, 게이트 상태 배지. 현재 STAGE에 `진행중`(7.11)."""
    with db() as s:
        p = project(s, "TST-V1")
        r = root(s, p.pjt_seq)
        s1 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="착수", act=(D(2026, 3, 2), D(2026, 3, 27)), rate=100)
        s2 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="설계")
        s3 = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="조달")
        s2.plan_to, s2.fc_to = D(2027, 5, 28), D(2027, 6, 11)
        s3.fc_to = D(2027, 7, 1)
        s1.plan_to = D(2026, 3, 26)
        gates = [{"stage_task_seq": s1.task_seq, "status_name": "통과", "gate_task_seq": 901}, {"stage_task_seq": s2.task_seq, "status_name": "진행"}]
        patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": gates})
        out = pj.stage_cards(s, pjt_seq=p.pjt_seq)
        c = out["cards"]
        assert out["current_stage_task_seq"] == s2.task_seq and [x["stage_name"] for x in c] == ["착수", "설계", "조달"]
        assert [x["phase"] for x in c] == ["완료", "진행", "예정"] and [x["is_current"] for x in c] == [False, True, False]
        assert (c[0]["done_date"], c[0]["gate_status"], c[0]["gate_code"], c[0]["stage_order"]) == (D(2026, 3, 27), "통과", "GR1", 1)
        assert (c[1]["plan_to"], c[1]["fc_to"], c[1]["late_days"], c[1]["gate_status"], c[1]["done_date"]) == (D(2027, 5, 28), D(2027, 6, 11), 14, "진행", None)
        assert c[2]["gate_status"] is None and c[2]["late_days"] is None
        one = pj.stage_cards(s, pjt_seq=p.pjt_seq, stage_seq=c[2]["stage_seq"])
        assert [x["stage_name"] for x in one["cards"]] == ["조달"]


def test_key_task_table_rows(db, make_user, monkeypatch):
    """# 02 5.2 구역 3 그 STAGE 아래 작업종류가 주요·Key인 말단 작업만. 담당자·실적기간(완료 전이면 오늘까지)·게이트 여부. 기본은 현재 STAGE."""
    u = make_user("vw2", name="박서준")
    with db() as s:
        p = project(s, "TST-V2")
        r = root(s, p.pjt_seq)
        st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="제작")
        a = mk(s, p.pjt_seq, "용접", st, frm=D(2027, 1, 1), to=D(2027, 1, 10), flag="주요", act=(D(2027, 1, 3), None), rate=40)
        g = mk(s, p.pjt_seq, "게이트", st, frm=D(2027, 1, 11), to=D(2027, 1, 11), ms=True, flag="Key")
        mk(s, p.pjt_seq, "일반", st, frm=D(2027, 1, 1), to=D(2027, 1, 2))
        assign(s, a, u)
        patch(monkeypatch, "gr", gate_of_task=lambda s, task_seq=None, pjt_seq=None: {"pjt_seq": pjt_seq, "gates": [
            {"stage_task_seq": st.task_seq, "status_name": "진행", "gate_task_seq": g.task_seq}]})
        with clock.freeze(datetime(2027, 1, 18, 9)):
            t = pj.key_task_table(s, pjt_seq=p.pjt_seq)
        assert t["stage_name"] == "제작" and [x["task_name"] for x in t["rows"]] == ["용접", "게이트"]
        w, k = t["rows"]
        assert (w["assignee"], w["act_days"], w["done_rate"], w["is_gate"], w["task_flag"]) == ("박서준", 16, 40.0, False, "주요")
        assert k["is_gate"] is True and k["act_days"] is None
        assert pj.key_task_table(s, pjt_seq=p.pjt_seq, stage_seq=999)["rows"] == []


def test_plan_mh_service_total_and_daily(db, make_user):
    """# 02 7.17 계획공수 조회: 합과 날짜별(평일만), 기간으로 자르기, 마일스톤 0."""
    u = make_user("vw3")
    with db() as s:
        p = project(s, "TST-V3")
        r = root(s, p.pjt_seq)
        st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage="제작")
        a = mk(s, p.pjt_seq, "가", st, frm=D(2027, 1, 4), to=D(2027, 1, 10))  # 월~일
        assign(s, a, u, 50)
        assert pj.plan_mh(s, pjt_seq=p.pjt_seq) == {"total_mh": 20.0, "daily": None}
        out = pj.plan_mh(s, user_seq=u, date_from=D(2027, 1, 6), date_to=D(2027, 1, 20), daily=True)
        assert out["total_mh"] == 12.0 and out["daily"] == {"2027-01-06": 4.0, "2027-01-07": 4.0, "2027-01-08": 4.0}


def test_open_plan_draft_flow(db, make_user, monkeypatch):
    """# 02 7.18 can(WB_EDIT)이고 잠금이 비었거나 자기 것이면 잠금·pending_catchup_seq·주소. 넣지 못한 행(없음·완료)은 경고. 남이 쥐면 locked, 다른 Catch-Up면 pending_other, 권한 없으면 forbidden."""
    pm, other = make_user("vw4pm"), make_user("vw4o")
    with db() as s:
        p, r = edit_project(s, "TST-V4", pm)
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=[srow(s, "제작"), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10)),
                                                   trow("b", "나", "제작", D(2027, 2, 1), D(2027, 2, 5))], deps=None, user_seq=pm, session_id="W1")
        t = by_name(s, p.pjt_seq)
        t["나"].act_to, t["나"].done_rate = D(2027, 2, 5), 100
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        rows = [{"task_key": t["가"].task_key, "plan_from": D(2027, 1, 1), "plan_to": D(2027, 1, 20)}, {"task_key": t["나"].task_key, "plan_from": None, "plan_to": None},
                {"task_key": "없는-키", "plan_from": None, "plan_to": None}]
        import pms.modules.sy.access as acc

        monkeypatch.setattr(acc, "can", lambda s, u, pjt, act: u == pm and act == "WB_EDIT")
        assert pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=1, rows=rows, requester_user_seq=other)["error"] == "forbidden"
        out = pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=1, rows=rows, requester_user_seq=pm)
        assert out["ok"] and out["url"] == f"/projects/{p.pjt_seq}/tasks?catchup=1" and out["error"] is None
        assert [x["task_key"] for x in out["draft_rows"]] == [t["가"].task_key] and len(out["warnings"]) == 2
        assert p.pending_catchup_seq == 1 and lock.lock_status(s, pjt_seq=p.pjt_seq)["user_seq"] == pm
        assert t["가"].plan_to == D(2027, 1, 10)  # 저장하지 않는다
        assert pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=1, rows=rows, requester_user_seq=pm)["ok"]  # 같은 Catch-Up, 자기 잠금
        assert pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=2, rows=rows, requester_user_seq=pm)["error"] == "pending_other"
        assert draft.cancel_plan_draft(s, pjt_seq=p.pjt_seq) is True and p.pending_catchup_seq is None
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=other, session_id="Z")
        monkeypatch.setattr(acc, "can", lambda s, u, pjt, act: True)
        res = pj.open_plan_draft(s, pjt_seq=p.pjt_seq, catchup_seq=1, rows=rows, requester_user_seq=pm)
        assert (res["ok"], res["error"], res["locked_by"]) == (False, "locked", other) and res["locked_since"] is not None and p.pending_catchup_seq is None


def test_check_project_access_delegates_to_01(db, monkeypatch):
    """# 02 9.2·8.2 `check_project_access`는 01 project_access·can을 부르는 입구일 뿐이다. 01이 없으면 거부."""
    import pms.modules.sy.access as acc

    with db() as s:
        monkeypatch.setattr(acc, "project_access", lambda s, u, p: {"visible": u == 1, "roles": [], "reason": "범위 밖"})
        monkeypatch.setattr(acc, "can", lambda s, u, p, a: a == "WB_EDIT")
        assert pj.check_project_access(s, user_seq=1, pjt_seq=5) == {"allowed": True, "reason": None}
        assert pj.check_project_access(s, user_seq=2, pjt_seq=5) == {"allowed": False, "reason": "범위 밖"}
        assert pj.check_project_access(s, user_seq=2, pjt_seq=5, action="WB_EDIT")["allowed"] is True
        assert pj.check_project_access(s, user_seq=2, pjt_seq=5, action="WB_BASELINE")["allowed"] is False
        import sys

        import pms.modules.sy as sy_pkg

        monkeypatch.delattr(sy_pkg, "access")
        monkeypatch.setitem(sys.modules, "pms.modules.sy.access", None)
        assert pj.check_project_access(s, user_seq=1, pjt_seq=5) == {"allowed": False, "reason": "not_implemented"}


def test_jobs_forecast_team_active_and_status(db, make_user, monkeypatch):
    """# 02 3.2 `PJ.FORECAST` 진행 프로젝트마다 recalc_forecast + 팀 구성 is_active 갱신, `PJ.STATUS` 프로젝트마다 판정. 종료 프로젝트는 예상 계산에서 뺀다."""
    from plant_common.codes import code
    from plant_common.jobs import JOBS

    a, b = make_user("jb1a"), make_user("jb1b")
    patch(monkeypatch, "wk", wk_project_delay_get=lambda s, pjt_seq, base_date=None: {"found": True, "judge": "정상"})
    with db() as s:
        p, r = edit_project(s, "TST-J1", a)
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=[srow(s, "제작"), trow("a", "가", "제작", D(2027, 3, 1), D(2027, 3, 10))], deps=None, user_seq=a, session_id="W1")
        done = project(s, "TST-J2")
        done.mgmt_status_cd = code("2002", "종료", session=s)
        old = team(s, p.pjt_seq, b, "팀원", join_to=D(2027, 1, 10))
        assert JOBS["PJ.FORECAST"] is job_forecast.run and JOBS["PJ.STATUS"] is job_status.run
        ctx = JobContext(s, 1, "예상 일정 재계산", "PJ.FORECAST", 1, "예약", datetime(2027, 1, 18, 6, 0))
        res = job_forecast.run(ctx)
        assert res.processed >= 1 and res.errors == 0 and old.is_active is False
        assert p.forecast_at is not None and done.forecast_at is None
        # 잠금도 유휴 시간이 지났으면 풀린다
        with clock.freeze(datetime(2027, 1, 18, 9, 0)):
            lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=a, session_id="Q")
        with clock.freeze(datetime(2027, 1, 18, 12, 0)):
            job_forecast.run(JobContext(s, 1, "x", "PJ.FORECAST", 1, "예약", datetime(2027, 1, 18, 12, 0)))
        assert lock.lock_status(s, pjt_seq=p.pjt_seq) is None
        out = job_status.run(JobContext(s, 2, "상태", "PJ.STATUS", 2, "예약", datetime(2027, 1, 18, 6, 20)))
        assert out.processed >= 1 and p.status_judged_at is not None


def test_compare_snapshots_added_deleted_changed_moved(db, make_user):
    """# 02 7.14 task_key로 맞춘다: 기준일에만 있으면 추가됨, 비교일에만 있으면 삭제됨, 둘 다 있으면 비교 칸이 다를 때 변경됨(ID·작업순서만 달라진 것은 변경이 아니다).
    상위가 바뀌면 `(위치 이동)`. 저장 때 바로 앞 스냅샷과 비교한 수를 wb_snapshot에 적는다."""
    pm = make_user("cp1")
    with db() as s:
        p, r = edit_project(s, "TST-C1", pm)
        first = edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=[srow(s, "제작"), srow(s, "설계"), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10)),
                                                          trow("b", "나", "제작", D(2027, 2, 1), D(2027, 2, 3)), trow("c", "다", "설계", D(2027, 3, 1), D(2027, 3, 2))],
                                deps=None, user_seq=pm, session_id="W1")
        t = by_name(s, p.pjt_seq)
        rows = [x for x in tree_rows(s, p) if x["task_key"] != t["나"].task_key]  # 나 삭제
        by_key = {x["task_key"]: x for x in rows}
        by_key[t["가"].task_key]["task_name"] = "가 수정"
        by_key[t["다"].task_key]["parent"] = by_key[t["가"].task_key]["parent"]  # 다를 제작 STAGE 아래로 이동
        rows.append(trow("n", "새 작업", rows[0]["task_key"], D(2027, 4, 1), D(2027, 4, 2)) | {"parent": rows[0]["task_key"]})
        second = edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=None, user_seq=pm, session_id="W1")
        from pms.modules.pj.models import WbSnapshot

        snap2 = s.get(WbSnapshot, second["snap_seq"])
        assert (snap2.added_count, snap2.deleted_count) == (1, 1) and snap2.changed_count >= 2 and s.get(WbSnapshot, first["snap_seq"]).changed_count == 0
        cmp = snapshot.compare_snapshots(s, pjt_seq=p.pjt_seq, base_snap_seq=second["snap_seq"], compare_snap_seq=first["snap_seq"])
        kinds = {x["task_name"].replace(" (위치 이동)", ""): x for x in cmp["rows"]}
        assert kinds["새 작업"]["change"] == "추가됨" and kinds["나"]["change"] == "삭제됨" and kinds["가 수정"]["change"] == "변경됨"
        assert kinds["가 수정"]["changed_fields"] == ["task_name"] and kinds["가 수정"]["compare"]["task_name"] == "가"
        assert cmp["rows"][[x["task_name"] for x in cmp["rows"]].index("다 (위치 이동)")]["changed_fields"].count("parent_key") == 1
        assert cmp["summary"]["added"] == 1 and cmp["summary"]["deleted"] == 1
        # `현재`와 비교, 같은 시점끼리는 변경 없음
        assert snapshot.compare_snapshots(s, pjt_seq=p.pjt_seq, base_snap_seq=None, compare_snap_seq=second["snap_seq"])["rows"] == []
        assert snapshot.compare_snapshots(s, pjt_seq=p.pjt_seq, base_snap_seq=first["snap_seq"], compare_snap_seq=first["snap_seq"])["rows"] == []


def test_compare_baselines_deviation_rows(db, make_user, make_dept, monkeypatch):
    """# 02 02-10 지금 계획과 기준선의 시작·완료 편차(늦으면 +), 기준선에 없던 작업, 기준선에만 있던(지운) 작업은 끝에 모은다."""
    from pms.modules.pj import baseline

    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq: [], register_module=lambda s, **kw: {"ok": True})
    pm = make_user("cp2")
    with db() as s:
        p, r = edit_project(s, "TST-C2", pm)
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=[srow(s, "제작"), trow("a", "가", "제작", D(2027, 1, 1), D(2027, 1, 10), assignees=[{"user_seq": pm}]),
                                                  trow("b", "나", "제작", D(2027, 2, 1), D(2027, 2, 3), assignees=[{"user_seq": pm}])],
                        deps=None, user_seq=pm, session_id="W1")
        lock.release_lock(s, pjt_seq=p.pjt_seq, user_seq=pm)
        baseline.save_baseline(s, pjt_seq=p.pjt_seq, kind="초기", reason_cd=None, reason_text=None, user_seq=pm)
        lock.acquire_lock(s, pjt_seq=p.pjt_seq, user_seq=pm, session_id="W1")
        t = by_name(s, p.pjt_seq)
        rows = [x for x in tree_rows(s, p) if x["task_key"] != t["나"].task_key]
        next(x for x in rows if x["task_key"] == t["가"].task_key).update(plan_from=D(2027, 1, 3), plan_to=D(2027, 1, 12))
        rows.append(trow("n", "새", rows[0]["task_key"], D(2027, 5, 1), D(2027, 5, 1)))
        rows[-1]["parent"] = rows[0]["task_key"]
        edit.save_tasks(s, pjt_seq=p.pjt_seq, rows=rows, deps=None, user_seq=pm, session_id="W1")
        out = snapshot.compare_baselines(s, pjt_seq=p.pjt_seq)
        by = {x["task_name"]: x for x in out["rows"]}
        assert (out["compare"]["bl_no"], by["가"]["start_dev"], by["가"]["finish_dev"], by["가"]["bl_from"]) == ("BL00", 2, 2, D(2027, 1, 1))
        assert by["새"]["in_baseline"] is False and by["새"]["finish_dev"] is None
        assert out["rows"][-1]["task_name"] == "나" and out["rows"][-1]["removed"] is True and out["rows"][-1]["plan_from"] is None
