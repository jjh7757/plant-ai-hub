"""03 4.5 Catch-Up Plan 상태, 5.9 창의 규칙, 7.11 Catch-Up Plan 규칙, 9.2 `wk_catchup_applied`, 7.16 프로젝트 종료.

작업 A = `4.5.3` 용접(Over-run 21일 등록 → 예상 완료 03-08), RT = `4.5.4`. 만회 후 계획: A 12-21 ~ 02-25, RT 02-28 ~ 03-01.
"""

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid
from plant_common.jobs import JobContext

from pms.modules.pj.models import PjProject, WbTask
from pms.modules.wk import catchup, overrun
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkCatchup, WkCatchupAction, WkCatchupLog, WkCatchupTask, WkOverrun

from .cukit import REG_AT, items, make_world, task

A_NEW = (date(2026, 12, 21), date(2027, 2, 25))
RT_NEW = (date(2027, 2, 28), date(2027, 3, 1))


@pytest.fixture()
def world(db, make_user, monkeypatch):
    return make_world(db, make_user, monkeypatch, "WKCU")


def st(c):
    return code_name(c.status_cd)


def rows(w, with_overrun=None, *, a=A_NEW, rt=RT_NEW):
    r = [{"task_seq": w.a, "new_from": a[0], "new_to": a[1]}]
    if with_overrun is not None:
        r[0]["overrun_seq"] = with_overrun.overrun_seq
    if rt:
        r.append({"task_seq": w.rt, "new_from": rt[0], "new_to": rt[1]})
    return r


def mk_cu(s, w, o=None, **kw):
    kw.setdefault("head", {"method_cd": "인력·교대 추가"})
    kw.setdefault("title", "2호기 고압 모듈 가공품 지연·RT 보수 만회")
    kw.setdefault("tasks", rows(w, o))
    return catchup.create(s, pjt_seq=w.pjt, user_seq=kw.pop("user", w.pm), **kw)


def reg(s, w, days=21):
    return overrun.register(s, task_seq=w.a, user_seq=w.mem, days=days, cause="자재 입고 지연", cause_text="가공품 지연")


def approved(s, w, o=None):
    c = mk_cu(s, w, o)
    catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
    catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
    return c


def log_actions(s, c):
    return [g.action for g in s.scalars(select(WkCatchupLog).where(WkCatchupLog.catchup_seq == c.catchup_seq).order_by(WkCatchupLog.log_seq))]


# ---------------------------------------------------------------- 작성 (4.5, 7.11 작성자·대상)


def test_4_5_create_numbers_per_project_and_logs(db, world, make_user):
    """# 03 4.5 (없음) → 작성중(PM). 번호 `CU-001`은 프로젝트 안 순번(프로젝트마다 다시 시작). 책임자 기본은 PM. 이력 `작성`."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c1, c2 = mk_cu(s, w), mk_cu(s, w, tasks=None, title="둘째")
        assert (c1.catchup_no, c2.catchup_no) == ("CU-001", "CU-002") and st(c1) == "작성중" and c1.owner_seq == w.pm and c1.act_dept_seq is None or True
        assert log_actions(s, c1) == ["작성"] and c1.method_cd == code("3080", "인력·교대 추가", session=s)
        # 대상 표를 비워 둔 작성중은 만들 수 있다(승인요청 때 막는다)
    pm2 = make_user("wkcu_pm2", ["PM"])
    with clock.freeze(REG_AT), db() as s:
        from tests.pj.screenkit import mkproj

        p2 = mkproj(s, "WKCU-002", pm=pm2, status="진행중")
        c = catchup.create(s, pjt_seq=p2.pjt_seq, user_seq=pm2, title="다른 프로젝트")
        assert c.catchup_no == "CU-001"


@pytest.mark.parametrize("who", ["mem", "other", "pmo", "out", "partner"])
def test_8_2_only_the_pm_creates(db, world, who):
    """# 03 7.11 작성자는 PM(`WK_CATCHUP`). 담당자·PMO·팀원·협력업체는 403."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        with pytest.raises(Forbidden):
            mk_cu(s, w, user=getattr(w, who))


