"""판정: 검사 결과(Findings) + 받는 도메인 + 보낸 사람 + 반출 승인 → 허용·차단·보류. 부수 효과가 없는 순수 함수."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .config import Approval, Policy
from .scan import Findings

ALLOW, BLOCK, HOLD = "허용", "차단", "보류"
_SEVERITY = {ALLOW: 0, HOLD: 1, BLOCK: 2}


@dataclass(frozen=True)
class Verdict:
    action: str
    rules: tuple[str, ...]
    grade: str
    docs: tuple[str, ...]
    approval: str | None = None
    approval_near: str | None = None


def grade_of(f: Findings) -> str:
    grades = set(f.markers) | {d["grade"] for d in f.docs}
    return "통제기술" if "통제기술" in grades else "대외비" if "대외비" in grades else "없음"


def message_rules(f: Findings, policy: Policy) -> tuple[str, ...]:
    """2절 표의 이름들. 순서가 곧 우선순위."""
    grade = grade_of(f)
    out = []
    if grade == "통제기술":
        out.append("통제기술")
    if f.rrn >= policy.rrn_min:
        out.append("주민등록번호")
    if f.unscannable:
        out.append("검사불가")
    if f.mislabeled:
        out.append("위장")
    if grade == "대외비":
        out.append("대외비")
    return tuple(out)


def check_approvals(approvals: tuple[Approval, ...], docs: tuple[str, ...], domain: str, sender: str | None,
                    now: datetime) -> tuple[str | None, str | None]:
    """(맞는 승인 번호, 하나만 어긋난 승인의 '번호 까닭'). 기간·받는 곳·문서·보내는 사람이 모두 맞아야 승인이다."""
    near = None
    for a in approvals:
        wrong = []
        if not a.start <= now <= a.end:
            wrong.append("기간 지남" if now > a.end else "기간 아님")
        if a.domain != domain and not domain.endswith("." + a.domain):
            wrong.append("받는 곳 다름")
        if a.docs is not None and (not docs or not set(docs) <= set(a.docs)):
            wrong.append("문서 다름")
        if sender is None or a.sender != sender:
            wrong.append("보내는 사람 다름")
        if not wrong:
            return a.id, None
        if len(wrong) == 1 and near is None:
            near = f"{a.id} {wrong[0]}"
    return None, near


def decide(f: Findings, policy: Policy, approvals: tuple[Approval, ...], *, domain: str, sender: str | None,
           now: datetime) -> Verdict:
    rules = message_rules(f, policy)
    grade = grade_of(f)
    docs = tuple(d["id"] for d in f.docs)
    if policy.is_internal(domain):  # 사내끼리는 검사하고 기록하되 막지 않는다
        return Verdict(ALLOW, rules, grade, docs)
    if "통제기술" in rules or "주민등록번호" in rules:
        return Verdict(BLOCK, rules, grade, docs)
    if "검사불가" in rules or "위장" in rules:
        return Verdict(HOLD, rules, grade, docs)
    if "대외비" in rules:
        ok, near = check_approvals(approvals, docs, domain, sender, now)
        return Verdict(ALLOW if ok else BLOCK, rules, grade, docs, ok, near)
    return Verdict(ALLOW, rules, grade, docs)


def worst(actions: list[str]) -> str:
    return max(actions, key=_SEVERITY.__getitem__) if actions else ALLOW
