"""05 7.14절 `NC.WATCH`(04 보수 상태 → 보수중·재검사대기·재검사 요청), 재검사 판정(검사 확정이 부르는 `ncr_on_inspected`), 발견 검사 정정(`ncr_on_insp_corrected`),
7.18절 `QI.DAILY` 단계 60·일일 알림 추출, 9.4절 `open_ncr`, 7.15절 IF-MES-07 송신(가짜 ERP `ncrs`). 이 파일은 04 보수 상태를 행으로 바꿔 흉내 낸다
(진짜 04 보수 처리는 `test_demo.py`)."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select


from plant_common.codes import code, code_name

from mes.modules.nc import ncr_services as ns
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcNcrHist, NcNcrTarget
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi.models import QiReq
from mes.modules.wd.models import WdJoint, WdRepair, WdWeld

from ..qi.helpers import item_seq, outbox_rows
from ..wd.helpers import make_pass
from .helpers import SYS, decide_and_consent, issued, rework, scene, step


def _linked(s, tag: str, cond: str | None = "보수 뒤 RT 영상 공인검사원 R"):
    x = scene(s, tag)
    n = issued(s, x)
    decide_and_consent(s, n, cond=cond)
    rw = rework(s, x, f"TW{tag}RW0001")
    nc.ncr_rework_linked(n.ncr_no, rw.wo_seq, session=s)
    t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)).one()
    return x, n, rw, t


def _rep(s, t, status: str):
    r = s.get(WdRepair, t.repair_seq)
    r.status = code("4510", status)
    s.flush()
    return r


def _weld_r1(s, t):
    """04 보수 용접 완료를 흉내: R1 용접 행 완료 + 이음 검사대기 + 보수 용접완료."""
    j = s.get(WdJoint, t.joint_seq)
    make_pass(s, j, repair_rev=1)
    w = s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.repair_rev == 1)).one()
    w.status = code("4522", "완료")
    j.status = code("4504", "검사대기")
    _rep(s, t, "용접완료")


def _retest(s, x, t, judge: str):
    j = s.get(WdJoint, t.joint_seq)
    b = nde.nde_batch_create({"wo_seq": x.sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"), "joints": [{"joint_seq": j.joint_seq, "repair_rev": 1}],
                              "technique": "X선", "gauge_no": x.gauge, "media_kind": "디지털(CR·DR)"}, actor=x.ra, session=s)
    seq = b["head"]["insp_seq"]
    nde.nde_shots(seq, [{"joint_seq": j.joint_seq, "media_no": "R1-1", "files": [{"name": "i.png", "data_b64": "iVBORw0KGgo="}]}], actor=x.ra, session=s)
    nde.nde_reads(seq, [{"joint_seq": j.joint_seq, "judge": judge, **({"defect_type_cd": "DT03", "ind_location": "루트"} if judge == "불합격" else {})}],
                  actor=x.ra, session=s)
    return ins.insp_confirm(seq, actor=x.ra, session=s)


def test_watch_repair_progress_to_retest_wait(db, d0118):  # 7.14 표: 보수중(처음 한 번) → 모든 대상 용접완료 → 재검사대기, IF-MES-07, NC-RETEST, 재검사 요청
    with db() as s:
        x, n, rw, t = _linked(s, "C1")
        assert ns.watch_run(session=s)["changed"] == 0
        _rep(s, t, "보수중")
        ns.watch_run(session=s)
        assert step(s, n) == ("처리중", "보수중")
        _weld_r1(s, t)
        r = ns.watch_run(session=s)
        assert step(s, n) == ("재검사대기", "재검사대기") and r["changed"] == 1
        assert outbox_rows(s, n.ncr_no)[-1]["body"]["status"] == "재검사대기"
        rq = s.scalars(select(QiReq).where(QiReq.wo_seq == x.sc.wos["P70"].wo_seq).order_by(QiReq.req_seq.desc())).first()
        assert rq is not None and n.ncr_no in rq.note and "공인검사원 R" in rq.note  # 조건부동의의 조건을 메모에


def test_watch_repair_canceled_back_to_wait(db, d0118):  # 7.14 표: 04 보수 취소 → 대상 행 비우고 재작업지시대기
    with db() as s:
        x, n, rw, t = _linked(s, "C2")
        _rep(s, t, "취소")
        ns.watch_run(session=s)
        assert step(s, n) == ("처리중", "재작업지시대기") and t.repair_seq is None and t.rework_wo_seq is None


def test_retest_pass_close_ready_then_close(db, d0118):  # 7.14 재검사 합격 → 종결대기(NC-CLOSE-READY), [종결] → 종결 IF-MES-07, open_ncr 0
    with db() as s:
        x, n, rw, t = _linked(s, "C3")
        _weld_r1(s, t)
        ns.watch_run(session=s)
        out = _retest(s, x, t, "합격")
        assert out["ncr_retest"] and out["ncr_retest"][0]["result"] == "close_ready"  # 검사 확정이 바로 알린다
        assert step(s, n) == ("재검사대기", "종결대기") and code_name(t.retest_judge) == "합격" and t.retest_insp_seq == out["insp_seq"]
        assert nc.open_ncr({"joint_seq": t.joint_seq}, session=s)[0]["ncr_no"] == n.ncr_no
        ns.ncr_close(n.ncr_seq, "처리완료", None, SYS, session=s)
        assert step(s, n) == ("종결", "종결") and str(n.closed_date) == "2027-01-18"
        assert outbox_rows(s, n.ncr_no)[-1]["body"]["status"] == "종결"
        assert nc.open_ncr({"plan_seq": x.sc.plan.plan_seq}, session=s) == []
        assert code_name(s.get(WdJoint, t.joint_seq).status) == "합격"


def test_retest_fail_back_to_decide(db, d0118):  # 7.14 재검사 불합격 → 처리중/결정대기, IF-MES-07(처리유형확정 0), 다음 차수 R2 결정
    with db() as s:
        x, n, rw, t = _linked(s, "C4")
        _weld_r1(s, t)
        ns.watch_run(session=s)
        _retest(s, x, t, "불합격")
        assert step(s, n) == ("처리중", "결정대기") and outbox_rows(s, n.ncr_no)[-1]["body"]["disp_confirmed"] == 0
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수"}, SYS, session=s)
        assert n.repair_rev == 2 and step(s, n) == ("처리중", "동의대기")  # 동의를 다시 받는다


def test_found_insp_corrected_decided_ncr_needs_qamgr(db, d0118):  # 7.14 부적합아님 — 처리유형 결정 뒤 건은 정정으로 합격이 돼도 자동으로 닫지 않고 품질책임자가 [종결(부적합아님)]
    with db() as s:
        x, n, rw, t = _linked(s, "C5")
        rep_seq = t.repair_seq
        ins.insp_correct(x.insp, "판독 재검토", actor=x.ra, session=s)
        nde.nde_reads(x.insp, [{"joint_seq": t.joint_seq, "judge": "합격"}], actor=x.ra, session=s)
        out = ins.insp_confirm(x.insp, actor=x.ra, session=s)
        assert out["ncr_review"]["result"][0]["result"] == "review"
        assert step(s, n) == ("처리중", "보수대기") and n.close_kind is None  # 닫히지 않았다
        assert any("[종결(부적합아님)]" in (h.reason or "") for h in s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq)))
        ns.ncr_close(n.ncr_seq, "부적합아님", "발견 검사 정정으로 합격", SYS, session=s)  # 품질책임자
        assert step(s, n) == ("종결", "종결") and code_name(n.close_kind) == "부적합아님"
        assert code_name(s.get(WdRepair, rep_seq).status) == "취소" and code_name(s.get(WdJoint, t.joint_seq).status) == "합격"


def test_insp_cancel_closes_draft(db, d0118):  # 정함: 취소된 발견 검사의 초안은 부적합아님으로 닫는다(초안은 ERP로 가지 않음)
    with db() as s:
        x = scene(s, "C6")
        from mes.modules.qi.common import Actor

        out = ins.insp_cancel(x.insp, "촬영 오류", actor=Actor(who=None, user_seq=1), session=s)
        assert out["ncr_closed"][0]["result"] == "closed"
        d = s.get(ns.NcNcr, x.drafts[0])
        assert step(s, d) == (None, "종결") and d.ncr_no is None


def test_open_ncr_scopes(db, d0118):  # 9.4 open_ncr: 초안 제외, 범위 키 하나, 발견한 작업지시도 센다
    with db() as s:
        x = scene(s, "C7")
        assert nc.open_ncr({"plan_seq": x.sc.plan.plan_seq}, session=s) == []  # 초안은 빼다
        n = issued(s, x)
        for sc in ({"plan_seq": x.sc.plan.plan_seq}, {"wo_seq": x.sc.wos["P70"].wo_seq}, {"wo_seq": x.sc.wos["P50"].wo_seq},
                   {"joint_seq": x.fails[0].joint_seq}, {"item_seq": x.sc.wos["P50"].item_seq}):
            r = nc.open_ncr(sc, session=s)
            assert [z["ncr_no"] for z in r] == [n.ncr_no], sc
        r = nc.open_ncr({"unit_no": n.unit_no}, session=s)[0]
        assert r["status_name"] == "발행" and r["days"] == 0 and r["wo_no"] == x.sc.wos["P50"].erp_wo_no
        with pytest.raises(nc.NcReject):
            nc.open_ncr({"plan_seq": 1, "wo_seq": 2}, session=s)


def test_daily_step_and_extractors(db, d0118):  # 7.18 QI.DAILY 5(order 60), 7.19 NC-DECIDE-DUE·NC-AGED 추출
    from mes.modules.nc.jobs import watch as wj
    from mes.modules.qi.jobs.daily import STEPS

    with db() as s:
        x = scene(s, "C8")
        n = issued(s, x)
        n.issue_date = date(2027, 1, 1)
        s.flush()
        assert 60 in STEPS
        assert [z.ncr_no for z in wj.due_ncrs(date(2027, 1, 18), s)] == [n.ncr_no]
        assert [z.ncr_no for z in wj.aged_ncrs(date(2027, 1, 18), s)] == [n.ncr_no]
        assert wj.due_ncrs(date(2027, 1, 3), s) == []  # 2일 지나야
    from mes.modules.nt.services import EXTRACTORS

    assert "NC-DECIDE-DUE" in EXTRACTORS and "NC-AGED" in EXTRACTORS


def test_send_to_erp_mock(db, d0118, erp_mock):  # 7.15·9.2: 쌓은 부적합 갈래가 가짜 ERP의 /ncrs까지 송신된다
    from mes.modules.ifm.services import dispatch_due

    sent = erp_mock()
    with db() as s:
        x = scene(s, "C9")
        n = issued(s, x)
        no = n.ncr_no
    with db() as s:
        dispatch_due(session=s) if "session" in dispatch_due.__code__.co_varnames else dispatch_due()
    paths = [str(r.url) for r in sent]
    assert any(p.endswith("/if/v1/erp/mes/ncrs") for p in paths)
    import json

    body = next(json.loads(r.content) for r in sent if str(r.url).endswith("/ncrs"))
    assert body["ncr_no"] == no and body["seq_no"] == 1 and body["status"] == "발행"
