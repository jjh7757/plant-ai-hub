"""01-23 예약작업등록 (01 5.23절, 4.7절, 7.15절, 8.1·8.2절): 조회·저장, 고칠 수 있는 칸, 다음 실행, SY.LOG.PURGE 사용 고정, [지금실행]. 시연 seed가 있다는 전제다."""

from __future__ import annotations

from datetime import datetime, time

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name

from gw.modules.sy.models import SyDataChangeLog, SyFunc, SyGroupFuncAuth, SyJob, SyJobRun

URL = "/api/v1/gw/sy/01-23"
T0 = datetime(2026, 12, 9, 10, 0, 0)  # 수요일


@pytest.fixture()
def sysadm(make_user, login_as):
    make_user("t23adm", ["SYSADMIN"])
    return login_as("t23adm")


@pytest.fixture()
def auditor(make_user, login_as):
    make_user("t23aud", ["AUDIT"])
    return login_as("t23aud")


def rows(c, cond=None):
    r = c.post(URL + "/query", json={"cond": cond or {}})
    assert r.status_code == 200, r.text
    return {x["task_name"]: x for x in r.json()["sheets"]["sheet1"]["rows"]}


def save(c, rs):
    return c.post(URL + "/save", json={"head": None, "sheets": {"sheet1": rs}})


def upd(row, **kw):
    return {**row, "_state": "U", **kw}


def err(r):
    return {(e["block"], e["row"], e["field"]) for e in r.json()["errors"]}


def test_definition_matches_5_23(sysadm):  # 5.23: 버튼 조회·저장·[지금실행], 조회조건, 시트 열과 회색 칸
    d = sysadm.get(URL + "/def").json()["def"]
    assert d["buttons"] == ["query", "save"] and [(a["id"], a["label"]) for a in d["actions"]] == [("run_now", "지금실행")]
    assert [f["label"] for f in d["cond"]] == ["예약명", "작업명", "담당 문서"]
    cols = [c for c in d["sheets"][0]["columns"] if not c["hidden"]]
    assert [c["label"] for c in cols] == ["예약명", "작업명", "담당 문서", "예약유형", "실행시각", "요일", "일자", "간격(분)", "선행 작업", "대기 한도(분)",
                                         "한도 지남", "주말 건너뜀", "사용", "다음 실행", "최근 결과", "비고"]
    assert {c["label"] for c in cols if c["readonly"]} == {"작업명", "담당 문서", "선행 작업", "한도 지남", "다음 실행", "최근 결과"}
    assert not d["sheets"][0]["row_add"] and not d["sheets"][0]["row_delete"]


def test_seed_table_4_7(sysadm):  # 4.7: seed의 예약 작업 열여섯과 선행 관계(NT.DAILY는 1~6 모두, 대기 한도 30분)
    r = rows(sysadm)
    assert len(r) == 16
    daily = r["NT.DAILY"]
    assert daily["job_name"] == "일일 알림" and daily["job_kind"] == code("1519", "매일") and daily["job_kind_nm"] == "매일"
    assert daily["run_time"] == "08:10" and daily["wait_max_min"] == 30 and daily["skip_weekend"] is True and daily["timeout_action"] == "실행"
    assert daily["prereq_tasks"].split(",") == ["SY.ORG.CHECK", "IF.KEY.CHECK", "AL.DAILY", "EX.DAILY", "AP.DAILY", "NT.REMIND"]
    assert r["AP.DAILY"]["prereq_tasks"] == "SY.ORG.CHECK,AL.DAILY,EX.DAILY" and r["AP.DAILY"]["owner_doc"] == "03"
    assert r["SY.LOG.PURGE"]["run_day"] == 1 and r["IF.OUTBOX.DISPATCH"]["interval_min"] == 1 and r["IF.OUTBOX.DISPATCH"]["run_time"] is None


def test_query_filters(sysadm):  # 5.23 조회조건: 예약명·작업명·담당 문서
    assert set(rows(sysadm, {"task_name": "DAILY"})) >= {"AL.DAILY", "AP.DAILY", "EX.DAILY", "NT.DAILY"}
    assert set(rows(sysadm, {"job_name": "알림"})) >= {"NT.DAILY", "NT.MAIL.SEND"}
    assert {x["owner_doc"] for x in rows(sysadm, {"owner_doc": "04"}).values()} == {"04"}


