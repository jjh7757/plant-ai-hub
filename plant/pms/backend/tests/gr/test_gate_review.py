"""04 4.2 상태 전이(심사 요청·회수·판정·스킵), 5.3 창 규칙, 7.2 통과 조건, 7.3 조건 이행, 7.12 알림 GR-01·GR-02, 4.6 시연 사례의 게이트 모습."""

from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Forbidden, Invalid

from pms.modules.gr import gate as G
from pms.modules.gr import gate_check as C
from pms.modules.gr import gate_review as R
from pms.modules.gr import services as gr
from pms.modules.gr.models import GrCheck, GrCondition, GrGate, GrGateHist, GrReview, IsIssue
from pms.modules.pj.models import WbTask

from .gkit import D, build, gates, synced
from .grkit import items, recipients

NOW = datetime(2027, 1, 18, 9, 0)
TODAY = NOW.date()


class P:
    def __init__(self, pjt_seq):
        self.pjt_seq = pjt_seq


@pytest.fixture()
def world(db, make_user, monkeypatch):
    # 게이트 시험은 산출물이 없는 WBS를 전제한다(필수 산출물 판정은 `test_deliv_required.py`가 본다). 산출물 묶음 이전의 `@pending` 기본값(빈 결과)을 그대로 쓴다.
    monkeypatch.setattr(gr, "deliv_required_check", lambda s, *, task_seqs: {})
    u = dict(pm=make_user("grpm", ["PM"]), pmo=make_user("grpmo", ["PMO"]), dev=make_user("grdev", ["GENERAL"]), dev2=make_user("grdev2", ["GENERAL"]),
             out=make_user("grout", ["GENERAL"]))
    with db() as s:
        p = build(s, "GR-1", pm=u["pm"], pmo=u["pmo"], members=(u["dev"], u["dev2"]))
        u["pjt"] = p.pjt_seq
    return u


@pytest.fixture()
def fake_wk(monkeypatch):
    """03 실적 반영을 가짜로(호출 기록). 실제 03을 쓰는 시험은 `test_real_wk_apply_actual`."""
    from pms.modules.wk import services as wk

    calls = []

    def f(s, **kw):
        calls.append(kw)
        return {"ok": True, "req_seq": 1, "reason": None}

    monkeypatch.setattr(wk, "wk_apply_actual", f)
    return calls


def fill(s, g, result="Pass", only=None):
    for r in s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == G.active_review_no(s, g))):
        if only is None or only(r):
            r.result_cd = code("4003", result)
    s.flush()
    G.recalc(s, g)


def ready(s, w, code_="GR1", result="Pass"):
    g = synced(s, P(w["pjt"]))[code_]
    C.refresh(s, g, w["pm"])
    fill(s, g, result)
    return g


def request(s, w, g, text="요청합니다"):
    with clock.freeze(NOW):
        return R.request_review(s, gate_seq=g.gate_seq, user_seq=w["pm"], opinion=text)


def decide(s, w, g, dec="통과", **kw):
    with clock.freeze(NOW):
        return R.decide(s, gate_seq=g.gate_seq, user_seq=w["pmo"], decision=dec, opinion=kw.pop("opinion", "의견"), **kw)


def hist(s, g):
    return [h.action for h in s.scalars(select(GrGateHist).where(GrGateHist.gate_seq == g.gate_seq).order_by(GrGateHist.hist_seq))]


# ---------------------------------------------------------------- 요청·회수 (4.2·5.3)


