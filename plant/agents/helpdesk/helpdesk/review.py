"""모델 답 검사(2026-12-18). 모델이 쓴 글을 그대로 믿지 않는다.

사내 3B 모델이 T-LOCKED 답에 받은 지시문을 되풀이하고("귀하의 요청은 사내 IT 헬프데스크 안내문 정련입니다 … 약속하지 않습니다"),
가명 토큰(`계정(P001)`)과 마크다운(`**안내문**`, `---`, `- 잠금 시각: …`)을 섞어 냈다. 그 글이 헬프데스크 대화와 승인함 상세의
"에이전트 의견"에 그대로 보였다. 이 검사는 화면에 내보내기 전에 한 번 거른다.

1. 마크다운 기호(굵게·제목·목록·가로줄·인용·코드)를 지우고 줄을 한 문단으로 잇는다. 화면은 평문이다.
2. 아래 중 하나라도 걸리면 모델 답을 버린다(돌려준 까닭 목록이 비지 않음). 부르는 쪽이 규칙 파일의 고정 문구로 답한다.
   - `leak`: 지시문·프롬프트 조각이 새어 나옴(규칙 파일 `[model_check] leak`)
   - `token`: 가명 토큰(`P001`·`C001`)이나 허브의 가림 표시가 남음. 에이전트는 토큰을 되돌릴 수 없다(되돌리기는 허브 화면의 일이고
     대화 답은 되돌리지 않는다). 그래서 남으면 버린다
   - `promise`: 조치를 약속하거나 끝났다고 함, 임시 비밀번호 같은 값
   - `need:…`: 문장틀이 요구하는 사실(시스템 이름, 상태, 다음 할 일)이 빠짐
   - `number`·`latin`: 자료와 고정 문구에 없는 숫자·로마자 낱말(지어낸 값)
   - `style`: 존댓말 문장(…니다·…요·…시오)으로 끝나지 않는 문장(음슴체·목록 조각·잘린 글)
   - `length`: 너무 김(승인함 상세가 300자에서 자른다)

낱말·문구는 모두 `rules.toml`의 `[model_check]`에 있다. 이 파일에는 마크다운 문법만 있다.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

# 마크다운 문법(낱말이 아니라 기호라 코드에 둔다)
_RULE_LINE = re.compile(r"^\s*([-*_=])(\s*\1){2,}\s*$")           # --- *** ___ ===
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*")
_QUOTE = re.compile(r"^\s*(>\s*)+")
_BULLET = re.compile(r"^\s*(?:[-*+•·▪◦]|\d{1,2}[.)])\s+")
_EMPH = re.compile(r"(\*\*|__|\*|`{1,3}|~~)")
_SENT_SPLIT = re.compile(r"(?<=[.!?。])\s+")
_TAIL_PAREN = re.compile(r"\s*\([^()]*\)\s*$")
_NUM = re.compile(r"\d+")
_LATIN = re.compile(r"[A-Za-z]+")


def strip_markdown(text: str) -> tuple[str, bool]:
    """마크다운 기호를 지우고 줄을 한 문단으로 잇는다. (글, 지운 것이 있었나)."""
    lines, changed = [], False
    for line in (text or "").splitlines():
        if _RULE_LINE.match(line):
            changed = True
            continue
        new = _HEADING.sub("", line, count=1)
        new = _QUOTE.sub("", new, count=1)
        new = _BULLET.sub("", new, count=1)
        new = _EMPH.sub("", new)
        changed = changed or new != line
        if new.strip():
            lines.append(new.strip())
    return " ".join(lines), changed


def sentences(text: str) -> list[str]:
    return [s for s in (x.strip() for x in _SENT_SPLIT.split(text)) if s]


def _ending(sentence: str) -> str:
    """문장 끝말: 끝 구두점·따옴표와 끝의 괄호 덧말("잠겼습니다(비밀번호 실패 5회).")을 떼어 낸다."""
    s = sentence.strip()
    while True:
        prev = s
        s = s.rstrip(" .!?。…'\"”’").strip()
        s = _TAIL_PAREN.sub("", s)
        if s == prev:
            return s


def _flat(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        for v in value.values():
            yield from _flat(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _flat(v)
    elif value is not None and not isinstance(value, bool):
        yield str(value)


def _system_words(rules: dict, system: str | None) -> str | None:
    """`{system}` 자리에 들어갈 낱말: 화면 이름 + 낱말 사전(rules [systems])의 그 시스템 낱말."""
    if not system:
        return None
    alts = [re.escape(rules["system_names"].get(system, system))] + list(rules["systems"].get(system, []))
    return "(?:" + "|".join(alts) + ")"


def review(text: str, template_id: str, *, rules: dict, fixed: str, system: str | None = None,
           item: dict | None = None) -> tuple[str, list[str]]:
    """모델 답을 검사한다. (정리한 글, 버릴 까닭들). 까닭이 비어 있을 때만 그 글을 쓴다.

    `fixed`는 같은 문장틀의 고정 문구(같은 자료로 채운 것), `item`은 `account.status`가 돌려준 항목이다. 둘에 있는 숫자·로마자 낱말만 쓸 수 있다.
    """
    mc = rules["model_check"]
    flags = re.I
    out, _ = strip_markdown(text)
    why: list[str] = []
    if not out:
        return "", ["empty"]

    if any(re.search(p, out, flags) for p in mc["leak"]):
        why.append("leak")
    if re.search(mc["token"], out) or re.search(mc["placeholder"], out):
        why.append("token")
    if any(re.search(p, out, flags) for p in mc["promise"]):
        why.append("promise")

    sys_words = _system_words(rules, system)
    groups = [str(g) for g in (item or {}).get("groups") or [] if str(g).strip()]
    for need in mc["need"].get(template_id, []):
        if need == "{groups}":
            if any(not re.search(re.escape(g), out, flags) for g in groups):
                why.append("need:groups")
            continue
        p = need
        if "{system}" in p:
            if sys_words is None:
                continue
            p = p.replace("{system}", sys_words)
        if not re.search(p, out, flags):
            why.append(f"need:{need[:30]}")

    known = " ".join([fixed, *_flat(item or {})])
    nums_ok = set(_NUM.findall(known))
    if any(n not in nums_ok and n.lstrip("0") not in {x.lstrip("0") for x in nums_ok} for n in _NUM.findall(out)):
        why.append("number")
    latin_ok = {w.lower() for w in _LATIN.findall(known)} | {w.lower() for w in mc["latin_ok"]}
    latin_ok |= {w.lower() for v in rules["system_names"].values() for w in _LATIN.findall(v)}
    if any(w.lower() not in latin_ok for w in _LATIN.findall(out)):
        why.append("latin")

    sents = sentences(out)
    if any(not re.search(mc["polite_end"], _ending(s)) for s in sents):
        why.append("style")
    if len(out) > int(mc["max_chars"]) or len(sents) > int(mc["max_sentences"]):
        why.append("length")
    return out, why
