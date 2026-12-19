"""03 4.2 승인 상태 전이, 7.1 실적 입력 검사, 7.2 승인 요청 검사, 7.3 승인 처리, 7.16 프로젝트 상태, 7.17 게이트 반영, 5.7 PM 입력.

작업 A = `4.5.3` 고압 모듈 용접(담당 `mem`, 지정 승인자 없음 = PM이 승인자). 기준일 2027-01-08(`wkkit.NOW`).
"""

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.sy.models import IfOutbox, NtItem, NtRule
from pms.modules.sy.services import set_config
from pms.modules.wk import actual
from pms.modules.wk import services as wk
from pms.modules.wk.models import WkActualLog, WkActualReq, WkCatchup, WkCatchupTask, WkOverrun, WkProgressReport, WkProgressReportRow, WkTaskState

from .wkkit import D, NOW, baseline, build, fakes

CODE_RULE = {}


def items(s, rule_cd, user_seq):
    rid = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == rule_cd))
    return list(s.scalars(select(NtItem).where(NtItem.rule_seq == rid, NtItem.recipient_seq == user_seq)))


def logs(s, task_seq):
    return [(g.action, g.req_seq) for g in s.scalars(select(WkActualLog).where(WkActualLog.task_seq == task_seq).order_by(WkActualLog.log_seq))]


def status_of(s, req_seq):
    return code_name(s.get(WkActualReq, req_seq).req_status_cd)


@pytest.fixture()
def world(db, make_user, monkeypatch):
    """PM·담당자(mem)·다른 팀원(other)·프로젝트 하나. 04·05는 가짜."""
    users = dict(pm=make_user("wkac_pm", ["PM"]), mem=make_user("wkac_mem", ["GENERAL"]), other=make_user("wkac_oth", ["GENERAL"]),
                 pmo=make_user("wkac_pmo", ["PMO"]))
    fx = fakes(monkeypatch)
    with db() as s:
        w = build(s, "WKAC-001", pm=users["pm"], member=users["mem"], pmo=users["pmo"], extra=(users["other"],))
        baseline(s, w)
        ids = dict(pjt=w.pjt, a=w.t3.task_seq, akey=w.t3.task_key, b=w.t2.task_seq, mod=w.mod.task_seq, done=w.t1.task_seq, ms=None)
    return type("W", (), {**users, **ids, "fx": fx})


def draft(db, w, rate=40, af=date(2026, 12, 21), at=None, user=None, task=None):
    with db() as s:
        return actual.save_draft(s, task_seq=task or w.a, user_seq=user or w.mem, act_from=af, act_to=at, rate=rate, memo="용접 40%").req_seq


# ---------------------------------------------------------------- 7.1 검사


@pytest.mark.parametrize("kw, field", [
    (dict(rate=101, af=date(2026, 12, 21), at=None), "rate"),
    (dict(rate=-1, af=date(2026, 12, 21), at=None), "rate"),
    (dict(rate=100, af=date(2026, 12, 21), at=date(2026, 12, 1)), "act_to"),  # 완료일 < 시작일
    (dict(rate=40, af=date(2027, 1, 9), at=None), "act_from"),  # 미래 날짜
    (dict(rate=40, af=date(2026, 12, 21), at=date(2026, 12, 30)), "rate"),  # 완료일이 있는데 100 미만
    (dict(rate=100, af=date(2026, 12, 21), at=None), "act_to"),  # 100인데 완료일 없음
    (dict(rate=40, af=None, at=None), "act_from"),  # 완료율 > 0인데 시작일 없음
])
def test_7_1_value_checks(db, world, kw, field):
    """# 03 7.1 완료율 범위·날짜 순서·미래 날짜·완료일과 100·시작일 필요. 422이고 칸 오류가 `params`/`sheet1` 칸 이름을 가리킨다."""
    with clock.freeze(NOW), db() as s:
        with pytest.raises(Invalid) as e:
            actual.save_draft(s, task_seq=world.a, user_seq=world.mem, act_from=kw["af"], act_to=kw["at"], rate=kw["rate"])
        assert field in {x.field for x in e.value.errors}


