"""점검 항목 조회·닫기 (그룹웨어 02 5.8절, 4.5절). 02-08 결재선점검현황이 부른다.

규칙(5.8절): ① 개인 즐겨찾는 결재선은 주인·이름을 보이지 않고 건수만 ② [처리됨]은 대상을 다시 검사해 문제가 남아 있으면 경고하고
메모를 받은 뒤에만 닫는다 ③ [무시]는 메모 필수 ④ 처리자·일시·메모가 남고 변경 기록이 쌓인다(`__change_log__`는 이 표에 없어 처리 칸으로 남긴다).
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import log_change
from plant_common.errors import Conflict, Forbidden, Invalid, NotFound

from ..fm.models import FmSeal
from ..og.models import OgEmp
from ..og.services import emp_can_join_line, emp_label
from ..sy.services import emp_is_active, emp_is_internal, has_func
from .absence import absence_check
from .checkitems import item_view, open_items
from .daily import _ABS_KIND
from .models import AlAbsence, AlCheckItem, AlFavLineItem, AlLineRule, AlLineRuleStep
from .regs import duty_ranks, reg_for
from .rules import refresh_rule_flag, rule_problems
from .util import C, N, S, uid_of

_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳"


def _target_text(s: Session, it: AlCheckItem) -> str:
    if it.ref_table == "al_absence":
        a = s.get(AlAbsence, int(it.ref_key))
        return f"부재 설정: {emp_label(a.emp_no, 'short', session=s)} {a.from_date} ~ {a.to_date}" if a else "부재 설정(없어짐)"
    if it.ref_table == "al_line_rule_step":
        rs, st = (it.ref_key.split(":") + ["0"])[:2]
        r = s.get(AlLineRule, int(rs))
        step = s.get(AlLineRuleStep, (int(rs), int(st)))
        if r and step:
            n = int(st)
            return f"규칙: {r.rule_cd} {_CIRCLED[n - 1] if 1 <= n <= len(_CIRCLED) else n} {step.label}"
        return "규칙 단계(없어짐)"
    if it.ref_table == "al_duty_rank":
        return f"직책 서열: {N(it.ref_key, s) or it.ref_key}"
    return it.summary  # 즐겨찾기("개인 결재선 3개(주인 2명)")·직인


def check_list(*, date_from: date | None = None, date_to: date | None = None, kind: str | None = None, status: str | None = None,
               emp_no: str | None = None, session: Session | None = None) -> list[dict]:
    """점검 항목 목록(발견일시 최신 순). 조건은 모두 선택. 즐겨찾기 항목은 대상 칸에 건수만 보인다."""
    s = S(session)
    q = select(AlCheckItem).order_by(AlCheckItem.found_at.desc(), AlCheckItem.check_seq.desc())
    if date_from:
        q = q.where(AlCheckItem.found_at >= datetime.combine(date_from, time.min))
    if date_to:
        q = q.where(AlCheckItem.found_at <= datetime.combine(date_to, time.max))
    if kind:
        q = q.where(AlCheckItem.check_kind == C("2513", kind, s))
    if status:
        q = q.where(AlCheckItem.status == C("2514", status, s))
    if emp_no:
        q = q.where(AlCheckItem.emp_no == emp_no)
    out = []
    for it in s.scalars(q):
        v = item_view(s, it)
        v["emp_label"] = emp_label(it.emp_no, "short", session=s) if it.emp_no else None
        v["target_text"] = _target_text(s, it)
        out.append(v)
    return out


def check_problem(s: Session, it: AlCheckItem) -> str | None:
    """대상을 다시 검사해 아직 남은 문제(없으면 None)."""
    kind = N(it.check_kind, s)
    if it.ref_table == "al_absence":
        a = s.get(AlAbsence, int(it.ref_key))
        if a is None or N(a.status, s) not in ("예정", "진행"):
            return None
        if not a.delegate_emp_no:
            return "대결자가 비어 있습니다."
        by_admin = N(a.set_kind, s) == "결재관리자"
        ck = absence_check(a.emp_no, a.delegate_emp_no, max(a.from_date, clock.today()), a.to_date, by_admin=by_admin,
                           exclude_absence_seq=a.absence_seq, session=s)
        for b in ck["blocks"]:
            if b["code"] in _ABS_KIND and _ABS_KIND[b["code"]][0] == kind:
                return b["message"]
        return None
    if it.ref_table == "al_line_rule_step":
        rs, st = it.ref_key.split(":")
        r = s.get(AlLineRule, int(rs))
        for p in (rule_problems(s, r) if r else []):
            if p["step_no"] == int(st):
                return p["summary"]
        return None
    if it.ref_table == "al_fav_line":
        for f in s.scalars(select(AlFavLineItem).where(AlFavLineItem.emp_no == it.ref_key)):
            if not emp_can_join_line(it.ref_key, None, None, session=s)["ok"]:
                return f"즐겨찾는 결재선에 쓸 수 없는 사람({it.ref_key})이 아직 들어 있습니다."
        return None
    if it.ref_table == "al_duty_rank":
        reg = reg_for(clock.today(), session=s)
        ranks = duty_ranks(s, reg["reg_seq"]) if reg else {}
        used = any(e.duty_cd == it.ref_key and emp_is_active(e) and emp_is_internal(e)
                   for e in s.scalars(select(OgEmp).where(OgEmp.duty_cd == it.ref_key)))
        return "직책 서열이 아직 없습니다." if used and it.ref_key not in ranks else None
    if it.ref_table == "fm_seal_grant" and it.ref_key.startswith("seal:"):
        seal = s.get(FmSeal, int(it.ref_key[5:]))
        if seal and not emp_can_join_line(seal.custodian_emp_no, None, None, session=s)["ok"]:
            return "직인 관리 담당을 아직 쓸 수 없습니다."
    return None


def check_close(check_seq: int, action: str, note: str | None, *, user: Any, session: Session | None = None) -> dict:
    """[처리됨]·[무시]. 기능 권한 `AL.CHECK.CLOSE`. `action`은 `처리됨` 또는 `무시`.
    `처리됨`은 대상을 다시 검사해 문제가 남아 있으면 메모 없이는 닫지 않는다(`Invalid`로 남은 문제를 알린다). `무시`는 메모 필수.
    돌려주는 값 `{check_seq, status, remaining_problem}`."""
    s = S(session)
    if not has_func(user, "AL.CHECK.CLOSE", session=s):
        raise Forbidden("점검 항목을 닫을 권한이 없습니다(AL.CHECK.CLOSE).")
    it = s.get(AlCheckItem, check_seq)
    if it is None:
        raise NotFound("점검 항목이 없습니다.")
    if N(it.status, s) != "열림":
        raise Conflict("이미 닫힌 점검 항목입니다.")
    if action not in ("처리됨", "무시"):
        raise Invalid("처리 구분은 처리됨 또는 무시입니다.")
    note = (note or "").strip()
    problem = None
    if action == "무시":
        if not note:
            raise Invalid("무시하려면 메모를 남겨야 합니다.")
    else:
        problem = check_problem(s, it)
        if problem and not note:
            raise Invalid(f"대상에 아직 문제가 남아 있습니다: {problem} 그래도 닫으려면 메모를 남기십시오.")
    it.status = C("2514", action, s)
    it.handled_by, it.handled_at, it.handle_note = uid_of(user), clock.now(), note[:300] or None
    s.flush()
    log_change("al_check_item", it.check_seq, action, {"status": ["열림", action], "note": note or None}, session=s)
    # 대상의 점검 표시를 맞춘다
    if it.ref_table == "al_line_rule_step":
        r = s.get(AlLineRule, int(it.ref_key.split(":")[0]))
        if r is not None:
            refresh_rule_flag(s, r)
    elif it.ref_table == "al_absence":
        a = s.get(AlAbsence, int(it.ref_key))
        if a is not None and not a.declined_at and not open_items(s, "al_absence", it.ref_key):
            a.check_yn, a.check_reason = False, None
    s.flush()
    return {"check_seq": it.check_seq, "status": action, "remaining_problem": problem}
