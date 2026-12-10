"""05 포인트 실행 — 4.3절 상태 전이, 7.2절 `insp_points`, 7.3절 포기(W·SW만, 기한 경과)·면제(서면, H도), `point_complete`·`point_uncomplete`·`point_sync`."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Forbidden, Invalid

from mes.modules.qi import point_services as ps
from mes.modules.qi import request_services as rs
from mes.modules.qi import services as qi
from mes.modules.qi.common import Actor

from .helpers import act_of, make_attach, make_flow_itp, make_flow_plan, make_insp, make_rework_wo, make_witness, nt_count, run_of


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


def test_insp_points_shape(db):  # 9.4 insp_points: 그 작업지시의 활동과 포인트, 앞 작업지시의 막는 H(표시용), 보수 활동은 rework_only
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0001")
        from .helpers import flow_acts

        acts = flow_acts(s, a20=("다음 공정 시작", "H", "R", None))
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QP1")
        p50 = qi.insp_points(wos["P50"].wo_seq, session=s)
        assert [p["sort_no"] for p in p50] == [10, 20, 40]
        a10 = p50[0]
        assert set(a10) >= {"act_seq", "sort_no", "act_name", "act_kind", "insp_item_cd", "block_target", "points"}
        assert {(x["insp_party_name"], x["point_kind_name"], x["status_name"]) for x in a10["points"]} == {("자체", "H", "미도래"), ("공인검사원", "R", "미도래")}
        assert p50[2]["rework_only"] is True and p50[2]["points"][0]["status"] is None
        p70 = qi.insp_points(wos["P70"].wo_seq, session=s)
        shown = [p for p in p70 if p.get("shown_for")]
        assert shown and shown[0]["sort_no"] == 20 and shown[0]["shown_for"] == "before" and shown[0]["wo_no"] == wos["P50"].erp_wo_no
        assert p50[1]["insp_item_cd"] == "VT"
        assert act_of(s, itp, 30).act_seq in {p["act_seq"] for p in p70}


def test_insp_points_empty_without_confirmed_itp(db):  # 5.1 규칙 ②: ITP가 확정이 아니면 포인트 줄을 보이지 않는다
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0002")
        make_flow_itp(s, plan, confirm=False)
        assert qi.insp_points(wos["P50"].wo_seq, session=s) == []


def test_point_complete_by_record(db):  # 7.5 확정의 한 트랜잭션: 실행 행 완료, 요청 갱신. 자체만 있는 활동은 미도래에서 곧바로 완료(7.3)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0003")
        itp = make_flow_itp(s, plan)
        a20 = act_of(s, itp, 20)
        i = make_insp(s, wos["P50"], a20, no="QI-T-0003")
        r = ps.point_complete(act_seq=a20.act_seq, insp_party="자체", wo_seq=wos["P50"].wo_seq, insp_seq=i.insp_seq, session=s)
        assert r["status_name"] == "완료" and r["insp_seq"] == i.insp_seq and r["done_at"] == datetime(2027, 1, 18, 9, 0)
        pts = {p["sort_no"]: p for p in qi.insp_points(wos["P50"].wo_seq, session=s)}
        assert next(x for x in pts[20]["points"] if x["insp_party_name"] == "자체")["insp_no"] == "QI-T-0003"
        assert ps.point_complete(act_seq=a20.act_seq, insp_party="발주처", wo_seq=wos["P50"].wo_seq, insp_seq=i.insp_seq, session=s) is None
        assert ps.point_uncomplete(i.insp_seq, session=s) == 1  # 7.5 취소 → 되돌림
        assert run_of(s, itp, 20, "자체", wos["P50"]).status == code("5505", "미도래", session=s)


def test_request_completes_when_all_runs_done(db):  # 7.3 완료: 요청의 실행 행이 모두 완료·포기·면제면 요청 완료
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0004")
        itp = make_flow_itp(s, plan)
        a20 = act_of(s, itp, 20)
        r = rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": a20.act_seq, "want_at": "2027-01-18T10:00"}, session=s)
        for party in ("자체", "공인검사원"):
            ps.point_complete(run_seq=run_of(s, itp, 20, party, wos["P50"]).run_seq, insp_seq=None, basis="시험", session=s)
        from mes.modules.qi.models import QiReq

        assert s.get(QiReq, r["req_seq"]).status == code("5506", "완료", session=s)


def _accepted(s, itp, wos, sort_no=30, want="2027-01-17T09:00"):
    a = act_of(s, itp, sort_no)
    r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a.act_seq, "want_at": want}, session=s)
    rs.req_accept(r["req_seq"], session=s)
    return r


def test_waive_rules(db, make_worker):  # 7.3 W·SW 포기: H 불가, 약속 시각 + qi.w_wait_h 경과, 사유★, QI.WAIVE, 자체 불가 → 포기·QI-W-WAIVED
    qa = make_worker("TQP901", groups=("QAMGR",))
    insp = make_worker("TQP902", groups=("INSPECTOR",))
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0005")
        itp = make_flow_itp(s, plan)
        _accepted(s, itp, wos)  # 30: 자체 H, 공인검사원 W, 발주처 R. 희망 01-17 09:00
        w_run = run_of(s, itp, 30, "공인검사원", wos["P70"])
        h_run = run_of(s, itp, 10, "자체", wos["P50"])
        with pytest.raises(Conflict) as e:
            ps.point_waive(h_run.run_seq, "x", session=s)
        assert e.value.code == "hold_no_waive"
        with pytest.raises(Forbidden):
            ps.point_waive(w_run.run_seq, "x", actor=Actor(who=insp), session=s)
        with pytest.raises(Conflict) as e:
            ps.point_waive(w_run.run_seq, "입회 없음", at=datetime(2027, 1, 18, 8, 0), session=s)
        assert e.value.code == "wait_not_over"
        with pytest.raises(Invalid):
            ps.point_waive(w_run.run_seq, " ", actor=Actor(who=qa), session=s)
        before = nt_count(s, "QI-W-WAIVED")
        r = ps.point_waive(w_run.run_seq, "약속 시각 경과, 입회 없음", actor=Actor(who=qa, worker_seq=qa), session=s)
        assert r["status_name"] == "포기" and r["waived_by"] == qa
        from mes.modules.qi.models import QiNotice

        n = s.get(QiNotice, w_run.notice_seq)
        assert n.outcome == code("5508", "포기(기한경과)", session=s)
        assert nt_count(s, "QI-W-WAIVED") > before  # 품질책임자(시연 seed의 QAMGR)·반장


def test_exempt_rules(db):  # 7.3 면제: 외부 행만, 사유★, 발주처 서면★(첨부 + 서면을 낸 발주처 입회자), H도 면제 가능
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0006")
        from .helpers import flow_acts

        acts = flow_acts(s, a10=("이 공정 시작", "R", "H", None), a20=("이음 단위", "H", "SW", None))
        itp = make_flow_itp(s, plan, acts, tpl_cd="TT-QP6")
        h_ai = run_of(s, itp, 10, "공인검사원", wos["P50"])
        owner = make_witness(s, "T발주처서면", "발주처")
        ai_w = make_witness(s, "T공인서면", "공인검사원")
        with pytest.raises(Conflict):
            ps.point_exempt(run_of(s, itp, 20, "자체", wos["P50"]).run_seq, "x", make_attach(s, "qi_notice"), owner_witness_seq=owner, session=s)
        with pytest.raises(Invalid) as e:
            ps.point_exempt(h_ai.run_seq, "발주처 서면 면제", None, owner_witness_seq=owner, session=s)
        assert e.value.code == "need_document"
        with pytest.raises(Invalid) as e:  # 아무 첨부 하나로는 안 된다 — 서면을 낸 발주처 입회자가 있어야 한다
            ps.point_exempt(h_ai.run_seq, "발주처 서면 면제", make_attach(s, "qi_notice"), session=s)
        assert e.value.code == "need_witness"
        with pytest.raises(Invalid) as e:  # 공인검사원 자신의 서면으로는 닫지 못한다
            ps.point_exempt(h_ai.run_seq, "공인검사원 서면", make_attach(s, "qi_notice"), owner_witness_seq=ai_w, session=s)
        assert e.value.code == "bad_value"
        r = ps.point_exempt(h_ai.run_seq, "발주처 서면 면제", make_attach(s, "qi_notice"), owner_witness_seq=owner, session=s)
        assert r["status_name"] == "면제" and r["waive_attach_group_seq"] and "발주처 서면: T발주처서면" in r["waive_reason"]
        assert qi.hold_check(wos["P50"].wo_seq, session=s)["waiting"] is False  # H 면제는 막지 않는다
        with pytest.raises(Conflict):
            ps.point_exempt(h_ai.run_seq, "다시", make_attach(s, "qi_notice"), owner_witness_seq=owner, session=s)


def test_exempt_sw_partial_attendance_needs_real_attendance(db, make_worker):  # 7.3 SW: "일부 입회 — 요청번호"는 실제로 입회한 같은 활동의 다른 요청이 있을 때만 서면 없이(품질책임자)
    qa = make_worker("TQP911", groups=("QAMGR",))
    insp = make_worker("TQP912", groups=("INSPECTOR",))
    with db() as s:
        from mes.modules.qi.models import QiItpPointRun, QiNotice

        plan, wos = make_flow_plan(s, "T-QP-0016")
        from .helpers import flow_acts

        itp = make_flow_itp(s, plan, flow_acts(s, a20=("이음 단위", "H", "SW", None)), tpl_cd="TT-QP16")
        a20 = act_of(s, itp, 20)
        r1 = rs.req_create({"wo_seq": wos["P50"].wo_seq, "act_seq": a20.act_seq, "want_at": "2027-01-25T08:30"}, session=s)
        rs.req_accept(r1["req_seq"], session=s)
        # 같은 활동의 다른 작업지시(피스) 행 — 이 행은 입회하지 않은 요청의 SW 행이다
        other = QiItpPointRun(act_seq=a20.act_seq, insp_party=code("6032", "공인검사원", session=s), point_kind=code("5502", "SW", session=s),
                              wo_seq=wos["P70"].wo_seq, status=code("5505", "미도래", session=s))
        s.add(other)
        s.flush()
        n1 = s.query(QiNotice).filter(QiNotice.req_seq == r1["req_seq"]).one()
        # 근거 요청이 존재하지 않으면 서면이 필요하다
        with pytest.raises(Invalid) as e:
            ps.point_exempt(other.run_seq, "일부 입회 — QR-NONE", None, actor=Actor(who=qa, worker_seq=qa), session=s)
        assert e.value.code == "need_document"
        # 근거 요청에 입회 기록이 없으면(통지만 대기) 서면이 필요하다
        with pytest.raises(Invalid) as e:
            ps.point_exempt(other.run_seq, f"일부 입회 — {r1['req_no']}", None, actor=Actor(who=qa, worker_seq=qa), session=s)
        assert e.value.code == "need_document"
        n1.outcome, n1.outcome_at = code("5508", "입회", session=s), datetime(2027, 1, 25, 9, 0)  # 실제 입회
        s.flush()
        # 검사원은 서면 없이 닫지 못한다(품질책임자 기능 QI.WAIVE 필요)
        with pytest.raises(Invalid) as e:
            ps.point_exempt(other.run_seq, f"일부 입회 — {r1['req_no']}", None, actor=Actor(who=insp, worker_seq=insp), session=s)
        assert e.value.code == "need_document"
        r = ps.point_exempt(other.run_seq, f"일부 입회 — {r1['req_no']}", None, actor=Actor(who=qa, worker_seq=qa), session=s)
        assert r["status_name"] == "면제" and r["waive_reason"] == f"일부 입회 — {r1['req_no']}"


def test_point_sync_idempotent_and_rework_rows(db):  # 7.1 포인트 실행 행: 확정 때 만들고, 다시 맞춰도 더하지 않는다. 재작업지시 행은 보수 활동만
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QP-0007")
        itp = make_flow_itp(s, plan)
        assert ps.point_sync(itp.itp_seq, session=s)["created"] == 0
        rw = make_rework_wo(s, plan, wos["P50"], "TWQP0007R1")
        r = ps.point_sync(itp.itp_seq, session=s)
        assert r["created"] == 1
        rows = ps.point_add_rework(plan.plan_seq, rw.wo_seq, session=s)
        assert len(rows) == 1 and rows[0]["block_wo_seq"] == rw.wo_seq and rows[0]["status_name"] == "미도래"
        assert [p["sort_no"] for p in qi.insp_points(rw.wo_seq, session=s)] == [40]
