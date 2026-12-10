"""04 게이트 테스트 도우미: STAGE·작업이 있는 WBS를 직접 만들고 `gate_sync`로 게이트를 만든다."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from pms.modules.gr import services as gr
from pms.modules.gr.models import GrGate
from pms.modules.pj.models import PjProject

from ..pj.pjkit import mk, root, stage_seq_of  # noqa: F401
from .grkit import join, mkproj

D = date
# (STAGE, 주요 작업 계획완료, 게이트 작업 이름, 게이트 작업 계획완료)
PLAN = [("착수", D(2027, 1, 20), "착수 검토(GR1)", D(2027, 1, 25)), ("설계", D(2027, 2, 20), "설계 검토(GR2)", D(2027, 2, 28)),
        ("조달", D(2027, 3, 20), "조달 점검(GR3)", D(2027, 3, 31))]


def build(s, no: str = "GK-1", *, pm: int, pmo: int, members: tuple[int, ...] = (), plan=PLAN) -> PjProject:
    """프로젝트 + 팀 + STAGE 행마다 주요 작업 하나와 Key 게이트 작업 하나. `gate_sync`는 부르지 않는다."""
    p = mkproj(s, no, pm=pm, pmo=pmo, name=f"게이트 시험 {no}")
    for u in members:
        join(s, p, u, "팀원")
    r = root(s, p.pjt_seq, "시험 WBS")
    s.flush()
    for i, (stage, major_to, gate_name, gate_to) in enumerate(plan, start=1):
        st = mk(s, p.pjt_seq, None, r, typ="STAGE", stage=stage)
        st.is_leaf = False
        st.disp_id = 100 * i
        a = mk(s, p.pjt_seq, f"{stage} 주요 작업", st, frm=D(2027, 1, 4), to=major_to, flag="주요")
        a.disp_id = 100 * i + 1
        g = mk(s, p.pjt_seq, gate_name, st, frm=gate_to, to=gate_to, ms=True, flag="Key")
        g.disp_id = 100 * i + 2
    s.flush()
    return p


def gates(s, p) -> dict[str, GrGate]:
    return {g.gate_code: g for g in s.scalars(select(GrGate).where(GrGate.pjt_seq == p.pjt_seq, GrGate.is_void == False).order_by(GrGate.gate_no))}  # noqa: E712


def synced(s, p):
    gr.gate_sync(s, pjt_seq=p.pjt_seq)
    return gates(s, p)
