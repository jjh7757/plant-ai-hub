"""예약 작업(ERP 01 4.8절), 변경 이력(7.8절), 비밀번호 정책(7.4절), 권한 판정 계산(7.1절)."""

import json
from datetime import datetime, time

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.context import use
from plant_common.jobs import JobResult, compute_next, job, run_due, run_job
from plant_common.screen.auth import GroupAuthInput, merge_screen_auth
from plant_common.security import PasswordPolicy, check_password, hash_password

from . import toy

# ---------- 예약 작업 ----------


def test_compute_next():
    t = datetime(2026, 12, 9, 10, 0)  # 수요일
    assert compute_next("매일", run_time=time(2, 0), weekday=None, day=None, interval_min=None, after=t) == datetime(2026, 12, 10, 2, 0)
    assert compute_next("매일", run_time=time(23, 0), weekday=None, day=None, interval_min=None, after=t) == datetime(2026, 12, 9, 23, 0)
    assert compute_next("간격", run_time=None, weekday=None, day=None, interval_min=5, after=t) == datetime(2026, 12, 9, 10, 5)
    assert compute_next("매주", run_time=time(1, 0), weekday=1, day=None, interval_min=None, after=t) == datetime(2026, 12, 14, 1, 0)
    assert compute_next("매월", run_time=time(3, 0), weekday=None, day=1, interval_min=None, after=t) == datetime(2027, 1, 1, 3, 0)
    assert compute_next("매월", run_time=time(3, 0), weekday=None, day=31, interval_min=None,
                        after=datetime(2027, 2, 1)) == datetime(2027, 2, 28, 3, 0)


CALLS = []


@job("TOY.OK")
def _ok(ctx):
    CALLS.append(ctx.task_name)
    return JobResult(processed=3)


@job("TOY.BOOM")
def _boom(ctx):
    raise RuntimeError("터졌다")


def test_run_due_records_and_reschedules(system):
    with system.database.session() as s:
        s.add(toy.Job(job_name="좋음", task_name="TOY.OK", job_kind_cd=code("1204", "간격"), interval_min=1, use_yn=True,
                      next_run_at=datetime(2026, 12, 9, 9, 0)))
        s.add(toy.Job(job_name="나쁨", task_name="TOY.BOOM", job_kind_cd=code("1204", "매일"), run_time=time(0, 5),
                      use_yn=True, next_run_at=datetime(2026, 12, 9, 9, 0)))
        s.add(toy.Job(job_name="없음", task_name="TOY.NONE", job_kind_cd=code("1204", "매일"), run_time=time(0, 5),
                      use_yn=True, next_run_at=datetime(2026, 12, 10, 0, 5)))
    t = datetime(2026, 12, 9, 9, 0, 30)
    with clock.freeze(t):
        runs = run_due()
    assert len(runs) == 2 and CALLS == ["TOY.OK"]
    with system.database.session() as s:
        ok = s.scalars(select(toy.Job).where(toy.Job.task_name == "TOY.OK")).one()
        assert ok.next_run_at == datetime(2026, 12, 9, 9, 1, 30) and ok.locked_until is None
        r_ok = s.get(toy.JobRun, ok.last_run_seq)
        assert r_ok.pms_result_cd == code("1205", "성공") and r_ok.processed_count == 3
        assert r_ok.run_kind_cd == code("1206", "예약")
        bad = s.scalars(select(toy.Job).where(toy.Job.task_name == "TOY.BOOM")).one()
        r_bad = s.get(toy.JobRun, bad.last_run_seq)
        assert r_bad.pms_result_cd == code("1205", "실패") and "RuntimeError" in r_bad.pms_detail
        assert "터졌다" not in r_bad.pms_detail  # 예외 원문은 기록에 남기지 않는다(서버 로그로)
        assert bad.next_run_at == datetime(2026, 12, 10, 0, 5)
        none_job = s.scalars(select(toy.Job).where(toy.Job.task_name == "TOY.NONE")).one()
        assert none_job.last_run_seq is None
        seq = none_job.job_seq
    # [지금실행]: 등록되지 않은 처리면 실패로 남는다
    run_seq = run_job(seq, manual_by=1)
    with system.database.session() as s:
        r = s.get(toy.JobRun, run_seq)
        assert r.run_kind_cd == code("1206", "수동") and "등록되지 않은" in r.pms_detail