def test_7_1_milestone_rate_only_0_or_100(db, world):
    """# 03 7.1 마일스톤(기간 0)의 완료율은 0·100만."""
    from tests.pj.pjkit import assign, mk
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW), db() as s:
        mod = s.get(WbTask, world.mod)
        ms = mk(s, world.pjt, "가공품 입고 ◆", mod, frm=date(2027, 1, 31), to=date(2027, 1, 31), ms=True)
        assign(s, ms, world.mem)
        with pytest.raises(Invalid) as e:
            actual.save_draft(s, task_seq=ms.task_seq, user_seq=world.mem, act_from=D, act_to=None, rate=50)
        assert "마일스톤" in e.value.message


def test_7_1_target_gate_pending_and_assignee_rules(db, world):
    """# 03 7.1 대상(완료 작업·요약 행·홀드 프로젝트)·게이트 작업·진행중 요청 → 409 문구. 담당자가 아니면 403(8.2절 행 조건)."""
    with clock.freeze(NOW), db() as s:
        for seq in (world.done, world.mod):  # 100% 승인된 작업, 요약 행
            with pytest.raises(Forbidden if seq == world.mod else Conflict) as e:
                actual.save_draft(s, task_seq=seq, user_seq=world.mem, act_from=D, act_to=None, rate=10)
            if seq == world.done:
                assert e.value.message == "실적을 입력할 수 없는 작업입니다."
        with pytest.raises(Forbidden):  # 담당자가 아닌 팀원
            actual.save_draft(s, task_seq=world.a, user_seq=world.other, act_from=D, act_to=None, rate=10)
        world.fx.gates.add(world.a)
        with pytest.raises(Conflict) as e:
            actual.save_draft(s, task_seq=world.a, user_seq=world.mem, act_from=D, act_to=None, rate=10)
        assert e.value.message == "게이트 심사로 완료됩니다."
        world.fx.gates.clear()


def test_4_2_draft_is_one_row_per_task_and_not_applied_to_wbs(db, world):
    """# 03 4.2 (없음) → 작성: 담당자가 저장하면 작성 행 하나. 다시 저장하면 같은 행. WBS(`wb_task`)에는 반영되지 않는다."""
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW):
        r1 = draft(db, world, rate=30)
        r2 = draft(db, world, rate=45)
        assert r1 == r2
        with db() as s:
            req = s.get(WkActualReq, r1)
            assert code_name(req.req_status_cd) == "작성" and code_name(req.source_cd) == "담당자" and req.rate == 45 and req.before_rate == 0
            assert req.requester_seq == world.mem and req.act_dept_seq is None  # 시험 사용자는 소속 이력이 없다
            t = s.get(WbTask, world.a)
            assert t.done_rate == 0 and t.act_from is None  # 승인 전에는 반영되지 않는다
            assert [a for a, _ in logs(s, world.a)] == ["작성", "작성"]
            # 진행중 요청이 있으면 막는다
            req.req_status_cd = code("3030", "진행중", session=s)
            s.flush()
            with pytest.raises(Conflict) as e:
                actual.save_draft(s, task_seq=world.a, user_seq=world.mem, act_from=D, act_to=None, rate=50)
            assert e.value.message == "승인 대기 중인 요청이 있습니다. 회수한 뒤 고쳐 주세요."


# ---------------------------------------------------------------- 7.1 작업시작


def test_7_1_start_task_applies_actual_start_immediately(db, world):
    """# 03 7.1 끝 `작업시작`: 실적시작일만 바로 반영(출처 `작업시작`), 이력 `작업시작`(요청 키 없음), 완료율·실적완료는 그대로, 착수지연이 풀린다."""
    from pms.modules.pj.models import PjHistory, WbTask

    with clock.freeze(NOW), db() as s:
        wk.wk_rejudge(s, pjt_seq=world.pjt)
        assert s.get(WkTaskState, world.a).delay_days == 18
        out = actual.start_task(s, task_seq=world.a, user_seq=world.mem)
        t = s.get(WbTask, world.a)
        assert t.act_from == D and t.done_rate == 0 and t.act_to is None
        assert t.act_src_req_seq == out["log_seq"]
        h = s.scalars(select(PjHistory).where(PjHistory.task_key == world.akey, PjHistory.src_kind == "작업시작")).all()
        assert h and h[0].src_key == str(out["log_seq"])
        assert logs(s, world.a)[-1] == ("작업시작", None)
        st = s.get(WkTaskState, world.a)
        assert code_name(st.status_cd) == "진행중" and st.delay_days == 0 and st.delay_since is None  # 착수지연이 풀림
        assert code_name(st.work_status_cd) == "지연진행"  # 0 < 계획 진척률 33.3
        with pytest.raises(Conflict):  # 이미 시작함
            actual.start_task(s, task_seq=world.a, user_seq=world.mem)
        with pytest.raises(Forbidden):
            actual.start_task(s, task_seq=world.b, user_seq=world.other)


