"""05 7.4절 외부 입회의 대리 기록 (5.8·5.13절): 연결 자체 기록·주체·서명본★, 확정은 자체 기록 확정 뒤, 훅 없으면 입회 기록만, 훅이 있으면 입회확인 기록과 포인트 완료."""

from __future__ import annotations

from datetime import datetime

import pytest

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Invalid

from mes.modules.qi import request_services as rs
from mes.modules.qi.models import QiItpPointRun, QiNotice

from .helpers import act_of, item_seq, make_attach, make_flow_itp, make_flow_plan, make_insp, make_witness, run_of


@pytest.fixture(autouse=True)
def _clock(app):
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    yield
    clock.set_frozen(None)


@pytest.fixture()
def no_hook(monkeypatch):
    monkeypatch.setattr(rs, "WITNESS_HOOK", {})


def _setup(s, no: str, *, self_status="확정"):
    plan, wos = make_flow_plan(s, no)
    itp = make_flow_itp(s, plan)  # 30: 자체 H, 공인검사원 W, 발주처 R (P70)
    a30 = act_of(s, itp, 30)
    r = rs.req_create({"wo_seq": wos["P70"].wo_seq, "act_seq": a30.act_seq, "want_at": "2027-01-17T08:30"}, session=s)
    rs.req_accept(r["req_seq"], session=s)
    me = make_insp(s, wos["P70"], a30, no=f"QI-T-{no[-4:]}", status=self_status, items=("RT",), req_seq=r["req_seq"])
    return plan, wos, itp, me, r


def _data(s, me, **kw):
    d = {"link_insp_seq": me.insp_seq, "insp_party": "공인검사원", "witness_seq": make_witness(s, "T입회공인", "공인검사원"), "witness_way": "입회",
         "witness_at": "2027-01-18T10:30", "attach_group_seq": make_attach(s, "qi_notice"),
         "items": []}
    d.update(kw)
    return d


def test_record_without_hook(db, no_hook):  # 7.4: 훅이 없으면 입회 기록(통지 행)만 — 입회자·입회결과·서명본·기록자, 포인트 입회확정
    with db() as s:
        plan, wos, itp, me, r = _setup(s, "T-QW-0001")
        out = rs.witness_save(_data(s, me), session=s)
        n = s.get(QiNotice, out["notice_seq"])
        assert code_name(n.outcome, session=s) == "입회" and n.outcome_at == datetime(2027, 1, 18, 10, 30) and n.attach_group_seq
        assert out["run_status_name"] == "입회확정" and out["insp_seq"] is None and out["warnings"]
        out2 = rs.witness_save(_data(s, me, confirm=True, notice_seq=out["notice_seq"]), session=s)
        assert out2["confirmed"] is False and out2["run_status_name"] == "입회확정"  # 훅 없이 확정하지 못한다


def test_record_rules(db, no_hook):  # 5.8 규칙: 연결은 자체 기록, 그 주체의 포인트, 서명본★, 확정은 자체 기록 확정 뒤
    with db() as s:
        plan, wos, itp, me, r = _setup(s, "T-QW-0002", self_status="작성")
        with pytest.raises(Invalid) as e:
            rs.witness_save(_data(s, me, attach_group_seq=None), session=s)
        assert e.value.code == "need_signed_copy"
        with pytest.raises(Invalid):
            rs.witness_save(_data(s, me, insp_party="자체"), session=s)
        with pytest.raises(Conflict) as e:
            rs.witness_save(_data(s, me, confirm=True), session=s)
        assert e.value.code == "self_not_confirmed"
        ext = make_insp(s, wos["P70"], act_of(s, itp, 30), no="QI-T-QW02X", party="공인검사원", mode="입회확인")
        with pytest.raises(Invalid) as e:
            rs.witness_save(_data(s, ext), session=s)
        assert e.value.code == "bad_link"
        a20 = act_of(s, itp, 20)  # 20: 발주처 포인트 없음
        me20 = make_insp(s, wos["P50"], a20, no="QI-T-QW02Y")
        with pytest.raises(Invalid):
            rs.witness_save(_data(s, me20, insp_party="발주처", witness_seq=make_witness(s, "T발주W", "발주처")), session=s)


