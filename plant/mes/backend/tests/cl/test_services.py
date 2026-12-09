"""05 계측기(`cl`)가 다른 문서에 주는 처리 검사(9.4절). `gauge_valid`는 서명만 있다(뒤 에이전트가 구현하며 이 시험을 바꾼다)."""

from __future__ import annotations

import inspect
from datetime import date

import pytest

from mes.modules.cl import services as cl


def test_gauge_valid_not_implemented(db):  # 서명만 둔 처리
    with db() as s:
        with pytest.raises(NotImplementedError, match="gauge_valid"):
            cl.gauge_valid("PG-018", date(2027, 1, 18), session=s)


def test_signature_matches_design():  # 05 9.4: `gauge_valid(gauge_no, d)`, 끝에 `*, session=None`
    got = [(p.name, p.kind.name) for p in inspect.signature(cl.gauge_valid).parameters.values()]
    assert got == [("gauge_no", "POSITIONAL_OR_KEYWORD"), ("d", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY")]
    assert cl.__all__ == ["gauge_valid"]
