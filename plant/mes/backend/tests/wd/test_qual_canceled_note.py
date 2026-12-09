"""`WD-QUAL-CANCELED`(04 7.17절): 자격을 취소하면 그 용접사가 배정된 작업지시 번호(`wo_nos`)를 알림 줄에 싣는다."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code

from mes.modules.nt.models import NtItem, NtRule
from mes.modules.wd import qual_services as qs
from mes.modules.wo.models import WoAssign

from ..md.docs_util import principal
from ..wo.helpers import make_plan, make_wo, set_dispatched
from .helpers import add_wpq, make_joint, make_welder, make_wps


def _notes(s) -> list[NtItem]:
    seq = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == "WD-QUAL-CANCELED"))
    return list(s.scalars(select(NtItem).where(NtItem.rule_seq == seq)))


def test_cancel_note_lists_assigned_work_orders(db, make_worker, make_user):
    wk = make_worker("TQC-1", plant="P1")
    qa = principal(make_user("tqc_qa", groups=["QAMGR"], plant="P1"))
    make_user("tqc_eng", groups=["WELDENG"], plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-QC1")
        p = add_wpq(s, w, "GTAW", date(2026, 11, 1), wpq_no="WQ-TQC-GT")
        add_wpq(s, w, "SMAW", date(2026, 11, 1), wpq_no="WQ-TQC-SM")
        ws = make_wps(s, "WPS-TQC-GT")
        plan = make_plan(s, "T-PLAN-QC")
        wo_gt = set_dispatched(s, make_wo(s, plan, "T0000000751", "P50", "배분"), "WC150-A", start=date(2027, 2, 1), end=date(2027, 2, 2))
        wo_other = set_dispatched(s, make_wo(s, plan, "T0000000752", "P50", "배분"), "WC150-A", start=date(2027, 2, 3), end=date(2027, 2, 4))
        make_joint(s, ws.rev, ws.combos[0], "TQC-CW-001", wo=wo_gt)  # GTAW를 쓰는 이음이 있는 작업지시
        for wo in (wo_gt, wo_other):  # wo_other는 이음이 없어 GTAW 작업이 아니다
            s.add(WoAssign(wo_seq=wo.wo_seq, worker_seq=wk, role=code("2506", "용접사", session=s), is_lead=False, from_other_crew=False,
                           assign_status=code("2508", "배정", session=s), assigned_by=1, assigned_at=datetime(2027, 1, 12, 9, 0)))
        s.flush()
        with clock.freeze(datetime(2027, 1, 13, 9, 0)):
            qs.wpq_cancel([p.wpq_seq], "같은 프로세스 불합격 연속", qa, session=s)
        notes = _notes(s)
        assert notes and all("T0000000751" in n.message and "T0000000752" not in n.message for n in notes)
        assert all("T-QC1" in n.message and "GTAW" in n.message and "같은 프로세스 불합격 연속" in n.message for n in notes)


def test_cancel_note_without_assignment(db, make_worker, make_user):  # 배정이 없으면 "없음"
    wk = make_worker("TQC-2", plant="P1")
    qa = principal(make_user("tqc_qa2", groups=["QAMGR"], plant="P1"))
    make_user("tqc_eng2", groups=["WELDENG"], plant="P1")
    with db() as s:
        w = make_welder(s, wk, "T-QC2")
        p = add_wpq(s, w, "GTAW", date(2026, 11, 1), wpq_no="WQ-TQC2-GT")
        with clock.freeze(datetime(2027, 1, 13, 9, 0)):
            qs.wpq_cancel([p.wpq_seq], "사유", qa, session=s)
        assert any("없음" in n.message for n in _notes(s))
