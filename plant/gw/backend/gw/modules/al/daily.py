"""매일 배치 `AL.DAILY`의 일곱 가지 (그룹웨어 02 7.11절, 4.3·4.4·4.6절). 작업 등록은 `jobs/daily.py`.

① 부재 상태(예정→진행, 진행→끝남 + 03 알림 + `AL-ABSENCE-END`) ② 전결 규정 판 대체(`AL-REG-CHANGE`) ③ 부재 점검(대결자 조건의 막음 줄)
④ 규칙 점검(`지정부서장`·`지정사원`·`직책` 단계) ⑤ 직책 서열 없는 직책 ⑥ 놓친 조직 변동(`og_status_changes`) ⑦ 직인 관리 담당.
같은 날 두 번 돌려도 점검 항목은 늘지 않는다(열린 항목은 하나). 알림은 점검 항목을 새로 만들었을 때만 보낸다.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..fm.models import FmSeal
from ..og.models import OgEmp
from ..og.services import emp_can_join_line, emp_get, og_status_changes
from ..sy.services import emp_is_active, emp_is_internal
from .absence import _active, _hook, absence_check
from .checkitems import SRC_DAILY, open_check, open_items
from .hooks import call_ap
from .models import AlAbsence, AlFinalReg, AlFinalRegRow, AlLineRule
from .notify import _notify
from .org_change import _flag_absence, apply_org_event
from .regs import duty_ranks, reg_for
from .rules import refresh_rule_flag, rule_problems
from .util import C, N, admin_recipients, emp_recipient, label_of

_ABS_KIND = {"자격": ("대결자 퇴직·휴직", "자격 없음"), "직책 서열": ("대결자 직책변경", "직책 서열"),
             "최소 직책": ("대결자 직책변경", "최소 직책 미달"), "부서": ("대결자 부서이동", "부서")}


def _absence_end(s: Session, a: AlAbsence, returned: int) -> None:
    done = call_ap("ap_delegated_actions", a.absence_seq) or []
    _notify("AL-ABSENCE-END", emp_recipient(s, a.emp_no, "원결재자"), {"ref_table": "al_absence", "ref_key": str(a.absence_seq)},
            {"emp_no": a.emp_no, "from_date": a.from_date.isoformat(), "to_date": a.to_date.isoformat(),
             "delegate_emp_no": a.delegate_emp_no, "delegated_count": len(done), "returned": returned,
             "delegated_by_action": dict(Counter(x.get("action") for x in done))},
            dedup_key=f"absence-end:{a.absence_seq}", session=s)


def step_absences(s: Session, today: date) -> int:
    """① 진행 중 종료일 < 오늘 → 끝남. 예정 중 시작일 ≤ 오늘 → 진행(기간이 이미 지났으면 바로 끝남, 03에 알리지 않는다)."""
    n = 0
    for a in list(s.scalars(select(AlAbsence).where(AlAbsence.status == C("2510", "진행", s), AlAbsence.to_date < today)
                            .order_by(AlAbsence.absence_seq))):
        a.status, a.ended_at = C("2510", "끝남", s), clock.now()
        s.flush()
        r = _hook(s, a, "끝남")
        _absence_end(s, a, int(r.get("moved", 0)))
        n += 1
    for a in list(s.scalars(select(AlAbsence).where(AlAbsence.status == C("2510", "예정", s), AlAbsence.from_date <= today)
                            .order_by(AlAbsence.absence_seq))):
        a.started_at = clock.now()
        if a.to_date < today:  # 배치가 며칠 못 돈 사이에 기간이 끝났다
            a.status, a.ended_at = C("2510", "끝남", s), clock.now()
            s.flush()
            _absence_end(s, a, 0)
        else:
            a.status = C("2510", "진행", s)
            s.flush()
            _hook(s, a, "시작")
        n += 1
    return n


def step_regs(s: Session, today: date) -> int:
    """② 오늘 적용되는 판보다 앞선 확정 판을 `대체됨`(`superseded_on` = 새 판의 적용 시작일), `AL-REG-CHANGE`("오늘부터 {판} 적용")."""
    cur = reg_for(today, session=s)
    if cur is None:
        return 0
    n = 0
    for r in list(s.scalars(select(AlFinalReg).where(AlFinalReg.status == C("2512", "확정", s),
                                                     AlFinalReg.effective_from < cur["effective_from"]))):
        r.status, r.superseded_on = C("2512", "대체됨", s), cur["effective_from"]
        n += 1
    if n:
        s.flush()
        reg = s.get(AlFinalReg, cur["reg_seq"])
        rows = len(list(s.scalars(select(AlFinalRegRow).where(AlFinalRegRow.reg_seq == reg.reg_seq))))
        _notify("AL-REG-CHANGE", admin_recipients(s, audit=True), {"ref_table": "al_final_reg", "ref_key": str(reg.reg_rev)},
                {"reg_rev": reg.reg_rev, "what": "적용 시작", "text": f"오늘부터 {reg.reg_rev}판 적용",
                 "effective_from": reg.effective_from.isoformat(), "basis_doc_id": reg.basis_doc_id, "changed_rows": rows},
                dedup_key=f"reg-start:{reg.reg_rev}", session=s)
    return n


def step_absence_checks(s: Session, today: date) -> int:
    """③ 예정·진행 부재의 대결자 조건(막음 줄)을 다시 보고 어긋나면 점검 항목과 `AL-DELEGATE-INVALID`."""
    new = 0
    for a in list(s.scalars(select(AlAbsence).where(AlAbsence.status.in_(_active(s))).order_by(AlAbsence.absence_seq))):
        if not a.delegate_emp_no:
            continue
        by_admin = N(a.set_kind, s) == "결재관리자"
        ck = absence_check(a.emp_no, a.delegate_emp_no, max(a.from_date, today), a.to_date, by_admin=by_admin,
                           exclude_absence_seq=a.absence_seq, session=s)
        hit = False
        for b in ck["blocks"]:
            if b["code"] not in _ABS_KIND:
                continue
            hit = True
            kind, why = _ABS_KIND[b["code"]]
            new += _flag_absence(s, a, kind, why, a.delegate_emp_no, b["message"], SRC_DAILY)
        if not hit and a.check_yn and not a.declined_at and not open_items(s, "al_absence", str(a.absence_seq)):
            a.check_yn, a.check_reason = False, None  # 고쳐졌다
    return new


def step_rules(s: Session) -> int:
    """④ 사용 중 규칙의 단계를 오늘 풀어 사람이 없으면 점검 항목·점검 필요·`AL-RULE-CHECK`."""
    new = 0
    for r in list(s.scalars(select(AlLineRule).where(AlLineRule.use_yn == True).order_by(AlLineRule.rule_seq))):  # noqa: E712
        for p in rule_problems(s, r):
            it, created = open_check(s, p["kind"], "al_line_rule_step", f"{r.rule_seq}:{p['step_no']}", p["summary"],
                                     emp_no=p["emp_no"], source=SRC_DAILY)
            if created:
                new += 1
                _notify("AL-RULE-CHECK", admin_recipients(s), {"ref_table": "al_line_rule_step", "ref_key": it.ref_key},
                        {"rule_cd": r.rule_cd, "step_no": p["step_no"], "reason": p["summary"], "form_seq": r.form_seq},
                        dedup_key=f"daily-rule:{it.ref_key}:{p['kind']}:{clock.today().isoformat()}", session=s)
        refresh_rule_flag(s, r)
    return new


def step_duty_ranks(s: Session, today: date) -> int:
    """⑤ 재직 사원이 쓰는 직책 중 오늘 판의 서열 표에 없는 것."""
    reg = reg_for(today, session=s)
    if reg is None:
        return 0
    ranks = duty_ranks(s, reg["reg_seq"])
    used: dict[str, int] = {}
    for e in s.scalars(select(OgEmp).where(OgEmp.duty_cd.is_not(None), OgEmp.erp_deleted == False)):  # noqa: E712
        if emp_is_active(e) and emp_is_internal(e):
            used[e.duty_cd] = used.get(e.duty_cd, 0) + 1
    new = 0
    for duty, n in sorted(used.items()):
        if duty in ranks:
            continue
        it, created = open_check(s, "규칙 부서장 없음", "al_duty_rank", duty, f"직책 {N(duty, s)}의 서열이 없습니다(사용 {n}명). 전결·대결을 할 수 없습니다.",
                                 source=SRC_DAILY)
        if created:
            new += 1
            _notify("AL-RULE-CHECK", admin_recipients(s), {"ref_table": "al_duty_rank", "ref_key": duty},
                    {"what": "직책 서열 없음", "duty": N(duty, s), "people": n},
                    dedup_key=f"daily-duty:{duty}:{clock.today().isoformat()}", session=s)
    return new


def step_missed_org(s: Session, since: datetime) -> int:
    """⑥ 01 `og_status_changes(지난 실행 시각)`을 읽어 퇴직·휴직 처리를 다시 부른다(지금도 그 상태인 사람만. 복직한 사람은 거른다)."""
    new = 0
    seen: set[tuple[str, str]] = set()
    for ch in og_status_changes(since, session=s):
        kind = ch["to_status"]
        if kind not in ("퇴직", "휴직") or (ch["emp_no"], kind) in seen:
            continue
        e = emp_get(ch["emp_no"], session=s)
        if e is None or e["work_status"] != kind:
            continue
        seen.add((ch["emp_no"], kind))
        r = apply_org_event(s, kind, ch["emp_no"], None, {"emp_no": ch["emp_no"], "kind": kind}, source=SRC_DAILY)
        new += r["checks"]
    return new


def step_seals(s: Session) -> int:
    """⑦ 직인 관리 담당이 쓸 수 없는 사람이면 점검 항목."""
    new = 0
    for seal in s.scalars(select(FmSeal).where(FmSeal.use_yn == True)):  # noqa: E712
        j = emp_can_join_line(seal.custodian_emp_no, None, None, session=s)
        if j["ok"]:
            continue
        it, created = open_check(s, "규칙 부서장 없음", "fm_seal_grant", f"seal:{seal.seal_seq}",
                                 f"직인 관리 담당 {label_of(s, seal.custodian_emp_no, 'short') or seal.custodian_emp_no}을(를) 쓸 수 없음({j['reason']})({seal.seal_name})",
                                 emp_no=seal.custodian_emp_no, source=SRC_DAILY)
        if created:
            new += 1
            _notify("AL-RULE-CHECK", admin_recipients(s), {"ref_table": "fm_seal_grant", "ref_key": it.ref_key},
                    {"what": "직인 관리 담당", "seal": seal.seal_name, "reason": j["reason"]},
                    dedup_key=f"daily-seal:{seal.seal_seq}:{clock.today().isoformat()}", session=s)
    return new


def run_daily(s: Session, *, since: datetime | None = None, today: date | None = None) -> dict:
    """한 번의 `AL.DAILY`. `{absences, regs, checks}`: 상태 바꾼 부재, 대체된 판, 새 점검 항목 수."""
    today = today or clock.today()
    since = since or (clock.now() - timedelta(days=1))
    absences = step_absences(s, today)
    regs = step_regs(s, today)
    checks = step_absence_checks(s, today)
    checks += step_rules(s)
    checks += step_duty_ranks(s, today)
    checks += step_missed_org(s, since)
    checks += step_seals(s)
    s.flush()
    return {"absences": absences, "regs": regs, "checks": checks}
