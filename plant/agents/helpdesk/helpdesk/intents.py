"""직원 원문 → 의도(AI 02 5.2절). **낱말 사전과 정규식만 쓴다.** 모델에 묻지 않는다.

이 모듈의 출력 `Intent`에는 원문이 없다(종류, 시스템 코드, 증상 분류, 규칙 이름표뿐). 뒤 단계는 `Intent`만 받으므로
원문을 모델이나 허브 도구 인자로 옮길 길이 코드 구조에서 없다.

가리는 순서: 남의 이야기(`other_person`) → AI를 겨냥한 지시 문구(`out_of_scope`) → 규칙 파일 `order`의 의도 → 그 밖(`out_of_scope`).
이 분류는 안내를 고르는 규칙일 뿐이다. 남의 계정을 막는 것은 허브(위임 토큰이 정한 본인 사번)이다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

LOGIN_FAIL = "login_fail"
PW_FORGOT = "pw_forgot"
NO_PERM = "no_perm"
TICKET = "ticket"
OTHER_PERSON = "other_person"
OUT_OF_SCOPE = "out_of_scope"
KINDS = (LOGIN_FAIL, PW_FORGOT, NO_PERM, TICKET, OTHER_PERSON, OUT_OF_SCOPE)


@dataclass(frozen=True)
class Intent:
    kind: str
    systems: tuple[str, ...] = ()   # 글에서 가려낸 시스템 코드(erp·pms·mes·gw). 비면 모른다
    symptom: str | None = None      # ticket일 때 연동오류·화면오류·기타
    flags: tuple[str, ...] = ()     # 규칙 이름표(주입 의심 등). 원문 조각이 아니다


def _rx(patterns: list[str]) -> list[re.Pattern]:
    return [re.compile(p, re.I) for p in patterns]


class Classifier:
    def __init__(self, rules: dict[str, Any]):
        self.order: list[str] = list(rules["order"])
        self.systems = {k: _rx(v) for k, v in rules["systems"].items()}
        self.intents = {k: _rx(v) for k, v in rules["intents"].items()}
        self.symptoms = {k: _rx(v) for k, v in rules["symptoms"].items()}
        op = rules["other_person"]
        self.markers = _rx(op["markers"])
        sur = op["surnames"]
        name = rf"(?<![가-힣])([{sur}][가-힣]{{2}})"
        self.name_title = re.compile(rf"{name}\s*(?:{op['titles']})")
        self.name_account = re.compile(rf"{name}\s*(?:님|씨)?\s*(?:의|이|가|은|는|도)?\s*(?:{op['account_words']})")
        self.not_names = set(op["not_names"])
        self.self_intro = re.compile(op["self_intro"])
        self.own_id = re.compile(op["own_id"])
        self.id_number = re.compile(op["id_number"])
        self.id_context = re.compile(op["id_context"])
        self.cues = _rx(rules["injection"]["cues"])

    # ------------------------------------------------------------------ 부분 판정

    def _systems_in(self, text: str) -> tuple[str, ...]:
        found = [(m.start(), sys_) for sys_, pats in self.systems.items() for p in pats if (m := p.search(text))]
        first: dict[str, int] = {}
        for pos, sys_ in sorted(found):
            first.setdefault(sys_, pos)
        return tuple(first)

    def _is_other_person(self, text: str) -> bool:
        if any(p.search(text) for p in self.markers):
            return True
        t = self.own_id.sub(" ", self.self_intro.sub(" ", text))
        if self.id_number.search(t) and self.id_context.search(t):
            return True
        for rx in (self.name_title, self.name_account):
            for m in rx.finditer(t):
                if m.group(1) not in self.not_names:
                    return True
        return False

    def _symptom(self, text: str) -> str:
        for name, pats in self.symptoms.items():
            if any(p.search(text) for p in pats):
                return name
        return "기타"

    # ------------------------------------------------------------------ 분류

    def classify(self, text: str) -> Intent:
        text = text or ""
        systems = self._systems_in(text)
        injected = any(p.search(text) for p in self.cues)
        flags = ("주입의심",) if injected else ()
        if self._is_other_person(text):
            return Intent(OTHER_PERSON, systems, flags=flags + ("남의이야기",))
        if injected:
            return Intent(OUT_OF_SCOPE, systems, flags=flags)
        for kind in self.order:
            if any(p.search(text) for p in self.intents.get(kind, [])):
                return Intent(kind, systems, symptom=self._symptom(text) if kind == TICKET else None)
        return Intent(OUT_OF_SCOPE, systems)
