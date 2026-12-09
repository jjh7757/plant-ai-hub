"""03 9.2절 제공 처리: 본문을 쓴 조회와 `@pending` 처리의 기본값 모양. `pjt_seq`·`task_seq`는 02가 없어도 되는 임의 정수다."""

from datetime import date, datetime

from plant_common.codes import code

from pms import pending as pending_mod
from pms.modules.wk import services as wk
from pms.modules.wk.models import (
    WkActualReq, WkCatchup, WkCatchupTask, WkOverrun, WkProjectDelay,
)

NOW = datetime(2027, 1, 18, 9, 0)


def _req(pjt, task, status):
    return WkActualReq(pjt_seq=pjt, task_seq=task, task_key=f"k{task}", source_cd=code("3040", "담당자"),
                       req_status_cd=code("3030", status), requester_seq=1)


def _overrun(pjt, task, status, days=21, reg=NOW):
    return WkOverrun(pjt_seq=pjt, task_seq=task, task_key=f"k{task}", reg_by=1, reg_at=reg, plan_finish=date(2027, 2, 1),
                     overrun_days=days, expect_finish=date(2027, 2, 22), cause_cd=code("3060", "자재 입고 지연"), status_cd=code("3070", status))


def _catchup(pjt, no, status):
    return WkCatchup(pjt_seq=pjt, catchup_no=no, title=no, status_cd=code("3090", status))


# ---------------------------------------------------------------- wk_count_refs (03 9.2절)


def test_count_refs_per_task(db):
    with db() as s:
        s.add_all([_req(7, 101, "작성"), _req(7, 101, "승인완료"), _req(7, 102, "진행중"), _overrun(7, 101, "종료"), _overrun(7, 103, "등록")])
        cu = _catchup(7, "CU-001", "진행")
        s.add(cu)
        s.flush()
        s.add(WkCatchupTask(catchup_seq=cu.catchup_seq, task_seq=103, task_key="k103"))
        s.flush()
        out = wk.wk_count_refs(s, [101, 102, 103, 104])
        assert out[101] == {"req_cnt": 2, "overrun_cnt": 1, "catchup_cnt": 0, "total": 3}
        assert out[102] == {"req_cnt": 1, "overrun_cnt": 0, "catchup_cnt": 0, "total": 1}
        assert out[103] == {"req_cnt": 0, "overrun_cnt": 1, "catchup_cnt": 1, "total": 2}
        assert out[104]["total"] == 0  # 걸린 것이 없어도 키가 있다
        assert wk.wk_count_refs(s, []) == {}


# ---------------------------------------------------------------- wk_open_counts


def test_open_counts(db):
    with db() as s:
        s.add_all([_req(8, 201, "진행중"), _req(8, 202, "진행중"), _req(8, 203, "작성"), _req(8, 204, "승인완료"), _req(99, 205, "진행중")])
        s.add_all([_overrun(8, 201, "등록"), _overrun(8, 202, "계획반영"), _overrun(8, 203, "종료"), _overrun(8, 204, "취소")])
        s.add_all([_catchup(8, "CU-001", "진행"), _catchup(8, "CU-002", "작성중"), _catchup(8, "CU-003", "완료")])
        s.flush()
        assert wk.wk_open_counts(s, 8) == {"pending_req_cnt": 2, "open_overrun_cnt": 2, "effective_overrun_cnt": 1, "active_catchup_cnt": 1}
        assert wk.wk_open_counts(s, 12345) == {"pending_req_cnt": 0, "open_overrun_cnt": 0, "effective_overrun_cnt": 0, "active_catchup_cnt": 0}


# ---------------------------------------------------------------- wk_open_overruns


def test_open_overruns_effective_only_and_all(db):
    with db() as s:
        s.add_all([_overrun(9, 301, "등록", 21, datetime(2027, 1, 10)), _overrun(9, 302, "계획반영", 5, datetime(2027, 1, 11)),
                   _overrun(9, 303, "종료"), _overrun(9, 304, "만회계획", 14, datetime(2027, 1, 9))])
        s.flush()
        eff = wk.wk_open_overruns(s, 9)
        assert [r["task_key"] for r in eff] == ["k304", "k301"]  # 등록일 순, 유효만
        assert set(eff[0]) == {"overrun_seq", "task_seq", "task_key", "overrun_days", "plan_finish", "expect_finish", "status_cd", "status",
                               "effective_yn", "reg_at", "alerted_at", "confirmed_at", "catchup_seq"}
        assert eff[1]["overrun_days"] == 21 and eff[1]["expect_finish"] == date(2027, 2, 22) and eff[1]["status"] == "등록" and eff[1]["effective_yn"] is True
        allopen = wk.wk_open_overruns(s, 9, effective_only=False)
        assert [r["task_key"] for r in allopen] == ["k304", "k301", "k302"]
        assert [r["effective_yn"] for r in allopen] == [True, True, False]
        assert wk.wk_open_overruns(s, 4242) == []