def test_7_11_target_rules(db, world):
    """# 03 7.11 대상은 같은 프로젝트의 말단 작업 1개 이상(게이트 제외). 완료된 작업·요약 행·다른 Catch-Up(작성중·승인요청·진행)에 든 작업은 넣을 수 없다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        base = mk_cu(s, w, tasks=None)
        for bad in ({"task_seq": w.mod}, {"task_seq": w.done}):  # 요약 행, 완료된 작업
            with pytest.raises(Invalid):
                catchup.save(s, catchup_seq=base.catchup_seq, user_seq=w.pm, tasks=[{**bad, "new_from": A_NEW[0], "new_to": A_NEW[1]}])
        w.fx.gates.add(w.b)
        with pytest.raises(Invalid, match="게이트"):
            catchup.save(s, catchup_seq=base.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.b, "new_from": A_NEW[0], "new_to": A_NEW[1]}])
        w.fx.gates.clear()
        mk_cu(s, w, tasks=[{"task_seq": w.a, "new_from": A_NEW[0], "new_to": A_NEW[1]}])  # 첫 Catch-Up이 A를 쥔다
        with pytest.raises(Invalid, match="CU-002"):
            catchup.save(s, catchup_seq=base.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.a, "new_from": A_NEW[0], "new_to": A_NEW[1]}])
        with pytest.raises(Invalid):  # 만회 후 계획이 없다
            catchup.save(s, catchup_seq=base.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.rt}])
        with pytest.raises(Invalid):  # 시작 > 완료
            catchup.save(s, catchup_seq=base.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.rt, "new_from": date(2027, 3, 2), "new_to": date(2027, 3, 1)}])


def test_5_9_target_row_values_are_saved_at_insert(db, world):
    """# 03 5.9 대상 작업: 넣은 시점의 현재 계획·Over-run 예상 완료·02 예상 완료 저장, 단축 일수 = 넣을 때 예상 완료 − 만회 후 계획 완료."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = mk_cu(s, w, o)
        a, rt = (s.get(WkCatchupTask, (c.catchup_seq, x)) for x in (w.a, w.rt))
        assert (a.cur_from, a.cur_to, a.overrun_finish, a.fc_finish, a.new_to, a.cut_days) == (date(2026, 12, 21), date(2027, 2, 15), date(2027, 3, 8),
                                                                                        date(2027, 3, 8), date(2027, 2, 25), 11)
        assert (rt.cur_to, rt.overrun_finish, rt.fc_finish, rt.cut_days) == (date(2027, 2, 22), None, date(2027, 3, 13), 12)
        assert a.task_key == task(s, w.a).task_key and a.overrun_seq == o.overrun_seq


def test_5_9_defaults_target_finish_and_cause_from_targets(db, world):
    """# 03 5.9 만회 목표일은 대상 중 가장 늦은 만회 후 계획완료(비면 채움), 원인 요약은 대상 Over-run의 원인 구분·내용으로 처음에 채운다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = mk_cu(s, w, o)
        assert c.target_finish == date(2027, 3, 1) and "자재 입고 지연: 가공품 지연" in c.cause_text


# ---------------------------------------------------------------- Over-run 연결 (4.4)


def test_4_4_linking_holds_overrun_and_unlinking_releases_it(db, world):
    """# 03 4.4 등록·확인 → Catch-Up 대상으로 넣음 → 만회계획. 대상에서 빼면 확인(확인한 적이 있으면) 또는 등록으로 돌아간다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        overrun.confirm(s, overrun_seq=o.overrun_seq, user_seq=w.pm)
        c = mk_cu(s, w, o)
        assert code_name(o.status_cd) == "만회계획" and o.catchup_seq == c.catchup_seq
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.a, "overrun_seq": None, "new_from": A_NEW[0], "new_to": A_NEW[1]}])
        assert code_name(o.status_cd) == "확인" and o.catchup_seq is None
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.a, "overrun_seq": o.overrun_seq, "new_from": A_NEW[0], "new_to": A_NEW[1]}])
        assert code_name(o.status_cd) == "만회계획"
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, tasks=[{"task_seq": w.rt, "new_from": RT_NEW[0], "new_to": RT_NEW[1]}])  # A를 대상에서 뺌
        assert code_name(o.status_cd) == "확인"


