"""04 게이트 일일 알림 대상 추출 처리 (설계서 7.12절·7.4절·7.3절). 01 `NT.DAILY`가 규칙의 `extractor` 이름으로 부른다.

- `gr_due_soon_targets` → `GR-03` 심사 임박: 계획일까지 남은 일수가 설정 `gr.due_soon_days` 이내가 된 처음 날 한 번. 중복 키 `gate_seq`.
- `gr_delay_targets` → `GR-04` 게이트 지연: 처음 지연이 판정되는 날과 이후 7일마다. 중복 키 `gate_seq:주차`.
- `gr_cond_targets` → `GR-05` 조건 기한 3일 전(설정 `gr.cond_notice_days`)·기한경과: 각각 처음 한 번. 중복 키 `cond_seq:D3`·`cond_seq:OVER`.
"처음"은 이전 기준일에 같은 키의 알림이 이미 있는지로 판정한다(배치가 하루 걸러도 빠뜨리지 않는다). 같은 기준일에 다시 돌리면 같은 결과가 나온다.
출력은 `[(recipients, target, params, dedup_key, importance, merge_key)]`. 관리 상태가 진행인 프로젝트만 대상이다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.codes import code
from plant_common.db.engine import current_session

from ..pj.models import PjProject
from ..sy.models import NtItem, NtRule
from ..sy.notify import nt_extractor
from ..sy.services import config
from . import gate as G
from . import qutil as q
from .models import GrCondition, GrGate


def _sent_before(s, rule_cd: str, key: str, base_date: date) -> bool:
    return s.scalars(select(NtItem.item_seq).join(NtRule, NtRule.rule_seq == NtItem.rule_seq).where(
        NtRule.rule_cd == rule_cd, NtItem.dedup_key == key, NtItem.base_date < base_date)).first() is not None


def _live_gates(s) -> list[tuple[GrGate, PjProject]]:
    going = code("2002", "진행", session=s)
    live = G.live_cds(s)
    rows = s.execute(select(GrGate, PjProject).join(PjProject, PjProject.pjt_seq == GrGate.pjt_seq).where(
        GrGate.is_void == False, GrGate.status_cd.in_(live), PjProject.mgmt_status_cd == going)  # noqa: E712
        .order_by(GrGate.gate_seq)).all()
    return [(g, p) for g, p in rows]


def _target(g: GrGate) -> dict:
    return {"pjt_seq": g.pjt_seq, "ref_table": "gr_gate", "ref_seq": g.gate_seq}


@nt_extractor("gr_due_soon_targets")
def gr_due_soon_targets(base_date: date) -> list[tuple]:
    s = current_session()
    soon = int(config("gr.due_soon_days", 7, session=s))
    out = []
    for g, p in _live_gates(s):
        plan = G.plan_to_of(s, g)
        if plan is None or not 0 <= (plan - base_date).days <= soon or _sent_before(s, "GR-03", str(g.gate_seq), base_date):
            continue
        params = {**q.pjt_params(p), "gate_label": q.gate_label(g), "plan_to": plan.isoformat(), "days_left": (plan - base_date).days, "gate_seq": g.gate_seq}
        out.append(([p.pm_user_seq, G.approver_of(s, g, p)], _target(g), params, str(g.gate_seq), None, None))
    return out


@nt_extractor("gr_delay_targets")
def gr_delay_targets(base_date: date) -> list[tuple]:
    s = current_session()
    out = []
    for g, p in _live_gates(s):
        plan = G.plan_to_of(s, g)
        if plan is None or base_date <= plan:
            continue
        days = (base_date - plan).days
        key = f"{g.gate_seq}:{(days - 1) // 7}"
        if _sent_before(s, "GR-04", key, base_date):
            continue
        params = {**q.pjt_params(p), "gate_label": q.gate_label(g), "plan_to": plan.isoformat(), "delay_days": days, "gate_seq": g.gate_seq}
        out.append(([p.pm_user_seq, G.approver_of(s, g, p)], _target(g), params, key, None, None))
    return out


@nt_extractor("gr_cond_targets")
def gr_cond_targets(base_date: date) -> list[tuple]:
    s = current_session()
    notice = int(config("gr.cond_notice_days", 3, session=s))
    going = code("2002", "진행", session=s)
    open_st = [code("4006", n, session=s) for n in ("미이행", "이행보고")]
    over_st = code("4006", "기한경과", session=s)
    rows = s.execute(select(GrCondition, GrGate, PjProject).join(GrGate, GrGate.gate_seq == GrCondition.gate_seq)
                     .join(PjProject, PjProject.pjt_seq == GrGate.pjt_seq).where(
        GrGate.is_void == False, PjProject.mgmt_status_cd == going, GrCondition.due_date.is_not(None),  # noqa: E712
        GrCondition.status_cd.in_([*open_st, over_st])).order_by(GrCondition.cond_seq)).all()
    out = []
    for c, g, p in rows:
        if c.status_cd == over_st:
            key, when = f"{c.cond_seq}:OVER", "이 지났습니다"
        elif 0 <= (c.due_date - base_date).days <= notice:
            key, when = f"{c.cond_seq}:D3", f"까지 {(c.due_date - base_date).days}일 남았습니다"
        else:
            continue
        rule_key = key
        if _sent_before(s, "GR-05", rule_key, base_date):
            continue
        params = {**q.pjt_params(p), "gate_label": q.gate_label(g), "cond_text": c.cond_text, "due_date": c.due_date.isoformat(), "when": when,
                  "gate_seq": g.gate_seq}
        out.append(([c.owner_user_seq, p.pm_user_seq], _target(g), params, key, None, None))
    return out
