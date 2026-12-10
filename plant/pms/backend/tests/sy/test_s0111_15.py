"""01-11 배치·연동 현황과 01-15 예약 작업 (01 5.11·5.15절, 4.9절)."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import JOBS, JobResult
from plant_common.screen import F

from pms.modules.sy.models import IfLog, SyAuditLog, SyJob, SyJobRun
from pms.modules.sy.runner import JOB_PARAMS, run_due_with_prereq
from pms.modules.sy.seed.s140_jobs import add_job

from .test_runner import Calls, add, runs, tick

S = "/api/v1/pms/sy/01-11"
J = "/api/v1/pms/sy/01-15"


def now0() -> datetime:
    return datetime.now().replace(microsecond=0)


def mk_run(db, task, *, start, end=None, wait=0, peer=None, pms="성공", detail=None, warn=0, err=0, proc=0, kind="예약"):
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == task)).one()
        r = SyJobRun(job_seq=j.job_seq, run_kind_cd=code("1206", kind, session=s), base_date=start.date(), started_at=start,
                     ended_at=end or start + timedelta(seconds=3), wait_min=wait, peer_result_cd=code("1205", peer, session=s) if peer else None,
                     pms_result_cd=code("1205", pms, session=s), pms_detail=detail, processed_count=proc, warn_count=warn, error_count=err)
        s.add(r)
        s.flush()
        return r.run_seq


def mk_log(db, if_no, direction, *, start, peer="성공", pms="성공", pms_detail=None, job_run_seq=None, key="K1"):
    with db() as s:
        lg = IfLog(direction_cd=code("1202", direction, session=s), if_no=if_no, if_key=key, started_at=start,
                   ended_at=start + timedelta(seconds=1), elapsed_ms=1500, peer_result_cd=code("1205", peer, session=s),
                   pms_result_cd=code("1205", pms, session=s), pms_detail=pms_detail, job_run_seq=job_run_seq, created_at=start)
        s.add(lg)
        s.flush()
        return lg.log_seq


def rows11(admin, **cond):
    r = admin.post(f"{S}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- 01-11


def test_5_11_definition(admin):
    d = admin.get(f"{S}/def").json()["def"]
    assert d["name"] == "배치·연동 현황" and d["menu_cd"] == "SET11"
    assert [c["label"] for c in d["cond"]] == ["처리일자(부터)", "처리일자(까지)", "예약유형", "인터페이스·작업명", "오류만"]
    assert [b["label"] for b in d["badges"]] == ["성공", "경고", "실패", "보류", "전체"]
    assert [c["label"] for c in d["sheets"][0]["columns"] if not c.get("hidden")] == [
        "예약명", "작업명", "예약유형", "시작", "종료", "소요(초)", "선행 대기(분)", "상대 결과", "상대 상세", "PMS 결과", "PMS 상세", "처리건수",
        "경고건수", "오류건수"]
    assert [j["label"] for j in d["jumps"]] == ["연동 기록", "연동 대기열"]
    assert next(c for c in d["cond"] if c["name"] == "run_from")["required"] is True


def test_5_11_one_row_per_run_in_start_order_with_wait_minutes_and_pms_result(admin, db):
    t = now0().replace(hour=6, minute=0, second=0)
    mk_run(db, "NT.DAILY", start=t + timedelta(hours=3), wait=30, pms="경고", detail="선행 미완료(WK.DELAY.JUDGE): 30분 기다린 뒤 실행.", warn=1)
    mk_run(db, "WK.DELAY.JUDGE", start=t, proc=4)
    mk_run(db, "PJ.FORECAST", start=t + timedelta(minutes=1), pms="실패", detail="RuntimeError", err=1)
    day = t.date().isoformat()
    res = rows11(admin, run_from=day, run_to=day)
    rows = res["sheets"]["sheet1"]["rows"]
    mine = [r for r in rows if r["task_name"] in ("NT.DAILY", "WK.DELAY.JUDGE", "PJ.FORECAST") and r["row_kind"] == "run"]
    assert [r["task_name"] for r in mine] == ["WK.DELAY.JUDGE", "PJ.FORECAST", "NT.DAILY"]  # 시작 시각 순
    nt = mine[2]
    assert nt["job_name"] == "일일 알림" and code_name(nt["job_kind_cd"]) == "매일" and nt["wait_min"] == 30
    assert code_name(nt["pms_result_cd"]) == "경고" and "선행 미완료" in nt["pms_detail"] and nt["warn_count"] == 1 and nt["elapsed_sec"] == 3
    assert mine[0]["processed_count"] == 4 and mine[0]["peer_result_cd"] is None
    b = res["badges"]
    assert b["경고"] >= 1 and b["실패"] >= 1 and b["성공"] >= 1 and b["all"] == b["성공"] + b["경고"] + b["실패"] + b["보류"]
    assert {r["task_name"] for r in rows11(admin, run_from=day, run_to=day, only_error=True)["sheets"]["sheet1"]["rows"]} == {"PJ.FORECAST"}
    other = (t + timedelta(days=400)).date().isoformat()  # 시연 seed의 실행 기록(2026-03 ~ 2027-01)과 겹치지 않는 날
    assert rows11(admin, run_from=other, run_to=other)["sheets"]["sheet1"]["rows"] == []


def test_5_11_if_log_rows_not_belonging_to_a_run_are_rows_too(admin, db):
    t = now0()
    run_seq = mk_run(db, "IF.OUTBOX.DISPATCH", start=t, peer="성공")
    mk_log(db, "IF-PMS-04", "보냄", start=t + timedelta(seconds=5), key="SEND-1")
    mk_log(db, "IF-PMS-01", "받음", start=t + timedelta(seconds=6), key="RECV-1")
    mk_log(db, "IF-PMS-03", "받음", start=t + timedelta(seconds=7), pms="실패", key="RECV-2")
    mk_log(db, "IF-PMS-02", "받음", start=t + timedelta(seconds=8), pms_detail="보류: 프로젝트 없음 HRS-1", key="RECV-3")
    mk_log(db, "IF-PMS-04", "보냄", start=t + timedelta(seconds=9), job_run_seq=run_seq, key="IN-RUN")  # 예약 실행에 속한 기록은 행이 아니다
    day = t.date().isoformat()
    res = rows11(admin, run_from=day, run_to=day)
    rows = res["sheets"]["sheet1"]["rows"]
    logs = {r["task_name"]: r for r in rows if r["row_kind"] == "log"}
    assert set(logs) == {"IF-PMS-04", "IF-PMS-01", "IF-PMS-03", "IF-PMS-02"} and len([r for r in rows if r["row_kind"] == "log"]) == 4
    assert code_name(logs["IF-PMS-04"]["job_kind_cd"]) == "즉시" and code_name(logs["IF-PMS-01"]["job_kind_cd"]) == "수신"
    assert logs["IF-PMS-01"]["job_name"] == "IF-PMS-01" and logs["IF-PMS-01"]["elapsed_sec"] in (1, 2)
    assert code_name(logs["IF-PMS-01"]["peer_result_cd"]) == "성공" and code_name(logs["IF-PMS-03"]["pms_result_cd"]) == "실패"
    b = res["badges"]
    assert b["보류"] >= 1 and b["실패"] >= 1  # 받은 호출을 보류로 남긴 행은 보류
    held = rows11(admin, run_from=day, run_to=day, state="보류")["sheets"]["sheet1"]["rows"]
    assert [r["task_name"] for r in held] == ["IF-PMS-02"]
    assert [r["task_name"] for r in rows11(admin, run_from=day, run_to=day, job_kind_cd=code("1204", "수신"), state="실패")["sheets"]["sheet1"]["rows"]
            ] == ["IF-PMS-03"]
    kinds = {r["row_kind"] for r in rows11(admin, run_from=day, run_to=day, job_kind_cd=code("1204", "매일"))["sheets"]["sheet1"]["rows"]}
    assert kinds <= {"run"}  # 예약유형을 고르면 연동 기록 행은 즉시·수신일 때만
    assert [r["task_name"] for r in rows11(admin, run_from=day, run_to=day, task_name="IF-PMS-03")["sheets"]["sheet1"]["rows"]] == ["IF-PMS-03"]
    bad = admin.post(f"{S}/query", json={"cond": {"run_from": day, "run_to": day, "state": "엉뚱"}})
    assert bad.status_code in (400, 422)


def test_5_11_jumps_open_the_log_and_the_queue_with_conditions(admin, db):
    t = now0()
    run_seq = mk_run(db, "SY.SESSION.PURGE", start=t)
    log_seq = mk_log(db, "IF-PMS-04", "보냄", start=t, key="JUMP-1")
    day = t.date().isoformat()
    r = admin.post(f"{S}/jump/to_log", json={"rows": [{"row_kind": "run", "run_seq": run_seq}]})
    assert r.status_code == 200 and r.json()["cond"] == {"log_from": day, "log_to": day}
    r = admin.post(f"{S}/jump/to_log", json={"rows": [{"row_kind": "log", "log_seq": log_seq}]})
    assert r.json()["cond"] == {"log_from": day, "log_to": day, "if_no": "IF-PMS-04", "if_key": "JUMP-1"}
    r = admin.post(f"{S}/jump/to_outbox", json={"rows": [{"row_kind": "log", "log_seq": log_seq}]})
    assert r.json()["cond"]["if_no"] == "IF-PMS-04" and r.json()["cond"]["created_from"] == day
    assert admin.post(f"{S}/jump/to_log", json={"rows": []}).status_code == 422
    assert admin.post(f"{S}/jump/to_log", json={"rows": [{"row_kind": "log", "log_seq": 99999999}]}).status_code == 404


def test_4_9_morning_batch_lines_with_waiting_show_up_together(admin, db, monkeypatch):
    """실제 실행기가 남긴 줄이 그대로 보인다: 선행을 기다린 줄은 선행 대기(분)와 PMS 결과 경고·사유."""
    calls = Calls(monkeypatch)
    calls.reg("T.A")
    calls.reg("T.B")
    d0 = datetime(2027, 1, 12, 6, 0, 0)
    add(db, "T.A", due=d0 + timedelta(days=1))
    add(db, "T.B", prereq=["T.A"], wait=30, due=d0)
    tick(d0 + timedelta(minutes=30))
    rows = rows11(admin, run_from="2027-01-12", run_to="2027-01-12")["sheets"]["sheet1"]["rows"]
    (r,) = [x for x in rows if x["task_name"] == "T.B"]
    assert r["wait_min"] == 30 and code_name(r["pms_result_cd"]) == "경고" and r["pms_detail"].startswith("선행 미완료(T.A)")


# ---------------------------------------------------------------- 01-15


def jobs15(admin, **cond):
    r = admin.post(f"{J}/query", json={"cond": cond})
    assert r.status_code == 200, r.text
    return r.json()["sheets"]["sheet1"]["rows"]


def job15(admin, task):
    return next(r for r in jobs15(admin) if r["task_name"] == task)


def jrow(db, task) -> SyJob:
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == task)).one()
        s.expunge(j)
        return j


def audits15(db, task):
    with db() as s:
        return [a for a in s.scalars(select(SyAuditLog).where(SyAuditLog.event_cd == code("1014", "예약작업변경")).order_by(SyAuditLog.audit_seq))
                if task in a.target_label]


def test_5_15_definition_and_rows(admin):
    d = admin.get(f"{J}/def").json()["def"]
    assert d["name"] == "예약 작업" and d["menu_cd"] == "SET11" and d["buttons"] == ["query", "save"]
    assert [c["label"] for c in d["cond"]] == ["예약명", "작업명", "담당 문서"]
    cols = {c["label"]: c for c in d["sheets"][0]["columns"] if not c.get("hidden")}
    assert list(cols) == ["예약명", "작업명", "예약유형", "실행시각", "요일", "일자", "간격(분)", "선행 작업", "대기 한도(분)", "한도 지남", "사용",
                          "다음 실행", "최근 결과", "담당 문서", "비고", "매개변수"]
    for gray in ("예약명", "작업명", "예약유형", "선행 작업", "한도 지남", "다음 실행", "최근 결과", "담당 문서", "비고", "매개변수"):
        assert cols[gray].get("readonly"), gray
    for edit in ("실행시각", "요일", "일자", "간격(분)", "대기 한도(분)", "사용"):
        assert not cols[edit].get("readonly"), edit
    assert [(a["label"], a["scope"]) for a in d["actions"]] == [("지금 실행", "rows")]
    assert [p["label"] for p in d["actions"][0]["params"]] == ["매개변수(이름=값, …)"]
    nt = job15(admin, "NT.DAILY")
    assert nt["job_name"] == "일일 알림" and nt["run_time"] == "09:00" and nt["wait_max_min"] == 30 and nt["timeout_action"] == "실행"
    assert nt["prereq_tasks"] == "WK.DELAY.JUDGE,PJ.FORECAST,gr.daily,MF.DAILY,PJ.STATUS,rp_daily_snapshot" and nt["param_names"] == "base_date(기준일)"
    assert [r["task_name"] for r in jobs15(admin, owner_doc="01")] and {r["owner_doc"] for r in jobs15(admin, owner_doc="01")} == {"01"}
    assert [r["task_name"] for r in jobs15(admin, task_name="NT.")] == ["NT.DAILY", "NT.MAIL.SEND"] or len(jobs15(admin, task_name="NT.")) == 2
    assert [r["task_name"] for r in jobs15(admin, job_name="세션")] == ["SY.SESSION.PURGE"]


def test_5_15_save_changes_time_wait_limit_and_use_recomputes_next_run_and_audits(admin, db):
    row = job15(admin, "NT.DAILY")
    r = admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "run_time": "08:30", "wait_max_min": 45}]}})
    assert r.status_code == 200 and "1건" in r.json()["message"], r.text
    j = jrow(db, "NT.DAILY")
    assert j.run_time == time(8, 30) and j.wait_max_min == 45 and j.use_yn is True
    assert j.next_run_at is not None and (j.next_run_at.hour, j.next_run_at.minute) == (8, 30) and j.next_run_at > clock.now()  # 다시 계산
    (a,) = audits15(db, "NT.DAILY")
    assert json.loads(a.before_val) == {"run_time": "09:00", "wait_max_min": 30} and json.loads(a.after_val) == {"run_time": "08:30", "wait_max_min": 45}
    # 사용 안 함 → 다음 실행을 비운다. 다시 켜면 다시 계산
    row = job15(admin, "SY.SESSION.PURGE")
    admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "use_yn": False}]}})
    assert jrow(db, "SY.SESSION.PURGE").use_yn is False and jrow(db, "SY.SESSION.PURGE").next_run_at is None
    admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**job15(admin, "SY.SESSION.PURGE"), "_state": "U", "use_yn": True, "interval_min": 5}]}})
    j = jrow(db, "SY.SESSION.PURGE")
    assert j.use_yn and j.interval_min == 5 and j.next_run_at is not None
    assert len(audits15(db, "SY.SESSION.PURGE")) == 2
    # 같은 값 저장은 감사 기록을 늘리지 않는다
    admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**job15(admin, "NT.DAILY"), "_state": "U"}]}})
    assert len(audits15(db, "NT.DAILY")) == 1


def test_5_15_only_schedule_wait_limit_and_use_can_be_changed(admin, db):
    row = job15(admin, "NT.DAILY")
    evil = {**row, "_state": "U", "job_name": "이름 바꿈", "task_name": "HACK", "job_kind_cd": code("1204", "간격"), "prereq_tasks": "",
            "timeout_action": "건너뜀", "owner_doc": "09", "remark": "바꿈", "next_run_at": "2030-01-01T00:00:00"}
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [evil]}}).status_code == 200
    j = jrow(db, "NT.DAILY")
    assert (j.job_name, j.task_name, code_name(j.job_kind_cd), j.timeout_action, j.owner_doc, j.remark) == ("일일 알림", "NT.DAILY", "매일", "실행", "01", None)
    assert j.prereq_tasks.startswith("WK.DELAY.JUDGE")  # 선행 관계는 seed로만 바꾼다
    assert audits15(db, "NT.DAILY") == []
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [{"_state": "A", "job_name": "x"}]}}).status_code in (400, 422)
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "D"}]}}).status_code == 422
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "wait_max_min": 1, "updated_at": "2020-01-01T00:00:00"}]}}
                      ).status_code == 409


@pytest.mark.parametrize("task,change,field", [
    ("NT.DAILY", {"run_time": ""}, "run_time"),            # 매일은 실행시각 필수
    ("NT.DAILY", {"run_time": "25:99"}, "run_time"),
    ("NT.DAILY", {"run_time": "아침"}, "run_time"),
    ("NT.MAIL.SEND", {"interval_min": 0}, "interval_min"),  # 간격은 1분 이상
    ("SY.LOG.PURGE", {"run_day": 40}, "run_day"),           # 매월 일자 1~31
    ("NT.DAILY", {"wait_max_min": -1}, "wait_max_min"),
    ("NT.DAILY", {"wait_max_min": 2000}, "wait_max_min"),
])
def test_5_15_validation_by_schedule_kind(admin, task, change, field):
    row = job15(admin, task)
    r = admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", **change}]}})
    assert r.status_code == 422 and any(e["field"] == field for e in r.json()["errors"]), r.text


def test_5_15_weekly_jobs_need_a_weekday(admin, db):
    with db() as s:
        add_job(s, "주간 시험", "T.WEEK", "매주", time(7, 0), run_weekday=1)
    row = job15(admin, "T.WEEK")
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "run_weekday": 9}]}}).status_code == 422
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "run_weekday": 3}]}}).status_code == 200
    assert jrow(db, "T.WEEK").run_weekday == 3 and jrow(db, "T.WEEK").next_run_at.isoweekday() == 3


def test_5_15_earlier_time_than_prerequisite_still_waits_for_it(admin, db, monkeypatch):
    calls = Calls(monkeypatch)
    calls.reg("T.A")
    calls.reg("T.B")
    add(db, "T.A", due=datetime(2027, 1, 13, 6, 0, 0))
    add(db, "T.B", prereq=["T.A"], wait=60, at=time(7, 0), due=datetime(2027, 1, 12, 7, 0, 0))
    row = job15(admin, "T.B")
    assert admin.post(f"{J}/save", json={"sheets": {"sheet1": [{**row, "_state": "U", "run_time": "05:00"}]}}).status_code == 200
    with db() as s:
        s.scalars(select(SyJob).where(SyJob.task_name == "T.B")).one().next_run_at = datetime(2027, 1, 12, 5, 0, 0)
    assert tick(datetime(2027, 1, 12, 5, 30, 0)) == [] and calls == []  # 선행(T.A)이 끝나기를 기다린다


def test_5_15_run_now_runs_once_and_records_a_manual_run(admin, db, monkeypatch):
    calls = Calls(monkeypatch)
    calls.reg("T.N")
    with db() as s:
        add_job(s, "지금 시험", "T.N", "매일", time(3, 0), prereq=["T.Never"])
    row = job15(admin, "T.N")
    r = admin.post(f"{J}/actions/run_now", json={"rows": [row], "params": {}})
    assert r.status_code == 200, r.text
    assert calls == ["T.N"] and "실행했습니다(결과: 성공)" in r.json()["message"] and "T.N 끝" in r.json()["message"]
    with db() as s:
        (run,) = list(s.scalars(select(SyJobRun).join(SyJob, SyJob.job_seq == SyJobRun.job_seq).where(SyJob.task_name == "T.N")))
    assert code_name(run.run_kind_cd) == "수동" and run.run_by is not None and run.wait_min == 0
    assert job15(admin, "T.N")["last_result"] == "성공"
    assert admin.post(f"{J}/actions/run_now", json={"rows": [], "params": {}}).status_code == 422
    assert admin.post(f"{J}/actions/run_now", json={"rows": [row, row], "params": {}}).status_code == 422


def test_5_15_run_now_asks_for_declared_params_and_rejects_bad_values(admin, db, monkeypatch):
    got = {}
    monkeypatch.setitem(JOBS, "T.Q", lambda ctx: got.update(ctx.params) or JobResult(processed=1))
    monkeypatch.setitem(JOB_PARAMS, "T.Q", [F("pjt_seq", "프로젝트", "int", required=True)])
    with db() as s:
        add_job(s, "매개변수 시험", "T.Q", "매일", time(3, 0))
    row = job15(admin, "T.Q")
    assert row["param_names"] == "pjt_seq(프로젝트)"
    r = admin.post(f"{J}/actions/run_now", json={"rows": [row], "params": {}})
    assert r.status_code == 422 and "프로젝트" in r.json()["message"] and got == {}  # 값을 묻는다(실행하지 않는다)
    assert admin.post(f"{J}/actions/run_now", json={"rows": [row], "params": {"run_params": "pjt_seq=abc"}}).status_code == 422
    assert admin.post(f"{J}/actions/run_now", json={"rows": [row], "params": {"run_params": "pjt_seq=7, x=1"}}).status_code == 422
    r = admin.post(f"{J}/actions/run_now", json={"rows": [row], "params": {"run_params": "pjt_seq=7"}})
    assert r.status_code == 200 and got == {"pjt_seq": 7}


def test_5_15_run_now_of_an_unregistered_job_leaves_a_warning_only(admin, db):
    with db() as s:
        add_job(s, "등록 없음", "T.Nothing", "매일", time(3, 0))
    r = admin.post(f"{J}/actions/run_now", json={"rows": [job15(admin, "T.Nothing")], "params": {}})
    assert r.status_code == 200 and "경고" in r.json()["message"] and "등록되지 않은" in r.json()["message"]
    assert job15(admin, "T.Nothing")["last_result"] == "경고"


def test_5_15_only_system_admins_open_both_screens(make_user, login_as):
    make_user("ntw1", ["GENERAL"])
    c = login_as("ntw1")
    assert c.get(f"{J}/def").status_code == 403 and c.get(f"{S}/def").status_code == 403
