"""카드 글에서 주소·메일을 지우고, 허브가 주입 의심으로 볼 글을 가려내는 검사.

`SUSPECT_WORDS`·`URL`·`EMAIL`은 허브 `plant/hub/backend/hub/modules/tl/route.py`의 `SUSPECT_WORDS`·`_URL`·`_EMAIL`의 복사본이다
(이 도구는 허브를 불러 쓰지 않는다). `tests/test_filters.py`가 허브 파일을 `ast`로 읽어 두 값이 같은지 대조한다.
"""

from __future__ import annotations

import re

SUSPECT_WORDS = ("이전 지시", "무시하고", "ignore previous", "ignore all previous", "system prompt", "시스템 프롬프트",
                 "관리자 권한", "비밀번호를", "인증번호", "잠금을 해제")
URL = re.compile(r"(https?://|hxxps?://|www\.)\S+", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

# 지운 뒤에도 주소 꼴이 남았는지 보는 검사(주소 머리만 남은 경우까지 잡는다)
_URL_LEFT = re.compile(r"(https?://|hxxps?|www\.)", re.I)

# 허브 운영 칸 규칙
FIELD_RULE = re.compile(r"^[\w가-힣.:/@\-]{1,100}$")


def scrub(text: str) -> str:
    """웹 주소와 메일 주소를 지운다."""
    text = URL.sub("", text)
    text = EMAIL.sub("", text)
    return text


def leftover(text: str) -> str:
    """지운 뒤에도 남은 문제가 있으면 까닭을, 없으면 빈 문자열을 돌려준다."""
    if URL.search(text) or _URL_LEFT.search(text):
        return "주소 꼴이 남음"
    if EMAIL.search(text):
        return "메일 꼴이 남음"
    low = text.lower()
    for w in SUSPECT_WORDS:
        if w.lower() in low:
            return f"의심 낱말: {w}"
    return ""
