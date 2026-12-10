"""결재선 자동 구성 `line_suggest` (그룹웨어 02 7.4절 1~10번, 3.5절).

순서 그대로: ① 입력 정리 ② 규칙 고르기 ③ 단계 풀기 ④ 찾지 못함 처리 ⑤ 여러 명 ⑥ 기안자 본인 칸 ⑦ 같은 사람 합치기 ⑧ 전결 자르기
⑨ 수신·열람 ⑩ 대결 예고. 막음·경고·안내는 `{code, message, target}` 목록이다(`target`은 `{rule_step_no}`나 `{emp_no}`).
`notify=False`면 `AL-RULE-CHECK`를 보내지 않는다([추천 시험]은 저장도 알림도 하지 않는다, 5.3절).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Invalid

from ..og.services import dept_chain, dept_get, dept_head, emp_by_duty, emp_can_join_line, emp_get, emp_label
from .absence import delegate_of
from .models import AlLineRule, AlLineRuleStep
from .notify import _notify
from .regs import band_label, duty_ranks, emp_rank, pick_row, reg_for
from .util import N, S, admin_recipients, day_of, dec, form_of


def _msg(code: str, message: str | None = None, **target: Any) -> dict:
    return {"code": code, "message": message or code, "target": target or None}


# ---------------------------------------------------------------- ② 규칙 고르기


def _cond_count(r: AlLineRule) -> int:
    return sum(x is not None for x in (r.cond_amount_from, r.cond_amount_to, r.cond_dept_cd, r.cond_pjt))


def pick_rule(s: Session, form_seq: int, amount: Decimal | None, dept_cd: str | None, is_pjt: bool) -> AlLineRule | None:
    """그 양식의 사용 중 규칙 중 조건(금액 구간·기안 부서(아래 포함이면 `dept_chain`)·프로젝트 문서)이 모두 맞는 것 가운데
    순위가 가장 작은 것. 순위가 같으면 조건 칸이 많은 것, 그래도 같으면 `rule_seq`가 작은 것."""
    chain = [c["dept_cd"] for c in dept_chain(dept_cd, session=s)] if dept_cd else []
    ok: list[AlLineRule] = []
    for r in s.scalars(select(AlLineRule).where(AlLineRule.form_seq == form_seq, AlLineRule.use_yn == True)):  # noqa: E712
        if r.cond_amount_from is not None and (amount is None or amount < r.cond_amount_from):
            continue
        if r.cond_amount_to is not None and (amount is None or amount >= r.cond_amount_to):
            continue
        if r.cond_dept_cd is not None:
            if not (dept_cd == r.cond_dept_cd or (r.cond_dept_sub and r.cond_dept_cd in chain)):
                continue
        if r.cond_pjt is not None and bool(r.cond_pjt) != is_pjt:
            continue
        ok.append(r)
    ok.sort(key=lambda r: (r.priority, -_cond_count(r), r.rule_seq))
    return ok[0] if ok else None


# ---------------------------------------------------------------- 본체


class _Ctx:
    """한 번의 추천 동안 쓰는 값."""

    def __init__(self, s: Session, d: date, sec_grade: Any, drafter: str, dept: str | None, pm: str | None):
        self.s, self.d, self.sec_grade, self.drafter, self.dept, self.pm = s, d, sec_grade, drafter, dept, pm
        self.chain = dept_chain(dept, session=s) if dept else []
        self._join: dict[str, dict] = {}

    def join(self, emp_no: str) -> dict:
        if emp_no not in self._join:
            self._join[emp_no] = emp_can_join_line(emp_no, self.d, self.sec_grade, session=self.s)
        return self._join[emp_no]

    def ok(self, emp_no: str | None) -> bool:
        return bool(emp_no) and self.join(emp_no)["ok"]

    def raise_up(self, start_dept_cd: str | None) -> str | None:
        """그 부서의 **위** 부서장을 차례로 찾아 처음 맞는 사람(7.4절 4번 `위로 올리기`)."""
        if not start_dept_cd:
            return None
        for c in dept_chain(start_dept_cd, session=self.s)[1:]:
            if c["head_emp_no"] and self.ok(c["head_emp_no"]):
                return c["head_emp_no"]
        return None


def _resolve(c: _Ctx, st: AlLineRuleStep, who: str, kind: str) -> dict:
    """③ 단계 풀기. `{emps, reason, step_dept}`. `emps`는 자격이 맞는 후보. 둘 이상이면 호출한 쪽이 `여러 명`으로 다룬다."""
    s = c.s
    found: list[str] = []
    step_dept: str | None = None
    reason: str | None = None
    if who == "기안자부서장":
        step_dept = c.dept
        h = dept_head(c.dept, session=s) if c.dept else None
        found = [h] if h else []
    elif who == "상위부서장":
        n = int(st.up_level or 1)
        if len(c.chain) > n:
            step_dept = c.chain[n]["dept_cd"]
            h = c.chain[n]["head_emp_no"]
            found = [h] if h else []
        else:
            step_dept = None
            reason = "상위 부서 없음"
    elif who == "지정부서장":
        step_dept = st.who_dept_cd
        h = dept_head(st.who_dept_cd, session=s) if st.who_dept_cd else None
        found = [h] if h else []
    elif who == "직책":
        found = emp_by_duty(None, st.who_duty_cd, session=s)
    elif who == "위로찾는직책":
        found = emp_by_duty(c.dept, st.who_duty_cd, up=True, session=s) if c.dept else []
    elif who == "지정사원":
        found = [st.who_emp_no] if st.who_emp_no else []
    elif who == "프로젝트PM":
        found = [c.pm] if c.pm else []
        reason = None if c.pm else "프로젝트 PM 없음"
    good: list[str] = []
    for e in found:
        j = c.join(e)
        if j["ok"]:
            good.append(e)
        else:
            reason = f"{emp_label(e, 'short', session=s)}: {j['reason']}"
    if not step_dept and good:
        step_dept = (emp_get(good[0], session=s) or {}).get("dept_cd")
    return {"emps": good, "reason": reason, "step_dept": step_dept}


def _raise_target(c: _Ctx, st: AlLineRuleStep, who: str) -> str | None:
    """`위로 올리기`가 가능한 단계(부서장 방식)에서 올라갈 사람."""
    if who == "기안자부서장":
        return c.raise_up(c.dept)
    if who == "상위부서장":
        n = int(st.up_level or 1)
        return c.raise_up(c.chain[n]["dept_cd"]) if len(c.chain) > n else None
    if who == "지정부서장":
        return c.raise_up(st.who_dept_cd)
    return None  # 직책·위로찾는직책·지정사원·프로젝트PM은 올릴 부서가 없다


def line_suggest(form_seq: int | str, drafter_emp_no: str, draft_dept_cd: str | None = None, amount: Any = None,
                 pjt_no: str | None = None, ctx: dict | None = None, on_date: date | datetime | None = None, *,
                 notify: bool = True, session: Session | None = None) -> dict:
    """결재선 자동 구성(7.4절). `ctx = {pjt_pm_emp_no, sec_grade}`. 출력의 키는 7.4절 "출력" 줄 그대로이고
    `final_auth_order`(전결 단계 칸의 순번), `form_seq`, `on_date`를 더했다. 금액 양식인데 `amount`가 없으면 전결 자르기를 하지 않고
    경고 `결재 금액 없음`(작성 화면이 금액을 넣기 전에 열릴 수 있다)."""
    s = S(session)
    d = day_of(on_date)
    ctx = ctx or {}
    form = form_of(s, form_seq)
    drafter = emp_get(drafter_emp_no, session=s)
    if drafter is None:
        raise Invalid(f"기안자를 찾을 수 없습니다: {drafter_emp_no}")
    dept = draft_dept_cd or drafter["dept_cd"]  # ① 입력 정리: 결재에 쓰는 부서는 소속 부서(01 7.7절)
    amt = dec(amount)
    is_pjt = bool(pjt_no)
    c = _Ctx(s, d, ctx.get("sec_grade"), drafter_emp_no, dept, ctx.get("pjt_pm_emp_no"))
    reg = reg_for(d, session=s)
    out: dict[str, Any] = {"form_seq": form.form_seq, "on_date": d, "rule_seq": None, "rule_cd": None,
                           "reg_rev": reg["reg_rev"] if reg else None, "reg_row_no": None, "band_label": None,
                           "edit_scope": N(form.edit_scope, s), "final_auth_order": None, "steps": [], "receivers": [],
                           "viewers": [], "skipped": [], "blocks": [], "warnings": [], "infos": []}
    blocks, warns, infos, skipped = out["blocks"], out["warnings"], out["infos"], out["skipped"]
    notices: list[dict] = []  # 살아남은 막음에만 AL-RULE-CHECK를 보낸다

    rule = pick_rule(s, form.form_seq, amt, dept, is_pjt)  # ② 규칙 고르기
    if rule is None:
        blocks.append(_msg("규칙 없음", "이 양식에 맞는 결재선 규칙이 없습니다."))
        if notify:
            _rule_check(s, "규칙 없음", {"form_seq": form.form_seq, "reason": "규칙 없음"}, f"norule:{form.form_seq}:{d.isoformat()}",
                        {"ref_table": "al_line_rule", "ref_key": str(form.form_seq)})
        return out
    out["rule_seq"], out["rule_cd"] = rule.rule_seq, rule.rule_cd
    steps = list(s.scalars(select(AlLineRuleStep).where(AlLineRuleStep.rule_seq == rule.rule_seq).order_by(AlLineRuleStep.step_no)))

    line: list[dict] = []  # 결재·협조 칸(막힌 빈 칸 포함)
    recv: list[dict] = []
    view: list[dict] = []
    for st in steps:
        kn, who, miss = N(st.line_kind, s), N(st.who_kind, s), N(st.if_missing, s)
        if kn == "기안":
            continue
        tgt = {"rule_step_no": st.step_no}
        # ⑨ 수신 + 지정부서장은 부서 그대로 둔다(부서 수신)
        if kn == "수신" and who == "지정부서장":
            dd = dept_get(st.who_dept_cd, session=s) if st.who_dept_cd else None
            if dd and dd["active"]:
                recv.append({"kind": "부서", "emp_no": None, "dept_cd": st.who_dept_cd, "label": dd["dept_name"], "rule_step_no": st.step_no})
            else:
                _missing_receiver(st, miss, warns, skipped, blocks, "종료된 부서")
            continue
        r = _resolve(c, st, who, kn)
        emps = r["emps"]
        emp: str | None = None
        cands: list[str] = []
        entry: dict | None = None
        raised = False
        if len(emps) == 1:  # ③ 한 명
            emp = emps[0]
        elif len(emps) > 1:  # ⑤ 여러 명: 후보를 돌려주고 막음. 아무나 고르지 않는다
            cands = emps
            entry = {"emp_no": None, "candidates": cands}
            if kn in ("결재", "협조"):
                blocks.append(_msg("결재자 고르기", f"{st.label}: 후보가 여럿입니다. 결재자를 고르십시오.", **tgt))
        else:  # ④ 찾지 못함 처리
            if miss == "위로 올리기":
                emp = _raise_target(c, st, who)
                raised = emp is not None
            if emp is None:
                if miss == "건너뛰기":
                    skipped.append({"rule_step_no": st.step_no, "label": st.label, "reason": "찾지 못함", "who_kind": who,
                                    **({"detail": r["reason"]} if r["reason"] else {})})  # 자격이 없어 못 찾았으면 사유를 남긴다(3번)
                    warns.append(_msg("단계 없음", f"{st.label} 없음", **tgt))
                    continue
                if miss == "기안자가 고름":
                    entry = {"emp_no": None, "candidates": []}
                    if kn in ("결재", "협조"):
                        blocks.append(_msg("결재자 고르기", f"{st.label}: 결재자를 고르십시오.", **tgt))
                else:  # 막기(위로 올리기가 실패한 경우 포함)
                    entry = {"emp_no": None, "candidates": []}
                    blocks.append(_msg("찾을 수 없음", f"{st.label}을 찾을 수 없음", **tgt, **({"detail": r["reason"]} if r["reason"] else {})))
                    notices.append({"step_no": st.step_no, "params": {"form_seq": form.form_seq, "rule_cd": rule.rule_cd,
                                                                    "step_no": st.step_no, "label": st.label, "reason": r["reason"] or "찾을 수 없음"},
                                    "dedup": f"rule-step:{rule.rule_seq}:{st.step_no}:{d.isoformat()}",
                                    "target": {"ref_table": "al_line_rule_step", "ref_key": f"{rule.rule_seq}:{st.step_no}"}})
        item = {"line_kind": kn, "emp_no": emp, "candidates": cands, "rule_step_no": st.step_no, "rule_label": st.label,
                "fixed_yn": bool(st.fixed_yn), "final_auth_yn": False, "notes": [], "step_dept": r["step_dept"], "who": who}
        if raised:
            item["notes"].append("위로 올림")
        if entry is not None and emp is None:
            item["blank"] = True
        if kn in ("결재", "협조"):
            # ⑥ 기안자 본인 칸: 위로 올리기를 한 번. 위 부서가 없으면 그 단계를 뺀다
            if emp is not None and emp == drafter_emp_no:
                new = c.raise_up(r["step_dept"] or (emp_get(emp, session=s) or {}).get("dept_cd"))
                if new is None:
                    skipped.append({"rule_step_no": st.step_no, "label": st.label, "reason": "기안자 본인", "who_kind": who})
                    infos.append(_msg("기안자 본인 칸", f"기안자 본인 칸: {emp_label(emp, 'short', session=s)} → (위 부서 없음, 칸 뺌)", **tgt))
                    continue
                infos.append(_msg("기안자 본인 칸", f"기안자 본인 칸: {emp_label(emp, 'short', session=s)} → {emp_label(new, 'short', session=s)}", **tgt))
                item["notes"].append("기안자 본인 칸")
                item["emp_no"] = new
            line.append(item)
        elif kn == "수신":
            if item["emp_no"]:
                recv.append({"kind": "사원", "emp_no": item["emp_no"], "dept_cd": None, "rule_step_no": st.step_no})
        elif kn == "열람":
            if item["emp_no"]:
                view.append({"emp_no": item["emp_no"], "rule_step_no": st.step_no})

    # ⑦ 같은 사람 합치기: 마지막 자리 하나. 그 사람의 칸 중 결재가 하나라도 있으면 결재
    last_at = {e["emp_no"]: i for i, e in enumerate(line) if e["emp_no"]}
    merged: list[dict] = []
    for i, e in enumerate(line):
        if e["emp_no"] and last_at[e["emp_no"]] != i:
            continue
        if e["emp_no"]:
            grp = [x for x in line if x["emp_no"] == e["emp_no"]]
            if len(grp) > 1:
                if any(x["line_kind"] == "결재" for x in grp):
                    e["line_kind"] = "결재"
                e["fixed_yn"] = any(x["fixed_yn"] for x in grp)
                e["notes"].append("같은 사람 합침")
                infos.append(_msg("같은 사람 합침", f"같은 사람 합침: {emp_label(e['emp_no'], 'short', session=s)}", rule_step_no=e["rule_step_no"]))
        merged.append(e)
    line = merged

    # ⑧ 전결 자르기
    cut_step_no: int | None = None
    row = None
    if reg is None:
        blocks.append(_msg("규정 없음", "적용되는 전결 규정이 없습니다."))
        notices.append({"step_no": None, "params": {"form_seq": form.form_seq, "reason": "규정 없음"}, "dedup": f"noreg:{form.form_seq}:{d.isoformat()}",
                        "target": {"ref_table": "al_final_reg", "ref_key": ""}})
    else:
        try:
            row = pick_row(s, reg["reg_seq"], form, amt)
            row_known = True
        except Invalid:
            row, row_known = None, False
            warns.append(_msg("결재 금액 없음", "결재 금액이 없어 전결 구간을 정하지 못했습니다."))
        if row is None and row_known:
            blocks.append(_msg("규정 없음", "전결 규정에 이 양식(금액)의 행이 없습니다."))
        if row is not None:
            out["reg_row_no"], out["band_label"] = row.row_no, band_label(s, row)
            ranks = duty_ranks(s, reg["reg_seq"])
            min_rank = ranks.get(row.min_duty_cd)
            no_final = N(row.min_duty_cd, s) == "대표"
            first = None
            if min_rank is not None:
                for i, e in enumerate(line):
                    if e["line_kind"] == "결재" and e["emp_no"] and (emp_rank(s, e["emp_no"], ranks) or -1) >= min_rank:
                        first = i
                        break
            blank_left = any(e["line_kind"] == "결재" and not e["emp_no"] for e in line)  # 고를 칸이 남았으면 아직 모른다
            if first is None and blank_left:
                pass  # 막음(결재자 고르기·찾을 수 없음)이 이미 있다. 사람이 정해지면 line_validate 7번이 본다
            elif first is None:
                blocks.append(_msg("전결권자 없음", "이 금액 구간을 끝낼 수 있는 결재자(전결 최소 직책 이상)가 결재선에 없습니다."))
                notices.append({"step_no": None, "params": {"form_seq": form.form_seq, "rule_cd": rule.rule_cd, "reason": "전결권자 없음"},
                                "dedup": f"nofinal:{form.form_seq}:{reg['reg_rev']}:{row.row_no}:{d.isoformat()}",
                                "target": {"ref_table": "al_final_reg", "ref_key": f"{reg['reg_rev']}:{row.row_no}"}})
            else:
                cut_step_no = line[first]["rule_step_no"]
                for e in line[first + 1:]:
                    skipped.append({"rule_step_no": e["rule_step_no"], "label": e["rule_label"], "reason": "전결 구간", "who_kind": e["who"]})
                    infos.append(_msg("전결 구간이라 생략", f"전결 구간이라 생략: {e['rule_label']}", rule_step_no=e["rule_step_no"]))
                line = line[:first + 1]
                line[first]["final_auth_yn"] = not no_final
    if cut_step_no is not None:  # 잘린 뒤 칸의 막음·경고는 필요 없다
        step_kind = {st.step_no: N(st.line_kind, s) for st in steps}

        def alive(m: dict) -> bool:  # 전결 자르기는 결재·협조 칸만 자른다(수신·열람 단계의 경고는 남긴다)
            t = (m.get("target") or {}).get("rule_step_no")
            return t is None or step_kind.get(t) in ("수신", "열람") or t <= cut_step_no
        blocks[:] = [m for m in blocks if alive(m)]
        warns[:] = [m for m in warns if alive(m)]
        notices = [n for n in notices if n["step_no"] is None or n["step_no"] <= cut_step_no]
    if notify:
        for n in notices:
            _rule_check(s, "막음", n["params"], n["dedup"], n["target"])

    # ⑩ 대결 예고 + 출력
    for i, e in enumerate(line, start=1):
        en = e["emp_no"]
        info = emp_get(en, session=s) if en else None
        dg = None
        if en:
            r = delegate_of(en, d, c.sec_grade, drafter_emp_no, session=s)
            if not r["none"]:
                dg = {"emp_no": r["delegate_emp_no"], "label": r["label"], "from": r["from_date"], "to": r["to_date"]}
                infos.append(_msg("대결 예고", f"부재 {r['from_date'].isoformat()} ~ {r['to_date'].isoformat()} → "
                                  f"{emp_label(r['delegate_emp_no'], 'short', session=s)}", emp_no=en))
        out["steps"].append({
            "order": i, "line_kind": e["line_kind"], "emp_no": en,
            "label": emp_label(en, "full", session=s) if en else e["rule_label"],
            "dept_name": info["dept_name"] if info else None, "duty_name": (info["duty"] or {}).get("name") if info else None,
            "rule_step_no": e["rule_step_no"], "fixed_yn": e["fixed_yn"], "final_auth_yn": e["final_auth_yn"],
            "candidates": [{"emp_no": x, "label": emp_label(x, "full", session=s)} for x in e["candidates"]],
            "notes": e["notes"], "delegate": dg, "rule_label": e["rule_label"]})
        if e["final_auth_yn"]:
            out["final_auth_order"] = i
    # 수신·열람: 결재선의 사람·기안자는 뺀다(7.3절), 같은 사람은 한 번만
    line_emps = {e["emp_no"] for e in line if e["emp_no"]} | {drafter_emp_no}
    seen_r: set = set()
    for x in recv:
        key = x["emp_no"] or ("D", x["dept_cd"])
        if x["emp_no"] and x["emp_no"] in line_emps:
            infos.append(_msg("수신·열람에서 뺌", f"수신·열람에서 뺌: {emp_label(x['emp_no'], 'short', session=s)}", emp_no=x["emp_no"]))
            continue
        if key in seen_r:
            continue
        seen_r.add(key)
        out["receivers"].append({"kind": x["kind"], "emp_no": x["emp_no"], "dept_cd": x["dept_cd"],
                                 "label": emp_label(x["emp_no"], "full", session=s) if x["emp_no"] else x["label"]})
    seen_v: set = set()
    for x in view:
        if x["emp_no"] in line_emps:
            infos.append(_msg("수신·열람에서 뺌", f"수신·열람에서 뺌: {emp_label(x['emp_no'], 'short', session=s)}", emp_no=x["emp_no"]))
            continue
        if x["emp_no"] in seen_v:
            continue
        seen_v.add(x["emp_no"])
        out["viewers"].append({"emp_no": x["emp_no"], "label": emp_label(x["emp_no"], "full", session=s)})
    return out


def _missing_receiver(st: AlLineRuleStep, miss: str | None, warns: list, skipped: list, blocks: list, why: str) -> None:
    if miss == "건너뛰기":
        skipped.append({"rule_step_no": st.step_no, "label": st.label, "reason": "찾지 못함", "who_kind": "지정부서장"})
        warns.append(_msg("단계 없음", f"{st.label} 없음", rule_step_no=st.step_no))
    else:
        blocks.append(_msg("찾을 수 없음", f"{st.label}을 찾을 수 없음({why})", rule_step_no=st.step_no))


def _rule_check(s: Session, what: str, params: dict, dedup: str, target: dict) -> None:
    """결재관리자에게 `AL-RULE-CHECK`(막음이면 즉시, 같은 단계는 하루 한 번: `dedup_key`)."""
    _notify("AL-RULE-CHECK", admin_recipients(s), target, params, dedup_key=dedup, session=s)
