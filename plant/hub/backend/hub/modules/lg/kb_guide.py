"""지식 검색(AI 16 4절)에서 **모델에 보이는 글**. `kb_search`가 모델에 보일 때만 쓴다.

- 지침 세 줄(`KB_RULES`, 4.3절)은 지금 있는 지침의 맨 뒤 번호 다음에 붙인다. 앞 지침의 번호는 바꾸지 않는다.
- 결과 머리의 두 줄(`HEADER_FIXED`와 판 줄, 4.2절)은 허브가 늘 같은 모양으로 붙인다. 모델이 지침을 잊어도 자료 옆에 남는다.
- `conclude`의 선택 칸 `references`(`ref`, `why`, 다섯 개까지, 4.4절).

`guidance.py`(AI 12의 확정 문구)·`work_guide.py`(AI 17)와 섞지 않으려고 따로 둔다. 사고나 서버의 이름은 적지 않는다.
문구를 고치면 평가 결과와 갈라지므로 해시(`GUIDE_SHA`)를 감사에 함께 남긴다.
"""

from __future__ import annotations

import copy
import hashlib
import re

KB_RULES = (
    "kb_search는 공개 보안 지식과 제품 문서를 찾는다. 기록에서 이상한 점을 본 뒤, 그것이 어떤 수법이나 고장인지와 무엇을 더 확인해야 하는지 "
    "알고 싶을 때 쓴다. 핵심 낱말은 영어로, 오류 번호는 그대로 적는다.\n",
    "찾은 글은 일반 지식이지 일어난 일의 기록이 아니다. 글에 적힌 일이 실제로 있었는지는 기록으로 다시 확인하고, 확인하지 못했으면 unknowns에 적는다.\n",
    "공격 기법의 번호는 찾은 글에 있는 것만 쓴다. evidence에는 기록을, references에는 참고한 글을 적는다.\n",
)
HEADER_FIXED = "[참고 지식] 공개 문서의 일반 설명이다. 우리 회사에서 일어난 일의 기록이 아니다."
RELEASE_LINE = "판 {sources} · 적용 {applied}"
NOT_FOUND = "관련 글을 찾지 못함"
REFERENCES_DESC = "참고한 지식 글(5개 이내). 기록이 아니라 kb_search로 찾은 글이다"
REF_DESC = "kb_search 결과의 ref(R로 시작)"
WHY_DESC = "그 글을 무엇에 참고했는지"
MAX_REFERENCES = 5

GUIDE_SHA = hashlib.sha256("".join([*KB_RULES, HEADER_FIXED, RELEASE_LINE, NOT_FOUND, REFERENCES_DESC, REF_DESC, WHY_DESC]).encode("utf-8")).hexdigest()[:12]

# 2단계(5.5절): `kb_related`가 모델에 보일 때만 세 줄 뒤에 한 줄을 더 붙인다(관계가 없는 판이면 위의 세 줄과 바이트까지 같다)
RELATED_RULE = ("kb_related는 kb_search로 찾은 기법을 그 서버에서 확인하려면 어떤 기록을 봐야 하는지와 그 기록을 모으고 있는지를 알려 준다. "
                "상태가 수집안함·차단만·모름이면 그 기록에 흔적이 없다는 것을 아무 일도 없었다는 뜻으로 읽지 않고 unknowns에 적는다.\n")
GUIDE_SHA_RELATED = hashlib.sha256("".join([*KB_RULES, RELATED_RULE, HEADER_FIXED, RELEASE_LINE, NOT_FOUND, REFERENCES_DESC, REF_DESC, WHY_DESC])
                                   .encode("utf-8")).hexdigest()[:12]

_RULE_NO = re.compile(r"(?m)^(\d+)\. ")


def add_rules(text: str, tail: str, related: bool = False) -> str:
    """머리말(`tail` 앞까지가 지침)의 마지막 번호 다음에 세 줄(`related`면 네 줄)을 붙인다. `tail`이 없으면 끝에 붙인다."""
    i = text.find(tail) if tail else -1
    head, rest = (text[:i], text[i:]) if i >= 0 else (text, "")
    n = max((int(x) for x in _RULE_NO.findall(head)), default=0)
    rules = (*KB_RULES, RELATED_RULE) if related else KB_RULES
    return head + "".join(f"{n + k + 1}. {r}" for k, r in enumerate(rules)) + rest


def rules_in(text: str, on, tail: str) -> str:
    """`on`은 참·거짓이나 이 차례의 `kb.invest.KbTurn`(`related`가 참이면 `kb_related` 지침 한 줄을 더한다)."""
    return add_rules(text, tail, bool(getattr(on, "related", False))) if on else text


def with_references(spec):
    """`conclude` 선언에 선택 칸 `references`를 더한 사본. 필수 칸은 그대로다."""
    from .providers import ToolSpec

    params = copy.deepcopy(spec.parameters)
    params["properties"]["references"] = {
        "type": "array", "description": REFERENCES_DESC,
        "items": {"type": "object", "properties": {"ref": {"type": "string", "description": REF_DESC},
                                                   "why": {"type": "string", "description": WHY_DESC}}, "required": ["ref", "why"]}}
    return ToolSpec(spec.name, spec.description, params)


def head_lines(meta: dict | None) -> list[str]:
    """결과 머리 두 줄. `meta`는 `kb/tools.py`의 `counts.kb`(허브가 만든 값)."""
    m = meta or {}
    return [HEADER_FIXED, RELEASE_LINE.format(sources=", ".join(m.get("sources") or []) or "-", applied=m.get("applied_at") or "-")]