def test_4_2_request_rules_and_copy(db, world):
    """# 04 4.2·5.3: PM만, 진행·반려만, 필수 체크리스트 미점검이면 거절. 요청하면 진행(심사중, 차수 1), 0의 행을 차수 1로 복사하고 0은 남긴다. GR-01은 승인자·점검자(같으면 한 명)."""
    with db() as s:
        g = synced(s, P(world["pjt"]))["GR1"]
        gr2 = gates(s, P(world["pjt"]))["GR2"]
        with pytest.raises(Forbidden):
            R.request_review(s, gate_seq=g.gate_seq, user_seq=world["pmo"], opinion="x")
        with pytest.raises(Conflict):
            R.request_review(s, gate_seq=gr2.gate_seq, user_seq=world["pm"], opinion="x")  # 대기 게이트
        with pytest.raises(Invalid) as e:
            R.request_review(s, gate_seq=g.gate_seq, user_seq=world["pm"], opinion="x")
        assert "미점검" in str(e.value)
        C.refresh(s, g, world["pm"])
        fill(s, g, "Pass")
        with pytest.raises(Invalid):
            R.request_review(s, gate_seq=g.gate_seq, user_seq=world["pm"], opinion=" ")
        r = request(s, world, g)
        assert r["review_no"] == 1 and "심사 보고서 없음" in r["warnings"]
        assert (code_name(g.status_cd), g.in_review, g.cur_review_no) == ("진행", True, 1)
        rv = s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq)).one()
        assert (code_name(rv.status_cd), rv.approver_user_seq, rv.req_by, rv.snap_pass, rv.snap_none) == ("요청", world["pmo"], world["pm"], 6, 0)
        n0 = s.query(GrCheck).filter_by(gate_seq=g.gate_seq, review_no=0).count()
        assert n0 == s.query(GrCheck).filter_by(gate_seq=g.gate_seq, review_no=1).count() == 6
        assert hist(s, g) == ["CREATE", "OPEN", "REQUEST"]
        assert recipients(s, "GR-01", world["pjt"]) == [world["pmo"]]
        with pytest.raises(Conflict):
            request(s, world, g)  # 이미 심사 중
        # 심사 중에는 점검 결과를 승인자·점검자만 고치고, 보고서가 잠긴다
        assert C.check_right(s, g, world["pmo"]) == "checker"
        with pytest.raises(Forbidden):
            C.check_right(s, g, world["pm"])
        with pytest.raises(Conflict):
            R.upload_report(s, gate_seq=g.gate_seq, user_seq=world["pm"], file_name="a.pdf", data=b"x")


def test_4_2_withdraw_returns_state_and_numbers_continue(db, world):
    """# 04 4.2: 회수(PM, 판정 전) → 차수 상태 회수, 진행으로(직전이 반려면 반려). 다음 요청은 차수 2."""
    with db() as s:
        g = ready(s, world)
        request(s, world, g)
        with pytest.raises(Forbidden):
            R.withdraw(s, gate_seq=g.gate_seq, user_seq=world["pmo"])
        R.withdraw(s, gate_seq=g.gate_seq, user_seq=world["pm"])
        assert (code_name(g.status_cd), g.in_review) == ("진행", False)
        assert code_name(s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq)).one().status_cd) == "회수"
        with pytest.raises(Conflict):
            R.withdraw(s, gate_seq=g.gate_seq, user_seq=world["pm"])
        assert request(s, world, g)["review_no"] == 2
        decide(s, world, g, "반려", opinion="보완")
        request(s, world, g)
        R.withdraw(s, gate_seq=g.gate_seq, user_seq=world["pm"])
        assert code_name(g.status_cd) == "반려"  # 직전 판정이 반려
        assert hist(s, g).count("WITHDRAW") == 2


# ---------------------------------------------------------------- 판정 (7.2)


