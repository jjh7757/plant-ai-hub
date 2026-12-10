"""조직 변동 대응 `al_on_org_change` (그룹웨어 02 7.9절). 01이 IF-GW-01 수신을 커밋한 뒤 `@og_listener`로 부른다.

같은 사건을 두 번 받아도 결과가 같다: 열린 점검 항목은 하나(6.9절), 이미 취소된 부재·회수된 허용·켜진 표시는 다시 건드리지 않고,
알림은 점검 항목이나 표시를 **새로 만들었을 때만** 보낸다. `AL.DAILY`가 놓친 사건을 같은 처리로 다시 부른다(`apply_org_event`).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..fm.models import FmSeal, FmSealGrant
from ..og.services import dept_chain, dept_get, emp_get, emp_label, og_listener
from ..sy.services import env_code, system_user
from .absence import _active, _cancel, _delegate_invalid
from .checkitems import SRC_ORG, open_check
from .hooks import call_ap
from .models import AlAbsence, AlFavLine, AlFavLineItem, AlLineRule, AlLineRuleStep
from .notify import _notify
from .regs import duty_ranks, emp_rank, reg_for
from .util import C, S, admin_recipients, emp_recipient

RETIRE_TEXT = "퇴직(IF-GW-01)"


def _name(s: Session, emp_no: str) -> str:
    return emp_label(emp_no, "short", session=s)


def _change_text(s: Session, kind: str, emp_no: str, before: dict | None, after: dict | None) -> str:
    if kind == "부서이동":
        a = (dept_get((before or {}).get("dept_cd") or "", session=s) or {}).get("dept_name") or "?"
        b = (dept_get((after or {}).get("dept_cd") or "", session=s) or {}).get("dept_name") or "?"
        return f"{a} → {b}"
    return f"{kind} {clock.today().isoformat()}"


def _delegate_absences(s: Session, emp_no: str) -> list[AlAbsence]:
    return list(s.scalars(select(AlAbsence).where(AlAbsence.delegate_emp_no == emp_no, AlAbsence.status.in_(_active(s)))
                          .order_by(AlAbsence.absence_seq)))


def _flag_absence(s: Session, a: AlAbsence, check_kind: str, why: str, who: str, text: str, source: str) -> int:
    """대결자 점검: 부재의 점검 필요를 켜고 점검 항목(열린 것 하나), 새로 만들었으면 `AL-DELEGATE-INVALID`."""
    a.check_yn, a.check_reason = True, f"대결자 {why}"
    it, created = open_check(s, check_kind, "al_absence", str(a.absence_seq),
                             f"{_name(s, a.emp_no)}의 부재({a.from_date}~{a.to_date}) 대결자 {_name(s, who)}: {why}",
                             emp_no=who, change_text=text, source=source)
    if created:
        _delegate_invalid(s, a, why, len(call_ap("ap_waiting_steps_of", a.emp_no) or []),
                          dedup=f"org-delegate:{a.absence_seq}:{check_kind}:{clock.today().isoformat()}")
    return int(created)


def apply_org_event(s: Session, kind: str, emp_no: str, before: dict | None = None, after: dict | None = None, *,
                    source: str = SRC_ORG) -> dict:
    """7.9절 표 한 사건의 처리. `{checks: 새 점검 항목 수, canceled: 취소한 부재 수, revoked: 회수한 직인 허용 수}`."""
    out = {"checks": 0, "canceled": 0, "revoked": 0}
    text = _change_text(s, kind, emp_no, before, after)
    leaving = kind in ("퇴직", "휴직")
    sys_user = system_user("SYSTEM-ERP", session=s)
    # ---- 그 사람이 원 결재자인 부재(퇴직만): 예정·진행 모두 취소
    if kind == "퇴직":
        for a in list(s.scalars(select(AlAbsence).where(AlAbsence.emp_no == emp_no, AlAbsence.status.in_(_active(s))))):
            _cancel(s, a, RETIRE_TEXT, sys_user)
            out["canceled"] += 1
    # ---- 그 사람이 대결자인 부재
    for a in _delegate_absences(s, emp_no):
        if leaving:
            out["checks"] += _flag_absence(s, a, "대결자 퇴직·휴직", kind, emp_no, text, source)
        elif kind == "부서이동":
            me = emp_get(a.emp_no, session=s)
            dg = emp_get(emp_no, session=s)
            chain = {c["dept_cd"] for c in dept_chain(me["dept_cd"], session=s)} if me and me["dept_cd"] else set()
            if dg and dg["dept_cd"] not in chain:
                out["checks"] += _flag_absence(s, a, "대결자 부서이동", "부서이동", emp_no, text, source)
        elif kind == "직책변경":
            reg = reg_for(clock.today(), session=s)
            ranks = duty_ranks(s, reg["reg_seq"]) if reg else {}
            r = emp_rank(s, emp_no, ranks)
            min_duty = env_code("al.delegate_min_duty", None, session=s)
            if r is None or (min_duty and ranks.get(min_duty) is not None and r < ranks[min_duty]):
                out["checks"] += _flag_absence(s, a, "대결자 직책변경", "직책변경", emp_no, text, source)
    # ---- 결재선 규칙의 지정사원
    if kind != "직책변경":
        ck = "규칙 사원 퇴직·휴직" if leaving else "규칙 사원 부서이동"
        for st in s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.who_emp_no == emp_no).order_by(AlLineRuleStep.rule_seq,
                                                                                                         AlLineRuleStep.step_no)):
            rule = s.get(AlLineRule, st.rule_seq)
            summary = f"{rule.rule_cd} {st.step_no}단계 {st.label}: 지정 사원 {_name(s, emp_no)} {text}"
            rule.check_yn, rule.check_reason = True, summary[:200]
            it, created = open_check(s, ck, "al_line_rule_step", f"{st.rule_seq}:{st.step_no}", summary, emp_no=emp_no,
                                     change_text=text, source=source)
            if created:
                out["checks"] += 1
                _notify("AL-RULE-CHECK", admin_recipients(s), {"ref_table": "al_line_rule_step", "ref_key": it.ref_key},
                        {"rule_cd": rule.rule_cd, "step_no": st.step_no, "label": st.label, "reason": text,
                         "form_seq": rule.form_seq}, dedup_key=f"org-rule:{it.ref_key}:{kind}:{clock.today().isoformat()}", session=s)
    # ---- 즐겨찾는 결재선(퇴직·휴직): 점검 표시, 주인에게 AL-FAV-STALE, 점검 항목은 건수만
    if leaving:
        fav_ids = sorted({i.fav_seq for i in s.scalars(select(AlFavLineItem).where(AlFavLineItem.emp_no == emp_no))})
        owners: set[str] = set()
        flagged = 0
        for fs in fav_ids:
            f = s.get(AlFavLine, fs)
            if f is None or f.owner_emp_no == emp_no:
                continue
            owners.add(f.owner_emp_no)
            flagged += 1
            note = f"{_name(s, emp_no)} {kind}"
            fresh = not f.stale_yn or f.stale_note != note
            f.stale_yn, f.stale_note = True, note
            if fresh:
                _notify("AL-FAV-STALE", emp_recipient(s, f.owner_emp_no, "본인"), {"ref_table": "al_fav_line", "ref_key": str(f.fav_seq)},
                        {"fav_name": f.fav_name, "people": [emp_no], "text": note},
                        dedup_key=f"fav:{f.fav_seq}:{emp_no}:{kind}", session=s)
        if flagged:
            it, created = open_check(s, "즐겨찾기 사람 빠짐", "al_fav_line", emp_no,
                                     f"개인 결재선 {flagged}개(주인 {len(owners)}명): {_name(s, emp_no)} {kind}", emp_no=emp_no,
                                     change_text=text, source=source)
            out["checks"] += int(created)
    # ---- 직인(퇴직: 허용 회수, 퇴직·휴직: 관리 담당 점검)
    if kind == "퇴직":
        for g in s.scalars(select(FmSealGrant).where(FmSealGrant.emp_no == emp_no, FmSealGrant.revoked_at.is_(None),
                                                     FmSealGrant.grant_kind == C("2517", "사원", s))):
            g.revoked_by, g.revoked_at, g.revoke_reason = sys_user, clock.now(), RETIRE_TEXT
            out["revoked"] += 1
            seal = s.get(FmSeal, g.seal_seq)
            _notify("FM-SEAL-CHANGE", admin_recipients(s, audit=True), {"ref_table": "fm_seal_grant", "ref_key": str(g.grant_seq)},
                    {"seal": seal.seal_name if seal else g.seal_seq, "what": "사용 허용 회수", "who": emp_no, "reason": RETIRE_TEXT},
                    dedup_key=f"seal-revoke:{g.grant_seq}", session=s)
    if leaving:
        for seal in s.scalars(select(FmSeal).where(FmSeal.custodian_emp_no == emp_no)):
            summary = f"직인 관리 담당 {_name(s, emp_no)} {text}({seal.seal_name})"
            it, created = open_check(s, "규칙 부서장 없음", "fm_seal_grant", f"seal:{seal.seal_seq}", summary, emp_no=emp_no,
                                     change_text=text, source=source)
            if created:
                out["checks"] += 1
                _notify("AL-RULE-CHECK", admin_recipients(s), {"ref_table": "fm_seal_grant", "ref_key": it.ref_key},
                        {"what": "직인 관리 담당", "seal": seal.seal_name, "reason": text},
                        dedup_key=f"org-seal:{seal.seal_seq}:{kind}:{clock.today().isoformat()}", session=s)
    s.flush()
    return out


@og_listener(["퇴직", "휴직", "부서이동", "직책변경"])
def al_on_org_change(emp_no: str, before: dict | None, after: dict | None, *, session: Session | None = None) -> dict:
    """01 IF-GW-01 수신 커밋 뒤에 불린다(7.9절). 사건 종류는 `after["kind"]`. 처리 결과 건수를 돌려준다(01은 쓰지 않는다)."""
    s = S(session)
    kind = (after or {}).get("kind")
    if kind not in ("퇴직", "휴직", "부서이동", "직책변경"):
        return {"checks": 0, "canceled": 0, "revoked": 0}
    return apply_org_event(s, kind, emp_no, before, after, source=SRC_ORG)