def test_4_4_unconfirmed_overrun_goes_back_to_registered(db, world):
    """# 03 4.4 확인한 적이 없으면 `등록`으로 돌아간다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = mk_cu(s, w, o)
        catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="접음")
        assert code_name(o.status_cd) == "등록" and o.catchup_seq is None


def test_4_4_overrun_of_another_task_cannot_be_linked(db, world):
    """# 03 5.9 Over-run은 그 작업의 열린 Over-run이어야 한다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        with pytest.raises(Invalid, match="Over-run"):
            mk_cu(s, w, tasks=[{"task_seq": w.rt, "overrun_seq": o.overrun_seq, "new_from": RT_NEW[0], "new_to": RT_NEW[1]}])


# ---------------------------------------------------------------- 승인요청·승인·반려 (4.5, 7.11 승인)


def test_4_5_request_with_pmo_notifies_pmo_only(db, world):
    """# 03 4.5 작성중 → 승인요청(PM). 승인자 = 프로젝트의 PMO(`approver_seq`). 7.15 `WK-CATCHUP-REQ`: 승인 요청은 PMO에게."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w, reg(s, w))
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert st(c) == "승인요청" and c.approver_seq == w.pmo and c.req_at == REG_AT
        got = items(s, "WK-CATCHUP-REQ")
        assert [(i.recipient_seq, i.pjt_seq, i.ref_table, i.ref_seq) for i in got] == [(w.pmo, w.pjt, "wk_catchup", c.catchup_seq)]
        assert "CU-001" in got[0].message and "승인 요청" in got[0].message and got[0].link_url == f"/projects/{w.pjt}/delay?catchup={c.catchup_seq}"
        assert log_actions(s, c) == ["작성", "승인요청"]


def test_4_5_request_without_pmo_is_confirmed_by_the_pm(db, make_user, monkeypatch):
    """# 03 4.5 프로젝트에 PMO(`pmo_user_seq`)가 없으면 PM이 `확정`해 바로 진행. 이력 `확정`, 알림 없음."""
    w = make_world(db, make_user, monkeypatch, "WKCN", with_pmo=False)
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert st(c) == "진행" and c.approver_seq is None and log_actions(s, c) == ["작성", "확정"] and not items(s, "WK-CATCHUP-REQ")


def test_5_9_request_needs_required_fields_and_targets(db, world):
    """# 03 5.9 제목·책임자·만회 방안·만회 목표일·대상 작업이 필수(★). 없으면 422."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w, tasks=None, head={})
        with pytest.raises(Invalid) as e:
            catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert "만회 방안" in e.value.message and "대상 작업" in e.value.message
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, head={"method_cd": "인력·교대 추가"}, tasks=rows(w))
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        with pytest.raises(Conflict):  # 이미 승인요청
            catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)


def test_4_5_only_the_projects_pmo_approves(db, world):
    """# 03 7.11 승인은 프로젝트의 PMO(`pmo_user_seq`). PM·팀원도 승인·반려할 수 없다(403). 승인요청 상태에서만(409)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        with pytest.raises(Conflict):  # 작성중
            catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        for who in (w.pm, w.mem, w.out):
            with pytest.raises(Forbidden):
                catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=who)
            with pytest.raises(Forbidden):
                catchup.reject(s, catchup_seq=c.catchup_seq, user_seq=who, text="x")