# ---------------------------------------------------------------- 7.2 승인 요청


def test_7_2_request_moves_draft_to_doing_and_notifies_approver(db, world):
    """# 03 7.2 / 4.2 작성 → 진행중: 승인자(PM) 정하기, 변경 전·후 글 기본값, 이력 `승인요청`, `WK-APPROVE-REQ`(승인자에게)."""
    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            out = actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem, after_text="용접 40% 진행")
            assert out["requested"] == [rid] and out["approved"] == [] and out["blocked"] == [] and out["skipped"] == []
            r = s.get(WkActualReq, rid)
            assert status_of(s, rid) == "진행중" and r.approver_seq == world.pm and r.req_at == NOW
            assert r.before_text.startswith("마지막 승인 값") and r.after_text == "용접 40% 진행"
            assert [a for a, _ in logs(s, world.a)][-1] == "승인요청"
            n = items(s, "WK-APPROVE-REQ", world.pm)
            assert len(n) == 1 and "40%" in n[0].message and n[0].link_url.endswith(f"req={rid}")
            # 한 작업에 진행중 요청은 하나뿐 → 같은 줄을 또 요청하면 건너뛴다
            again = actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
            assert again["requested"] == [] and again["skipped"][0]["reason"] == "승인 대기 중인 요청이 있습니다. 회수한 뒤 고쳐 주세요."


def test_7_2_blocked_and_skipped_rows_are_reported(db, world):
    """# 03 7.2 / 5.2 막힌 줄(필수 산출물·미결 NCR)·작성 행 없는 줄은 건너뛰고 사유를 모은다. 100 미만 요청은 NCR로 막지 않는다."""
    with clock.freeze(NOW):
        draft(db, world, rate=40)
        with db() as s:
            world.fx.deliv[world.a] = {"is_required": True, "registered": False}
            out = actual.request_approval(s, task_seqs=[world.a, world.b], user_seq=world.mem)
            assert out["requested"] == []
            assert out["blocked"][0]["reason"] == "4.5.3 고압 모듈 용접의 필수 산출물이 등록되지 않아 승인요청할 수 없습니다." or \
                "필수 산출물이 등록되지 않아 승인요청할 수 없습니다." in out["blocked"][0]["reason"]
            assert [x["task_seq"] for x in out["skipped"]] == [world.b]  # 작성 행이 없음
            world.fx.deliv[world.a] = {"is_required": True, "registered": True}
            world.fx.ncr[world.akey] = ["NCR-2026-0031"]
            ok = actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)  # 40%: NCR이 있어도 가능
            assert len(ok["requested"]) == 1


def test_7_2_ncr_blocks_100_percent(db, world):
    """# 03 7.2 4 / 7.3 1: 100% 요청은 미결 NCR이면 막는다. 문구 그대로."""
    with clock.freeze(NOW):
        draft(db, world, rate=100, af=date(2026, 12, 21), at=date(2027, 1, 7))
        with db() as s:
            world.fx.ncr[world.akey] = ["NCR-2026-0031"]
            out = actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
            assert out["blocked"][0]["reason"] == "미결 NCR NCR-2026-0031가 있어 100%로 올릴 수 없습니다. NCR이 종결되면 승인할 수 있습니다."


def test_7_2_rate_down_requires_after_text(db, world):
    """# 03 5.2 / 6.3 완료율이 마지막 승인 값보다 낮으면 `변경 후` 사유가 필수(승인 취소가 없어 이것이 고치는 길)."""
    with clock.freeze(NOW), db() as s:
        a = s.get(__import__("pms.modules.pj.models", fromlist=["WbTask"]).WbTask, world.a)
        a.done_rate, a.act_from = Decimal(75), date(2026, 12, 21)
        s.flush()
    with clock.freeze(NOW):
        draft(db, world, rate=60)
        with db() as s:
            with pytest.raises(Invalid) as e:
                actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
            assert "완료율이 낮아집니다(75 → 60)" in e.value.message
            ok = actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem, after_text="측정 오류 정정")
            assert s.get(WkActualReq, ok["requested"][0]).rate_down_yn is True