def test_edit_time_wait_use_and_next_run_7_15(sysadm, db):  # 5.23: 시각·대기 한도·사용을 바꾸고 `다음 실행`을 다시 계산한다
    with clock.freeze(T0):
        row = rows(sysadm)["NT.DAILY"]
        r = save(sysadm, [upd(row, run_time="10:30", wait_max_min=45, remark="출근 뒤로")])
        assert r.status_code == 200, r.text
        got = rows(sysadm)["NT.DAILY"]
        assert (got["run_time"], got["wait_max_min"], got["remark"]) == ("10:30", 45, "출근 뒤로")
        assert got["next_run_at"] == "2026-12-09T10:30:00"
        assert got["prereq_tasks"] == row["prereq_tasks"] and got["timeout_action"] == "실행"  # 선행·한도 지남은 seed로만
        assert save(sysadm, [upd(got, use_yn=False)]).status_code == 200
        off = rows(sysadm)["NT.DAILY"]
        assert off["use_yn"] is False and off["next_run_at"] is None  # 끄면 비운다
        assert save(sysadm, [upd(off, use_yn=True)]).status_code == 200
        assert rows(sysadm)["NT.DAILY"]["next_run_at"] == "2026-12-09T10:30:00"  # 켜면 지금부터 다시 계산
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "NT.DAILY")).one()
        assert j.run_time == time(10, 30) and s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_job")).first()


def test_gray_columns_cannot_be_changed(sysadm, db):  # 5.23: 작업명·담당 문서·선행 작업·한도 지남은 요청 값을 믿지 않는다(회색)
    row = rows(sysadm)["SY.SESSION.PURGE"]
    r = save(sysadm, [upd(row, task_name="HACK", owner_doc="99", prereq_tasks="X", timeout_action="건너뜀", interval_min=20)])
    assert r.status_code == 200
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.job_seq == row["job_seq"])).one()
        assert (j.task_name, j.owner_doc, j.prereq_tasks, j.timeout_action, j.interval_min) == ("SY.SESSION.PURGE", "01", None, "실행", 20)


def test_schedule_validation(sysadm):  # 5.23·7.15: 예약유형별 필수 칸과 범위(422, row·field)
    r = rows(sysadm)
    cases = [
        (upd(r["NT.DAILY"], run_time="25:00"), "run_time"), (upd(r["NT.DAILY"], run_time="8시"), "run_time"),
        (upd(r["NT.DAILY"], run_time=""), "run_time"),
        (upd(r["SY.SESSION.PURGE"], interval_min=0), "interval_min"),
        (upd(r["SY.SESSION.PURGE"], interval_min=None), "interval_min"),
        (upd(r["SY.LOG.PURGE"], run_day=32), "run_day"), (upd(r["SY.LOG.PURGE"], run_day=0), "run_day"),
        (upd(r["NT.DAILY"], job_kind=code("1519", "매주"), run_weekday=8), "run_weekday"),
        (upd(r["NT.DAILY"], job_kind=code("1519", "즉시")), "job_kind"), (upd(r["NT.DAILY"], job_kind=code("1519", "수신")), "job_kind"),
        (upd(r["NT.DAILY"], wait_max_min=2000), "wait_max_min"), (upd(r["NT.DAILY"], job_name=" "), "job_name"),
    ]
    for row, field in cases:
        res = save(sysadm, [row])
        assert res.status_code == 422, (field, res.text)
        assert ("sheet1", 0, field) in err(res), field
    res = save(sysadm, [upd(r["NT.DAILY"], job_kind=code("1519", "매주"), run_weekday=3, run_time="07:05")])
    assert res.status_code == 200
    g = rows(sysadm)["NT.DAILY"]
    assert (code_name(g["job_kind"]), g["run_weekday"], g["run_time"]) == ("매주", 3, "07:05")


def test_log_purge_cannot_be_disabled_5_23(sysadm):  # 5.23: `SY.LOG.PURGE`는 사용을 끌 수 없다(보관 기간이 지난 개인 정보가 남지 않게)
    row = rows(sysadm)["SY.LOG.PURGE"]
    r = save(sysadm, [upd(row, use_yn=False)])
    assert r.status_code == 422 and ("sheet1", 0, "use_yn") in err(r)
    assert rows(sysadm)["SY.LOG.PURGE"]["use_yn"] is True
    assert save(sysadm, [upd(row, run_time="04:00")]).status_code == 200  # 시각은 바꿀 수 있다


