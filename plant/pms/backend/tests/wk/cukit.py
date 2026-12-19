"""03 Over-run·Catch-Up 테스트 도우미: 지연 시연 사례(03 4.6절)의 작은 WBS와 사람들을 만든다.

`wkkit.build`의 말단 넷(A = 4.5.3 용접 · B = 4.5.2 조립 · RT = 4.5.4 · 설계 = 4.5.1 완료)에 출하 마일스톤을 더하고 선후 관계 A → RT → 출하를 잇는다.
A는 12-21에 착수해 40%(실적 시작 2026-12-21). 05의 NCR·조달·호기 처리는 가짜(`Fx`의 `ncr_rows`·`mat_rows`·`units`)다.

| 사람 | 역할 |
|---|---|
| `pm` | 프로젝트 PM(팀 역할 PM) |
| `pmo` | 기본정보의 PMO(`pmo_user_seq`, 팀 역할 PMO) |
| `mem` | 말단 네 줄의 대표 담당자(팀원) |
| `other` | 담당이 아닌 팀원 |
| `out` | 프로젝트와 상관없는 사람 |
| `partner` | 협력업체 역할로 팀에 든 사람(담당자는 아님) |
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace

from sqlalchemy import select

from plant_common import clock

from pms.modules.pj.models import PjProject, WbTask
from pms.modules.sy.models import NtItem, NtRule
from tests.pj.pjkit import dep, mk, patch
from tests.pj.screenkit import join

from .wkkit import baseline, build, fakes

REG_AT = datetime(2027, 1, 12, 16, 20)  # 03 4.6절: 박서준이 Over-run 21일을 등록한 때
DUE = date(2027, 3, 17)  # 가짜 05가 주는 2호기 납품예정일


def items(s, rule_cd: str, user_seq: int | None = None) -> list[NtItem]:
    rid = s.scalar(select(NtRule.rule_seq).where(NtRule.rule_cd == rule_cd))
    demo_pjt = select(PjProject.pjt_seq).where(PjProject.erp_pjt_no == "HRS-260202-001")  # 시연 seed의 알림은 거른다
    q = select(NtItem).where(NtItem.rule_seq == rid, NtItem.pjt_seq.not_in(demo_pjt) | NtItem.pjt_seq.is_(None))
    if user_seq is not None:
        q = q.where(NtItem.recipient_seq == user_seq)
    return list(s.scalars(q.order_by(NtItem.item_seq)))


def fakes05(monkeypatch, fx) -> None:
    """05의 목록 처리(`list_ncr`·`list_mat`·`list_units`)를 `fx`의 값으로 가짜 끼운다."""
    fx.ncr_rows, fx.mat_rows = [], []

    def list_ncr(s, *, pjt_seq=None, pjt_seqs=None, status="open", **kw):
        return [r for r in fx.ncr_rows if r.get("pjt_seq") in (None, pjt_seq)]

    def list_mat(s, *, pjt_seq=None, pjt_seqs=None, alert="alert", **kw):
        return [r for r in fx.mat_rows if r.get("pjt_seq") in (None, pjt_seq)]

    def list_units(s, *, pjt_seq=None, pjt_seqs=None):
        return [{"unit_seq": 2, "due_date": DUE}]

    patch(monkeypatch, "mf", list_ncr=list_ncr, list_mat=list_mat, list_units=list_units)


def make_world(db, make_user, monkeypatch, tag: str = "WKCU", *, with_pmo: bool = True) -> SimpleNamespace:
    """사람·프로젝트·WBS·초기계획 BL00. `tag`는 프로젝트번호와 사용자ID 머리다(테스트마다 다르게)."""
    t = tag.lower()
    u = dict(pm=make_user(f"{t}_pm", ["PM"], name="김도윤"), mem=make_user(f"{t}_mem", ["GENERAL"], name="박서준"),
             other=make_user(f"{t}_oth", ["GENERAL"], name="오세훈"), out=make_user(f"{t}_out", ["GENERAL"], name="외부인"),
             partner=make_user(f"{t}_par", ["PARTNER"], kind="협력업체", name="협력직원"))
    u["pmo"] = make_user(f"{t}_pmo", ["PMO"], name="정민아") if with_pmo else None
    fx = fakes(monkeypatch)
    fakes05(monkeypatch, fx)
    with db() as s:
        w = build(s, f"{tag}-001", pm=u["pm"], member=u["mem"], pmo=u["pmo"], extra=(u["other"],))
        if u["pmo"]:
            join(s, w.p, u["pmo"], "PMO")
        join(s, w.p, u["partner"], "협력업체")
        ship = mk(s, w.pjt, "[2호기] 출하 ◆", w.mod, frm=date(2027, 3, 1), to=date(2027, 3, 1), ms=True, proc="출하", unit_seq=2)
        ship.disp_id, ship.wbs_no = 6, "6.3"
        dep(s, w.t3, w.t4)
        dep(s, w.t4, ship)
        w.t3.act_from, w.t3.done_rate = date(2026, 12, 21), 40  # A는 12-21 착수, 40%
        s.flush()
        baseline(s, w)
        from pms.modules.pj import services as pj

        pj.recalc_summary(s, pjt_seq=w.pjt)
        with clock.freeze(REG_AT):
            pj.recalc_forecast(s, pjt_seq=w.pjt)
        ids = dict(pjt=w.pjt, a=w.t3.task_seq, akey=w.t3.task_key, b=w.t2.task_seq, rt=w.t4.task_seq, rtkey=w.t4.task_key, ship=ship.task_seq,
                   mod=w.mod.task_seq, done=w.t1.task_seq, root=w.root.task_seq)
    return SimpleNamespace(**u, **ids, fx=fx)


def task(s, seq: int) -> WbTask:
    return s.get(WbTask, seq)
