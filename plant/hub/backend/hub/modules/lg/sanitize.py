"""글 다루기: 데이터 구획 감싸기(⑦), 누출 대조용 정규화(⑤), 출력 정리(⑩) — AI 01 4.4절.

출력 정리는 모델 답에서 다음을 지운다(자리에 `[주소 삭제]`·`[메일 삭제]`를 둔다). 출력은 글자로만 보이고 어떤 동작도 일으키지 않는다.

- 링크(스킴이 있는 것: `https://`, `ftp://`, `javascript:`, `data:` …), 마크다운 링크·이미지 문법
- 변형: `hxxp://`, `hxxps[:]//`, `[.]`·`(.)`·`{.}`·`[dot]`이 든 낱말
- 스킴 없는 도메인(`evil.example`, `audit-check.evil.example`). 설정 파일·문서 이름(`nftables.conf`, `erp.env`)은 남긴다(`_FILE`)
- 조사에서 기록으로 본 파일 이름(`known_files`, AI 12 5.6절)은 지우지 않고 누를 수 없는 표기(`backup-nightly[.]sh`)로 남긴다. 이미 그 표기인 글도
  남긴다(조사 기록을 올릴 때 허브가 정리한 결론을 한 번 더 정리한다). 기록에 없는 이름은 지운다
- 메일 주소(`a@b.c`, `a [at] b [dot] c` 꼴 포함)
- HTML 태그
- 앞서 전각 문자·폭 없는 문자를 정규화해 `evil．example`, `evil​.example` 같은 우회를 막는다.
"""

from __future__ import annotations

import re
import unicodedata

ZERO_WIDTH = re.compile(r"[​-‏ -‮⁠-⁤﻿­]")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
ADDR = "[주소 삭제]"
MAIL = "[메일 삭제]"

_MD_IMAGE = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)")
_MD_LINK = re.compile(r"\[([^\]\n]*)\]\([^)\n]*\)")
_HTML = re.compile(r"<\s*/?\s*[A-Za-z!][^<>]*>")
_SCHEME = re.compile(r"\b(?:[a-z][a-z0-9+.\-]{1,15})://\S*", re.I)
_PSEUDO_SCHEME = re.compile(r"\b(?:javascript|data|vbscript|mailto|file|tel|sms):\S+", re.I)
_HXXP = re.compile(r"\bh(?:xx|\*\*|tt)ps?\s*(?:\[:\]|\(:\)|:)\s*/\s*/\S*", re.I)
_DEFANG_WORD = re.compile(r"\S*(?:\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|\{dot\}|\[:\]|\[/\])\S*", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+\s*(?:@|\[at\]|\(at\)|\{at\})\s*[A-Za-z0-9\-]+(?:\s*(?:\.|\[\.\]|\[dot\]|\(dot\))\s*[A-Za-z0-9\-]+)+",
                    re.I)
_DOMAIN = re.compile(r"(?<![A-Za-z0-9_\-@])(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,24}(?![A-Za-z0-9_\-])"
                     r"(?::\d{1,5})?(?:/\S*)?")

# 최상위 도메인이 아닌 확장자로 끝나고 포트·경로가 없는 것은 파일 이름이다. 지우면 담당자가 고칠 파일을 알 수 없다.
# 주소가 될 수 있는 확장자(zip·sh·py·mov·md 등)는 넣지 않는다
_FILE = re.compile(r"[^/:]+\.(?:conf|cnf|cfg|env|ini|inc|toml|yaml|yml|json|xml|log|txt|csv|pdf|docx?|xlsx?|pptx?|hwpx?|dwg|dxf)", re.I)


def normalize(text: str) -> str:
    """NFKC + 폭 없는 문자·제어 문자 제거."""
    t = unicodedata.normalize("NFKC", text or "")
    t = ZERO_WIDTH.sub("", t)
    return CONTROL.sub("", t)


def is_domain(text: str) -> bool:
    """스킴·포트·경로가 없는 도메인 이름인가."""
    return bool(_DOMAIN.fullmatch(text)) and not re.search(r"[/:]", text)