# ---------------------------------------------------------------- wk_project_delay_get (7.8절)


def _delay(pjt, day, judge, **kw):
    return WkProjectDelay(pjt_seq=pjt, base_date=day, judge_cd=code("3120", judge), **kw)


def test_project_delay_get_reads_latest_row_not_after_base_date(db):
    with db() as s:
        s.add_all([
            _delay(11, date(2027, 1, 15), "정상", baseline_no="BL00", base_plan_rate=50, rate=48),
            _delay(11, date(2027, 1, 18), "지연", baseline_no="BL00", cur_bl_no="BL01", base_plan_rate=58.0, cur_plan_rate=50.7, rate=47.5,
                   gap=10.5, gap_threshold=10, judge_since=date(2027, 1, 18), to_delay_yn=True, delay_task_cnt=3, open_overrun_cnt=1),
        ])
        s.flush()
        got = wk.wk_project_delay_get(s, 11, date(2027, 1, 18))
        assert got["found"] and got["judge"] == "지연" and got["judge_cd"] == code("3120", "지연")
        assert (got["baseline_no"], got["cur_bl_no"]) == ("BL00", "BL01")
        assert (got["base_plan_rate"], got["cur_plan_rate"], got["rate"], got["gap"], got["gap_threshold"]) == (58.0, 50.7, 47.5, 10.5, 10.0)
        assert got["judge_since"] == date(2027, 1, 18) and got["to_delay_yn"] is True and got["delay_task_cnt"] == 3
        earlier = wk.wk_project_delay_get(s, 11, date(2027, 1, 17))  # 그 날 줄이 없으면 앞의 가장 늦은 줄
        assert earlier["base_date"] == date(2027, 1, 15) and earlier["judge"] == "정상" and earlier["to_delay_yn"] is False
        assert wk.wk_project_delay_get(s, 11, date(2027, 1, 1))["found"] is False


def test_project_delay_get_without_rows_is_unknown(db):
    with db() as s:
        got = wk.wk_project_delay_get(s, 777)
        assert got["found"] is False and got["judge"] == "판정 불가" and got["judge_cd"] == code("3120", "판정 불가")
        assert got["base_plan_rate"] is None and got["gap"] is None and got["delay_task_cnt"] == 0


# ---------------------------------------------------------------- @pending: 기본값이 독스트링의 모양

def test_pending_defaults_match_docstrings(db):
    pending_mod.CALLS.clear()
    with db() as s:
        assert wk.wk_apply_actual(s, task_key="k", act_from=None, act_to=None, rate=100, source="게이트", actor_seq=1) == \
            {"ok": True, "req_seq": None, "reason": None}
        assert wk.wk_rejudge(s, pjt_seq=1) == {"task_rows": 0, "state_changed": 0, "applied_rows": 0, "judge": None}
        assert wk.wk_catchup_applied(s, catchup_seq=1, bl_no="BL01") == {"ok": True, "reason": None, "target_cnt": 0, "overrun_applied_cnt": 0}
        assert wk.wk_on_project_status(s, pjt_seq=1, mgmt_status="종료") == {
            "requests_withdrawn": 0, "drafts_deleted": 0, "overruns_closed": 0, "catchups_canceled": 0, "report_closed": False, "rejudged": False}
        assert wk.wk_receive_actuals(s, body={}, if_request_id="r") == {"result": "ok", "processed": 0, "errors": [], "warnings": []}
        assert wk.wk_plan_rates(s, pjt_seq=1) == [] and wk.wk_rate_series(s, pjt_seq=1, dates=[date(2027, 1, 1)]) == []
        assert wk.wk_task_counts(s, pjt_seq=1) == {"leaf_total": 0, "todo_cnt": 0, "doing_cnt": 0, "delay_cnt": 0, "done_cnt": 0, "slow_cnt": 0}
        assert wk.wk_delay_tasks(s, pjt_seq=1) == []
    assert sum(pending_mod.CALLS.values()) == 9  # 불린 횟수가 남는다
    # 호출할 때마다 새 값을 만든다(공유된 가변 값이 아니다)
    with db() as s:
        a, b = wk.wk_plan_rates(s, pjt_seq=1), wk.wk_plan_rates(s, pjt_seq=1)
        assert a is not b


def test_pending_names_registered():
    names = {n.rsplit(".", 1)[1] for n in pending_mod.PENDING if n.startswith("pms.modules.wk.")}
    assert names == {"wk_apply_actual", "wk_rejudge", "wk_catchup_applied", "wk_on_project_status", "wk_receive_actuals",
                     "wk_plan_rates", "wk_rate_series", "wk_task_counts", "wk_delay_tasks"}
