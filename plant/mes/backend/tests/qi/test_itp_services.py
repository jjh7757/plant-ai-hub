"""05 7.1절 ITP 만들기와 개정 — 템플릿 고르기·공정 순서 짝짓기, 확정의 길(내부 승인 → 공인검사원 검토 → 발주처 승인), 포인트 실행 행, 개정."""

from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.qi import itp_services as its
from mes.modules.qi import point_services as ps
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiItpPointRun, QiItpRev, QiTrv

from .helpers import act, act_of, flow_acts, make_attach, make_flow_itp, make_flow_plan, make_witness, run_of


def _runs(s, itp):
    from mes.modules.qi.models import QiItpAct

    acts = [a.act_seq for a in s.scalars(select(QiItpAct).where(QiItpAct.itp_seq == itp.itp_seq))]
    return list(s.scalars(select(QiItpPointRun).where(QiItpPointRun.act_seq.in_(acts))))


def test_create_from_template_pairs_steps(db):  # 7.1 만드는 때·템플릿·활동과 작업지시: ITP-{생산계획번호}, 작성, 공정 순서 짝짓기
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QI-0001")
        itp = make_flow_itp(s, plan, confirm=False)
        assert itp.itp_no == "ITP-T-QI-0001" and its.status_name(itp, s) == "작성" and itp.rev_no == 0 and itp.tpl_seq > 0
        assert itp.sec_grade == plan.sec_grade and itp.pjt_no == plan.pjt_no
        assert act_of(s, itp, 10).step_no == 10 and act_of(s, itp, 30).step_no == 20 and act_of(s, itp, 30).proc_seq == wos["P70"].proc_seq
        assert _runs(s, itp) == []  # 실행 행은 확정 때
        with pytest.raises(Conflict) as e:
            its.itp_create(plan.plan_seq, session=s)
        assert e.value.code == "itp_exists"


def test_default_template_by_routing_or_fill_default(db, monkeypatch):  # 7.1 템플릿 고르기: 공정흐름유형의 유효 템플릿, 없으면 기본값 채우기
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0002")
        itp = its.itp_create("T-QI-0002", session=s)  # 생산계획번호(str)로도 연다. 견본 ITPT-CWELD가 기본
        from mes.modules.qi.models import QiItpTpl

        assert s.get(QiItpTpl, itp.tpl_seq).tpl_cd == "ITPT-CWELD"
        plan2, _ = make_flow_plan(s, "T-QI-0003")
        monkeypatch.setattr(its.ts, "tpl_for_routing", lambda *a, **k: None)
        itp2 = its.itp_create(plan2.plan_seq, session=s)
        assert itp2.tpl_seq == 0 and len(its.itp_acts(itp2.itp_seq, s)) >= 1  # md_proc_insp_items(P50 VT, P70 RT…)로 만든 행


def test_grade_not_below_plan(db):  # 7.1 등급: ITP 등급은 생산계획 등급 이상
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0004")
        plan.sec_grade = code("1511", "대외비", session=s)
        with pytest.raises(Invalid):
            its.itp_create(plan.plan_seq, sec_grade=code("1511", "사내", session=s), session=s)


def test_confirm_path_without_a_point(db):  # 7.1 확정의 길, 4.3: 작성 → 검토 → 공인검사원검토 → 확정(A 없음). 실행 행·개정 이력·이동표 행
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QI-0005")
        acts = flow_acts(s, a30=("다음 공정 시작", "H", "W", "R"))
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QI5", confirm=False)
        its.itp_submit(itp.itp_seq, session=s)
        assert its.status_name(itp, s) == "검토"
        its.itp_approve(itp.itp_seq, actor=Actor(user_seq=999), session=s)
        assert its.status_name(itp, s) == "공인검사원검토" and itp.int_approved_by == 999
        with pytest.raises(Invalid) as e:  # 서명본 없이
            its.itp_ai_review(itp.itp_seq, make_witness(s, "T검토1"), date(2027, 1, 10), session=s)
        assert e.value.code == "need_signed_copy"
        with pytest.raises(Invalid):  # 공인검사원이 아닌 입회자
            its.itp_ai_review(itp.itp_seq, make_witness(s, "T발주1", "발주처"), date(2027, 1, 10), None, make_attach(s, "qi_itp"), session=s)
        its.itp_ai_review(itp.itp_seq, make_witness(s, "T검토2"), date(2027, 1, 10), "60 RT R", make_attach(s, "qi_itp"), session=s)
        assert its.status_name(itp, s) == "확정" and itp.ai_review_note == "60 RT R"
        runs = _runs(s, itp)
        # 10: 자체·공인검사원 × P50, 20: 자체·공인 × P50, 30: 자체·공인·발주처 × P70, 40(보수): 재작업지시가 없어 없음
        assert len(runs) == 7 and all(code("5505", "미도래", session=s) == r.status for r in runs)
        rv = s.get(QiItpRev, (itp.itp_seq, 0))
        assert rv.confirmed_at is not None and rv.reason == "최초 확정" and rv.ai_review_by == itp.ai_review_by
        assert s.get(QiTrv, itp.itp_seq).trv_status == "진행"