# ---------- 변경 이력 ----------


def test_change_log_auto(system):
    with use(user_seq=7, program_seq=55), system.database.session() as s:
        w = toy.Widget(widget_cd="W1", widget_name="첫째", status=code("1018", "작성"))
        s.add(w)
    with use(user_seq=8), system.database.session() as s:
        w = s.scalars(select(toy.Widget)).one()
        assert w.created_by == 7 and w.updated_by == 7 and w.company_seq == 1
        w.widget_name = "둘째"
    with use(user_seq=9), system.database.session() as s:
        w = s.scalars(select(toy.Widget)).one()
        assert w.updated_by == 8
        s.delete(w)
    with system.database.session() as s:
        logs = s.scalars(select(toy.ChangeLog).order_by(toy.ChangeLog.log_seq)).all()
    assert [lg.work_kind for lg in logs] == ["추가", "수정", "삭제"]
    assert logs[0].row_key == "1" and logs[0].actor_user_seq == 7 and logs[0].program_seq == 55
    assert json.loads(logs[1].changes) == {"widget_name": ["첫째", "둘째"]}
    assert logs[2].actor_user_seq == 9


# ---------- 비밀번호 ----------


def test_password_policy():
    p = PasswordPolicy(min_len=9, repeat_limit=3, req_digit=True, req_lower=True, req_special=True, reuse_limit=3)
    assert check_password("Good!pass1", p) == []
    assert any("9자" in e for e in check_password("a!1", p))
    assert any("연속" in e for e in check_password("aaab!1xyzw", p))
    assert any("특수" in e for e in check_password("abcdefgh12", p))
    assert any("숫자" in e for e in check_password("abcdefgh!!x", p))
    assert any("사용자ID" in e for e in check_password("hong1234!x", p, personal=["hong1234"]))
    hist = [hash_password("Old!pass11")]
    assert any("최근" in e for e in check_password("Old!pass11", p, history_hashes=hist))
    assert any("64자" in e for e in check_password("a1!" * 30, p))


# ---------- 권한 판정 계산 ----------


T, Fa = True, False


@pytest.mark.parametrize(
    "kw, expect",
    [
        (dict(is_admin=True, user_except=None, groups=[]), (T, T, T, T, T)),
        # 사용자 예외가 있으면 그 값이 결과
        (dict(is_admin=False, user_except=(Fa, T, Fa, Fa, Fa),
              groups=[GroupAuthInput("g", menu_details=[(T, T, T, T, T)])]), (T, Fa, Fa, Fa, Fa)),
        # 그룹 예외가 그 그룹의 메뉴 권한을 대신한다
        (dict(is_admin=False, user_except=None,
              groups=[GroupAuthInput("g", group_except=(Fa, Fa, Fa, Fa, Fa), menu_details=[(T, T, T, T, T)])]),
         (Fa, Fa, Fa, Fa, Fa)),
        # 그룹 값들을 칸마다 OR, 읽고쓰기면 읽기도 참
        (dict(is_admin=False, user_except=None,
              groups=[GroupAuthInput("a", menu_details=[(T, Fa, Fa, Fa, Fa)]),
                      GroupAuthInput("b", menu_details=[(Fa, Fa, T, Fa, Fa)])]), (T, T, T, Fa, Fa)),
    ],
)
def test_merge_screen_auth(kw, expect):
    a = merge_screen_auth(is_ext=False, ext_access=True, amount_auth_yn=True, **kw)
    assert (a.can_read, a.can_rw, a.can_excel, a.can_print, a.can_amount) == expect


def test_merge_ext_and_amount():
    g = [GroupAuthInput("a", menu_details=[(T, T, T, T, Fa)])]
    # 외부사원은 외부접근 권한이 꺼진 화면에 잠긴다(관리자여도)
    assert not merge_screen_auth(is_admin=True, user_except=None, groups=g, is_ext=True, ext_access=False,
                                 amount_auth_yn=True).can_read
    # 금액권한 여부가 꺼진 화면은 금액을 가리지 않는다
    assert merge_screen_auth(is_admin=False, user_except=None, groups=g, is_ext=False, ext_access=True,
                             amount_auth_yn=False).can_amount
    assert not merge_screen_auth(is_admin=False, user_except=None, groups=g, is_ext=False, ext_access=True,
                                 amount_auth_yn=True).can_amount