def test_7_2_pass_updates_next_gate_task_and_notifies(db, world, fake_wk):
    """# 04 5.3 규칙 1~3, 4.2: 통과 → 게이트 통과, 03 `wk_apply_actual`(출처 게이트, 100%, 시작 = 1차 요청일), 다음 게이트 진행, 게이트 지연 이슈 종료, GR-02는 PM·팀원."""
    from pms.modules.gr import gate_daily
    with db() as s:
        g = ready(s, world)
        s.get(WbTask, g.gate_task_seq).plan_to = D(2027, 1, 10)
        with clock.freeze(NOW):
            gate_daily.run(s, TODAY, pjt_seq=world["pjt"])
        issue = s.get(IsIssue, g.delay_issue_seq)
        assert issue is not None and code_name(issue.status_cd) == "오픈"
        request(s, world, g)
        out = decide(s, world, g, "통과", opinion="좋습니다")
        assert out["status_cd"] == code("4001", "통과") and (g.decided_on, g.decided_by, g.in_review) == (TODAY, world["pmo"], False)
        call = fake_wk[-1]
        assert (call["source"], call["rate"], call["act_from"], call["act_to"], call["actor_seq"], call["gate_seq"]) == ("게이트", 100, TODAY, TODAY, world["pmo"], g.gate_seq)
        assert call["task_key"] == s.get(WbTask, g.gate_task_seq).task_key
        nxt = gates(s, P(world["pjt"]))["GR2"]
        assert code_name(nxt.status_cd) == "진행" and "OPEN" in hist(s, nxt)
        assert code_name(s.get(IsIssue, g.delay_issue_seq).status_cd) == "종료"
        assert hist(s, g)[-1] == "PASS" and code_name(s.scalars(select(GrReview).where(GrReview.gate_seq == g.gate_seq)).one().status_cd) == "통과"
        assert sorted(recipients(s, "GR-02", world["pjt"])) == sorted({world["pm"], world["pmo"], world["dev"], world["dev2"]})
        assert gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][0]["status_name"] == "통과"


def test_7_2_pass_blocked_by_each_condition(db, world, fake_wk):
    """# 04 7.2: 통과는 ① GR 블로커 ③ Fail ④ 필수 미점검 ⑤ 앞 게이트 ⑥ 앞 게이트 기한경과 조건 중 하나라도 있으면 막힌다. 조건부통과는 ①⑤만, 반려는 막지 않는다."""
    with db() as s:
        g = ready(s, world)
        request(s, world, g)
        # 3 Fail
        rv = [c for c in s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 1))]
        rv[0].result_cd = code("4003", "Fail")
        rv[1].result_cd = None
        s.flush()
        b = R.pass_blocks(s, g, 1)
        assert set(b) == {3, 4} and b[3] == "Fail 항목 1건"
        with pytest.raises(Conflict):
            decide(s, world, g, "통과")
        # 1 블로커: 조건부통과도 막는다
        from pms.modules.gr import issue as iss
        iss.create(s, pjt_seq=world["pjt"], title="막는 이슈", type_cd="품질 문제", raised_by=world["pm"], action_user_seq=world["dev"], is_gr_blocker=True,
                   blocker_gate_seq=g.gate_seq)
        assert 1 in R.pass_blocks(s, g, 1)
        with pytest.raises(Conflict) as e:
            decide(s, world, g, "조건부통과", conditions=[{"cond_text": "c", "owner_user_seq": world["dev"], "due_date": D(2027, 2, 1)}])
        assert "GR 블로커" in str(e.value)
        # 5·6 앞 게이트: GR2를 심사 중으로 만들고 GR1이 아직 끝나지 않았다
        g2 = gates(s, P(world["pjt"]))["GR2"]
        b2 = R.pass_blocks(s, g2, 0)
        assert 5 in b2 and "GR1" in b2[5]
        g.status_cd = code("4001", "조건부통과")
        s.add(GrCondition(gate_seq=g.gate_seq, review_no=1, cond_text="x", status_cd=code("4006", "기한경과")))
        s.flush()
        assert 6 in R.pass_blocks(s, g2, 0) and 5 not in R.pass_blocks(s, g2, 0)
        # 반려는 막지 않는다
        g.status_cd = code("4001", "진행")
        decide(s, world, g, "반려", opinion="이슈 해결 후 다시")
        assert code_name(g.status_cd) == "반려"


