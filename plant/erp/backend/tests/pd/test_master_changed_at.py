"""IF-MES-01 목록 묶음의 changed_at: 머리와 줄 가운데 가장 늦은 값 (04 9.1절, MES 받는 쪽 차분 판정)."""

from datetime import datetime

from sqlalchemy import select, update

from erp.modules.pd.interfaces.master import routing_row
from erp.modules.pd.models import PdProc, PdRoutingStep, PdRoutingType
from erp.modules.qc.interfaces.master import proc_insp_items_row
from erp.modules.qc.models import QcProcInspItem


def _stamp(s, model, where, at):
    # 감사 칸 자동 갱신을 거치지 않도록 값을 직접 박는다
    s.execute(update(model).where(where).values(updated_at=at))
    s.expire_all()


def test_routing_changed_at_follows_latest_step(db):
    with db() as s:
        r = s.scalars(select(PdRoutingType).where(PdRoutingType.routing_cd == "CWELD")).first()
        seq = r.routing_seq
        step = s.scalars(select(PdRoutingStep).where(PdRoutingStep.routing_seq == seq)).first()
        _stamp(s, PdRoutingType, PdRoutingType.routing_seq == seq, datetime(2026, 1, 1, 9))
        _stamp(s, PdRoutingStep, PdRoutingStep.routing_seq == seq, datetime(2026, 1, 1, 9))
        _stamp(s, PdRoutingStep, (PdRoutingStep.routing_seq == seq) & (PdRoutingStep.step_no == step.step_no), datetime(2026, 3, 1, 9))  # 순서 줄만 바뀐 저장
        assert routing_row(s, s.get(PdRoutingType, seq))["changed_at"] == "2026-03-01T09:00:00"
        _stamp(s, PdRoutingType, PdRoutingType.routing_seq == seq, datetime(2026, 5, 1, 9))
        assert routing_row(s, s.get(PdRoutingType, seq))["changed_at"] == "2026-05-01T09:00:00"


def test_proc_insp_items_changed_at_is_latest_of_head_and_rows(db):
    with db() as s:
        first = s.scalars(select(QcProcInspItem)).first()
        pseq = first.proc_seq
        _stamp(s, PdProc, PdProc.proc_seq == pseq, datetime(2026, 6, 1, 9))
        _stamp(s, QcProcInspItem, QcProcInspItem.proc_seq == pseq, datetime(2026, 1, 1, 9))
        assert proc_insp_items_row(s, s.get(PdProc, pseq))["changed_at"] == "2026-06-01T09:00:00"
        _stamp(s, QcProcInspItem, (QcProcInspItem.proc_seq == pseq) & (QcProcInspItem.insp_item_seq == first.insp_item_seq) & (QcProcInspItem.insp_party == first.insp_party), datetime(2026, 7, 1, 9))
        assert proc_insp_items_row(s, s.get(PdProc, pseq))["changed_at"] == "2026-07-01T09:00:00"