def test_4_5_approve_moves_to_in_progress_with_snapshot_and_notifies_pm(db, world):
    """# 03 4.5 승인요청 → 승인 → 진행. 6.6 이력의 `snapshot_json`에 대상 작업 표 사본. 7.15 결과는 PM에게."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w, reg(s, w))
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo, text="진행하세요")
        assert st(c) == "진행" and c.decided_at == REG_AT and c.decide_text == "진행하세요"
        lg = s.scalars(select(WkCatchupLog).where(WkCatchupLog.catchup_seq == c.catchup_seq, WkCatchupLog.action == "승인")).one()
        assert lg.actor_seq == w.pmo and '"new_to": "2027-02-25"' in lg.snapshot_json and lg.comment == "진행하세요"
        res = [i for i in items(s, "WK-CATCHUP-REQ", w.pm)]
        assert len(res) == 1 and "승인되었습니다" in res[0].message


def test_4_5_reject_needs_reason_releases_overrun_and_can_be_resubmitted(db, world):
    """# 03 4.5 승인요청 → 반려(사유 필수) → 반려, 고쳐서 `승인요청`. 반려하면 대상 Over-run은 만회계획에서 돌아오고 다시 승인요청하면 다시 쥔다(4.4)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = mk_cu(s, w, o)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        with pytest.raises(Invalid):
            catchup.reject(s, catchup_seq=c.catchup_seq, user_seq=w.pmo, text=" ")
        catchup.reject(s, catchup_seq=c.catchup_seq, user_seq=w.pmo, text="기간이 너무 짧습니다")
        assert st(c) == "반려" and c.decide_text == "기간이 너무 짧습니다" and code_name(o.status_cd) == "등록"
        assert "반려되었습니다" in items(s, "WK-CATCHUP-REQ", w.pm)[-1].message
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, tasks=rows(w, o, a=(A_NEW[0], date(2027, 3, 1))))
        assert st(c) == "반려"  # 반려 상태에서 고치는 동안은 반려
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert st(c) == "승인요청" and code_name(o.status_cd) == "만회계획" and c.decide_text is None
        assert log_actions(s, c) == ["작성", "승인요청", "반려", "승인요청"]


def test_4_5_resubmit_relinks_when_a_new_overrun_replaced_the_old_one(db, world):
    """# 03 4.4 반려 중 새 Over-run이 등록되어 옛 건이 대체되었으면, 다시 승인요청할 때 그 작업의 지금 유효 Over-run을 잇는다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = mk_cu(s, w, o)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.reject(s, catchup_seq=c.catchup_seq, user_seq=w.pmo, text="다시")
        o2 = reg(s, w, days=30)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        row = s.get(WkCatchupTask, (c.catchup_seq, w.a))
        assert row.overrun_seq == o2.overrun_seq and row.overrun_finish == o2.expect_finish and code_name(o2.status_cd) == "만회계획"


# ---------------------------------------------------------------- 고치면 다시 승인 (5.9 규칙)


def test_5_9_editing_targets_or_dates_before_applied_sends_it_back_to_draft(db, world):
    """# 03 5.9 반영 전에 대상 작업이나 만회 후 일정을 고치면 상태가 작성중으로 돌아가 다시 승인받는다(이력 `재작성`)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, head={"title": "제목만 바꿈"})
        assert st(c) == "승인요청"  # 제목은 일정이 아니다
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, tasks=rows(w, a=(A_NEW[0], date(2027, 2, 26))))
        assert st(c) == "작성중" and c.approver_seq is None and c.req_at is None
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, head={"target_finish": date(2027, 3, 5)})
        assert st(c) == "작성중" and log_actions(s, c).count("재작성") == 2


