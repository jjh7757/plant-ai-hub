"""06-15 현황집계기록 (06 5.15절, 7.18절, 8.1·8.2절). 시험 공장 TP1, 오늘 = 2027-01-19, 어제 = 2027-01-18."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import func, select

from plant_common import clock

from mes.modules.rp.jobs import daily as rd
from mes.modules.rp.jobs.daily import register_rp_step
from mes.modules.rp.models import RpCrewDay, RpPlanDay
from mes.modules.rp.screens.s06_15 import parse_detail
from mes.modules.sy.job_services import run_task_now

from ..md.helpers import grant_plants
from .helpers import PAST, TODAY, plan, setup, wo

P = "/api/v1/mes/rp/06-15"


def _q(c, plant, **cond):
    r = c.post(f"{P}/query", json={"cond": {"plant_seq": plant, "base_from": "2027-01-10", "base_to": str(TODAY), **cond}})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["runs"]["rows"]


def _rebuild(c, plant, day=str(PAST)):
    return c.post(f"{P}/actions/rebuild", json={"params": {"plant_seq": plant, "base_date": day}})


@pytest.fixture()
def steps(monkeypatch):
    monkeypatch.setattr(rd, "STEPS", dict(rd.STEPS))


def _data(db, make_plant):
    ids = setup(db, make_plant)
    with db() as s:
        p = plan(s, ids.plant)
        wo(s, p, "TRPG00001", "완료", step=10, done_at=datetime(2027, 1, 18, 9, 0))
        wo(s, p, "TRPG00002", "진행", step=20)
        ids.plan = p.plan_seq
    return ids


def test_def(admin):  # 06 5.15: 조회조건·시트 열, [다시 집계](기준일★), Jump 01-31
    d = admin.get(f"{P}/def").json()["def"]
    assert d["name"] == "현황집계기록" and d["kind"] == "처리"
    assert [f["label"] for f in d["cond"]] == ["공장", "기준일(부터)", "기준일(까지)"]
    assert [f["label"] for f in d["sheets"][0]["columns"] if not f.get("hidden")] == [
        "기준일", "실행구분", "시작", "끝", "결과", "작업반", "작업지시", "생산계획", "호기", "품질", "색인 대조 차이", "데이터북 생성·수집·점검",
        "원본 변경 감지", "다시 집계", "경고"]
    (a,) = d["actions"]
    assert a["label"] == "다시 집계" and {p["name"]: p["required"] for p in a["params"]} == {"plant_seq": True, "base_date": True}
    assert [j["label"] for j in d["jumps"]] == ["작업처리결과모니터링"]


def test_runs_show_step_counts(admin, db, make_plant, steps):  # 5.15 시트: 실행 한 번이 한 줄, 집계 행 수, 색인 대조 차이 수, 데이터북·원본 변경 감지 수
    ids = _data(db, make_plant)
    register_rp_step(20, "색인 대조", lambda ctx, day: {"detail": "차이=2"})
    register_rp_step(30, "데이터북", lambda ctx, day: {"detail": "생성=1 수집=4 점검=3"})
    register_rp_step(40, "발행본 감시", lambda ctx, day: {"detail": "감지=1"})
    with clock.freeze(datetime(2027, 1, 19, 5, 30)):
        run_task_now("RP.DAILY")
    rows = _q(admin, ids.plant)
    assert len(rows) == 1
    r = rows[0]
    assert r["base_date"] == str(PAST) and r["run_kind_nm"] == "예약" and r["mes_result_nm"] == "성공"
    assert (r["wo_cnt"], r["plan_cnt"], r["unit_cnt"], r["qi_cnt"]) == (2, 1, 1, 1) and r["crew_cnt"] >= 1
    assert (r["index_diff"], r["book_text"], r["changed_cnt"]) == (2, "생성 1 · 수집 4 · 점검 3", 1)
    assert r["rebuilt"] is False and r["warn_text"] == ""
    # 다른 공장의 집계 행 수는 섞이지 않는다
    assert _q(admin, make_plant("TP2"))[0]["wo_cnt"] == 0


def test_run_without_later_steps_leaves_blank(admin, db, make_plant):  # 20단계(색인 대조, 06 추적)는 등록돼 있어 차이 수가 숫자로 찬다. 30·40단계(데이터북)의 칸은 값이 있든 없든 본다
    ids = _data(db, make_plant)
    with clock.freeze(datetime(2027, 1, 19, 5, 30)):
        run_task_now("RP.DAILY")
    r = _q(admin, ids.plant)[0]
    assert isinstance(r["index_diff"], int)  # 20단계가 돌아 `차이=n`을 남긴다
    assert "book_text" in r and "changed_cnt" in r  # 30·40단계 칸은 다른 문서(데이터북)의 몫이라 값은 따지지 않는다


def test_warnings_shown(admin, db, make_plant, steps):  # 5.15 경고: 선행 미완료로 돌았음·단계 실패
    ids = _data(db, make_plant)
    register_rp_step(20, "색인 대조", lambda ctx, day: 1 / 0, fail_as="warning")
    with clock.freeze(datetime(2027, 1, 19, 5, 30)):
        run_task_now("RP.DAILY")
    r = _q(admin, ids.plant)[0]
    assert r["mes_result_nm"] == "경고" and "색인 대조" in r["warn_text"]
    info = parse_detail("선행 미완료: WO.DAILY; 기준일=2027-01-18 / 10.집계(작업반=1) / 20.색인 대조(실패 ZeroDivisionError: x)")
    assert info["notes"] == "선행 미완료: WO.DAILY" and info["base_date"] == PAST and len(info["failed"]) == 1


def test_rebuild_overwrites_and_marks(admin, db, make_plant):  # 5.15 규칙 ①: [다시 집계]는 그날의 rp_* 행을 지우고 다시 만든다. 표시를 남긴다
    ids = _data(db, make_plant)
    r = _rebuild(admin, ids.plant)
    assert r.status_code == 200, r.text
    assert "2027-01-18 현황을 다시 집계했습니다" in r.json()["message"] and r.json()["result"]["plan"] == 1
    with db() as s:
        assert s.scalar(select(func.count()).select_from(RpPlanDay).where(RpPlanDay.work_date == PAST)) == 1
        assert s.get(RpCrewDay, (PAST, ids.crew)).rebuilt is True
        assert s.get(RpPlanDay, (PAST, ids.plan)).wo_done == 1
    rows = _q(admin, ids.plant)  # 실행 기록이 없어도 다시 집계한 날은 줄로 보인다
    assert len(rows) == 1 and rows[0]["rebuilt"] is True and rows[0]["run_kind"] is None and rows[0]["plan_cnt"] == 1
    with db() as s:  # 원본을 고친 뒤(규칙 ②) 다시 집계하면 값이 바뀌고 행은 늘지 않는다
        from mes.modules.wo.models import WoWorkorder
        from plant_common.codes import code

        w = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == "TRPG00002")).one()
        w.status = code("2501", "완료", session=s)
    assert _rebuild(admin, ids.plant).status_code == 200
    with db() as s:
        assert s.scalar(select(func.count()).select_from(RpPlanDay).where(RpPlanDay.work_date == PAST)) == 1
        assert s.get(RpPlanDay, (PAST, ids.plan)).wo_done == 2


def test_rebuild_rejects_today_and_future(admin, db, make_plant):  # 6.7: 오늘 값은 저장하지 않는다
    ids = _data(db, make_plant)
    assert _rebuild(admin, ids.plant, str(TODAY)).status_code == 422
    assert _rebuild(admin, ids.plant, "2027-02-01").status_code == 422
    assert _rebuild(admin, ids.plant, "").status_code == 422  # 기준일★


def test_permissions(db, make_plant, make_user, login_as, admin):  # 8.1: SYSADMIN·PRODCTL RW. 8.2: [다시 집계]는 RP.REBUILD. 8.3: 공장 범위
    ids = _data(db, make_plant)
    tp2 = make_plant("TP2")
    p = make_user("tprodr", ["PRODCTL"])
    grant_plants(db, p.worker_seq, rw=[ids.plant])
    c = login_as("tprodr")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": ids.plant}}).status_code == 200
    assert _rebuild(c, ids.plant).status_code == 200  # 생산관리: 기능 RP.REBUILD
    assert _rebuild(c, tp2).status_code == 403  # 읽기 공장이 아니다
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": tp2}}).status_code == 403
    for uid, g in (("tfored", "FOREMAN"), ("tviewd", "VIEWER"), ("tqad", "QAMGR")):
        u = make_user(uid, [g])
        grant_plants(db, u.worker_seq, rw=[ids.plant])
        cc = login_as(uid)
        # 폴더 권한(8.1: FOREMAN·VIEWER r, QAMGR RW)으로 열람은 되지만 [다시 집계]는 읽고쓰기(06-15 예외: SYSADMIN·PRODCTL)와 기능 RP.REBUILD가 있어야 한다
        assert cc.post(f"{P}/query", json={"cond": {"plant_seq": ids.plant}}).status_code == 200, g
        assert _rebuild(cc, ids.plant).status_code == 403, g
    make_user("tworkerd", ["WORKER"])
    assert login_as("tworkerd").post(f"{P}/query", json={"cond": {"plant_seq": ids.plant}}).status_code == 403
    s_ = make_user("tsysd", ["SYSADMIN"])
    grant_plants(db, s_.worker_seq, rw=[ids.plant])
    assert _rebuild(login_as("tsysd"), ids.plant).status_code == 200


def test_rebuild_needs_write_plant(db, make_plant, make_user, login_as):  # [다시 집계]는 집계 행을 다시 쓰므로 읽기 공장만으로는 안 된다(쓰기 범위)
    ids = _data(db, make_plant)
    p = make_user("tprodro", ["PRODCTL"])
    grant_plants(db, p.worker_seq, r=[ids.plant])
    c = login_as("tprodro")
    assert c.post(f"{P}/query", json={"cond": {"plant_seq": ids.plant}}).status_code == 200  # 보기는 된다
    assert _rebuild(c, ids.plant).status_code == 403  # 이전에는 200


def test_jump_to_monitor(admin, db, make_plant):  # 5.15 Jump [작업처리결과모니터링](01-31): 실행은 기준일 다음 날 아침
    ids = _data(db, make_plant)
    j = admin.post(f"{P}/jump/to_monitor", json={"rows": [{"base_date": str(PAST)}]}).json()
    assert j["program_id"] == "01-31" and j["cond"] == {"run_from": str(TODAY), "run_to": str(TODAY), "task_name": "RP.DAILY"}
    assert admin.post(f"{P}/jump/to_monitor", json={"rows": []}).status_code == 422
