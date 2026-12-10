"""03 테스트 도우미: 손으로 검산할 수 있는 작은 WBS를 만들고, 04·05의 처리를 가짜로 끼운다.

기본 WBS(7.13절 견본의 모듈 행): PROJECT > 모듈 `4.5` > 말단 네 줄.

| 말단 | 기간 | 완료율 |
|---|---|---|
| 4.5.1 | 2026-11-23 ~ 2026-12-20 (28일) | 100 (실적 11-23 ~ 12-20) |
| 4.5.2 | 2027-01-04 ~ 2027-01-17 (14일) | 0 |
| 4.5.3 (A) | 2026-12-21 ~ 2027-02-15 (57일) | 0 |
| 4.5.4 | 2027-02-18 ~ 2027-02-22 (5일) | 0 |

2027-01-08 계획 진척률 = (28×100 + 14×(5÷14×100) + 57×(19÷57×100) + 0) ÷ 104 = 5,200 ÷ 104 = 50.0.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

from sqlalchemy import select

from pms.modules.pj.models import WbBaseline, WbBaselineTask, WbTask
from tests.pj.pjkit import assign, mk, patch, root
from tests.pj.screenkit import join, mkproj

from plant_common.codes import code

D = date(2027, 1, 8)
NOW = datetime(2027, 1, 8, 10, 0)


class Fx:
    """04·05 가짜의 상태. 테스트가 고쳐서 상황을 만든다."""

    def __init__(self) -> None:
        self.gates: set[int] = set()
        self.deliv: dict[int, dict] = {}  # task_seq → deliv_required_check 한 줄
        self.ncr: dict[str, list[str]] = {}  # task_key → 미결 NCR 번호
        self.issue_create: list[dict] = []
        self.issue_close: list[dict] = []
        self.file_put: list[dict] = []


def fakes(monkeypatch) -> Fx:
    fx = Fx()

    def gate_of_task(s, *, task_seq=None, pjt_seq=None):
        if pjt_seq is not None:
            return {"pjt_seq": pjt_seq, "gates": [{"gate_task_seq": g} for g in fx.gates]}
        return {"task_seq": task_seq, "is_gate_task": task_seq in fx.gates, "gate": None}

    def deliv_required_check(s, *, task_seqs):
        return {t: fx.deliv[t] for t in task_seqs if t in fx.deliv}

    def issue_create(s, **kw):
        fx.issue_create.append(kw)
        return {"issue_seq": 900 + len(fx.issue_create), "issue_no": len(fx.issue_create), "created": 1, "warnings": []}

    def issue_close(s, **kw):
        fx.issue_close.append(kw)
        return [{"issue_seq": 901, "result": "종료함"}]

    def file_put(s, **kw):
        fx.file_put.append(kw)
        return {"file_seq": 1}

    def task_blockers(s, *, task_keys, include_children=False):
        return {k: {"ncrs": [{"ncr_no": n} for n in fx.ncr.get(k, [])], "mats": [], "block_100": bool(fx.ncr.get(k))} for k in task_keys}

    patch(monkeypatch, "gr", gate_of_task=gate_of_task, deliv_required_check=deliv_required_check, issue_create=issue_create,
          issue_close=issue_close, file_put=file_put)
    patch(monkeypatch, "mf", task_blockers=task_blockers)
    return fx


def build(s, no: str, *, pm: int, member: int | None = None, pmo: int | None = None, extra: tuple[int, ...] = ()) -> SimpleNamespace:
    """기본 WBS를 만든다. `member`는 말단 네 줄의 담당자(대표)이고 승인자는 지정하지 않아 PM이 승인자다."""
    p = mkproj(s, no, pm=pm, status="진행중", pmo_user_seq=pmo, plan=(date(2026, 11, 23), date(2027, 2, 22)))
    r = s.scalars(select(WbTask).where(WbTask.pjt_seq == p.pjt_seq, WbTask.parent_seq.is_(None))).one()
    mod = mk(s, p.pjt_seq, "[2호기] 고압 모듈", r, typ="모듈")
    t1 = mk(s, p.pjt_seq, "고압 모듈 설계", mod, frm=date(2026, 11, 23), to=date(2026, 12, 20), rate=100, act=(date(2026, 11, 23), date(2026, 12, 20)))
    t2 = mk(s, p.pjt_seq, "고압 모듈 조립 (헤더 취부)", mod, frm=date(2027, 1, 4), to=date(2027, 1, 17))
    t3 = mk(s, p.pjt_seq, "고압 모듈 용접", mod, frm=date(2026, 12, 21), to=date(2027, 2, 15), flag="주요")
    t4 = mk(s, p.pjt_seq, "고압 모듈 비파괴검사(RT)", mod, frm=date(2027, 2, 18), to=date(2027, 2, 22))
    for i, t in enumerate((t1, t2, t3, t4), start=1):
        t.disp_id, t.wbs_no = i + 1, f"4.5.{i}"
    mod.disp_id, mod.wbs_no, r.disp_id = 1, "4.5", 0
    s.flush()
    if member:
        join(s, p, member, "팀원")
        for t in (t1, t2, t3, t4):
            assign(s, t, member)
    for u in extra:
        join(s, p, u, "팀원")
    from pms.modules.pj import services as pj

    pj.recalc_summary(s, pjt_seq=p.pjt_seq)
    return SimpleNamespace(p=p, pjt=p.pjt_seq, root=r, mod=mod, t1=t1, t2=t2, t3=t3, t4=t4)


def baseline(s, w: SimpleNamespace, bl_no: str = "BL00", kind: str = "초기계획", *, edits: dict | None = None) -> WbBaseline:
    """지금 계획을 기준선으로 저장한다. `edits` = `{task_seq: (계획시작, 계획완료)}`로 그 기준선의 일정만 다르게 둔다."""
    bl = WbBaseline(pjt_seq=w.pjt, bl_no=bl_no, bl_kind_cd=code("2008", kind, session=s), bl_name=kind, saved_by=1, saved_at=NOW)
    s.add(bl)
    s.flush()
    tasks = list(s.scalars(select(WbTask).where(WbTask.pjt_seq == w.pjt).order_by(WbTask.task_seq)))
    seqs = {t.task_seq: t for t in tasks}
    n = 0
    for t in tasks:
        frm, to = (edits or {}).get(t.task_seq, (t.plan_from, t.plan_to))
        leaf = t.task_type_cd == code("2004", "TASK", session=s)
        days = ((to - frm).days + 1) if (frm and to and not t.is_milestone) else (0 if t.is_milestone else t.plan_days)
        parent = seqs.get(t.parent_seq)
        s.add(WbBaselineTask(bl_seq=bl.bl_seq, task_key=t.task_key, parent_key=parent.task_key if parent else None, wbs_no=t.wbs_no,
                             disp_id=t.disp_id, task_name=t.task_name, task_type_cd=t.task_type_cd, is_milestone=bool(t.is_milestone),
                             is_leaf=leaf, plan_from=frm, plan_to=to, plan_days=days, weight_days=days if leaf else None))
        n += 1
    bl.task_count = n
    s.flush()
    return bl