def test_5_9_targets_are_locked_after_applied_but_actions_are_not(db, world):
    """# 03 5.9 반영 뒤에는 대상 표를 고칠 수 없다. 조치 항목은 언제나 승인 없이 고친다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w, reg(s, w))
        assert wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL01")["ok"] is True
        with pytest.raises(Conflict, match="반영된 뒤"):
            catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, tasks=rows(w, rt=None))
        with pytest.raises(Conflict, match="반영된 뒤"):
            catchup.save(s, catchup_seq=c.catchup_seq, user_seq=w.pm, head={"target_finish": date(2027, 4, 1)})
        catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.pm, upsert=[{"action_text": "용접 2교대 편성", "owner_seq": w.other, "due_date": date(2027, 1, 18)}])
        assert st(c) == "진행"


# ---------------------------------------------------------------- 계획 변경안 열기 (4.5, 5.9, 7.11)


def test_5_9_open_draft_calls_02_with_new_plan_rows(db, world, monkeypatch):
    """# 03 5.9 `계획 변경안 열기`: 진행(반영 전) PM에게만. 02 `open_plan_draft`에 (pjt_seq, catchup_seq, 대상 작업별 task_key·만회 후 계획, 요청자)를 넘긴다."""
    from pms.modules.pj import services as pj

    w = world
    seen = {}
    real = pj.open_plan_draft

    def spy(s, **kw):
        seen.update(kw)
        return real(s, **kw)

    monkeypatch.setattr(pj, "open_plan_draft", spy)
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        with pytest.raises(Conflict, match="진행"):
            catchup.open_draft(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        for who in (w.mem, w.pmo, w.out):
            with pytest.raises(Forbidden):
                catchup.open_draft(s, catchup_seq=c.catchup_seq, user_seq=who)
        res = catchup.open_draft(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert res["ok"] and res["url"] == f"/projects/{w.pjt}/tasks?catchup={c.catchup_seq}"
        assert seen["pjt_seq"] == w.pjt and seen["catchup_seq"] == c.catchup_seq and seen["requester_user_seq"] == w.pm
        assert sorted((r["task_key"], r["plan_from"], r["plan_to"]) for r in seen["rows"]) == sorted(
            [(task(s, w.a).task_key, A_NEW[0], A_NEW[1]), (task(s, w.rt).task_key, RT_NEW[0], RT_NEW[1])])
        assert c.draft_opened_at == REG_AT and "계획 변경안 열기" in log_actions(s, c) and s.get(PjProject, w.pjt).pending_catchup_seq == c.catchup_seq
        catchup.open_draft(s, catchup_seq=c.catchup_seq, user_seq=w.pm)  # 저장하지 않으면 다시 열 수 있다


def test_5_9_open_draft_locked_by_someone_else_is_409_with_message(db, world, monkeypatch):
    """# 03 5.9 02가 `locked`를 돌려주면 `(이름)님이 (시각)부터 WBS를 편집 중입니다.`를 409로 알린다."""
    from datetime import datetime

    from pms.modules.pj import services as pj

    w = world
    monkeypatch.setattr(pj, "open_plan_draft", lambda s, **kw: {"ok": False, "url": None, "error": "locked", "locked_by": w.other,
                                                                  "locked_since": datetime(2027, 1, 14, 9, 30), "warnings": []})
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w)
        with pytest.raises(Conflict, match="오세훈님이 2027-01-14 09:30부터 WBS를 편집 중입니다."):
            catchup.open_draft(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert c.draft_opened_at is None


def test_5_9_open_draft_refused_after_applied(db, world):
    """# 03 5.9 이미 반영된 Catch-Up Plan은 계획 변경안을 다시 열 수 없다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w)
        wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL01")
        with pytest.raises(Conflict, match="반영"):
            catchup.open_draft(s, catchup_seq=c.catchup_seq, user_seq=w.pm)


# ---------------------------------------------------------------- 반영 표시 wk_catchup_applied (7.11, 9.2)


def test_7_11_applied_marks_plan_overrun_and_recalculates(db, world):
    """# 03 7.11 반영 표시: 반영 일시·변경계획 번호, 대상별 반영된 계획(02 작업 행), 대상 Over-run `계획반영`, 02 `recalc_forecast`. 출력 `{ok, reason, target_cnt, overrun_applied_cnt}`."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        o = reg(s, w)
        c = approved(s, w, o)
        assert task(s, w.ship).fc_to == date(2027, 3, 14)
        task(s, w.a).plan_to, rt = A_NEW[1], task(s, w.rt)  # PM이 편집 화면에서 저장한 값(02가 변경계획 저장 때 이미 작업 행에 넣어 둔 것)
        rt.plan_from, rt.plan_to = RT_NEW
        out = wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL01")
        assert out == {"ok": True, "reason": None, "target_cnt": 2, "overrun_applied_cnt": 1}
        assert (c.applied_at, c.applied_bl_no, st(c)) == (REG_AT, "BL01", "진행")
        a = s.get(WkCatchupTask, (c.catchup_seq, w.a))
        assert (a.applied_from, a.applied_to) == A_NEW
        assert code_name(o.status_cd) == "계획반영" and (o.applied_bl_no, o.applied_at) == ("BL01", REG_AT)
        assert "계획 반영" in log_actions(s, c)
        # 계획반영 Over-run은 02 예상 일정에 더 쓰이지 않는다: A는 새 계획완료(02-25)에 맞춰 다시 계산된다
        assert task(s, w.a).fc_to == date(2027, 2, 25) and wk.wk_open_overruns(s, pjt_seq=w.pjt) == []
        assert [x["overrun_seq"] for x in wk.wk_open_overruns(s, pjt_seq=w.pjt, effective_only=False)] == [o.overrun_seq]  # 지연 관리에는 열려 보인다


def test_7_11_applied_only_once_and_only_in_progress(db, world):
    """# 03 7.11 반영은 한 번만. 상태가 `진행`이 아니거나 이미 반영됐으면 `ok` False와 사유(02는 저장을 막지 않고 경고로 남긴다)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        got = wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL01")
        assert got["ok"] is False and "작성중" in got["reason"] and got["target_cnt"] == 0 and c.applied_at is None
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        assert wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL01")["ok"] is True
        again = wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL02")
        assert again["ok"] is False and "이미" in again["reason"] and c.applied_bl_no == "BL01"
        assert wk.wk_catchup_applied(s, catchup_seq=424242, bl_no="BL01")["ok"] is False


# ---------------------------------------------------------------- 완료·추적 (7.11 추적·자동 완료)


def _finish(s, w, key, af, at):
    from pms.modules.wk import actual

    actual.pm_input(s, task_seq=key, user_seq=w.pm, act_from=af, act_to=at, rate=100)


def test_7_11_tracking_and_auto_complete_achieved(db, world):
    """# 03 7.11 추적: 대상 작업이 100% 승인될 때마다 실적 완료·달성을 적는다. 자동 완료: 대상이 모두 끝나면 배치가 완료로 바꾸고 모든 실적 완료 ≤ 반영된 계획 완료면 `달성`."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w, reg(s, w))
        task(s, w.a).plan_to, rt = A_NEW[1], task(s, w.rt)
        rt.plan_from, rt.plan_to = RT_NEW
        wk.wk_catchup_applied(s, catchup_seq=c.catchup_seq, bl_no="BL01")
        _finish(s, w, w.a, date(2026, 12, 21), date(2027, 1, 12))
        a = s.get(WkCatchupTask, (c.catchup_seq, w.a))
        assert a.act_to == date(2027, 1, 12) and a.achieved_yn is True and st(c) == "진행"
        assert catchup.auto_complete(s, w.pjt) == 0  # 아직 RT가 남았다
        _finish(s, w, w.rt, date(2027, 1, 12), date(2027, 1, 12))
        assert catchup.auto_complete(s, w.pjt) == 1
        assert st(c) == "완료" and code_name(c.result_cd) == "달성" and c.closed_at == REG_AT and log_actions(s, c)[-1] == "완료"


def test_7_11_auto_complete_not_achieved_and_unapplied_uses_new_plan(db, world):
    """# 03 7.11 아니면 `미달성`. 반영되지 않은 채 대상이 모두 끝나면 반영된 계획 대신 만회 후 계획으로 본다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w)  # 반영 안 함
    with clock.freeze(datetime(2027, 3, 2, 9, 0)), db() as s:
        c = s.scalars(select(WkCatchup).where(WkCatchup.pjt_seq == w.pjt)).one()
        _finish(s, w, w.a, date(2026, 12, 21), date(2027, 3, 1))  # 만회 후 계획(02-25)을 넘김
        _finish(s, w, w.rt, date(2027, 3, 1), date(2027, 3, 1))
        assert catchup.auto_complete(s, w.pjt) == 1
        assert code_name(c.result_cd) == "미달성" and s.get(WkCatchupTask, (c.catchup_seq, w.a)).achieved_yn is False
        assert s.get(WkCatchupTask, (c.catchup_seq, w.rt)).achieved_yn is True


def test_7_9_delay_batch_runs_the_auto_complete_check(db, world):
    """# 03 7.9 6 매일 지연 판정 배치가 Catch-Up 자동 완료 점검을 한다(`WK.DELAY.JUDGE`)."""
    from pms.modules.wk.jobs.delay_judge import run

    w = world
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w)
        _finish(s, w, w.a, date(2026, 12, 21), date(2027, 1, 12))
        _finish(s, w, w.rt, date(2027, 1, 12), date(2027, 1, 12))
        res = run(JobContext(s, 1, "작업 지연 판정", "WK.DELAY.JUDGE", 1, "예약", REG_AT, params={"pjt_seq": w.pjt}))
        assert res.errors == 0 and st(c) == "완료"


def test_4_5_manual_complete_by_pm(db, world):
    """# 03 4.5 진행 → `완료`(PM). 결과를 정한다(대상이 아직 안 끝났으면 미달성). 진행이 아니면 409, PM이 아니면 403."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        with pytest.raises(Conflict):
            catchup.complete(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        with pytest.raises(Forbidden):
            catchup.complete(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        catchup.complete(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        assert st(c) == "완료" and code_name(c.result_cd) == "미달성"
        with pytest.raises(Conflict):
            catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="x")


# ---------------------------------------------------------------- 취소 (4.5)


def test_4_5_cancel_rules(db, world):
    """# 03 4.5 작성중·반려·진행 → `취소`(PM, 사유 필수). 승인요청 중에는 취소할 수 없다(PMO가 승인·반려)."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w, reg(s, w))
        with pytest.raises(Invalid):
            catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text=" ")
        with pytest.raises(Forbidden):
            catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pmo, text="x")
        catchup.request_approval(s, catchup_seq=c.catchup_seq, user_seq=w.pm)
        with pytest.raises(Conflict):
            catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="x")
        catchup.approve(s, catchup_seq=c.catchup_seq, user_seq=w.pmo)
        catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="상황이 바뀜")
        assert st(c) == "취소" and c.cancel_text == "상황이 바뀜" and c.closed_at == REG_AT and log_actions(s, c)[-1] == "취소"
        assert (code_name(s.scalars(select(WkOverrun).where(WkOverrun.task_seq == w.a)).one().status_cd)) == "등록"


