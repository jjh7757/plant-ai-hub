"""06 추적(`tr`)이 다른 문서에 주는 처리 검사(9.3절). 두 처리 모두 서명만 있다(뒤 에이전트가 구현하며 이 시험을 바꾼다)."""

from __future__ import annotations

import inspect

import pytest

from mes.modules.tr import services as tr


def test_signature_matches_design():  # 06 9.3: 이름·인자 이름·순서는 설계서 그대로, 끝에 `*, session=None`
    for name, first in (("trace_forward", "start"), ("trace_backward", "target")):
        params = list(inspect.signature(getattr(tr, name)).parameters.values())
        assert [p.name for p in params] == [first, "opts", "session"]
        assert params[2].kind is inspect.Parameter.KEYWORD_ONLY and params[2].default is None


def test_trace_forward_not_implemented(db):  # 06 7.4
    with db() as s, pytest.raises(NotImplementedError, match="06 trace_forward"):
        tr.trace_forward({"kind": "용해번호", "key": "6A2107K"}, {}, session=s)


def test_trace_backward_not_implemented(db):  # 06 7.5
    with db() as s, pytest.raises(NotImplementedError, match="06 trace_backward"):
        tr.trace_backward({"kind": "이음", "key": "HPEV-CW-017"}, session=s)


def test_kind_names_and_reject():  # 06 7.4·7.5 시작·대상의 종류
    assert tr.FORWARD_KINDS == ("용해번호", "자재Lot", "식별표", "피스", "생산Lot", "용접사", "WPS", "용접재료", "PWHT차지")
    assert tr.BACKWARD_KINDS == ("호기", "생산계획", "생산Lot", "이음")
    e = tr.TrReject("bad_kind", "시작 종류가 아닙니다")
    assert e.code == "bad_kind" and e.message and "bad_kind" in str(e)