def test_a_point_needs_owner_approval(db):  # 7.1·5.10 규칙 ③: A 포인트가 있으면 발주처 승인을 거쳐야 확정
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0006")
        acts = flow_acts(s, a10=("이 공정 시작", "R", "R", "A"))
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QI6", confirm=False)
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_approve(itp.itp_seq, session=s)
        its.itp_ai_review(itp.itp_seq, make_witness(s, "T검토3"), date(2027, 1, 10), None, make_attach(s, "qi_itp"), session=s)
        assert its.status_name(itp, s) == "발주처승인대기"
        with pytest.raises(Invalid):  # 서명본 묶음이 공인검사원 검토와 같으면 새 서명본이 필요
            its.itp_owner_approve(itp.itp_seq, make_witness(s, "T발주2", "발주처"), date(2027, 1, 11), itp.ai_attach_group_seq, session=s)
        its.itp_owner_approve(itp.itp_seq, make_witness(s, "T발주3", "발주처"), date(2027, 1, 11), make_attach(s, "qi_itp"), session=s)
        assert its.status_name(itp, s) == "확정" and itp.owner_approved_at == date(2027, 1, 11)


def test_author_cannot_approve_and_reject_goes_back(db):  # 8.2 행 조건(작성한 사람 아님), 4.3 반려 → 작성
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0007")
        itp = make_flow_itp(s, plan, confirm=False)
        itp.created_by = 77
        its.itp_submit(itp.itp_seq, session=s)
        with pytest.raises(Forbidden):
            its.itp_approve(itp.itp_seq, actor=Actor(user_seq=77), session=s)
        its.itp_reject(itp.itp_seq, "다시", session=s)
        assert its.status_name(itp, s) == "작성"
        with pytest.raises(Conflict):
            its.itp_approve(itp.itp_seq, session=s)


def test_func_required(db, make_worker):  # 8.2: QI.ITP.EDIT 없는 사람은 만들 수 없고, QI.ITP.APPROVE 없는 검사원은 승인할 수 없다
    w = make_worker("TQI901", groups=("WORKER",))
    insp = make_worker("TQI902", groups=("INSPECTOR",))
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0008")
        with pytest.raises(Forbidden):
            its.itp_create(plan.plan_seq, actor=Actor(who=w), session=s)
        itp = its.itp_create(plan.plan_seq, actor=Actor(who=insp), session=s)
        its.itp_submit(itp.itp_seq, actor=Actor(who=insp), session=s)
        with pytest.raises(Forbidden):
            its.itp_approve(itp.itp_seq, actor=Actor(who=insp), session=s)


def test_save_rules(db):  # 5.10·5.9 규칙: 작성·개정중만 고침, 순서 유일, H는 막는대상 없음 불가, 행 추가
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0009")
        itp = make_flow_itp(s, plan, confirm=False)
        a20 = act_of(s, itp, 20)
        with pytest.raises(Invalid):
            its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a20.act_seq, "sort_no": 10}], session=s)
        with pytest.raises(Invalid):
            its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a20.act_seq, "block_target": code("5504", "없음", session=s)}], session=s)
        its.itp_save(itp.itp_seq, {"remark": "비고"}, [act(s, 50, "치수 확인", "공정검사", proc="P70", item="DIM", self_="R")], session=s)
        assert act_of(s, itp, 50).step_no == 20 and itp.remark == "비고"
        its.itp_submit(itp.itp_seq, session=s)
        with pytest.raises(Conflict) as e:
            its.itp_save(itp.itp_seq, None, [{"_state": "D", "act_seq": a20.act_seq}], session=s)
        assert e.value.code == "bad_state"


def test_revision_rules(db):  # 7.1 개정·5.10 규칙 ⑤: 확정만, 바뀐 점★, 진행된 행은 못 지우고 포인트는 올리기만, 올리기만 한 개정은 내부 승인으로 확정
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QI-0010")
        itp = make_flow_itp(s, plan)
        with pytest.raises(Invalid):
            its.itp_revise(itp.itp_seq, " ", session=s)
        ps.point_complete(run_seq=run_of(s, itp, 20, "자체", wos["P50"]).run_seq, basis="끝", session=s)  # 20 진행됨
        its.itp_revise(itp.itp_seq, "20 공인검사원 R → W, 30 자체 칸 조정", session=s)
        assert itp.rev_no == 1 and its.status_name(itp, s) == "개정중"
        a20, a30 = act_of(s, itp, 20), act_of(s, itp, 30)
        with pytest.raises(Conflict):
            its.itp_save(itp.itp_seq, None, [{"_state": "D", "act_seq": a20.act_seq}], session=s)
        with pytest.raises(Invalid):  # 진행된 행의 포인트를 내림(H → W)
            its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a20.act_seq, "pt_self": code("5502", "W", session=s)}], session=s)
        its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a20.act_seq, "pt_ai": code("5502", "W", session=s)}], session=s)
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_approve(itp.itp_seq, session=s)
        assert its.status_name(itp, s) == "확정"  # 올리기만 → 공인검사원 검토 없이
        rv = s.get(QiItpRev, (itp.itp_seq, 1))
        ch = json.loads(rv.changes)
        assert rv.confirmed_at and rv.reason.startswith("20") and any(c["field"] == "pt_ai" and c["before"] == "R" and c["after"] == "W" for c in ch)
        assert run_of(s, itp, 20, "공인검사원", wos["P50"]).point_kind == code("5502", "W", session=s)  # 미도래 행은 새 값으로
        # 포인트를 내리는 개정은 공인검사원 검토가 다시 필요
        its.itp_revise(itp.itp_seq, "30 자체 H → R", session=s)
        its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a30.act_seq, "pt_self": code("5502", "R", session=s)}], session=s)
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_approve(itp.itp_seq, session=s)
        assert its.status_name(itp, s) == "공인검사원검토"
        its.itp_ai_review(itp.itp_seq, make_witness(s, "T검토9"), date(2027, 1, 12), None, make_attach(s, "qi_itp"), session=s)
        assert its.status_name(itp, s) == "확정" and itp.rev_no == 2