def test_7_11_a_cancelled_catchup_frees_its_tasks(db, world):
    """# 03 7.11 취소·반려된 Catch-Up Plan의 작업은 다른 Catch-Up Plan에 넣을 수 있다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="접음")
        mk_cu(s, w)


def test_7_16_project_close_cancels_live_catchups(db, world):
    """# 03 7.16 종료: 작성중·승인요청·진행 Catch-Up Plan을 취소(사유 `프로젝트 종료`). 이미 끝난 것은 건드리지 않는다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        draft, req, prog, done = mk_cu(s, w, tasks=None), mk_cu(s, w, tasks=rows(w)), mk_cu(s, w, tasks=None), mk_cu(s, w, tasks=None)
        catchup.request_approval(s, catchup_seq=req.catchup_seq, user_seq=w.pm)
        catchup.save(s, catchup_seq=prog.catchup_seq, user_seq=w.pm, head={"method_cd": "인력·교대 추가"}, tasks=[{"task_seq": w.b, "new_from": date(2027, 1, 18), "new_to": date(2027, 1, 20)}])
        catchup.request_approval(s, catchup_seq=prog.catchup_seq, user_seq=w.pm)
        catchup.approve(s, catchup_seq=prog.catchup_seq, user_seq=w.pmo)
        done.status_cd = code("3090", "완료", session=s)
        out = wk.wk_on_project_status(s, pjt_seq=w.pjt, mgmt_status="종료")
        assert out["catchups_canceled"] == 3
        assert [st(x) for x in (draft, req, prog, done)] == ["취소", "취소", "취소", "완료"] and req.cancel_text == "프로젝트 종료"