def test_7_2_decide_rules(db, world, fake_wk):
    """# 04 5.3 판정 창: 요청 때 고정된 승인자만, 판정일은 오늘 이전 7일까지, 조건부통과·반려는 의견 필수, 조건부통과는 조건 1건 이상(담당은 팀원·기한 필수)."""
    with db() as s:
        g = ready(s, world)
        with pytest.raises(Conflict):
            decide(s, world, g)  # 요청 없음
        request(s, world, g)
        with clock.freeze(NOW):
            with pytest.raises(Forbidden):
                R.decide(s, gate_seq=g.gate_seq, user_seq=world["pm"], decision="통과", opinion="x")
            with pytest.raises(Invalid):
                R.decide(s, gate_seq=g.gate_seq, user_seq=world["pmo"], decision="보류", opinion="x")
            with pytest.raises(Invalid):
                R.decide(s, gate_seq=g.gate_seq, user_seq=world["pmo"], decision="통과", decided_on=TODAY - timedelta(days=8))
            with pytest.raises(Invalid):
                R.decide(s, gate_seq=g.gate_seq, user_seq=world["pmo"], decision="통과", decided_on=TODAY + timedelta(days=1))
            with pytest.raises(Invalid):
                R.decide(s, gate_seq=g.gate_seq, user_seq=world["pmo"], decision="반려", opinion=" ")
            with pytest.raises(Invalid):
                R.decide(s, gate_seq=g.gate_seq, user_seq=world["pmo"], decision="조건부통과", opinion="조건 있음")  # 조건 없음
            for bad, why in (({"cond_text": "c", "owner_user_seq": world["out"], "due_date": D(2027, 2, 1)}, "팀원"),
                             ({"cond_text": "c", "owner_user_seq": world["dev"]}, "기한"), ({"cond_text": " ", "owner_user_seq": world["dev"], "due_date": D(2027, 2, 1)}, "내용")):
                with pytest.raises(Invalid) as e:
                    R.decide(s, gate_seq=g.gate_seq, user_seq=world["pmo"], decision="조건부통과", opinion="o", conditions=[bad])
                assert why in str(e.value)
        assert fake_wk == []  # 거절된 판정은 03을 부르지 않았다
        decide(s, world, g, "통과", decided_on=TODAY - timedelta(days=7))
        assert g.decided_on == TODAY - timedelta(days=7)


def test_5_3_wk_refusal_means_no_decision(db, world, monkeypatch):
    """# 04 5.3 규칙 1: 03이 거부하면 판정도 저장하지 않는다."""
    from pms.modules.wk import services as wk

    monkeypatch.setattr(wk, "wk_apply_actual", lambda s, **kw: {"ok": False, "req_seq": None, "reason": "진행중 요청이 있습니다."})
    with db() as s:
        g = ready(s, world)
        request(s, world, g)
        with pytest.raises(Conflict) as e:
            decide(s, world, g)
        assert "진행중 요청" in str(e.value)
        assert (g.in_review, code_name(g.status_cd)) == (True, "진행") and hist(s, g)[-1] == "REQUEST"


def test_4_2_reject_then_reapply_and_skip(db, world, fake_wk):
    """# 04 4.2: 반려 → 보완 → 재심사 요청(차수 2). 스킵은 승인자만, 사유 필수, 심사중에는 안 되고 차수를 만들지 않으며 03을 부른다(실적 = 판정일). GR-02에 사유."""
    with db() as s:
        g = ready(s, world)
        request(s, world, g)
        decide(s, world, g, "반려", opinion="도면 회신 누락")
        assert (code_name(g.status_cd), g.in_review) == ("반려", False) and fake_wk == []
        items_ = [i for i in items(s, "GR-02", world["pjt"])]
        assert any("반려(사유: 도면 회신 누락)" in i.message for i in items_)
        assert recipients(s, "GR-02", world["pjt"]).count(world["pm"]) == 1
        with pytest.raises(Forbidden):
            R.skip(s, gate_seq=g.gate_seq, user_seq=world["pm"], reason="x")
        with pytest.raises(Invalid):
            R.skip(s, gate_seq=g.gate_seq, user_seq=world["pmo"], reason=" ")
        assert request(s, world, g, "보완했습니다")["review_no"] == 2
        with pytest.raises(Conflict):
            R.skip(s, gate_seq=g.gate_seq, user_seq=world["pmo"], reason="사유")  # 심사중
        R.withdraw(s, gate_seq=g.gate_seq, user_seq=world["pm"])
        with clock.freeze(NOW):
            R.skip(s, gate_seq=g.gate_seq, user_seq=world["pmo"], reason="계약상 해당 없음")
        assert (code_name(g.status_cd), g.decided_on) == ("스킵", TODAY) and s.query(GrReview).filter_by(gate_seq=g.gate_seq).count() == 2
        assert (fake_wk[-1]["act_from"], fake_wk[-1]["act_to"]) == (TODAY, TODAY)
        assert code_name(gates(s, P(world["pjt"]))["GR2"].status_cd) == "진행" and hist(s, g)[-1] == "SKIP"
        with pytest.raises(Conflict):
            R.skip(s, gate_seq=g.gate_seq, user_seq=world["pmo"], reason="또")  # 이미 끝남