def test_7_2_approver_falls_back_to_pm_when_account_not_usable(db, world, make_user):
    """# 03 7.2 5: 지정 승인자의 계정이 `사용`이 아니거나 팀에서 빠졌으면 PM."""
    from pms.modules.pj.models import WbTask
    from pms.modules.sy.models import SyUser

    designated = make_user("wkac_des", ["GENERAL"])
    with clock.freeze(NOW):
        with db() as s:
            from tests.pj.screenkit import join
            from pms.modules.pj.models import PjProject

            join(s, s.get(PjProject, world.pjt), designated, "PL")
            s.get(WbTask, world.a).approver_user_seq = designated
        draft(db, world)
        with db() as s:
            t = s.get(WbTask, world.a)
            assert actual.approver_of(s, t, s.get(__import__("pms.modules.pj.models", fromlist=["PjProject"]).PjProject, world.pjt)) == designated
            s.get(SyUser, designated).acct_status_cd = code("1006", "중지", session=s) if _has_code("1006", "중지", s) else code("1006", "잠금", session=s)
            s.flush()
            from pms.modules.pj.models import PjProject

            assert actual.approver_of(s, t, s.get(PjProject, world.pjt)) == world.pm


def _has_code(major, name, s):
    try:
        code(major, name, session=s)
        return True
    except Exception:  # noqa: BLE001
        return False


def test_7_2_self_approval_when_requester_is_approver(db, world):
    """# 03 7.2 6: 요청자가 승인자(PM이 자기 작업을 요청)이면 요청과 동시에 승인. 이력은 `승인요청`·`승인`(본인 입력 승인)."""
    from tests.pj.pjkit import assign

    with clock.freeze(NOW):
        with db() as s:
            from pms.modules.pj.models import WbTask

            assign(s, s.get(WbTask, world.a), world.pm, 100, False)
        rid = draft(db, world, user=world.pm)
        with db() as s:
            out = actual.request_approval(s, task_seqs=[world.a], user_seq=world.pm)
            assert out["approved"] == [rid] and status_of(s, rid) == "승인완료"
            assert [a for a, _ in logs(s, world.a)][-2:] == ["승인요청", "승인"]
            assert s.scalars(select(WkActualLog).where(WkActualLog.action == "승인")).all()[-1].comment == "본인 입력 승인"
            assert items(s, "WK-APPROVE-RESULT", world.pm) == []  # 자기에게는 결과 알림을 보내지 않는다


# ---------------------------------------------------------------- 7.3 승인 처리


def test_7_3_approve_applies_values_rejudges_and_queues_if_pms_05(db, world):
    """# 03 7.3 승인: 요청 승인완료(처리자·보고차수), 02 `update_task_actual`로 완료율 반영, 상위 행 48.8, 재판정, IF-PMS-05 즉시 통지, 요청자에게 결과 알림."""
    from pms.modules.pj.models import WbTask
    from pms.modules.sy.models import SyUser

    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
        with db() as s:
            out = actual.approve(s, req_seq=rid, user_seq=world.pm, text="확인했습니다")
            assert out["rate"] == 40 and out["proxy"] is False
            r = s.get(WkActualReq, rid)
            assert code_name(r.req_status_cd) == "승인완료" and r.decided_by == world.pm and r.decided_at == NOW and r.period_no == "2027-01W"
            assert r.decide_text == "확인했습니다" and r.proxy_yn is False
            t = s.get(WbTask, world.a)
            assert t.done_rate == 40 and t.act_from == date(2026, 12, 21) and t.act_src_req_seq == rid
            assert s.get(WbTask, world.mod).done_rate == Decimal("48.8")  # 7.4절 숫자
            st = s.get(WkTaskState, world.a)
            assert code_name(st.status_cd) == "진행중" and code_name(st.work_status_cd) == "정상진행"  # 40 ≥ 계획 33.3
            assert [a for a, _ in logs(s, world.a)][-1] == "승인"
            res = items(s, "WK-APPROVE-RESULT", world.mem)
            assert len(res) == 1 and "승인완료" in res[0].message
            # 진척 통지 즉시: 말단 A와 위 모듈 행, PROJECT 행은 보내지 않는다
            rep = s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == world.pjt)).one()
            assert rep.period_no == "2027-01W" and rep.status == "열림" and rep.report_date == D and rep.reporter_seq == world.pm
            rows = {x.task_seq: x for x in s.scalars(select(WkProgressReportRow).where(WkProgressReportRow.report_seq == rep.report_seq))}
            assert set(rows) == {world.a, world.mod}
            assert rows[world.mod].rate == Decimal("48.8") and rows[world.mod].plan_rate == Decimal("50.0")
            assert rows[world.a].rate == 40 and rows[world.a].plan_rate == Decimal("33.3") and rows[world.a].done_yn is False
            ob = s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-05").order_by(IfOutbox.outbox_seq)).all()[-1]
            body = json.loads(ob.payload)
            assert ob.if_key == "WKAC-001|2027-01W" and body["erp_pjt_no"] == "WKAC-001" and body["period_no"] == "2027-01W"
            assert body["close_yn"] is False and body["report_date"] == "2027-01-08" and body["reporter_emp_no"] == s.get(SyUser, world.pm).emp_no
            assert set(body) == {"erp_pjt_no", "period_no", "report_date", "reporter_emp_no", "close_yn", "pjt_rate", "current_stage", "rows"}
            assert {r["task_key"]: r for r in body["rows"]}[world.akey] == {
                "task_key": world.akey, "plan_rate": 33.3, "rate": 40.0, "done_yn": False, "act_from": "2026-12-21", "act_to": None}


