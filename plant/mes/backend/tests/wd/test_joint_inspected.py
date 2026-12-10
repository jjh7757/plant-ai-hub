"""이음 상태 전이와 검사 반영(04 7.10절, 4.2절 전이 표): `joint_set_inspected`·`joint_nde_targets`."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.wd import services as wd
from mes.modules.wd.models import WdJoint, WdJointHist, WdJointNde, WdRepair, WdWeld

from ..wo.helpers import make_plan, make_wo
from .helpers import _add_nde, insp_item_seq, make_joint, make_pass, make_wps

NOW = datetime(2027, 1, 18, 9, 0)


def welded(s, tag: str, *, wo=None, status="검사대기", ndes=(("RT", "용접뒤"),), done=True, rev=0, **kw) -> WdJoint:
    """용접이 끝난(또는 진행 중) 이음 하나."""
    w = make_wps(s, f"WPS-TJI-{tag}")
    j = make_joint(s, w.rev, w.combos[0], f"TJI-CW-{tag}", wo=wo, status=status, **kw)
    for m, st in ndes:
        _add_nde(s, j, m, st, rev=rev)
    make_pass(s, j, repair_rev=rev)
    if done:
        weld = s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.repair_rev == rev)).one()
        weld.status, weld.done_at = code("4522", "완료", session=s), NOW
        j.welded_at = NOW
    s.flush()
    return j


def insp(s, no: str, cd: str = "RT", **kw) -> dict:
    return {"insp_seq": abs(hash(no)) % 10**6, "insp_no": no, "insp_item_seq": insp_item_seq(s, cd), "insp_date": NOW.date(), **kw}


def test_refusals(db):  # 7.10 1: not_welded·void_joint·no_such_joint (결과로)
    with db() as s:
        j = welded(s, "001", done=False, status="취부")
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-1"), "합격", session=s)
        assert r == {"ok": False, "code": "not_welded", "message": r["message"]}
        k = welded(s, "002", is_void=True)
        assert wd.joint_set_inspected(k.joint_seq, insp(s, "QI-T-2"), "합격", session=s)["code"] == "void_joint"
        assert wd.joint_set_inspected(987654, insp(s, "QI-T-3"), "합격", session=s)["code"] == "no_such_joint"


@pytest.mark.parametrize("verdict,to", [("합격", "합격"), ("불합격", "불합격"), ("보류", "검사대기"), ("면제", "합격")])
def test_verdicts(db, verdict, to):  # 7.10 4, 4.2: 검사대기 → 합격/불합격, 보류는 검사대기
    with db() as s:
        j = welded(s, "010")
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-10"), verdict, session=s)
        assert r["ok"] and code_name(r["from_status"]) == "검사대기" and code_name(r["to_status"]) == to and r["repair_rev"] == 0
        assert r["joint_no"] == "TJI-CW-010" and r["to_status_name"] == to
        n = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)).one()
        assert code_name(n.req_status) == verdict and n.insp_no == "QI-T-10" and n.judged_at is not None
        assert j.last_insp_no == "QI-T-10"
        h = s.scalars(select(WdJointHist).where(WdJointHist.joint_seq == j.joint_seq)).one()
        assert code_name(h.event) == "검사반영" and h.ref_text == "QI-T-10" and h.src == "05"


def test_two_requirements_and_pwht_stage(db):  # 7.10: 요구가 남으면 검사대기, PWHT 반영 뒤 기본 시점은 PWHT뒤
    with db() as s:
        j = welded(s, "020", ndes=(("RT", "용접뒤"), ("UT", "PWHT뒤")))
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-20"), "합격", session=s)
        assert code_name(r["to_status"]) == "검사대기"
        j.pwht_done_at = NOW
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-21", "UT"), "합격", session=s)  # stage 기본: PWHT뒤
        assert code_name(r["to_status"]) == "합격"
        assert {code_name(n.stage): code_name(n.req_status) for n in s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq))} == {
            "용접뒤": "합격", "PWHT뒤": "합격"}


def test_correction_same_insp(db):  # 7.10 2: 같은 insp_seq로 반영된 행은 고친다(정정 확정)
    with db() as s:
        j = welded(s, "030")
        i = insp(s, "QI-T-30")
        wd.joint_set_inspected(j.joint_seq, i, "불합격", session=s)
        r = wd.joint_set_inspected(j.joint_seq, i, "합격", session=s)
        assert code_name(r["from_status"]) == "불합격" and code_name(r["to_status"]) == "합격"
        assert len(list(s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq)))) == 1


def test_extra_method_and_pass_back_to_wait(db):  # 7.10 2 is_extra, 4.2 합격 → (05의 다른 확정) 검사대기·불합격
    with db() as s:
        j = welded(s, "040")
        wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-40"), "합격", session=s)
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-41", "MT", stage="PWHT뒤"), "보류", session=s)
        assert code_name(r["from_status"]) == "합격" and code_name(r["to_status"]) == "검사대기"
        x = s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == j.joint_seq, WdJointNde.is_extra == True)).one()  # noqa: E712
        assert x.src_note == "추가" and x.extent_pct == Decimal("100")
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-42", "MT", stage="PWHT뒤"), "불합격", session=s)
        assert code_name(r["to_status"]) == "불합격"


def test_repair_rev_closes_repair(db):  # 7.10 5: 보수 차수면 보수 상태도 합격·불합격으로 닫는다
    with db() as s:
        plan = make_plan(s, "T-PLAN-JI5")
        wo = make_wo(s, plan, "TJI0000050", "P50")
        rw = make_wo(s, plan, "TJI0000051", "P50", step_no=None, rework_step=1, orig_wo_seq=wo.wo_seq, work_kind=code("6011", "재작업", session=s))
        j = welded(s, "050", wo=wo, ndes=(("RT", "용접뒤"),), status="검사대기", repair_rev=1, rev=1)
        rep = WdRepair(joint_seq=j.joint_seq, repair_rev=1, ncr_no="NCR-T-50", rework_wo_seq=rw.wo_seq, repair_wps_rev_seq=j.wps_rev_seq,
                       repair_combo_seq=j.combo_seq, status=code("4510", "용접완료", session=s), opened_at=NOW)
        s.add(rep)
        s.flush()
        j.repair_seq = rep.repair_seq
        s.scalars(select(WdWeld).where(WdWeld.joint_seq == j.joint_seq, WdWeld.repair_rev == 1)).one().repair_seq = rep.repair_seq
        r = wd.joint_set_inspected(j.joint_seq, insp(s, "QI-T-50"), "합격", session=s)
        assert r["repair_rev"] == 1 and code_name(r["to_status"]) == "합격"
        assert code_name(rep.status) == "합격" and rep.closed_at is not None and j.repair_seq is None


def test_nde_targets(db):  # 9.3 joint_nde_targets: 대기·보류이고 그 차수 용접이 완료된 것, 방법·시점·품목·검사 작업지시
    with db() as s:
        plan = make_plan(s, "T-PLAN-JI6")
        wo = make_wo(s, plan, "TJI0000060", "P50")
        p70 = make_wo(s, plan, "TJI0000061", "P70")
        a = welded(s, "060", wo=wo, ndes=(("RT", "용접뒤"), ("UT", "PWHT뒤")))
        b = welded(s, "061", wo=wo, done=False, status="취부")
        c = welded(s, "062", wo=wo)
        wd.joint_set_inspected(c.joint_seq, insp(s, "QI-T-62"), "합격", session=s)
        rows = wd.joint_nde_targets(wo.wo_seq, session=s)
        assert [(r["joint_no"], r["insp_item_cd"], r["stage_name"]) for r in rows] == [("TJI-CW-060", "RT", "용접뒤"), ("TJI-CW-060", "UT", "PWHT뒤")]
        assert rows[0]["req_status_name"] == "대기" and rows[0]["pwht_done"] is False and rows[0]["welded_at"] == NOW
        assert [r["insp_item_cd"] for r in wd.joint_nde_targets(wo.wo_seq, insp_item_seq(s, "UT"), session=s)] == ["UT"]
        assert [r["stage_name"] for r in wd.joint_nde_targets(wo.wo_seq, None, "용접뒤", session=s)] == ["용접뒤"]
        assert len(wd.joint_nde_targets(p70.wo_seq, session=s)) == 2  # 검사 작업지시: 같은 생산계획의 용접 작업지시 이음
        assert len(wd.joint_nde_targets(None, item_seq=a.item_seq, session=s)) == 2
        assert b.joint_seq not in {r["joint_seq"] for r in rows}