def test_real_wk_apply_actual_makes_gate_task_100(db, world):
    """# 04 5.3 규칙 1: 03 `wk_apply_actual`을 실제로 부른다. 게이트 작업이 100%·실적 완료일이 판정일이 된다."""
    with db() as s:
        g = ready(s, world)
        request(s, world, g)
        decide(s, world, g, "통과")
        t = s.get(WbTask, g.gate_task_seq)
        assert float(t.done_rate) == 100 and t.act_to == TODAY


# ---------------------------------------------------------------- 조건 (7.3·5.2 탭 3)


def conditional(s, w, g):
    request(s, w, g)
    R.save_conditions(s, gate_seq=g.gate_seq, user_seq=w["pmo"], rows=[
        {"_state": "A", "cond_text": "4호기 덕트 지지대 도면 보완", "owner_user_seq": w["dev"], "due_date": D(2027, 2, 1)}])
    return decide(s, w, g, "조건부통과", opinion="조건을 단다")


def test_5_2_condition_drafts_become_conditions_and_other_verdicts_drop_them(db, world, fake_wk):
    """# 04 5.3·5.2 탭 3: 심사 중 승인자가 조건 시트를 저장 → 조건부통과면 정식 조건(미이행), 통과·반려·회수면 초안이 사라진다. 승인자만, 심사 중에만."""
    with db() as s:
        g = ready(s, world)
        request(s, world, g)
        with pytest.raises(Forbidden):
            R.save_conditions(s, gate_seq=g.gate_seq, user_seq=world["pm"], rows=[])
        row = {"_state": "A", "cond_text": "c1", "owner_user_seq": world["dev"], "due_date": D(2027, 2, 1)}
        R.save_conditions(s, gate_seq=g.gate_seq, user_seq=world["pmo"], rows=[row])
        assert len(R.drafts(s, g)) == 1
        R.withdraw(s, gate_seq=g.gate_seq, user_seq=world["pm"])
        assert s.query(GrCondition).filter_by(gate_seq=g.gate_seq).count() == 0
        out = conditional(s, world, g)
        assert out["conditions"] == 1
        c = s.scalars(select(GrCondition).where(GrCondition.gate_seq == g.gate_seq)).one()
        assert (code_name(c.status_cd), c.review_no, c.sort_no, code_name(g.status_cd)) == ("미이행", 2, 1, "조건부통과")
        assert hist(s, g)[-1] == "COND_PASS"
        with pytest.raises(Conflict):
            R.save_conditions(s, gate_seq=g.gate_seq, user_seq=world["pmo"], rows=[])
        # 열린 게이트: 조건이 확인될 때까지
        assert gr.gate_open_list(s, pjt_seq=world["pjt"])["gates"][0]["unconfirmed_cond_count"] == 1