def test_7_3_approve_checks_status_and_decider(db, world):
    """# 03 7.3 1: 진행중만, 처리자는 지정 승인자 또는 PM(`wk.pm_can_approve_all`). 아니면 403·409."""
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            with pytest.raises(Conflict):  # 작성 상태는 승인할 수 없다
                actual.approve(s, req_seq=rid, user_seq=world.pm)
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
            with pytest.raises(Forbidden):  # 담당자 본인도, 다른 팀원도 승인할 수 없다
                actual.approve(s, req_seq=rid, user_seq=world.mem)
            with pytest.raises(Forbidden):
                actual.approve(s, req_seq=rid, user_seq=world.other)
            # 지정 승인자(other)가 있으면 other가 승인자, PM은 대리
            s.get(WbTask, world.a).approver_user_seq = None
            s.get(WkActualReq, rid).approver_seq = world.other
            s.flush()
            set_config("wk.pm_can_approve_all", False, session=s)
            with pytest.raises(Forbidden):
                actual.approve(s, req_seq=rid, user_seq=world.pm)
            set_config("wk.pm_can_approve_all", True, session=s)
            out = actual.approve(s, req_seq=rid, user_seq=world.pm)
            assert out["proxy"] is True and s.get(WkActualReq, rid).proxy_yn is True
            assert "PM 대리 처리" in s.scalars(select(WkActualLog).where(WkActualLog.action == "승인")).all()[-1].comment


def test_7_3_100_percent_rechecks_and_cleans_up(db, world):
    """# 03 7.3 1·6: 100% 승인 때 산출물·NCR을 다시 검사하고(걸리면 409), 승인되면 지연 이슈 종료·열린 Over-run 종료·Catch-Up 대상 추적."""
    with clock.freeze(NOW):
        rid = draft(db, world, rate=100, at=date(2027, 1, 7))
        with db() as s:
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
        with db() as s:
            world.fx.ncr[world.akey] = ["NCR-1"]  # 요청 뒤에 NCR이 생겼다
            with pytest.raises(Conflict) as e:
                actual.approve(s, req_seq=rid, user_seq=world.pm)
            assert "미결 NCR NCR-1" in e.value.message
            assert status_of(s, rid) == "진행중"
            world.fx.ncr.clear()
            s.add(WkOverrun(pjt_seq=world.pjt, task_seq=world.a, task_key=world.akey, reg_by=world.mem, reg_at=NOW, plan_finish=date(2027, 2, 15),
                            overrun_days=21, expect_finish=date(2027, 3, 8), cause_cd=code("3060", "자재 입고 지연", session=s),
                            status_cd=code("3070", "확인", session=s)))
            cu = WkCatchup(pjt_seq=world.pjt, catchup_no="CU-001", title="만회", status_cd=code("3090", "진행", session=s))
            s.add(cu)
            s.flush()
            s.add(WkCatchupTask(catchup_seq=cu.catchup_seq, task_seq=world.a, task_key=world.akey, applied_to=date(2027, 2, 25)))
            s.flush()
            actual.approve(s, req_seq=rid, user_seq=world.pm)
            assert world.fx.issue_close == [{"src_cd": "작업 지연", "src_key": str(world.a), "reason": "작업 100% 완료 승인 — 자동 종료",
                                             "acted_by": world.fx.issue_close[0]["acted_by"]}]
            o = s.scalars(select(WkOverrun).where(WkOverrun.task_seq == world.a)).one()
            assert code_name(o.status_cd) == "종료" and o.close_reason == "작업 완료" and o.closed_at == NOW
            ct = s.get(WkCatchupTask, (cu.catchup_seq, world.a))
            assert ct.act_to == date(2027, 1, 7) and ct.achieved_yn is True
            st = s.get(WkTaskState, world.a)
            assert code_name(st.status_cd) == "완료" and code_name(st.work_status_cd) == "완료"
            rep = s.scalars(select(WkProgressReportRow).where(WkProgressReportRow.task_seq == world.a)).one()
            assert rep.done_yn is True and rep.act_to == date(2027, 1, 7)


