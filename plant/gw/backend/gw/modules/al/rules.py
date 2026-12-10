"""결재선 규칙 저장과 점검, [추천 시험] (그룹웨어 02 5.3절, 4.5절, 7.9절).

5.3절 규칙: ① 사용 중인 양식마다 조건 없는 사용 중 규칙이 하나 있어야 한다 ② 같은 양식에 순위와 조건이 같은 사용 중 규칙 둘은 안 된다
③ 결재 단계가 없는 규칙은 안 되고 결재·협조의 마지막 칸은 결재 ④ `지정사원`은 경고. 변경 기록은 `__change_log__`가 남긴다.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, FieldError, Invalid, NotFound

from ..fm.models import FmForm
from ..og.services import dept_get, dept_head, emp_by_duty, emp_can_join_line, emp_get, emp_label
from ..sy.services import code_list
from .checkitems import open_items
from .models import AlLineRule, AlLineRuleStep
from .regs import reg_for
from .suggest import line_suggest
from .util import C, N, S, dec, form_of, kind_name

WARN_EMP = "사람이 바뀌면 규칙을 고쳐야 합니다. 부서장·직책 방식을 먼저 쓰십시오"


def rule_problems(s: Session, rule: AlLineRule) -> list[dict]:
    """사용 중 규칙의 `지정부서장`·`지정사원`·`직책` 단계를 오늘 풀어 사람이 없으면 `[{step_no, kind, emp_no, summary}]`(7.11절 4번)."""
    out = []
    for st in s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == rule.rule_seq).order_by(AlLineRuleStep.step_no)):
        who = N(st.who_kind, s)
        if who == "지정부서장":
            dd = dept_get(st.who_dept_cd, session=s) if st.who_dept_cd else None
            if dd is None or not dd["active"]:
                out.append({"step_no": st.step_no, "kind": "규칙 부서 종료", "emp_no": None,
                            "summary": f"{rule.rule_cd} {st.step_no}단계 {st.label}: 부서 {st.who_dept_cd}이(가) 종료되었거나 없습니다."})
            elif dept_head(st.who_dept_cd, session=s) is None:
                out.append({"step_no": st.step_no, "kind": "규칙 부서장 없음", "emp_no": None,
                            "summary": f"{rule.rule_cd} {st.step_no}단계 {st.label}: {dd['dept_name']}의 부서장이 비어 있습니다."})
        elif who == "지정사원":
            ok = emp_can_join_line(st.who_emp_no, None, None, session=s) if st.who_emp_no else {"ok": False, "reason": "사원 아님"}
            if not ok["ok"]:
                out.append({"step_no": st.step_no, "kind": "규칙 사원 퇴직·휴직", "emp_no": st.who_emp_no,
                            "summary": f"{rule.rule_cd} {st.step_no}단계 {st.label}: 지정 사원을 쓸 수 없습니다({ok['reason']})."})
        elif who == "직책":
            if not emp_by_duty(None, st.who_duty_cd, session=s):
                out.append({"step_no": st.step_no, "kind": "규칙 부서장 없음", "emp_no": None,
                            "summary": f"{rule.rule_cd} {st.step_no}단계 {st.label}: 직책 {N(st.who_duty_cd, s)}인 사람이 없습니다."})
    return out


def refresh_rule_flag(s: Session, rule: AlLineRule) -> None:
    """점검 필요 표시를 지금 상태에 맞춘다: 열린 점검 항목이 있거나 지금도 풀리지 않는 단계가 있으면 켜고, 아니면 끈다."""
    items = [i for i in open_items(s, "al_line_rule_step") if i.ref_key.split(":")[0] == str(rule.rule_seq)]
    probs = rule_problems(s, rule)
    if items or probs:
        rule.check_yn = True
        rule.check_reason = ((items[0].summary if items else probs[0]["summary"]) or "")[:200]
    else:
        rule.check_yn, rule.check_reason = False, None
    s.flush()


# ---------------------------------------------------------------- 저장

_STEP_KINDS = ("결재", "협조", "수신", "열람")


def _cond_key(r: AlLineRule | dict) -> tuple:
    g = (lambda k: r[k]) if isinstance(r, dict) else (lambda k: getattr(r, k))
    return (g("cond_amount_from"), g("cond_amount_to"), g("cond_dept_cd"), bool(g("cond_dept_sub")) if g("cond_dept_cd") else False,
            g("cond_pjt"))


def _check_forms(s: Session, form_seqs: set[int]) -> None:
    """① 사용 중인 양식마다 조건 없는 사용 중 규칙이 하나 있어야 한다."""
    for fs in form_seqs:
        f = s.get(FmForm, fs)
        if f is None or not f.use_yn:
            continue
        rows = s.scalars(select(AlLineRule).where(AlLineRule.form_seq == fs, AlLineRule.use_yn == True))  # noqa: E712
        if not any(r.cond_amount_from is None and r.cond_amount_to is None and r.cond_dept_cd is None and r.cond_pjt is None
                   for r in rows):
            raise Invalid(f"{f.form_name}: 사용 중인 양식에는 조건 없는 사용 중 규칙이 하나 있어야 합니다.")


def rule_save(data: dict, *, user: Any = None, rule_seq: int | None = None, session: Session | None = None) -> dict:
    """규칙 한 건(머리 + `steps`)을 저장한다. `data`: `{form_seq | form_cd, rule_cd, rule_name, priority, cond_amount_from, cond_amount_to,
    cond_dept_cd, cond_dept_sub, cond_pjt, use_yn, remark, steps: [{line_kind, who_kind, who_dept_cd, who_duty_cd | who_duty, who_emp_no,
    up_level, label, if_missing, fixed_yn, remark}]}`. 위반은 `Invalid`. 돌려주는 값 `{rule_seq, rule_cd, warnings: [...]}`
    (`지정사원` 경고, 4번)."""
    s = S(session)
    old = s.get(AlLineRule, rule_seq) if rule_seq is not None else None
    if rule_seq is not None and old is None:
        raise NotFound("결재선 규칙이 없습니다.")
    form = form_of(s, data["form_seq"] if data.get("form_seq") is not None else (data.get("form_cd") or (old.form_seq if old else None)))
    errs: list[FieldError] = []
    if not (data.get("rule_name") or (old.rule_name if old else "")).strip():
        errs.append(FieldError("head", None, "rule_name", "규칙 이름을 넣으십시오."))
    prio = data.get("priority", old.priority if old else None)
    if prio is None:
        errs.append(FieldError("head", None, "priority", "순위를 넣으십시오."))
    def g(k, default=None):
        return data[k] if k in data else (getattr(old, k) if old else default)
    cond = {"cond_amount_from": dec(g("cond_amount_from")), "cond_amount_to": dec(g("cond_amount_to")),
            "cond_dept_cd": g("cond_dept_cd") or None, "cond_dept_sub": bool(g("cond_dept_sub", False)),
            "cond_pjt": None if g("cond_pjt") in (None, "") else int(g("cond_pjt"))}
    if cond["cond_amount_from"] is not None and cond["cond_amount_to"] is not None and cond["cond_amount_to"] <= cond["cond_amount_from"]:
        errs.append(FieldError("head", None, "cond_amount_to", "금액 미만은 금액 이상보다 커야 합니다."))
    if cond["cond_dept_cd"] and dept_get(cond["cond_dept_cd"], session=s) is None:
        errs.append(FieldError("head", None, "cond_dept_cd", "기안 부서를 찾을 수 없습니다."))
    if cond["cond_pjt"] not in (None, 0, 1):
        errs.append(FieldError("head", None, "cond_pjt", "프로젝트 문서 조건은 무관·1·0 중 하나입니다."))
    # ---- 단계
    steps_in = data.get("steps")
    if steps_in is None:
        steps_in = [_step_dict(s, x) for x in s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == old.rule_seq)
                                                       .order_by(AlLineRuleStep.step_no))] if old else []
    warns: list[str] = []
    steps: list[dict] = []
    for i, x in enumerate(steps_in):
        kn, who, miss = kind_name(x.get("line_kind"), s), kind_name(x.get("who_kind"), s), kind_name(x.get("if_missing"), s)

        def bad(field: str, msg: str) -> None:
            errs.append(FieldError("steps", i, field, msg))

        if kn not in _STEP_KINDS:
            bad("line_kind", "구분은 결재·협조·수신·열람 중 하나입니다.")
        if who not in [c["name"] for c in code_list("2507", session=s)]:
            bad("who_kind", "지정방식을 고르십시오.")
        if miss not in [c["name"] for c in code_list("2508", session=s)]:
            bad("if_missing", "찾지 못하면 처리를 고르십시오.")
        if not (x.get("label") or "").strip():
            bad("label", "표시 이름을 넣으십시오.")
        st = {"line_kind": kn, "who_kind": who, "if_missing": miss, "label": (x.get("label") or "").strip()[:30],
              "fixed_yn": bool(x.get("fixed_yn")), "remark": x.get("remark"), "who_dept_cd": None, "who_duty_cd": None,
              "who_emp_no": None, "up_level": None}
        if who == "지정부서장" or (kn == "수신" and x.get("who_dept_cd")):
            st["who_dept_cd"] = x.get("who_dept_cd")
            if not st["who_dept_cd"] or dept_get(st["who_dept_cd"], session=s) is None:
                bad("who_dept_cd", "부서를 찾을 수 없습니다.")
        if who in ("직책", "위로찾는직책"):
            v = x.get("who_duty_cd") or x.get("who_duty")
            try:
                st["who_duty_cd"] = v if (v and len(str(v)) == 7 and str(v).isdigit()) else C("2005", str(v), s)
            except LookupError:
                bad("who_duty_cd", "직책을 찾을 수 없습니다.")
        if who == "지정사원":
            st["who_emp_no"] = x.get("who_emp_no")
            if not st["who_emp_no"] or emp_get(st["who_emp_no"], session=s) is None:
                bad("who_emp_no", "사원을 찾을 수 없습니다.")
            if WARN_EMP not in warns:
                warns.append(WARN_EMP)
        if who == "상위부서장":
            st["up_level"] = int(x.get("up_level") or 0)
            if st["up_level"] < 1:
                bad("up_level", "상위 단계 수는 1 이상입니다.")
        steps.append(st)
    line_steps = [st for st in steps if st["line_kind"] in ("결재", "협조")]
    if not any(st["line_kind"] == "결재" for st in line_steps):
        errs.append(FieldError("steps", None, None, "결재 단계가 하나도 없는 규칙은 저장할 수 없습니다."))
    elif line_steps[-1]["line_kind"] != "결재":
        errs.append(FieldError("steps", None, None, "단계의 마지막 결재·협조 칸은 결재여야 합니다."))
    use = bool(g("use_yn", True))
    # ② 순위와 조건이 같은 사용 중 규칙
    if use and prio is not None:
        for o in s.scalars(_other_rules(form.form_seq, old)):
            if o.use_yn and o.priority == prio and _cond_key(o) == _cond_key(cond):
                errs.append(FieldError("head", None, "priority", f"순위와 조건이 같은 사용 중 규칙({o.rule_cd})이 이미 있습니다."))
    code_ = data.get("rule_cd") or (old.rule_cd if old else None)
    if not code_:
        nums = [int(r[1:]) for r in s.scalars(select(AlLineRule.rule_cd).where(AlLineRule.form_seq == form.form_seq))
                if r[:1] == "R" and r[1:].isdigit()]
        code_ = f"R{max(nums, default=0) + 1}"
    elif s.scalars(select(AlLineRule).where(AlLineRule.form_seq == form.form_seq, AlLineRule.rule_cd == code_,
                                            AlLineRule.rule_seq != (old.rule_seq if old else -1))).first():
        errs.append(FieldError("head", None, "rule_cd", "같은 양식에 같은 규칙 번호가 있습니다."))
    if errs:
        raise Invalid(" / ".join(e.message for e in errs), errs)
    from_form = old.form_seq if old else None
    with s.begin_nested():  # ① 위반이면 이 안의 쓰기를 모두 되돌린다(같은 트랜잭션에서 실패를 받아도 반쯤 저장되지 않게)
        if old is None:
            r = AlLineRule(rule_cd=code_, form_seq=form.form_seq, rule_name=data["rule_name"].strip(), priority=int(prio), use_yn=use,
                           check_yn=False, remark=data.get("remark"), **cond)
            s.add(r)
        else:
            r = old
            r.form_seq, r.rule_cd, r.rule_name, r.priority, r.use_yn = form.form_seq, code_, g("rule_name").strip(), int(prio), use
            r.remark = g("remark")
            for k, v in cond.items():
                setattr(r, k, v)
        s.flush()
        s.execute(delete(AlLineRuleStep).where(AlLineRuleStep.rule_seq == r.rule_seq))
        s.flush()
        for i, st in enumerate(steps, start=1):
            s.add(AlLineRuleStep(rule_seq=r.rule_seq, step_no=i, line_kind=C("2506", st["line_kind"], s), who_kind=C("2507", st["who_kind"], s),
                                 who_dept_cd=st["who_dept_cd"], who_duty_cd=st["who_duty_cd"], who_emp_no=st["who_emp_no"],
                                 up_level=st["up_level"], label=st["label"], if_missing=C("2508", st["if_missing"], s),
                                 fixed_yn=st["fixed_yn"], remark=st["remark"]))
        s.flush()
        _check_forms(s, {form.form_seq} | ({from_form} if from_form else set()))
    refresh_rule_flag(s, r)
    return {"rule_seq": r.rule_seq, "rule_cd": r.rule_cd, "warnings": warns}


def _other_rules(form_seq: int, old: AlLineRule | None):
    q = select(AlLineRule).where(AlLineRule.form_seq == form_seq)
    return q.where(AlLineRule.rule_seq != old.rule_seq) if old else q


def _step_dict(s: Session, x: AlLineRuleStep) -> dict:
    return {"step_no": x.step_no, "line_kind": N(x.line_kind, s), "who_kind": N(x.who_kind, s), "who_dept_cd": x.who_dept_cd,
            "who_duty_cd": x.who_duty_cd, "who_duty": N(x.who_duty_cd, s), "who_emp_no": x.who_emp_no, "up_level": x.up_level,
            "label": x.label, "if_missing": N(x.if_missing, s), "fixed_yn": bool(x.fixed_yn), "remark": x.remark}


def rule_delete(rule_seq: int, *, user: Any = None, session: Session | None = None) -> None:
    """규칙 삭제. 사용 중인 양식의 마지막 조건 없는 규칙은 지울 수 없다(① 규칙이 계속 지켜지게)."""
    s = S(session)
    r = s.get(AlLineRule, rule_seq)
    if r is None:
        raise NotFound("결재선 규칙이 없습니다.")
    form_seq = r.form_seq
    try:
        with s.begin_nested():  # 마지막 조건 없는 규칙이면 지운 것을 되돌린다
            s.execute(delete(AlLineRuleStep).where(AlLineRuleStep.rule_seq == rule_seq))
            s.delete(r)
            s.flush()
            _check_forms(s, {form_seq})
    except Invalid as e:
        raise Conflict(str(e)) from None


def rule_copy(rule_seq: int, *, rule_cd: str | None = None, session: Session | None = None) -> dict:
    """[규칙 복사]. 같은 순위·조건 충돌(②)을 피하려고 사용 안 함으로 만든다."""
    s = S(session)
    src = s.get(AlLineRule, rule_seq)
    if src is None:
        raise NotFound("결재선 규칙이 없습니다.")
    data = {"form_seq": src.form_seq, "rule_cd": rule_cd, "rule_name": f"{src.rule_name} (복사)", "priority": src.priority,
            "cond_amount_from": src.cond_amount_from, "cond_amount_to": src.cond_amount_to, "cond_dept_cd": src.cond_dept_cd,
            "cond_dept_sub": src.cond_dept_sub, "cond_pjt": src.cond_pjt, "use_yn": False, "remark": src.remark,
            "steps": [_step_dict(s, x) for x in s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == rule_seq)
                                                          .order_by(AlLineRuleStep.step_no))]}
    return rule_save(data, session=s)


# ---------------------------------------------------------------- 읽기·시험

def _cond_summary(s: Session, r: AlLineRule) -> str:
    parts = []
    if r.cond_amount_from is not None or r.cond_amount_to is not None:
        parts.append(f"금액 {r.cond_amount_from or 0} 이상" + (f" {r.cond_amount_to} 미만" if r.cond_amount_to is not None else ""))
    if r.cond_dept_cd:
        parts.append(f"기안 부서 {r.cond_dept_cd}" + ("(아래 포함)" if r.cond_dept_sub else ""))
    if r.cond_pjt is not None:
        parts.append("프로젝트 문서" if r.cond_pjt else "프로젝트 아닌 것")
    return ", ".join(parts) or "없음"


def rule_list(*, form_seq: int | str | None = None, use: bool | None = None, check_only: bool = False,
              session: Session | None = None) -> list[dict]:
    s = S(session)
    q = select(AlLineRule).order_by(AlLineRule.form_seq, AlLineRule.priority, AlLineRule.rule_seq)
    if form_seq is not None:
        q = q.where(AlLineRule.form_seq == form_of(s, form_seq).form_seq)
    if use is not None:
        q = q.where(AlLineRule.use_yn == use)
    if check_only:
        q = q.where(AlLineRule.check_yn == True)  # noqa: E712
    names = {f.form_seq: f.form_name for f in s.scalars(select(FmForm))}
    out = []
    for r in s.scalars(q):
        n = len(list(s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == r.rule_seq))))
        out.append({"rule_seq": r.rule_seq, "rule_cd": r.rule_cd, "form_seq": r.form_seq, "form_name": names.get(r.form_seq),
                    "rule_name": r.rule_name, "priority": r.priority, "cond_summary": _cond_summary(s, r), "step_count": n,
                    "use_yn": bool(r.use_yn), "check_yn": bool(r.check_yn), "check_reason": r.check_reason})
    return out


def rule_get(rule_seq: int, *, session: Session | None = None) -> dict:
    """규칙 한 건. 단계마다 `today_who`("오늘 풀리는 사람": 기안자와 상관없는 방식만 `이름 직급(직책)`, 아니면 `기안자마다 다름`)."""
    s = S(session)
    r = s.get(AlLineRule, rule_seq)
    if r is None:
        raise NotFound("결재선 규칙이 없습니다.")
    steps = []
    for x in s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == rule_seq).order_by(AlLineRuleStep.step_no)):
        st = _step_dict(s, x)
        who = st["who_kind"]
        if who in ("기안자부서장", "상위부서장", "위로찾는직책"):
            tw = "기안자마다 다름"
        elif who == "프로젝트PM":
            tw = "프로젝트마다 다름"
        elif who == "지정부서장":
            h = dept_head(x.who_dept_cd, session=s) if x.who_dept_cd else None
            tw = emp_label(h, "full", session=s) if h else None
        elif who == "직책":
            hs = emp_by_duty(None, x.who_duty_cd, session=s)
            tw = emp_label(hs[0], "full", session=s) if len(hs) == 1 else (None if not hs else "여러 명")
        else:
            tw = emp_label(x.who_emp_no, "full", session=s) if x.who_emp_no else None
        st["today_who"] = tw
        steps.append(st)
    return {"rule_seq": r.rule_seq, "rule_cd": r.rule_cd, "form_seq": r.form_seq, "rule_name": r.rule_name, "priority": r.priority,
            "cond_amount_from": r.cond_amount_from, "cond_amount_to": r.cond_amount_to, "cond_dept_cd": r.cond_dept_cd,
            "cond_dept_sub": bool(r.cond_dept_sub), "cond_pjt": r.cond_pjt, "use_yn": bool(r.use_yn), "check_yn": bool(r.check_yn),
            "check_reason": r.check_reason, "remark": r.remark, "cond_summary": _cond_summary(s, r), "steps": steps}


def rule_try(form_seq: int | str, drafter_emp_no: str, *, draft_dept_cd: str | None = None, amount: Any = None,
             pjt_no: str | None = None, pjt_pm_emp_no: str | None = None, sec_grade: Any = None,
             on_date: date | datetime | None = None, session: Session | None = None) -> dict:
    """[추천 시험]: `line_suggest`와 같은 답(저장도 알림도 하지 않는다). `reg_name`을 더한다."""
    s = S(session)
    out = line_suggest(form_seq, drafter_emp_no, draft_dept_cd, amount, pjt_no,
                       {"pjt_pm_emp_no": pjt_pm_emp_no, "sec_grade": sec_grade}, on_date, notify=False, session=s)
    reg = reg_for(on_date, session=s)
    out["reg_name"] = reg["reg_name"] if reg else None
    return out
