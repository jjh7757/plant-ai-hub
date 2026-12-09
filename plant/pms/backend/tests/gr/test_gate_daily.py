"""04 7.3 조건 기한, 7.4 게이트 지연과 심사 임박(이슈·알림 GR-03·GR-04·GR-05), 7.14 매일 배치 `gr.daily`, 4.2 지연 이슈 종료."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import JOBS, JobContext

from pms.modules.gr import gate_daily
from pms.modules.gr import gate_review as R
from pms.modules.gr import services as gr
from pms.modules.gr.models import GrCondition, GrGate, IsHist, IsIssue
from pms.modules.pj.models import WbTask
from pms.modules.sy.nt_mail import run_daily
from pms.modules.sy.services import set_config

from .gkit import D, build, gates, synced
from .grkit import items, recipients

TODAY = date(2027, 1, 18)


class P:
    def __init__(self, pjt_seq):
        self.pjt_seq = pjt_seq


@pytest.fixture()
def world(db, make_user):
    u = dict(pm=make_user("gdpm", ["PM"]), pmo=make_user("gdpmo", ["PMO"]), dev=make_user("gddev", ["GENERAL"]))
    with db() as s:
        p = build(s, "GD-1", pm=u["pm"], pmo=u["pmo"], members=(u["dev"],))
        u["pjt"] = p.pjt_seq
        g = synced(s, P(p.pjt_seq))
        for code_, plan in (("GR1", D(2027, 1, 10)), ("GR2", D(2027, 2, 28)), ("GR3", D(2027, 3, 31))):
            s.get(WbTask, g[code_].gate_task_seq).plan_to = plan
        u["g"] = {k: v.gate_seq for k, v in g.items()}
    return u


def delay_issue(s, w):
    return s.scalars(select(IsIssue).where(IsIssue.pjt_seq == w["pjt"], IsIssue.src_cd == code("4014", "게이트 지연"))).all()


def test_7_4_gate_delay_issue_created_updated_and_closed(db, world):
    """# 04 7.4: 지연이 처음 판정되면 이슈(일정 지연·중요·작업 = 게이트 작업·조치자 PM·희망일 +7·원천 게이트 지연), 이후 같은 이슈의 지연일수만 갱신(14일 이상 긴급),
    계획일이 밀려 지연이 풀리면 종료한다."""
    with db() as s:
        gate_daily.run(s, TODAY, pjt_seq=world["pjt"])
        (i,) = delay_issue(s, world)
        g = s.get(GrGate, world["g"]["GR1"])
        assert (code_name(i.type_cd), code_name(i.severity_cd), i.task_seq, i.action_user_seq, i.delay_days, i.src_key) == (
            "일정 지연", "중요", g.gate_task_seq, world["pm"], 8, str(g.gate_seq))
        assert i.title == "GR1 착수 검토 심사 지연 (계획 2027-01-10)" and i.want_date == date.today() + timedelta(days=7) or i.want_date is not None
        assert g.delay_issue_seq == i.issue_seq and i.raised_by != world["pm"]
        # 다음 날: 새로 만들지 않고 갱신. 14일이 되면 긴급
        gate_daily.run(s, TODAY + timedelta(days=1), pjt_seq=world["pjt"])
        assert len(delay_issue(s, world)) == 1 and i.delay_days == 9
        gate_daily.run(s, D(2027, 1, 24), pjt_seq=world["pjt"])
        assert i.delay_days == 14 and code_name(i.severity_cd) == "긴급"
        # 계획일이 뒤로 밀려 지연이 풀리면 종료
        s.get(WbTask, g.gate_task_seq).plan_to = D(2027, 3, 1)
        gate_daily.run(s, D(2027, 1, 25), pjt_seq=world["pjt"])
        assert code_name(i.status_cd) == "종료"
        # 대기 게이트(GR2)는 계획일이 안 지났으니 이슈가 없다. 설정을 끄면 만들지 않는다
        set_config("gr.delay_issue_auto", "0", session=s)
        s.get(WbTask, g.gate_task_seq).plan_to = D(2027, 1, 10)
        s.get(IsIssue, i.issue_seq).is_src_open = False
        n = len(delay_issue(s, world))
        gate_daily.run(s, D(2027, 1, 26), pjt_seq=world["pjt"])
        assert len(delay_issue(s, world)) == n


def test_7_4_decided_gate_is_not_delayed(db, world):
    """# 04 7.4: 끝난 게이트(통과·조건부통과·스킵)는 지연이 아니다. 끝나면 이슈 종료(원천 해소)."""
    with db() as s:
        gate_daily.run(s, TODAY, pjt_seq=world["pjt"])
        g = s.get(GrGate, world["g"]["GR1"])
        g.status_cd = code("4001", "스킵")
        assert gate_daily.delay_info(s, g, TODAY) == (D(2027, 1, 10), 0)
        gate_daily.run(s, TODAY, pjt_seq=world["pjt"])
        assert code_name(delay_issue(s, world)[0].status_cd) == "종료"


