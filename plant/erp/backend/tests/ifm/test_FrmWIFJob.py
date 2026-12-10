"""예약작업등록 (ERP 01 5.57절) — 시각·사용여부 수정, [지금실행], [전체재전송]."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.jobs import JOBS, JobContext, JobResult

from erp.modules.sy.models import SyJob, SyJobRun, SyUser

P = "/api/v1/if/FrmWIFJob"


def _job(db, task: str) -> SyJob:
    with db() as s:
        return s.scalars(select(SyJob).where(SyJob.task_name == task)).one()


def _rows(admin, **cond):
    return admin.post(f"{P}/query", json={"cond": cond}).json()["sheets"]["sheet1"]["rows"]


def _row(admin, task: str) -> dict:
    return next(r for r in _rows(admin) if r["task_name"] == task)


def _save(admin, row: dict, **changes):
    return admin.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", **changes}]}})


def _kind(name: str) -> str:
    return code("1011", name)


# 5.57 화면 정의
def test_def_buttons_and_columns(admin):
    d = admin.get(f"{P}/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [a["id"] for a in d["actions"]] == ["run_now", "full_resend"]
    sh = d["sheets"][0]
    assert sh["row_add"] is False and sh["row_delete"] is False
    labels = [c["label"] for c in sh["columns"]]
    for want in ("예약명", "작업명", "예약유형", "실행시각", "요일", "일자", "간격(분)", "사용여부", "다음실행일시",
                 "최근실행결과", "담당 문서", "비고"):
        assert want in labels
    assert [c["label"] for c in d["cond"]] == ["예약명", "작업명", "담당 문서"]


def test_query_lists_seeded_jobs_and_conditions(admin):
    rows = _rows(admin)
    tasks = {r["task_name"] for r in rows}
    assert {"HR.ORDER.APPLY", "IF.OUTBOX.DISPATCH", "SY.APPR.EXPIRE", "SY.LOG.PURGE", "IF-MES-01.DAILY"} <= tasks
    one = _row(admin, "IF.OUTBOX.DISPATCH")
    assert one["job_kind_nm"] == "간격" and one["interval_min"] == 1 and one["last_result"] is None
    assert one["run_time"] is None and _row(admin, "HR.ORDER.APPLY")["run_time"] == "00:05"
    assert [r["task_name"] for r in _rows(admin, task_name="SY.APPR")] == ["SY.APPR.EXPIRE"]
    assert all("동기화" in r["job_name"] for r in _rows(admin, job_name="동기화"))
    assert {r["owner_doc"] for r in _rows(admin, owner_doc="01")} == {"01"}


# 5.57 규칙: 여기서는 시각·사용여부만 바꾼다. 다음실행일시를 다시 계산한다
def test_save_time_recomputes_next_run_and_disable_clears_it(admin, db):
    row = _row(admin, "HR.ORDER.APPLY")
    r = _save(admin, row, run_time="13:30", remark="점심 뒤로 미룸")
    assert r.status_code == 200, r.text
    j = _job(db, "HR.ORDER.APPLY")
    assert j.run_time.hour == 13 and j.run_time.minute == 30 and j.remark == "점심 뒤로 미룸"
    assert j.next_run_at is not None and j.next_run_at > clock.now() - timedelta(seconds=5)
    assert (j.next_run_at.hour, j.next_run_at.minute) == (13, 30)
    # 사용 안 함: 다음실행일시를 비운다(다시 켤 때 옛 시각으로 바로 돌지 않게)
    row = _row(admin, "HR.ORDER.APPLY")
    assert _save(admin, row, use_yn=False).status_code == 200
    assert _job(db, "HR.ORDER.APPLY").next_run_at is None and _job(db, "HR.ORDER.APPLY").use_yn is False
    row = _row(admin, "HR.ORDER.APPLY")
    assert _save(admin, row, use_yn=True).status_code == 200
    assert _job(db, "HR.ORDER.APPLY").next_run_at is not None


def test_save_cannot_rename_add_or_delete(admin, db):
    row = _row(admin, "HR.ORDER.APPLY")
    assert _save(admin, row, job_name="바꾼 이름", task_name="X.Y").status_code == 200  # 읽기 전용 칸은 무시
    j = _job(db, "HR.ORDER.APPLY")
    assert j.job_name == "발령 반영" and j.task_name == "HR.ORDER.APPLY"
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [{"_state": "A", "job_name": "새 작업", "task_name": "NEW.TASK",
                                                              "job_kind": _kind("매일"), "run_time": "01:00"}]}})
    assert r.status_code == 422
    r = admin.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "_state": "D"}]}})
    assert r.status_code == 422
    with db() as s:
        assert s.scalars(select(SyJob).where(SyJob.task_name == "NEW.TASK")).first() is None
        assert s.scalars(select(SyJob).where(SyJob.task_name == "HR.ORDER.APPLY")).first() is not None


def test_save_validates_schedule_by_kind(admin):
    row = _row(admin, "HR.ORDER.APPLY")
    fields = lambda r: {(e["field"], e["row"]) for e in r.json()["errors"]}  # noqa: E731
    r = _save(admin, row, job_kind=_kind("매주"))  # 요일 없음
    assert r.status_code == 422 and ("run_weekday", 0) in fields(r)
    r = _save(admin, row, job_kind=_kind("매주"), run_weekday=8)
    assert r.status_code == 422 and ("run_weekday", 0) in fields(r)
    r = _save(admin, row, job_kind=_kind("매월"), run_day=0)
    assert r.status_code == 422 and ("run_day", 0) in fields(r)
    r = _save(admin, row, job_kind=_kind("간격"), interval_min=0)
    assert r.status_code == 422 and ("interval_min", 0) in fields(r)
    r = _save(admin, row, run_time=None)  # 매일은 실행시각 필수
    assert r.status_code == 422 and ("run_time", 0) in fields(r)
    r = _save(admin, row, run_time="25:99")
    assert r.status_code == 422 and ("run_time", 0) in fields(r)
    r = _save(admin, row, job_kind=_kind("즉시"))  # 즉시·수신은 예약이 아니다
    assert r.status_code == 422 and ("job_kind", 0) in fields(r)
    ok = _save(admin, row, job_kind=_kind("매주"), run_weekday=3, run_time="09:00")
    assert ok.status_code == 200
    got = _row(admin, "HR.ORDER.APPLY")
    assert got["job_kind_nm"] == "매주" and got["run_weekday"] == 3 and got["run_time"] == "09:00"


# 5.57 규칙: [지금실행]은 예약유형과 상관없이 한 번 실행하고 실행구분을 수동으로 남긴다
@pytest.fixture()
def echo_handler(monkeypatch):
    seen = {"calls": 0, "params": []}

    def handler(ctx: JobContext) -> JobResult:
        seen["calls"] += 1
        seen["params"].append(dict(ctx.params))
        return JobResult(processed=3, detail="시험 실행")

    monkeypatch.setitem(JOBS, "SY.USER.DORMANT", handler)
    monkeypatch.setitem(JOBS, "IF-MES-01.DAILY", handler)
    return seen


def test_run_now_records_manual_run(admin, db, echo_handler):
    row = _row(admin, "SY.USER.DORMANT")
    admin_seq = None
    with db() as s:
        admin_seq = s.scalars(select(SyUser).where(SyUser.user_id == "admin")).one().user_seq
    r = admin.post(f"{P}/actions/run_now", json={"rows": [row]})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    assert res["erp_result"] == "성공" and res["processed_count"] == 3 and echo_handler["calls"] == 1
    with db() as s:
        run = s.get(SyJobRun, res["run_seq"])
        assert run.run_kind == "수동" and run.run_by == admin_seq and run.processed_count == 3
        assert run.erp_result == "성공" and run.ended_at is not None
        j = s.scalars(select(SyJob).where(SyJob.task_name == "SY.USER.DORMANT")).one()
        assert j.last_run_seq == run.run_seq
    # 최근실행결과가 목록에 보인다
    assert _row(admin, "SY.USER.DORMANT")["last_result"] == "성공"
    # 사용 안 함인 작업도, 예약유형과 상관없이 한 번 돌린다
    assert _save(admin, _row(admin, "SY.USER.DORMANT"), use_yn=False).status_code == 200
    assert admin.post(f"{P}/actions/run_now", json={"rows": [row]}).status_code == 200
    assert echo_handler["calls"] == 2


def test_run_now_failure_and_unregistered_handler(admin, db, monkeypatch):
    def boom(ctx):
        raise RuntimeError("마감된 달")

    monkeypatch.setitem(JOBS, "SY.USER.DORMANT", boom)
    r = admin.post(f"{P}/actions/run_now", json={"rows": [_row(admin, "SY.USER.DORMANT")]})
    assert r.status_code == 200 and r.json()["result"]["erp_result"] == "실패" and "RuntimeError" in r.json()["result"]["erp_detail"] and "마감된 달" not in r.json()["result"]["erp_detail"]
    monkeypatch.delitem(JOBS, "SY.USER.DORMANT")
    r = admin.post(f"{P}/actions/run_now", json={"rows": [_row(admin, "SY.USER.DORMANT")]})
    assert r.json()["result"]["erp_result"] == "실패" and "등록되지 않은 처리" in r.json()["result"]["erp_detail"]
    assert _row(admin, "SY.USER.DORMANT")["last_result"] == "실패"


def test_run_now_rejects_locked_and_bad_rows(admin, db, echo_handler):
    row = _row(admin, "SY.USER.DORMANT")
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "SY.USER.DORMANT")).one()
        j.locked_until = clock.now() + timedelta(minutes=10)
    r = admin.post(f"{P}/actions/run_now", json={"rows": [row]})
    assert r.status_code == 409 and echo_handler["calls"] == 0
    assert admin.post(f"{P}/actions/run_now", json={"rows": []}).status_code == 422
    assert admin.post(f"{P}/actions/run_now", json={"rows": [{"job_seq": 99999}]}).status_code == 404


# 5.57 규칙: [전체재전송]은 기준정보 동기화 작업만. 차분이 아니라 전체를 쌓도록 매개변수를 넘긴다
def test_full_resend_only_for_sync_jobs(admin, db, echo_handler):
    r = admin.post(f"{P}/actions/full_resend", json={"rows": [_row(admin, "SY.USER.DORMANT")]})
    assert r.status_code == 409 and "기준정보 동기화" in r.json()["message"] and echo_handler["calls"] == 0
    r = admin.post(f"{P}/actions/full_resend", json={"rows": [_row(admin, "IF-MES-01.DAILY")]})
    assert r.status_code == 200, r.text
    assert echo_handler["params"] == [{"full": True}] and r.json()["message"].startswith("전체재전송")
    with db() as s:
        run = s.get(SyJobRun, r.json()["result"]["run_seq"])
        assert run.run_kind == "수동"
    # [지금실행]은 전체 매개변수를 넘기지 않는다(차분)
    admin.post(f"{P}/actions/run_now", json={"rows": [_row(admin, "IF-MES-01.DAILY")]})
    assert echo_handler["params"][-1] == {}


# 7.1 권한
def test_permissions(admin, make_user, login_as, echo_handler):
    make_user("job_viewer", ["회계"])
    make_user("job_none", ["인사"])
    row = _row(admin, "SY.USER.DORMANT")
    v = login_as("job_viewer")
    d = v.get(f"{P}/def").json()
    assert d["def"]["actions"] == [] and not d["auth"]["can_rw"] and v.post(f"{P}/query", json={"cond": {}}).status_code == 200
    assert v.post(f"{P}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "use_yn": False}]}}).status_code == 403
    assert v.post(f"{P}/actions/run_now", json={"rows": [row]}).status_code == 403
    assert v.post(f"{P}/actions/full_resend", json={"rows": [row]}).status_code == 403
    n = login_as("job_none")
    assert n.post(f"{P}/query", json={"cond": {}}).status_code == 403
    assert n.post(f"{P}/actions/run_now", json={"rows": [row]}).status_code == 403
    assert echo_handler["calls"] == 0