def test_7_3_hold_project_blocks_approval(db, world):
    """# 03 7.3 1 / 7.16: 홀드 프로젝트는 승인을 막는다(`홀드 프로젝트입니다`). 진행중 요청은 그대로 둔다."""
    from pms.modules.pj.models import PjProject

    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
            s.get(PjProject, world.pjt).mgmt_status_cd = code("2002", "홀드", session=s)
            s.flush()
            assert wk.wk_on_project_status(s, pjt_seq=world.pjt, mgmt_status="홀드")["requests_withdrawn"] == 0
            with pytest.raises(Conflict) as e:
                actual.approve(s, req_seq=rid, user_seq=world.pm)
            assert e.value.message == "홀드 프로젝트입니다."
            assert status_of(s, rid) == "진행중"


def test_7_3_reject_requires_text_and_makes_new_draft(db, world):
    """# 03 7.3 끝 `작업반려`: 내용 필수, 반려 상태, 같은 값의 새 작성 행(4.2절), 요청자에게 결과 알림. 승인 때의 반영·통지는 하지 않는다."""
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
        with db() as s:
            with pytest.raises(Invalid):
                actual.reject(s, req_seq=rid, user_seq=world.pm, text=" ")
            actual.reject(s, req_seq=rid, user_seq=world.pm, text="산출물을 먼저 올려 주세요")
            r = s.get(WkActualReq, rid)
            assert code_name(r.req_status_cd) == "반려" and r.decide_text == "산출물을 먼저 올려 주세요" and r.decided_by == world.pm
            nd = s.scalars(select(WkActualReq).where(WkActualReq.task_seq == world.a, WkActualReq.req_status_cd == code("3030", "작성", session=s))).one()
            assert nd.rate == 40 and nd.prev_req_seq == rid and nd.requester_seq == world.mem
            assert s.get(WbTask, world.a).done_rate == 0  # 반영 없음
            assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-05", IfOutbox.if_key.not_like("HRS-260202-001%"))).all() == []  # 시연 seed의 통지는 거른다
            res = items(s, "WK-APPROVE-RESULT", world.mem)
            assert len(res) == 1 and "반려" in res[0].message
            with pytest.raises(Conflict):  # 이미 처리됨
                actual.reject(s, req_seq=rid, user_seq=world.pm, text="again")


def test_4_2_withdraw_only_requester_while_doing_and_not_erp(db, world):
    """# 03 4.2 진행중 → 회수(요청자), 회수 뒤 같은 값의 새 작성 행. 요청자가 아니면 403, ERP 출처는 회수 없음(409)."""
    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
        with db() as s:
            with pytest.raises(Forbidden):
                actual.withdraw(s, req_seq=rid, user_seq=world.other)
            actual.withdraw(s, req_seq=rid, user_seq=world.mem)
            r = s.get(WkActualReq, rid)
            assert code_name(r.req_status_cd) == "회수" and r.withdrawn_at == NOW
            assert s.scalars(select(WkActualReq).where(WkActualReq.prev_req_seq == rid, WkActualReq.req_status_cd == code("3030", "작성", session=s))).one().rate == 40
            with pytest.raises(Conflict):
                actual.withdraw(s, req_seq=rid, user_seq=world.mem)
            # ERP 출처
            req = WkActualReq(pjt_seq=world.pjt, task_seq=world.b, task_key="k", source_cd=code("3040", "ERP 제작 실적", session=s),
                              req_status_cd=code("3030", "진행중", session=s), requester_seq=world.mem, approver_seq=world.pm, rate=10)
            s.add(req)
            s.flush()
            with pytest.raises(Conflict) as e:
                actual.withdraw(s, req_seq=req.req_seq, user_seq=world.mem)
            assert "ERP" in e.value.message


