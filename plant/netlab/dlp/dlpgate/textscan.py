"""글에서 표시·주민등록번호·문서 지문을 찾는 순수 함수. 파일 열기·메일 처리와 무관하다."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

_MASK = (1 << 61) - 1
_BASE = 1000003


def _compact(line: str) -> str:
    """공백·보이지 않는 글자(제어·서식 문자)를 지우고 소문자로. '대 외 비'나 폭 없는 공백으로 쪼갠 표시도 같게 본다."""
    line = unicodedata.normalize("NFKC", line)
    return "".join(c.lower() for c in line if not c.isspace() and unicodedata.category(c) not in ("Cf", "Cc", "Zs", "Zl", "Zp"))


_DECOR = r"[\[\(<【《「『\-–—*_=#~・·]*"
_CLOSE = r"[\]\)>】》」』\-–—*_=#~・·]*"


def marker_pattern(markers: dict[str, tuple[str, ...]], labels: tuple[str, ...]) -> dict[str, re.Pattern]:
    """등급마다: ① 줄 전체가 표시 ② `[대외비] 제목` 같은 머리 표시 ③ `등급: 대외비`."""
    out = {}
    for grade, words in markers.items():
        alt = "|".join(re.escape(w) for w in words)
        lab = "|".join(re.escape(x) for x in labels)
        out[grade] = re.compile(rf"^(?:{_DECOR}(?:{alt}){_CLOSE}|[\[\(<【](?:{alt})[\]\)>】].*|(?:{lab})[:：](?:{alt}))$", re.S)
    return out


def find_markers(text: str, patterns: dict[str, re.Pattern]) -> set[str]:
    """줄이나 칸 전체가 표시일 때만. `대외비가 아닌 자료` 같은 문장에는 걸리지 않는다."""
    found: set[str] = set()
    for line in text.replace("\r", "\n").replace("\x0b", "\n").replace("\x0c", "\n").split("\n"):
        if not line or len(line) > 300:
            continue
        c = _compact(line)
        if not c or len(c) > 200:
            continue
        for grade, pat in patterns.items():
            if grade not in found and pat.match(c):
                found.add(grade)
    return found


# ---------------------------------------------------------------- 주민등록번호

_RRN = re.compile(r"(?<!\d)(\d{6})[- ]?([1-8]\d{6})(?!\d)")
_W = (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5)


def _valid_date(yy: int, mm: int, dd: int, gender: int) -> bool:
    century = {1: 1900, 2: 1900, 5: 1900, 6: 1900, 3: 2000, 4: 2000, 7: 2000, 8: 2000}[gender]
    try:
        date(century + yy, mm, dd)
    except ValueError:
        return False
    return True


def valid_rrn(first6: str, last7: str) -> bool:
    """생년월일이 맞고 검증 숫자가 맞는 것. 외국인(5~8)은 옛 방식(+2)도 인정한다."""
    if not _valid_date(int(first6[:2]), int(first6[2:4]), int(first6[4:]), int(last7[0])):
        return False
    digits = [int(c) for c in first6 + last7]
    check = (11 - sum(d * w for d, w in zip(digits, _W)) % 11) % 10
    if check == digits[12]:
        return True
    return digits[6] >= 5 and (check + 2) % 10 == digits[12]


def find_rrns(text: str) -> set[str]:
    """서로 다른 유효 번호 집합(값은 호출한 쪽이 개수만 센다. 로그에 남기지 않는다)."""
    return {a + b for a, b in _RRN.findall(text) if valid_rrn(a, b)}


# ---------------------------------------------------------------- 문서 지문(winnowing)

def normalize(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def fingerprints(text: str, ngram: int = 20, window: int = 8) -> set[int]:
    """정규화한 글에서 ngram 글자씩의 해시를 window 칸마다 가장 작은 것 하나만 고른다(Schleimer 외 winnowing).
    같은 글이면 어디를 잘라 붙여도 같은 조각이 골라진다. 32비트 값."""
    s = normalize(text)
    n = len(s)
    if n < ngram:
        return set()
    top = pow(_BASE, ngram - 1, _MASK)
    codes = [ord(c) for c in s]
    h = 0
    for c in codes[:ngram]:
        h = (h * _BASE + c) % _MASK
    hs = [h]
    for i in range(ngram, n):
        h = ((h - codes[i - ngram] * top) * _BASE + codes[i]) % _MASK
        hs.append(h)
    mix = [((x * 0x9E3779B97F4A7C15) >> 29) & 0xFFFFFFFF for x in hs]
    if len(mix) <= window:
        return {min(mix)}
    return {min(mix[i:i + window]) for i in range(len(mix) - window + 1)}
