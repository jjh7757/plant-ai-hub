"""`AL-RULE-CHECK`의 일일 묶음 (그룹웨어 02 7.12절 "일일(`NT.DAILY`) · 막음이면 즉시", 9.4절 `@nt_extractor`).

점검 항목이 생긴 날에는 처리가 `_notify`로 바로 알렸다(막음이면 즉시, `AL.DAILY`·조직 변동 안). 이 처리는 `NT.DAILY`가 부를 때
**전날 이전에 열려서 아직 열려 있는** 결재선 규칙·직책 서열·직인 관리 담당 점검 항목을 결재관리자에게 다시 모아 알린다
(설계서가 일일 묶음의 대상을 따로 적지 않아, 처리되지 않은 것을 매일 한 장씩 보이게 읽었다). 처리됨·무시로 닫으면 더는 나오지 않는다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from plant_common.db import current_session

from ...nt.services import nt_extractor
from ..models import AlCheckItem, AlLineRule
from ..nt_params import shape
from ..util import C, admin_recipients

REF_TABLES = ("al_line_rule_step", "al_duty_rank", "fm_seal_grant")


@nt_extractor("AL-RULE-CHECK")
def al_rule_check_targets(base_date: date) -> list[tuple]:
    s = current_session()
    admins = admin_recipients(s)
    if not admins:
        return []
    out = []
    q = select(AlCheckItem).where(AlCheckItem.status == C("2514", "열림", s), AlCheckItem.ref_table.in_(REF_TABLES)).order_by(AlCheckItem.check_seq)
    for it in s.scalars(q):
        if it.first_found_at.date() >= base_date:  # 오늘 생긴 것은 이미 즉시 알렸다
            continue
        p: dict = {"reason": it.summary}
        if it.ref_table == "al_line_rule_step":
            seq, _, step = it.ref_key.partition(":")
            rule = s.get(AlLineRule, int(seq)) if seq.isdigit() else None
            if rule is not None:
                p.update(form_seq=rule.form_seq, rule_cd=rule.rule_cd, step_no=int(step) if step.isdigit() else None)
        elif it.ref_table == "al_duty_rank":
            p["what"] = "직책 서열 없음"
        else:
            p["what"] = "직인 관리 담당"
        ref = int(it.ref_key) if it.ref_key.isdigit() else None
        out.append((admins, {"ref_table": it.ref_table, "ref_seq": ref}, shape(s, "AL-RULE-CHECK", p), f"open:{it.check_seq}", None, None))
    return out
