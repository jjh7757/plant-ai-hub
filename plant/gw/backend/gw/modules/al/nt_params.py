"""02 알림 규칙의 카드 자리표시자를 채우는 도우미 (그룹웨어 02 7.12절).

`al`의 처리는 사번·번호·건수 같은 날것을 `_notify`의 `params`로 넘기고, 카드는 이름·건수 글로 보인다. 이 파일이 둘 사이를 잇는다:
`shape(s, 규칙코드, params)`가 `params`를 건드리지 않고 카드의 자리표시자(`s680_nt_rules.py`의 `params`)를 모두 채워 돌려준다.
처리 파일(`absence.py`·`daily.py` …)의 `params`가 바뀌어도 자리표시자가 비지 않게, 없는 값은 빈칸이나 `-`로 둔다.
`fm`이 직접 보내는 규칙(`FM-*`)은 이미 카드 모양으로 넘기므로 그대로 통과한다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..og.services import emp_get
from .util import label_of

DASH = "-"


def _period(p: dict) -> str:
    return f"{p.get('from_date') or DASH} ~ {p.get('to_date') or DASH}"


def _lab(s: Session, emp_no: Any, style: str = "dept_paren") -> str:
    """카드의 사람 표기. 기본은 02 7.13절 견본의 `임수빈 부장(재무팀)`(이름 직급(부서)). 부서가 없으면 `이름 직급`."""
    if not emp_no:
        return DASH
    if style == "dept_paren":
        base = label_of(s, str(emp_no), "short") or DASH
        e = emp_get(str(emp_no), session=s)
        dept = (e or {}).get("dept_name")
        return f"{base}({dept})" if dept else base
    if style == "name":
        e = emp_get(str(emp_no), session=s)
        return (e or {}).get("name") or DASH
    return label_of(s, str(emp_no), style) or DASH


def _form_name(s: Session, form_seq: Any) -> str:
    from ..fm.models import FmForm

    f = s.get(FmForm, form_seq) if form_seq else None
    return f.form_name if f else DASH


def _delegate_set(s: Session, p: dict) -> dict:
    return {"what": p.get("what") or "", "emp_label": _lab(s, p.get("emp_no")), "period": _period(p),
            "reason": p.get("reason") or DASH, "set_by_label": _lab(s, p["set_by"]) if p.get("set_by") and p.get("set_by") != p.get("emp_no") else "본인",
            "waiting": p.get("waiting") if p.get("waiting") is not None else 0}


def _absence_end(s: Session, p: dict) -> dict:
    by = p.get("delegated_by_action") or {}
    text = ", ".join(f"{k or '처리'} {v}건" for k, v in sorted(by.items(), key=lambda kv: str(kv[0]))) or "없음"
    return {"period": _period(p), "delegate_label": _lab(s, p.get("delegate_emp_no"), "name"),  # 견본: "대결자 조현우"(02 7.13절 D 뒤)
            "delegated_count": p.get("delegated_count") or 0, "delegated_text": text, "returned": p.get("returned") or 0}


def _delegate_invalid(s: Session, p: dict) -> dict:
    w = p.get("waiting")
    return {"emp_label": _lab(s, p.get("emp_no")), "period": _period(p), "delegate_label": _lab(s, p.get("delegate_emp_no")),
            "why": p.get("why") or DASH, "waiting_text": f"{w}건" if w is not None else "확인 중"}


def _fav_stale(s: Session, p: dict) -> dict:
    people = p.get("people") or []
    names = ", ".join(_lab(s, e, "short") for e in people) if isinstance(people, (list, tuple)) else str(people)
    return {"fav_name": p.get("fav_name") or DASH, "people_text": names or p.get("text") or DASH}


def _rule_check(s: Session, p: dict) -> dict:
    """막음(`suggest.py`)·일일(`daily.py`)·조직 변동(`org_change.py`)이 서로 다른 칸을 넘긴다: 양식·규칙·단계 중 있는 것만 보인다."""
    step = p.get("label") or (f"{p['step_no']}단계" if p.get("step_no") else None) or p.get("duty") or p.get("seal") or DASH
    reason = p.get("reason")
    if reason is None and p.get("duty"):
        reason = f"직책 {p['duty']}의 서열이 없습니다(사용 {p.get('people', 0)}명)"
    return {"form_name": _form_name(s, p.get("form_seq")), "rule_name": p.get("rule_cd") or p.get("what") or DASH,
            "step_text": step, "reason": reason or DASH}


def _reg_change(s: Session, p: dict) -> dict:
    return {"what": p.get("what") or "", "what_text": p.get("text") or "", "reg_rev": p.get("reg_rev"),
            "effective_from": p.get("effective_from") or DASH,
            "confirmed_by_label": _lab(s, p.get("confirmed_by")) if p.get("confirmed_by") else "시스템",
            "basis_doc_id": p.get("basis_doc_id") or DASH, "changed_rows": p.get("changed_rows") or 0}


def _seal_change(s: Session, p: dict) -> dict:
    """조직 변동의 허용 회수(`org_change.py`)는 `who`(회수된 사원)를 넘기고 바꾼 사람이 없다(시스템)."""
    what = p.get("what") or ""
    if p.get("who"):
        what = f"{what}({_lab(s, p['who'], 'short')})"
    return {"seal": p.get("seal") or DASH, "what": what, "by_name": p.get("by_name") or "시스템", "reason": p.get("reason") or DASH}


SHAPERS = {"AL-DELEGATE-SET": _delegate_set, "AL-ABSENCE-END": _absence_end, "AL-DELEGATE-INVALID": _delegate_invalid,
           "AL-FAV-STALE": _fav_stale, "AL-RULE-CHECK": _rule_check, "AL-REG-CHANGE": _reg_change,
           "FM-SEAL-CHANGE": _seal_change}


def shape(s: Session, rule_cd: str, params: dict | None) -> dict:
    """카드 자리표시자 값. 처리가 넘긴 값 위에 카드가 쓰는 칸을 얹는다(같은 이름이면 카드 칸이 이긴다)."""
    p = dict(params or {})
    fn = SHAPERS.get(rule_cd)
    return {**p, **fn(s, p)} if fn else p

