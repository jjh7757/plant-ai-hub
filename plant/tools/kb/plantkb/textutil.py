"""카드 글 정리에 쓰는 작은 함수들."""

from __future__ import annotations

import html
import re

TEXT_LIMIT = 1000

_CITATION = re.compile(r"\s*\(Citation:[^)]*\)")
_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_MD_LINK = re.compile(r"(?<!!)\[([^\]]*)\]\([^)]*\)")
_SPACES = re.compile(r"[ \t\u00a0]+")


def clean_inline(s: str) -> str:
    """인용 표시·HTML 태그·마크다운 링크(글자만 남김)·HTML 엔터티를 정리한다. 주소는 여기서 지우지 않는다(filters.scrub)."""
    s = _CITATION.sub("", s)
    s = _MD_LINK.sub(r"\1", s)
    s = _TAG.sub("", s)
    s = html.unescape(s)
    return s


def tidy(s: str) -> str:
    """줄 끝 공백을 없애고 빈 줄은 하나로 줄인다."""
    lines = [_SPACES.sub(" ", ln).strip() for ln in s.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: list[str] = []
    for ln in lines:
        if not ln and (not out or not out[-1]):
            continue
        out.append(ln)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def cut(s: str, limit: int) -> str:
    """limit자 안으로 줄인다. 문장 끝(`. `)이 있으면 거기서, 없으면 낱말 경계에서 자르고 `…`을 붙인다."""
    s = s.strip()
    if len(s) <= limit:
        return s
    head = s[:limit]
    i = max(head.rfind(". "), head.rfind(".\n"))
    if i >= limit // 3:
        return head[: i + 1].strip()
    j = head.rfind(" ")
    if j >= limit // 3:
        head = head[:j]
    return head[: limit - 1].rstrip() + "…"