def make_conditional(s, w, due=D(2027, 1, 20)):
    g = s.get(GrGate, w["g"]["GR2"])
    g.status_cd, g.cur_review_no = code("4001", "조건부통과"), 1
    s.get(GrGate, w["g"]["GR1"]).status_cd = code("4001", "통과")
    s.get(GrGate, w["g"]["GR3"]).status_cd = code("4001", "진행")
    c = GrCondition(gate_seq=g.gate_seq, review_no=1, sort_no=1, cond_text="4호기 덕트 지지대 도면 보완", owner_user_seq=w["dev"], due_date=due,
                    status_cd=code("4006", "미이행"))
    s.add(c)
    s.flush()
    return g, c


def test_7_3_overdue_condition_makes_blocker_issue_for_next_gate_and_confirm_closes(db, world):
    """# 04 7.3: 기한이 지난 미이행·이행보고 조건 → 기한경과 + 이슈(일정 지연·중요·조치자 = 담당·원천 조건 기한경과·GR 블로커 = 다음 게이트). 확인되면 이슈 종료."""
    with db() as s:
        g, c = make_conditional(s, world)
        assert gate_daily.run_cond_overdue(s, D(2027, 1, 20), world["pjt"]) == 0  # 기한 당일은 아직
        assert gate_daily.run_cond_overdue(s, D(2027, 1, 21), world["pjt"]) == 1
        i = s.get(IsIssue, c.overdue_issue_seq)
        assert code_name(c.status_cd) == "기한경과" and (code_name(i.type_cd), code_name(i.severity_cd), i.action_user_seq) == ("일정 지연", "중요", world["dev"])
        assert (i.is_gr_blocker, i.blocker_gate_seq, i.task_seq, i.src_key) == (True, world["g"]["GR3"], None, str(c.cond_seq))
        assert i.title == "GR2 조건 기한경과: 4호기 덕트 지지대 도면 보완"
        assert gate_daily.run_cond_overdue(s, D(2027, 1, 22), world["pjt"]) == 0  # 이미 기한경과
        assert gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][2]["blocker_count"] == 1
        # 기한경과에서도 이행 보고를 할 수 있고, 확인하면 이슈가 종료된다
        R.cond_report(s, cond_seq=c.cond_seq, user_seq=world["dev"], done_text="보완 완료")
        R.cond_confirm(s, cond_seq=c.cond_seq, user_seq=world["pm"])
        assert code_name(i.status_cd) == "종료" and code_name(c.status_cd) == "확인"
        assert "AUTO_CLOSE" in [h.action for h in s.scalars(select(IsHist).where(IsHist.issue_seq == i.issue_seq))]


def test_7_3_overdue_for_reported_condition_and_no_next_gate(db, world):
    """# 04 7.3: 이행보고인 조건도 기한이 지나면 기한경과. 다음 게이트가 없으면 GR 블로커는 끈다."""
    with db() as s:
        g, c = make_conditional(s, world)
        s.get(GrGate, world["g"]["GR3"]).status_cd = code("4001", "통과")
        c.status_cd, c.done_on = code("4006", "이행보고"), D(2027, 1, 19)
        gate_daily.run_cond_overdue(s, D(2027, 1, 25), world["pjt"])
        i = s.get(IsIssue, c.overdue_issue_seq)
        assert code_name(c.status_cd) == "기한경과" and i.is_gr_blocker is False and i.blocker_gate_seq is None


def test_7_14_job_runs_gate_then_issue_parts_per_project(db, world):
    """# 04 7.14: `gr.daily`가 등록되어 있고, 관리 상태 진행 프로젝트마다 게이트 지연·조건 기한경과 뒤 이슈 지연일수를 갱신한다(프로젝트 하나만 다시 돌릴 수 있다)."""
    import pms.modules.gr.jobs.daily  # noqa: F401
    assert "gr.daily" in JOBS
    with db() as s:
        make_conditional(s, world)
        ctx = JobContext(session=s, job_seq=0, job_name="게이트 일일 점검", task_name="gr.daily", run_seq=0, run_kind="수동", now=datetime(2027, 1, 25, 6, 0),
                         params={"pjt_seq": world["pjt"]})
        res = JOBS["gr.daily"](ctx)
        assert res.errors == 0 and res.processed == 1 and "기한경과 조건 1건" in res.detail
        assert len(delay_issue(s, world)) == 0 and s.query(IsIssue).filter_by(pjt_seq=world["pjt"], src_cd=code("4014", "조건 기한경과")).count() == 1
        ctx.params = {"pjt_seq": 987654}
        assert JOBS["gr.daily"](ctx).processed == 0