def test_7_3_condition_report_confirm_return(db, world, fake_wk):
    """# 04 7.3·8.3: 이행 보고는 조건 담당 본인만(이행 내용 필수), 확인·되돌림은 PM 또는 승인자(되돌림은 의견 필수)."""
    with db() as s:
        g = ready(s, world)
        conditional(s, world, g)
        c = s.scalars(select(GrCondition).where(GrCondition.gate_seq == g.gate_seq)).one()
        with pytest.raises(Forbidden):
            R.cond_report(s, cond_seq=c.cond_seq, user_seq=world["pm"], done_text="내가 함")
        with pytest.raises(Invalid):
            R.cond_report(s, cond_seq=c.cond_seq, user_seq=world["dev"], done_text=" ")
        with pytest.raises(Conflict):
            R.cond_confirm(s, cond_seq=c.cond_seq, user_seq=world["pmo"])  # 보고 전
        with clock.freeze(NOW):
            R.cond_report(s, cond_seq=c.cond_seq, user_seq=world["dev"], done_text="도면 v2 발행")
            assert (code_name(c.status_cd), c.done_on) == ("이행보고", TODAY)
            with pytest.raises(Forbidden):
                R.cond_confirm(s, cond_seq=c.cond_seq, user_seq=world["dev"])
            with pytest.raises(Invalid):
                R.cond_return(s, cond_seq=c.cond_seq, user_seq=world["pm"], opinion=" ")
            R.cond_return(s, cond_seq=c.cond_seq, user_seq=world["pm"], opinion="보완 필요")
            assert code_name(c.status_cd) == "미이행"
            R.cond_report(s, cond_seq=c.cond_seq, user_seq=world["dev"], done_text="다시 보고")
            R.cond_confirm(s, cond_seq=c.cond_seq, user_seq=world["pmo"])
        assert (code_name(c.status_cd), c.confirmed_by, c.confirmed_on) == ("확인", world["pmo"], TODAY)
        assert hist(s, g)[-4:] == ["COND_DONE", "COND_RETURN", "COND_DONE", "COND_CONFIRM"]
        assert gr.gate_open_list(s, pjt_seq=world["pjt"])["count"] == 2  # GR1은 닫혔고 GR2·GR3이 남음
        assert all(x["gate_code"] != "GR1" for x in gr.gate_open_list(s, pjt_seq=world["pjt"])["gates"])


# ---------------------------------------------------------------- 4.6 시연 사례 (GR1~GR3 + NCR 블로커)


def test_4_6_demo_shape_gr1_pass_gr2_conditional_after_reject_gr3_in_progress(db, world, fake_wk):
    """# 04 4.6: GR1 통과(1차), GR2는 1차 반려 뒤 2차 조건부통과(조건 1건, 이행·확인), 다음 게이트가 진행 — 건수 통과 1 · 조건부 1 · 진행 1 · 대기 0 + GR 블로커는 다음 게이트."""
    with db() as s:
        g1 = ready(s, world, "GR1")
        request(s, world, g1)
        decide(s, world, g1, "통과")
        g2 = gates(s, P(world["pjt"]))["GR2"]
        C.refresh(s, g2, world["pm"])
        fill(s, g2, "Pass")
        request(s, world, g2)
        decide(s, world, g2, "반려", opinion="발주처 도면 승인 회신 2건 미반영")
        request(s, world, g2, "보완")
        R.save_conditions(s, gate_seq=g2.gate_seq, user_seq=world["pmo"], rows=[{"_state": "A", "cond_text": "4호기 덕트 지지대 도면 보완", "owner_user_seq": world["dev"], "due_date": D(2027, 3, 1)}])
        decide(s, world, g2, "조건부통과", opinion="조건부")
        c = s.scalars(select(GrCondition).where(GrCondition.gate_seq == g2.gate_seq)).one()
        R.cond_report(s, cond_seq=c.cond_seq, user_seq=world["dev"], done_text="완료")
        R.cond_confirm(s, cond_seq=c.cond_seq, user_seq=world["pm"])
        got = gates(s, P(world["pjt"]))
        assert [code_name(x.status_cd) for x in got.values()] == ["통과", "조건부통과", "진행"]
        assert [(r.review_no, code_name(r.status_cd)) for r in s.scalars(select(GrReview).where(GrReview.gate_seq == g2.gate_seq).order_by(GrReview.review_no))] == [(1, "반려"), (2, "조건부통과")]
        assert gr.gate_open_list(s, pjt_seq=world["pjt"])["reason"] == "열린 게이트 1건: GR3 조달 점검(진행)"
        # GR3: 미결 이슈가 GR3을 막는다
        from pms.modules.gr import issue as iss
        iss.create(s, pjt_seq=world["pjt"], title="NCR 막음", type_cd="품질 문제", raised_by=world["pm"], action_user_seq=world["dev"], is_gr_blocker=True,
                   blocker_gate_seq=got["GR3"].gate_seq)
        assert gr.gate_of_task(s, pjt_seq=world["pjt"])["gates"][2]["blocker_count"] == 1