def test_record_needs_request(db, no_hook):  # 정함: 요청이 없는 포인트는 409 no_request(통지 행이 요청에 매임)
    with db() as s:
        plan, wos = make_flow_plan(s, "T-QW-0003")
        itp = make_flow_itp(s, plan)
        me = make_insp(s, wos["P50"], act_of(s, itp, 20), no="QI-T-QW03")
        with pytest.raises(Conflict) as e:
            rs.witness_save(_data(s, me, witness_way="서류확인"), session=s)
        assert e.value.code == "no_request"


def test_hook_creates_and_confirms(db, monkeypatch):  # 7.4 확정: 입회확인 기록(검사 기록 에이전트 훅) → 실행 행 완료(연결 검사번호 = 자체)
    calls = []

    def hook(payload, *, session):
        calls.append(payload)
        return {"insp_seq": 424242, "insp_no": "QI-T-HOOK", "status": "확정" if payload["action"] == "confirm" else "작성"}

    monkeypatch.setattr(rs, "WITNESS_HOOK", {})
    rs.register_witness_confirm(hook)
    with db() as s:
        plan, wos, itp, me, r = _setup(s, "T-QW-0004")
        out = rs.witness_save(_data(s, me, opinion="이상 없음", confirm=True,
                                    items=[{"insp_item_seq": item_seq(s, "RT"), "item_judge": code("6034", "합격", session=s)}]), session=s)
        p = calls[-1]
        assert p["action"] == "confirm" and p["link_insp_seq"] == me.insp_seq and p["insp_party"] == code("6032", "공인검사원", session=s)
        assert p["witness_kind"] == code("6033", "W", session=s) and p["witness_way"] == code("5508", "입회", session=s) and p["opinion"] == "이상 없음"
        assert out["confirmed"] is True and out["insp_no"] == "QI-T-HOOK"
        run = s.get(QiItpPointRun, out["run_seq"])
        assert code_name(run.status, session=s) == "완료" and run.insp_seq == 424242


def test_delete_witness_record(db, no_hook):  # 5.13 삭제(작성만): 입회 기록으로 만든 통지 행은 지우고 포인트는 되돌린다
    with db() as s:
        plan, wos, itp, me, r = _setup(s, "T-QW-0005")
        out = rs.witness_save(_data(s, me, insp_party="발주처", witness_seq=make_witness(s, "T발주D", "발주처"), witness_way="서류확인"), session=s)
        run = s.get(QiItpPointRun, out["run_seq"])
        assert code_name(run.status, session=s) == "입회확정"
        rs.witness_delete(out["notice_seq"], session=s)
        assert s.get(QiNotice, out["notice_seq"]) is None and code_name(run.status, session=s) == "요청"
        with pytest.raises(Conflict):
            rs.witness_correct(rs.witness_save(_data(s, me), session=s)["notice_seq"], session=s)


def test_witness_form(db, no_hook):  # P05-08 위: 연결할 자체 기록과 항목, 외부 포인트, 입회자 후보
    with db() as s:
        plan, wos, itp, me, r = _setup(s, "T-QW-0006")
        f = rs.witness_form(wos["P70"].wo_seq, session=s)
        a = next(x for x in f["acts"] if x["sort_no"] == 30)
        assert a["self_records"][0]["insp_no"] == me.insp_no and a["self_records"][0]["items"][0]["insp_item_cd"] == "RT"
        assert {p["insp_party_name"] for p in a["points"]} == {"공인검사원", "발주처"}
        assert set(a["candidates"]) == {"공인검사원", "발주처"}
        assert run_of(s, itp, 30, "자체", wos["P70"]) is not None