def test_revision_void_and_resync(db):  # 7.1 개정: 확정된 적이 있는 ITP의 활동 삭제는 무효로만 두고, 미도래 행은 새 Rev가 확정될 때 지운다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QI-0011")
        itp = make_flow_itp(s, plan)
        a20 = act_of(s, itp, 20)
        its.itp_revise(itp.itp_seq, "20 삭제", session=s)
        its.itp_save(itp.itp_seq, None, [{"_state": "D", "act_seq": a20.act_seq}], session=s)
        s.refresh(a20)
        assert a20.is_void is True
        assert its.needs_ai_review(itp, s) is True  # 무효는 내림
        assert any(r.act_seq == a20.act_seq for r in _runs(s, itp))  # 확정 전에는 앞 Rev가 유효 — 미도래 행도 그대로
        assert any(e.act.act_seq == a20.act_seq for e in ps.expected_runs(itp, s))
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_approve(itp.itp_seq, session=s)
        its.itp_ai_review(itp.itp_seq, make_witness(s, "T검토11"), date(2027, 1, 12), None, make_attach(s, "qi_itp"), session=s)
        assert its.status_name(itp, s) == "확정"
        assert all(r.act_seq != a20.act_seq for r in _runs(s, itp))  # 새 Rev 확정 때 지운다
        assert all(e.act.act_seq != a20.act_seq for e in ps.expected_runs(itp, s))


def test_raise_only_revision_with_a_point_needs_owner_approval(db):  # 5.10 규칙 ③·7.1: 올리기만 한 개정도 A 포인트가 있으면 발주처 승인 기록 뒤에 확정된다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QI-0014")
        itp = make_flow_itp(s, plan)
        a10 = act_of(s, itp, 10)  # 10 착수 서류 검토: 발주처 칸이 비어 있다
        its.itp_revise(itp.itp_seq, "10 발주처 A 추가", session=s)
        its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a10.act_seq, "pt_owner": code("5502", "A", session=s)}], session=s)
        assert its.needs_ai_review(itp, s) is False  # 올리기만 한 개정
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_approve(itp.itp_seq, session=s)
        assert its.status_name(itp, s) == "발주처승인대기"  # 바로 확정되지 않는다
        assert s.get(QiItpRev, (itp.itp_seq, 1)).confirmed_at is None
        its.itp_owner_approve(itp.itp_seq, make_witness(s, "T발주처A", "발주처"), date(2027, 1, 12), make_attach(s, "qi_itp"), session=s)
        assert its.status_name(itp, s) == "확정" and s.get(QiItpRev, (itp.itp_seq, 1)).confirmed_at is not None


def test_reject_keeps_previous_remark(db):  # 하: [반려] 사유는 앞 비고를 지우지 않고 덧붙인다
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0012")
        itp = make_flow_itp(s, plan, confirm=False)
        its.itp_save(itp.itp_seq, {"remark": "발주처 사양 B"}, [], session=s)
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_reject(itp.itp_seq, "순서 오류", session=s)
        assert itp.remark.startswith("발주처 사양 B") and "[반려] 순서 오류" in itp.remark
        its.itp_submit(itp.itp_seq, session=s)
        its.itp_reject(itp.itp_seq, "또 반려", session=s)
        assert itp.remark.count("[반려]") == 1 and "또 반려" in itp.remark and itp.remark.startswith("발주처 사양 B")


def test_block_release_counts_as_down(db):  # 12: 막는대상을 풀거나 옮기는 개정도 내림 → 공인검사원 검토가 필요
    with db() as s:
        plan, _ = make_flow_plan(s, "T-QI-0013")
        itp = make_flow_itp(s, plan)
        its.itp_revise(itp.itp_seq, "20 막는대상", session=s)
        a10 = act_of(s, itp, 10)
        its.itp_save(itp.itp_seq, None, [{"_state": "U", "act_seq": a10.act_seq, "block_target": code("5504", "이음 단위", session=s)}], session=s)
        assert its.needs_ai_review(itp, s) is True