# ---------------------------------------------------------------- 5.7 PM 입력, 6.3 승인자 수정


def test_5_7_pm_input_creates_approved_request_with_self_approval_log(db, world):
    """# 03 5.7 / 4.2 (없음) → 승인완료(출처 PM 입력): PM·지정 승인자만. 7.2 검사(NCR)도 거친다. 이력 `승인요청`·`승인`(본인 입력 승인)."""
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW), db() as s:
        with pytest.raises(Forbidden):
            actual.pm_input(s, task_seq=world.a, user_seq=world.other, act_from=D, act_to=None, rate=10)
        world.fx.ncr[world.b and world.akey] = ["NCR-9"]
        with pytest.raises(Conflict):
            actual.pm_input(s, task_seq=world.a, user_seq=world.pm, act_from=date(2026, 12, 21), act_to=date(2027, 1, 7), rate=100)
        out = actual.pm_input(s, task_seq=world.a, user_seq=world.pm, act_from=date(2026, 12, 21), act_to=None, rate=30, memo="현장 확인")
        r = s.get(WkActualReq, out["req_seq"])
        assert code_name(r.source_cd) == "PM 입력" and code_name(r.req_status_cd) == "승인완료" and r.requester_seq == r.approver_seq == world.pm
        assert s.get(WbTask, world.a).done_rate == 30
        assert [a for a, _ in logs(s, world.a)][-2:] == ["승인요청", "승인"]


def test_6_3_approver_can_edit_erp_request_but_not_assignee_request(db, world):
    """# 03 5.6 ERP 출처는 승인자가 값을 고쳐 승인(이력 `승인자 수정`, `edited_by_approver_yn`), 담당자 출처는 고칠 수 없다(반려해야 한다)."""
    from pms.modules.pj.models import WbTask
    from pms.modules.sy.services import system_user

    with clock.freeze(NOW), db() as s:
        sysu = system_user("시스템(ERP)", session=s)
        e = WkActualReq(pjt_seq=world.pjt, task_seq=world.a, task_key=world.akey, source_cd=code("3040", "ERP 제작 실적", session=s),
                        req_status_cd=code("3030", "진행중", session=s), requester_seq=sysu, approver_seq=world.pm, before_rate=0,
                        act_from=date(2026, 12, 22), rate=75, erp_rate=75, req_at=NOW)
        s.add(e)
        s.flush()
        s.get(WbTask, world.a).act_from = date(2026, 12, 21)  # 담당자의 `작업시작`이 더 이르다
        with pytest.raises(Conflict):  # 담당자 출처는 고칠 수 없다
            d = WkActualReq(pjt_seq=world.pjt, task_seq=world.b, task_key="k2", source_cd=code("3040", "담당자", session=s),
                            req_status_cd=code("3030", "진행중", session=s), requester_seq=world.mem, approver_seq=world.pm, before_rate=0,
                            act_from=D, rate=10, req_at=NOW)
            s.add(d)
            s.flush()
            actual.approve(s, req_seq=d.req_seq, user_seq=world.pm, edit={"rate": 5})
        actual.approve(s, req_seq=e.req_seq, user_seq=world.pm, edit={"rate": 70})
        s.refresh(e)
        assert e.rate == 70 and e.erp_rate == 75 and e.edited_by_approver_yn is True  # ERP 원값은 남는다
        t = s.get(WbTask, world.a)
        assert t.done_rate == 70 and t.act_from == date(2026, 12, 21)  # 승인 때 둘 중 이른 시작일(7.12절)
        assert "승인자 수정" in [a for a, _ in logs(s, world.a)]
        assert items(s, "WK-APPROVE-RESULT", world.pm) == []  # 요청자는 시스템(ERP): 대표 담당자(mem)에게 간다
        assert len(items(s, "WK-APPROVE-RESULT", world.mem)) == 1


# ---------------------------------------------------------------- 7.17 게이트 반영, 7.16 프로젝트 상태


