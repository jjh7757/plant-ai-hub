"""05 부적합(`nc`)이 다른 문서에 주는 처리 검사(9.4절). `ncr_get`은 구현했고 나머지는 서명만 있다(뒤 에이전트가 구현하며 이 시험을 바꾼다)."""

from __future__ import annotations

import inspect
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdDefectCause, MdDefectType
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcConsent, NcNcr, NcNcrHist, NcNcrTarget

from ..wo.helpers import make_plan, make_wo

NOW = datetime(2027, 1, 12, 9, 0, 0)


def _ncr(s, plan, wo, no, *, step="결정대기", status="발행", **kw) -> NcNcr:
    dt = s.scalars(select(MdDefectType).where(MdDefectType.defect_type_name == "융합불량")).one()
    v = dict(ncr_no=no, plant_seq=plan.plant_seq, status=code("6036", status, session=s) if status else None,
             detail_step=code("5515", step, session=s), issue_date=date(2027, 1, 11), drafted_by=1, drafted_at=NOW, wo_seq=wo.wo_seq,
             proc_seq=wo.proc_seq, found_via=code("5517", "검사", session=s), target_text="원주 용접부 T-J-001", content="융합불량",
             defect_type_seq=dt.defect_type_seq, qty=Decimal("1"), sec_grade=plan.sec_grade, data_origin=plan.data_origin,
             unit_no=plan.unit_no, pjt_no=plan.pjt_no)
    v.update(kw)
    n = NcNcr(**v)
    s.add(n)
    s.flush()
    return n


def test_ncr_get_full(db):  # 05 9.4 ncr_get: 머리 + 대상 + 동의 + 이력
    with db() as s:
        plan = make_plan(s, "T-NC-0001")
        wo = make_wo(s, plan, "T0NC00000001", "P50")
        rw = make_wo(s, plan, "T0NC00000002", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq)
        cause = s.scalars(select(MdDefectCause).where(MdDefectCause.defect_cause_name == "예열 부족")).one()
        n = _ncr(s, plan, wo, "NCR-T-0001", step="보수대기", status="처리중", proposed_disp=code("6035", "보수", session=s),
                 disp_kind=code("6035", "보수", session=s), defect_cause_seq=cause.defect_cause_seq, rework_wo_seq=rw.wo_seq,
                 attach_group_seq=9)
        for serl, no in ((2, "T-J-002"), (1, "T-J-001")):
            s.add(NcNcrTarget(ncr_seq=n.ncr_seq, serl=serl, target_kind=code("5516", "이음", session=s), joint_seq=serl, target_no=no,
                              qty=Decimal("1"), retest_judge=code("5514", "합격", session=s) if serl == 1 else None))
        s.add(NcConsent(ncr_seq=n.ncr_seq, kind=code("5518", "공인검사원회부", session=s), witness_seq=1, disp_kind=code("6035", "보수", session=s),
                        asked_at=NOW, ask_method=code("5507", "메일", session=s), answer=code("5519", "동의", session=s), sign_method="대리"))
        s.add(NcNcrHist(ncr_seq=n.ncr_seq, event=code("5521", "발행", session=s), src="POP", at=NOW))
        s.add(NcNcrHist(ncr_seq=n.ncr_seq, event=code("5521", "결정", session=s), src="관리화면", at=NOW))
        s.flush()

        a = nc.ncr_get(n.ncr_seq, session=s)
        assert a["ncr_no"] == "NCR-T-0001" and a["status_name"] == "처리중" and a["detail_step_name"] == "보수대기"
        assert a["disp_kind_name"] == "보수" and a["found_via_name"] == "검사" and a["defect_type_name"] == "융합불량"
        assert a["defect_cause_name"] == "예열 부족" and a["wo_no"] == "T0NC00000001" and a["rework_wo_no"] == "T0NC00000002"
        assert a["found_wo_no"] is None and a["proc_cd"] == "P50" and a["attach_group_seq"] == 9
        assert [(t["serl"], t["target_no"], t["target_kind_name"], t["retest_judge_name"]) for t in a["targets"]] == [
            (1, "T-J-001", "이음", "합격"), (2, "T-J-002", "이음", None)]
        assert [(c["kind_name"], c["answer_name"]) for c in a["consents"]] == [("공인검사원회부", "동의")]
        assert [h["event_name"] for h in a["hist"]] == ["발행", "결정"]
        b = nc.ncr_get("NCR-T-0001", session=s)  # str = 부적합번호
        assert b["ncr_seq"] == n.ncr_seq
        assert nc.ncr_get(999999, session=s) is None and nc.ncr_get("NOPE", session=s) is None and nc.ncr_get(None, session=s) is None


def test_ncr_get_draft_by_seq_only(db):  # 05 6.6: 초안은 번호가 없다 — 키로만 찾는다
    with db() as s:
        plan = make_plan(s, "T-NC-0002")
        wo = make_wo(s, plan, "T0NC00000003", "P50")
        d = _ncr(s, plan, wo, None, step="초안", status=None, issue_date=None)
        a = nc.ncr_get(d.ncr_seq, session=s)
        assert a["ncr_no"] is None and a["status"] is None and a["status_name"] is None and a["detail_step_name"] == "초안"
        assert a["targets"] == [] and a["consents"] == [] and a["hist"] == []


def test_implemented_functions_basic_rejections(db):  # 서명만 있던 처리가 구현됨(2026-12-10): 없는 것·틀린 입력의 답
    with db() as s:
        assert nc.open_ncr({"unit_no": "X"}, session=s) == []
        with pytest.raises(nc.NcReject) as e:
            nc.open_ncr({}, session=s)
        assert e.value.code == "bad_scope"
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({}, {}, "초안", session=s)
        assert e.value.code == "no_target"
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({}, {}, "임시", session=s)
        assert e.value.code == "bad_act"
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_rework_linked("NCR-2027-0031", 1, session=s)
        assert e.value.code == "not_found"
        assert nc.ncr_repair_allowed(1, session=s)["ok"] is False and nc.ncr_repair_allowed(1, session=s)["message"] == "부적합 없음"


def test_signatures_match_design():  # 05 9.4: 이름·인자 이름·순서는 설계서 글자 그대로, 끝에 `*, session=None`
    def sig(fn):
        return [(p.name, p.kind.name) for p in inspect.signature(fn).parameters.values()]

    kw = ("session", "KEYWORD_ONLY")
    assert sig(nc.open_ncr) == [("scope", "POSITIONAL_OR_KEYWORD"), kw]
    assert sig(nc.ncr_create) == [("ctx", "POSITIONAL_OR_KEYWORD"), ("data", "POSITIONAL_OR_KEYWORD"), ("act", "POSITIONAL_OR_KEYWORD"), kw]
    assert sig(nc.ncr_rework_linked) == [("ncr_no", "POSITIONAL_OR_KEYWORD"), ("wo_seq", "POSITIONAL_OR_KEYWORD"), kw]
    assert sig(nc.ncr_repair_allowed) == [("ncr_seq", "POSITIONAL_OR_KEYWORD"), kw]
    assert sig(nc.ncr_get) == [("ncr_seq", "POSITIONAL_OR_KEYWORD"), kw]


def test_nc_reject_carries_code():
    e = nc.NcReject("bad_state", "상태가 맞지 않습니다", {"04_code": "repair_open"})
    assert e.code == "bad_state" and e.detail == {"04_code": "repair_open"} and "bad_state" in str(e)