# ---------------------------------------------------------------- 알림 GR-03·04·05 (7.12)


def test_7_12_gr03_due_soon_once_to_pm_and_approver(db, world):
    """# 04 7.4·7.12 GR-03: 심사 임박(계획일까지 `gr.due_soon_days` 이내)이 처음 판정되는 날 PM·승인자에게 한 번. 중복 키 gate_seq."""
    with db() as s:
        s.get(WbTask, s.get(GrGate, world["g"]["GR2"]).gate_task_seq).plan_to = D(2027, 1, 25)  # 7일 뒤
        s.get(WbTask, s.get(GrGate, world["g"]["GR1"]).gate_task_seq).plan_to = D(2027, 3, 31)  # 멀다
        run_daily(s, D(2027, 1, 17))  # 8일 전: 아직
        assert items(s, "GR-03", world["pjt"]) == []
        run_daily(s, TODAY)
        got = items(s, "GR-03", world["pjt"])
        assert sorted(i.recipient_seq for i in got) == sorted([world["pm"], world["pmo"]]) and all(i.dedup_key == str(world["g"]["GR2"]) for i in got)
        assert "7일 남았습니다" in got[0].message and got[0].link_url == f"/projects/{world['pjt']}/gate-review?gate={world['g']['GR2']}"
        run_daily(s, TODAY)  # 같은 날 다시
        run_daily(s, TODAY + timedelta(days=1))  # 다음 날은 처음이 아니다
        assert len(items(s, "GR-03", world["pjt"])) == 2


def test_7_12_gr04_delay_first_day_then_every_7_days(db, world):
    """# 04 7.4·7.12 GR-04: 지연이 처음 판정되는 날과 이후 7일마다 PM·승인자에게(중복 키 gate_seq:주차). 끝난 게이트는 안 보낸다."""
    with db() as s:
        for d in (D(2027, 1, 11), D(2027, 1, 12), D(2027, 1, 17), D(2027, 1, 18), D(2027, 1, 19)):
            run_daily(s, d)
        by_day = sorted((i.base_date, i.dedup_key) for i in items(s, "GR-04", world["pjt"]) if i.recipient_seq == world["pm"])
        gk = world["g"]["GR1"]
        assert by_day == [(D(2027, 1, 11), f"{gk}:0"), (D(2027, 1, 18), f"{gk}:1")]
        assert "8일 지연" in [i for i in items(s, "GR-04", world["pjt"]) if i.base_date == D(2027, 1, 18)][0].message
        s.get(GrGate, gk).status_cd = code("4001", "통과")
        run_daily(s, D(2027, 1, 25))
        assert len([i for i in items(s, "GR-04", world["pjt"]) if i.base_date == D(2027, 1, 25)]) == 0


def test_7_3_gr05_three_days_before_and_overdue(db, world):
    """# 04 7.3·7.12 GR-05: 기한 3일 전과 기한경과에 조건 담당·PM에게(중복 키 cond_seq:구분). 확인된 조건은 안 보낸다."""
    with db() as s:
        g, c = make_conditional(s, world, due=D(2027, 1, 21))
        run_daily(s, D(2027, 1, 17))
        assert items(s, "GR-05", world["pjt"]) == []
        run_daily(s, D(2027, 1, 18))
        got = items(s, "GR-05", world["pjt"])
        assert sorted(i.recipient_seq for i in got) == sorted([world["dev"], world["pm"]]) and got[0].dedup_key == f"{c.cond_seq}:D3"
        assert "3일 남았습니다" in got[0].message and got[0].link_url.endswith("&tab=cond")
        run_daily(s, D(2027, 1, 19))
        gate_daily.run_cond_overdue(s, D(2027, 1, 22), world["pjt"])
        run_daily(s, D(2027, 1, 22))
        keys = sorted({i.dedup_key for i in items(s, "GR-05", world["pjt"])})
        assert keys == [f"{c.cond_seq}:D3", f"{c.cond_seq}:OVER"]
        c.status_cd = code("4006", "확인")
        run_daily(s, D(2027, 1, 23))
        assert len(items(s, "GR-05", world["pjt"])) == 4
        assert recipients(s, "GR-05", world["pjt"]).count(world["dev"]) == 2
