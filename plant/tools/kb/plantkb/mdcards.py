"""제품 문서(markdown)를 소제목 단위 카드로 바꾼다.

지우는 것: 머리말(YAML front matter), `[!INCLUDE …]`, 그림, HTML 주석, moniker 구획 표시, MyST 앵커(`(label)=`).
링크는 글자만 남기고 코드 블록과 표는 글로 남긴다. 소제목(`##`·`###`) 아래 글이 1,000자를 넘으면 문단 경계에서 나눈다.
"""

from __future__ import annotations

import hashlib
import re

from .textutil import TEXT_LIMIT, clean_inline, tidy

MIN_CHARS = 80

_FRONT = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_INCLUDE = re.compile(r"\[!INCLUDE\s*\[[^\]]*\]\([^)]*\)\s*\]", re.I)
_INCLUDE_LEFT = re.compile(r"\[!INCLUDE[^\]\n]*\]", re.I)
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MONIKER = re.compile(r"^:::\s*moniker[^\n]*$", re.M | re.I)
_COLON_BLOCK = re.compile(r"^:::[^\n]*$", re.M)
_ANCHOR = re.compile(r"^\([A-Za-z0-9_\-]+\)=\s*$", re.M)
_ALERT = re.compile(r"^\s*>?\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", re.M | re.I)
_ATX = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_SLUG_BAD = re.compile(r"[^a-z0-9]+")


def preclean(raw: str) -> str:
    s = raw.replace("\r\n", "\n").replace("\r", "\n")
    s = _FRONT.sub("", s, count=1)
    s = _COMMENT.sub("", s)
    s = _INCLUDE.sub("", s)
    s = _INCLUDE_LEFT.sub("", s)
    s = _IMAGE.sub("", s)
    s = _MONIKER.sub("", s)
    s = _COLON_BLOCK.sub("", s)
    s = _ANCHOR.sub("", s)
    s = _ALERT.sub("", s)
    return s


def _normalize_headings(lines: list[str]) -> list[str]:
    """setext 소제목(`제목` 다음 줄이 `===`·`---`)을 `#`·`##`로 바꾼다. 코드 블록 안은 건드리지 않는다."""
    out: list[str] = []
    fence = False
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and i + 1 < len(lines) and ln.strip() and not ln.lstrip().startswith(("|", "#", ">", "-", "*", "`")):
            nxt = lines[i + 1].strip()
            if re.fullmatch(r"=+", nxt) and len(nxt) >= 3:
                out.append("# " + ln.strip())
                continue
            if re.fullmatch(r"-+", nxt) and len(nxt) >= 3:
                out.append("## " + ln.strip())
                continue
        if not fence and re.fullmatch(r"(=|-){3,}", ln.strip()) and out and out[-1].startswith(("# ", "## ")) and i > 0 \
                and lines[i - 1].strip() and out[-1].lstrip("# ") == lines[i - 1].strip():
            continue  # 위에서 바꾼 제목의 밑줄
        out.append(ln)
    return out


def split_sections(raw: str, fallback_title: str) -> tuple[str, list[tuple[str, str]]]:
    """(문서 제목, [(소제목 또는 "", 본문)]). 소제목이 "" 인 것은 첫 `##` 앞의 머리글이다."""
    lines = _normalize_headings(preclean(raw).split("\n"))
    title = ""
    sections: list[tuple[str, list[str]]] = [("", [])]
    fence = False
    for ln in lines:
        if ln.lstrip().startswith(("```", "~~~")):
            fence = not fence
        m = None if fence else _ATX.match(ln)
        if m:
            level, text = len(m.group(1)), clean_inline(m.group(2)).strip()
            if level == 1 and not title:
                title = text
                continue
            if level in (2, 3):
                sections.append((text, []))
                continue
        sections[-1][1].append(ln)
    return title or fallback_title, [(h, "\n".join(b)) for h, b in sections]


def _split_long(body: str, limit: int) -> list[str]:
    """문단 경계에서 limit자 이하로 나눈다. 한 문단이 너무 길면 줄, 그래도 길면 낱말 경계에서 자른다."""
    if len(body) <= limit:
        return [body]
    units: list[str] = []
    for para in re.split(r"\n\s*\n", body):
        if len(para) <= limit:
            units.append(para)
            continue
        for ln in para.split("\n"):
            while len(ln) > limit:
                j = ln.rfind(" ", 0, limit)
                j = j if j > limit // 3 else limit
                units.append(ln[:j].strip())
                ln = ln[j:].strip()
            units.append(ln)
    parts: list[str] = []
    cur = ""
    for u in units:
        if not u.strip():
            continue
        sep = "\n\n" if cur else ""
        if len(cur) + len(sep) + len(u) <= limit:
            cur += sep + u
        else:
            if cur:
                parts.append(cur)
            cur = u
    if cur:
        parts.append(cur)
    return parts


def slug_for(rel: str, taken: set[str]) -> str:
    stem = rel.rsplit("/", 1)[-1]
    if stem.endswith(".md"):
        stem = stem[:-3]
    s = _SLUG_BAD.sub("-", stem.lower()).strip("-") or "doc"
    if len(s) > 60:
        s = s[:53].rstrip("-") + "-" + hashlib.sha256(rel.encode()).hexdigest()[:6]
    if s in taken:  # 다른 폴더의 같은 이름
        s = s[:53].rstrip("-") + "-" + hashlib.sha256(rel.encode()).hexdigest()[:6]
    taken.add(s)
    return s


def build_cards(raw: str, rel: str, source_key: str, site: str, taken: set[str]) -> tuple[list[dict], int]:
    """파일 하나의 카드와, 80자 미만이라 만들지 않은 조각 수."""
    stem = rel.rsplit("/", 1)[-1].removesuffix(".md")
    doc_title, sections = split_sections(raw, stem)
    slug = slug_for(rel, taken)
    url = site.rstrip("/") + "/" + rel.removesuffix(".md").removesuffix("/index") + ("" if site.endswith("/") else "")
    cards: list[dict] = []
    skipped = 0
    n = 0
    for head, body in sections:
        title = f"{doc_title} — {head}" if head else doc_title
        text_full = tidy(clean_inline(body))
        if not text_full:
            skipped += 1
            continue
        for part in _split_long(text_full, TEXT_LIMIT):
            part = part.strip()
            if len(part) < MIN_CHARS:
                skipped += 1
                continue
            n += 1
            cards.append({"id": f"{source_key}/{slug}:{n:02d}", "title": title, "text": part, "index_text": part, "url": url})
    return cards, skipped