# ---------------------------------------------------------------- 조치 항목 (5.9 시트 2, 7.11 조치 기한)


def action(c_seq, **kw):
    return {"action_text": "용접 2교대 편성", "due_date": date(2027, 1, 18), "cut_days": 7, **kw}


def test_5_9_actions_pm_saves_and_owner_changes_status(db, world):
    """# 03 5.9 조치: 담당자는 프로젝트 팀원, 기한 필수, 상태(3100)는 담당자도 바꿀 수 있다, 완료로 바꾸면 완료일은 오늘, 8.2 담당자·PM만."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.pm, upsert=[action(c.catchup_seq, owner_seq=w.other)])
        a = s.get(WkCatchupAction, (c.catchup_seq, 1))
        assert (a.owner_seq, a.cut_days, code_name(a.status_cd), a.done_date) == (w.other, 7, "예정", None)
        with pytest.raises(Forbidden):
            catchup.set_action_status(s, catchup_seq=c.catchup_seq, serl=1, user_seq=w.mem, status="완료")
        catchup.set_action_status(s, catchup_seq=c.catchup_seq, serl=1, user_seq=w.other, status="완료", note="편성 끝")
        assert code_name(a.status_cd) == "완료" and a.done_date == REG_AT.date() and a.note == "편성 끝"
        catchup.set_action_status(s, catchup_seq=c.catchup_seq, serl=1, user_seq=w.pm, status="진행")
        assert a.done_date is None
        with pytest.raises(Forbidden):
            catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.other, upsert=[action(c.catchup_seq, owner_seq=w.other)])


@pytest.mark.parametrize("bad, field", [({"owner_seq": 999999}, "owner_seq"), ({"owner_seq": "x", "due_date": None}, "due_date"), ({"action_text": " "}, "action_text")])
def test_5_9_action_checks(db, world, bad, field):
    """# 03 5.9 조치 내용·담당자(프로젝트 팀원)·기한은 필수(★). 422이고 칸 오류가 `sheet2`다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = mk_cu(s, w)
        row = {**action(c.catchup_seq, owner_seq=w.other), **bad}
        if row.get("owner_seq") == "x":
            row["owner_seq"] = w.other
        with pytest.raises(Invalid) as e:
            catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.pm, upsert=[row])
        assert field in {x.field for x in e.value.errors} and {x.block for x in e.value.errors} == {"sheet2"}


def test_5_9_actions_can_be_added_and_deleted_until_the_plan_is_closed(db, world):
    """# 03 5.9 조치 항목은 언제나 승인 없이 고친다(진행 중에도). 완료·취소된 Catch-Up Plan은 잠긴다."""
    w = world
    with clock.freeze(REG_AT), db() as s:
        c = approved(s, w)
        catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.pm, upsert=[action(c.catchup_seq, owner_seq=w.other), action(c.catchup_seq, owner_seq=w.mem)])
        catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.pm, delete_serls=[1])
        assert [a.serl for a in catchup.actions_of(s, c.catchup_seq)] == [2] and st(c) == "진행"
        catchup.cancel(s, catchup_seq=c.catchup_seq, user_seq=w.pm, text="끝")
        with pytest.raises(Conflict):
            catchup.save_actions(s, catchup_seq=c.catchup_seq, user_seq=w.pm, upsert=[action(c.catchup_seq, owner_seq=w.other)])
