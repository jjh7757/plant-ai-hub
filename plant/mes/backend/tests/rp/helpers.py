"""06 현황 시험 자료 도우미. 시험 공장 `TP1`에 시험 작업반 `WCRP1-A`를 만들고 번호는 `T-RP-…`·`TRP…`로 지어 시연과 겹치지 않게 한다.

- 시각은 `conftest`의 `frozen`이 2027-01-19 10:00으로 고정한다: `TODAY` = 오늘(화면을 열 때 계산), `PAST` = 어제(집계를 읽는다).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from plant_common.codes import code

from mes.modules.md.models import MdWorker
from mes.modules.nc.models import NcNcr
from mes.modules.qi.models import QiNotice, QiReq
from mes.modules.wd.models import WdJointNde

from ..md.helpers import make_crew, make_wc
from ..wd.helpers import make_joint, make_wps
from ..wo.helpers import make_plan, make_wo, set_dispatched

NOW = datetime(2027, 1, 19, 10, 0, 0)
TODAY = date(2027, 1, 19)
PAST = date(2027, 1, 18)


def setup(db, make_plant) -> SimpleNamespace:
    """TP1 + 워크센터 `WCRP1` + 작업반 `WCRP1-A`."""
    tp1 = make_plant("TP1")
    wc = make_wc(db, tp1, "WCRP1")
    crew = make_crew(db, tp1, wc, "WCRP1-A")
    return SimpleNamespace(plant=tp1, wc=wc, crew=crew)


def plan(s, tp1: int, no: str = "T-RP-PLAN-1", *, pjt: str = "T-RP-PJT", unit: str = "T-RP-U1", **kw):
    return make_plan(s, no, plant_seq=tp1, pjt_no=pjt, unit_no=unit, unit_name=f"시험호기 {unit}", **kw)


def wo(s, p, no: str, status: str = "배분", *, proc: str = "P50", step: int = 10, start: date = date(2027, 1, 19), end: date = date(2027, 1, 21),
       crew: bool = True, rework_of=None, **kw):
    """작업지시 한 건. `crew`가 참이면 시험 작업반에 배분한다. `rework_of`를 주면 그 작업지시의 재작업지시다."""
    extra = dict(kw)
    if rework_of is not None:
        extra.update(rework_step=1, orig_wo_seq=rework_of.wo_seq, ncr_no="NCR-T-RP-1",
                     work_kind=code("6011", "재작업", session=s))
        step = None
    w = make_wo(s, p, no, proc, "접수", step_no=step, **extra)
    if crew:
        set_dispatched(s, w, "WCRP1-A", start, end, status=status)
    else:
        w.status = code("2501", status, session=s)
        s.flush()
    return w


def joints(s, w, statuses: list[str], prefix: str = "T-RP-J"):
    """작업지시 `w`의 이음 여러 개(상태 이름 목록). 같은 일람표에 쌓인다."""
    ns = make_wps(s, f"WPS-{prefix}", rev_no="1")
    return [make_joint(s, ns.rev, ns.combos[0], f"{prefix}{i:02d}", wo=w, status=st) for i, st in enumerate(statuses, start=1)]


def nde(s, joint, verdict: str, *, judged: datetime | None = NOW, rev: int = 0, method: str = "RT"):
    """이음의 검사 요구 한 줄. `verdict`는 4509 이름(대기·합격·불합격·보류·면제)."""
    from ..qi.helpers import item_seq

    n = WdJointNde(joint_seq=joint.joint_seq, repair_rev=rev, insp_item_seq=item_seq(s, method), extent_pct=Decimal("100"),
                   stage=code("4508", "용접뒤", session=s), req_status=code("4509", verdict, session=s),
                   judged_at=None if verdict == "대기" else judged)
    s.add(n)
    s.flush()
    return n


def ncr(s, p, w, no: str | None, *, status: str | None = "발행", step: str = "결정대기", issue: date | None = date(2027, 1, 11), **kw) -> NcNcr:
    from mes.modules.md.models import MdDefectType

    dt = s.scalars(select(MdDefectType).where(MdDefectType.defect_type_name == "융합불량")).one()
    v = dict(ncr_no=no, plant_seq=p.plant_seq, status=code("6036", status, session=s) if status else None,
             detail_step=code("5515", step, session=s), issue_date=issue, drafted_by=1, drafted_at=NOW, wo_seq=w.wo_seq,
             proc_seq=w.proc_seq, found_via=code("5517", "검사", session=s), target_text="원주 용접부", content="융합불량",
             defect_type_seq=dt.defect_type_seq, qty=Decimal("1"), sec_grade=p.sec_grade, data_origin=p.data_origin,
             unit_no=p.unit_no, pjt_no=p.pjt_no)
    v.update(kw)
    n = NcNcr(**v)
    s.add(n)
    s.flush()
    return n


def req(s, p, w, no: str, status: str = "요청", *, at: datetime = datetime(2027, 1, 19, 8, 0, 0), notice_due: datetime | None = None) -> QiReq:
    r = QiReq(req_no=no, plant_seq=p.plant_seq, wo_seq=w.wo_seq, act_seq=0, target_kind="작업지시", want_at=at, status=code("5506", status, session=s),
              requested_by=1, requested_at=at)
    s.add(r)
    s.flush()
    if notice_due is not None:
        s.add(QiNotice(req_seq=r.req_seq, run_seq=0, insp_party=code("6032", "공인검사원", session=s), point_kind=code("5502", "H", session=s),
                       due_at=notice_due, outcome=code("5508", "대기", session=s), recorded_by=1))
        s.flush()
    return r


def worker(db, emp_no: str) -> int:
    with db() as s:
        return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp_no)).one()