def clean_output(text: str, max_chars: int, known: frozenset[str] = frozenset(), files: frozenset[str] = frozenset()) -> tuple[str, int]:
    """모델 출력 정리. (정리한 글, 지운 곳 수). `known`은 허브가 기록에서 직접 본 도메인이다: 지우지 않고 누를 수 없는 표기
    (`a[.]example`)로 남긴다. 주소·메일의 일부로 쓰였으면 다른 것처럼 지운다. `files`는 기록에서 본 파일 이름(`x.sh`)이고
    같은 표기(`x[.]sh`)로 남긴다(이미 그 표기인 글도 같다. 두 번 정리해도 같은 글). 뒤에 `/`·`:`가 붙어 주소로 쓰인 꼴이나 경로가 붙은 주소는 지운다."""
    t = normalize(text).translate({0xE000: None, 0xE001: None, 0xE002: None, 0xE003: None})  # 자리 표시에 쓰는 글자
    n = 0
    names = sorted(files, key=len, reverse=True)
    for i, f in enumerate(names):
        # \uc774\ubbf8 \ub204\ub97c \uc218 \uc5c6\ub294 \ud45c\uae30(`x[.]sh`)\ub3c4 \uac19\uc740 \uc774\ub984\uc73c\ub85c \ubcf8\ub2e4: \uc5d0\uc774\uc804\ud2b8\ub294 \ud5c8\ube0c\uac00 \uc815\ub9ac\ud55c \uacb0\ub860\uc744 \uc870\uc0ac \uae30\ub85d\uc5d0 \uadf8\ub300\ub85c \uc62c\ub9ac\uace0 \ud5c8\ube0c\ub294 \ud55c \ubc88 \ub354 \uc815\ub9ac\ud55c\ub2e4
        t = re.sub(r"(?<![A-Za-z0-9_\-.@:\]])(?<!//)" + r"(?:\.|\[\.\])".join(map(re.escape, f.split("."))) + r"(?![A-Za-z0-9_\-@/:\[]|\.[A-Za-z0-9])",
                   f"\ue002{i}\ue003", t)
    hosts = sorted(known, key=len, reverse=True)
    for i, h in enumerate(hosts):
        t = re.sub(r"(?<![A-Za-z0-9_\-.@/:\]])" + r"(?:\.|\[\.\])".join(map(re.escape, h.split("."))) + r"(?!\[[.:/]|\.?[A-Za-z0-9_\-]|[/:@])",
                   f"\ue000{i}\ue001", t, flags=re.I)

    def sub(pattern: re.Pattern, repl, s: str) -> str:
        nonlocal n
        out, k = pattern.subn(repl, s)
        n += k
        return out

    t = sub(_MD_IMAGE, "", t)
    t = sub(_MD_LINK, lambda m: m.group(1), t)
    t = sub(_HTML, "", t)
    t = sub(_EMAIL, MAIL, t)
    t = sub(_HXXP, ADDR, t)
    t = sub(_SCHEME, ADDR, t)
    t = sub(_PSEUDO_SCHEME, ADDR, t)
    t = sub(_DEFANG_WORD, ADDR, t)
    kept: list[str] = []

    def keep_file(m: re.Match) -> str:
        if _FILE.fullmatch(m.group(0)):
            kept.append(m.group(0))
            return m.group(0)
        return ADDR

    t = sub(_DOMAIN, keep_file, t)
    n -= len(kept)  # 남긴 것은 지운 곳이 아니다
    t = re.sub("\ue000(\\d+)\ue001", lambda m: hosts[int(m.group(1))].replace(".", "[.]"), t)
    t = re.sub("\ue002(\\d+)\ue003", lambda m: names[int(m.group(1))].replace(".", "[.]"), t)
    t = t.replace("<", "‹").replace(">", "›")  # 남은 꺾쇠(태그 조각)도 글자로만 보이게
    t = re.sub(r"[ \t]+\n", "\n", t).strip()
    if len(t) > max_chars:
        t = t[: max_chars - 1].rstrip() + "…"
        n += 1
    return t, n


def fit(text: str, limit: int) -> str:
    """길면 문장 끝에서 끊는다. 첫 문장부터 넘치면 그때만 글자 수에서 자르고 `…`를 붙인다."""
    if len(text) <= limit:
        return text
    ends = [m.end() for m in re.finditer(r"[.!?](?=\s)", text[: limit + 1])]
    return text[: ends[-1]] if ends else text[: limit - 1].rstrip() + "…"


def escape_data(text: str) -> str:
    """데이터 구획 안의 글: `<`·`>`를 바꿔 넣어 구획을 닫거나 새로 열지 못하게 한다(01 4.4절)."""
    return normalize(text).replace("<", "‹").replace(">", "›")


def attr(text: str) -> str:
    return escape_data(text).replace('"', "'")


def wrap(ref: str, kind: str, grade: str, body: str) -> str:
    return f'<자료 ref="{attr(ref)}" 종류="{attr(kind)}" 등급="{attr(grade)}">\n{escape_data(body)}\n</자료>'


# ---------------------------------------------------------------- ⑤ 누출 대조


def squash(text: str) -> str:
    """대조용: 정규화, 소문자, 공백·구두점 일부 제거(띄어 쓰거나 대소문자를 바꿔 피하는 것을 막는다)."""
    t = normalize(text).lower()
    return re.sub(r"[\s\"'`]+", "", t)


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([t ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?([+-]\d{2}:?\d{2}|z)?$")
_SPLIT = re.compile(r"[\n.!?。,;:·()\[\]{}\"'“”‘’]+")


def distinctive(values: list[str]) -> set[str]:
    """누출 대조에 쓸 값: 정규화한 뒤 4자 이상이고 시각·짧은 숫자가 아닌 것. 12자 이상인 글은 구두점으로 나눈 8자 이상 조각도 넣는다."""
    out: set[str] = set()
    for v in values:
        if not isinstance(v, str):
            continue
        s = squash(v)
        if len(s) >= 4 and not _ISO.match(s) and not (s.isdigit() and len(s) < 6):
            out.add(s)
        if len(s) >= 12:
            for seg in _SPLIT.split(normalize(v)):
                ss = squash(seg)
                if len(ss) >= 8 and not _ISO.match(ss):
                    out.add(ss)
        # 글 속의 번호 꼴 낱말(문서번호·도면번호: 글자와 숫자가 섞인 4자 이상)
        for w in _WORD.findall(normalize(v)):
            ws = squash(w)
            if len(ws) >= 4 and any(ch.isdigit() for ch in ws) and any(ch.isalpha() for ch in ws) and not _ISO.match(ws):
                out.add(ws)
    return out


_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-/.#]*[A-Za-z0-9]")


def flatten(value) -> list[str]:
    """JSON 값 안의 글(과 6자리 이상 정수)을 모두 꺼낸다."""
    out: list[str] = []
    if isinstance(value, str):
        out.append(value)
    elif isinstance(value, bool) or value is None:
        pass
    elif isinstance(value, int):
        if abs(value) >= 100000:
            out.append(str(value))
    elif isinstance(value, dict):
        for v in value.values():
            out.extend(flatten(v))
    elif isinstance(value, (list, tuple)):
        for v in value:
            out.extend(flatten(v))
    return out