def test_7_17_apply_gate_actual_creates_approved_request(db, world):
    """# 03 7.17: 게이트 작업의 실적을 출처 `게이트`·승인완료 요청으로 만들고(이력 `게이트 반영`) 7.3절 3~7을 한다. 필수 산출물·NCR은 보지 않는다. 지연 이슈 종료·결과 알림은 없다."""
    from pms.modules.pj.models import WbTask

    with clock.freeze(NOW), db() as s:
        world.fx.gates.add(world.mod)  # 요약 행이라 거부
        r = wk.wk_apply_actual(s, task_key=s.get(WbTask, world.mod).task_key, act_from=D, act_to=D, rate=100, source="게이트", actor_seq=world.pmo)
        assert r["ok"] is False and r["req_seq"] is None
        world.fx.gates.clear()
        r = wk.wk_apply_actual(s, task_key=world.akey, act_from=D, act_to=D, rate=100, source="게이트", actor_seq=world.pmo)
        assert r["ok"] is False and "게이트" in r["reason"]  # 게이트 작업이 아님
        world.fx.gates.add(world.a)
        world.fx.ncr[world.akey] = ["NCR-1"]  # 게이트 반영은 NCR을 보지 않는다
        r = wk.wk_apply_actual(s, task_key=world.akey, act_from=date(2026, 12, 21), act_to=D, rate=100, source="게이트", actor_seq=world.pmo, gate_seq=77)
        assert r["ok"] is True and r["reason"] is None
        req = s.get(WkActualReq, r["req_seq"])
        assert code_name(req.source_cd) == "게이트" and code_name(req.req_status_cd) == "승인완료" and req.gate_seq == 77
        assert req.requester_seq == req.approver_seq == req.decided_by == world.pmo
        t = s.get(WbTask, world.a)
        assert t.done_rate == 100 and t.act_to == D
        assert logs(s, world.a)[-1] == ("게이트 반영", r["req_seq"])
        assert world.fx.issue_close == []
        assert s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-05")).all()  # 진척 통지는 간다
        # 이미 진행중 요청이 있으면 거부
        world.fx.gates.add(world.b)
        s.add(WkActualReq(pjt_seq=world.pjt, task_seq=world.b, task_key="kk", source_cd=code("3040", "담당자", session=s),
                          req_status_cd=code("3030", "진행중", session=s), requester_seq=world.mem, rate=1))
        s.flush()
        from pms.modules.pj.models import WbTask as T

        r = wk.wk_apply_actual(s, task_key=s.get(T, world.b).task_key, act_from=D, act_to=D, rate=100, source="게이트", actor_seq=world.pmo)
        assert r["ok"] is False and "승인 대기" in r["reason"]


def test_7_16_project_end_withdraws_requests_deletes_drafts_closes_report(db, world):
    """# 03 7.16 종료: 진행중 요청 시스템 회수, 작성 행 삭제, 열린 보고차수 마감·IF-PMS-05 마감 통지. 다시 진행: `wk_rejudge`를 한 번."""
    from pms.modules.pj.models import PjProject

    with clock.freeze(NOW):
        rid = draft(db, world)
        with db() as s:
            actual.request_approval(s, task_seqs=[world.a], user_seq=world.mem)
        draft(db, world, task=world.b, af=D, rate=10)  # 다른 작업의 작성 행(작업 B는 담당자가 mem)
        with db() as s:
            # 이번 차수 보고 행이 있도록 한 건을 승인해 둔다(PM 입력)
            actual.pm_input(s, task_seq=world.b, user_seq=world.pm, act_from=D, act_to=None, rate=20)
            s.get(PjProject, world.pjt).mgmt_status_cd = code("2002", "종료", session=s)
            s.flush()
            out = wk.wk_on_project_status(s, pjt_seq=world.pjt, mgmt_status="종료")
            assert out["requests_withdrawn"] == 1 and out["drafts_deleted"] == 1
            assert status_of(s, rid) == "회수" and "시스템 회수" in [a for a, _ in logs(s, world.a)]
            assert out["report_closed"] is True and out["overruns_closed"] == 0 and out["catchups_canceled"] == 0
            rep = s.scalars(select(WkProgressReport).where(WkProgressReport.pjt_seq == world.pjt)).one()
            assert rep.status == "마감" and rep.closed_at == NOW
            last = json.loads(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-PMS-05").order_by(IfOutbox.outbox_seq)).all()[-1].payload)
            assert last["close_yn"] is True
        with db() as s:
            s.get(PjProject, world.pjt).mgmt_status_cd = code("2002", "진행", session=s)
            s.flush()
            assert wk.wk_on_project_status(s, pjt_seq=world.pjt, mgmt_status="진행")["rejudged"] is True