def test_no_add_no_delete(sysadm):  # 5.23: 행은 각 문서가 seed로 넣는다 — 더하거나 지우면 화면 틀이 422로 막는다
    row = rows(sysadm)["NT.DAILY"]
    assert save(sysadm, [{**row, "_state": "D"}]).status_code == 422
    assert save(sysadm, [{**row, "_state": "A", "job_seq": None, "task_name": "NEW.TASK"}]).status_code == 422


def test_run_now_records_manual_run_5_23(sysadm, db, make_user):  # 5.23·7.15: [지금실행]은 한 번 실행하고 실행구분 `수동`으로 남긴다(사용 여부와 상관없이)
    row = rows(sysadm)["IF.KEY.CHECK"]
    assert save(sysadm, [upd(row, use_yn=False)]).status_code == 200
    r = sysadm.post(URL + "/actions/run_now", json={"rows": [rows(sysadm)["IF.KEY.CHECK"]]})
    assert r.status_code == 200, r.text
    run_seq = r.json()["result"]["run_seq"]
    assert r.json()["result"]["gw_result"] in ("성공", "경고", "실패") and "실행했습니다" in r.json()["message"]
    with db() as s:
        run = s.get(SyJobRun, run_seq)
        assert code_name(run.run_kind) == "수동" and run.run_by is not None and run.ended_at is not None
        assert run.job_seq == row["job_seq"] and s.get(SyJob, row["job_seq"]).last_run_seq == run_seq
    assert rows(sysadm)["IF.KEY.CHECK"]["last_result"] == r.json()["result"]["gw_result"]  # 최근 결과 칸
    assert sysadm.post(URL + "/actions/run_now", json={"rows": []}).status_code == 422
    assert sysadm.post(URL + "/actions/run_now", json={"rows": [{"job_seq": 99999}]}).status_code == 404


def test_run_now_conflicts_while_running(sysadm, db):  # 7.15: 잠금(`locked_until`)이 걸린 작업은 서버 하나에서만 돈다 — 실행 중이면 409
    row = rows(sysadm)["IF.KEY.CHECK"]
    with db() as s:
        s.get(SyJob, row["job_seq"]).locked_until = datetime(2099, 1, 1)
    assert sysadm.post(URL + "/actions/run_now", json={"rows": [row]}).status_code == 409


def test_run_now_needs_func_8_2(sysadm, db):  # 8.2: 화면 권한(읽고쓰기)이 있어도 기능 권한 `SY.JOB.RUN`이 없으면 [지금실행]은 403
    row = rows(sysadm)["IF.KEY.CHECK"]
    with db() as s:
        f = s.scalars(select(SyFunc).where(SyFunc.func_cd == "SY.JOB.RUN")).one()
        for a in s.scalars(select(SyGroupFuncAuth).where(SyGroupFuncAuth.func_seq == f.func_seq)):
            s.delete(a)
    assert sysadm.post(URL + "/actions/run_now", json={"rows": [row]}).status_code == 403
    assert save(sysadm, [upd(row, remark="저장은 된다")]).status_code == 200


def test_permissions_8_1(sysadm, auditor, make_user, login_as):  # 8.1: SYSADMIN 읽고쓰기, AUDIT 읽기만(저장·지금실행 403), 일반 사원 403
    assert rows(auditor)
    row = rows(auditor)["NT.DAILY"]
    assert save(auditor, [upd(row, remark="x")]).status_code == 403
    assert auditor.post(URL + "/actions/run_now", json={"rows": [row]}).status_code == 403
    make_user("t23gen")
    assert login_as("t23gen").post(URL + "/query", json={"cond": {}}).status_code == 403


def test_stale_row_conflict(sysadm):  # 2.2: 다른 사람이 먼저 고쳤으면 409
    row = rows(sysadm)["NT.DAILY"]
    assert save(sysadm, [upd(row, remark="먼저")]).status_code == 200
    assert save(sysadm, [upd(row, remark="늦게", updated_at="2001-01-01T00:00:00")]).status_code == 409
