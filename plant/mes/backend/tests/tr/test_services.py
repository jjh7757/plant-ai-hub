"""06 추적(`tr`)이 다른 문서에 주는 처리 검사(9.3절): 서명, 거절 코드, 빈 색인. 추적 규칙 본문은 `test_trace.py`."""

from __future__ import annotations

import inspect

import pytest

from mes.modules.tr import services as tr


def test_signature_matches_design():  # 06 9.3: 이름·인자 이름·순서는 설계서 그대로, 끝에 `*, session=None`
    for name, first in (("trace_forward", "start"), ("trace_backward", "target")):
        params = list(inspect.signature(getattr(tr, name)).parameters.values())
        assert [p.name for p in params] == [first, "opts", "session"]
        assert params[2].kind is inspect.Parameter.KEYWORD_ONLY and params[2].default is None


def test_kind_names_and_reject():  # 06 7.4·7.5 시작·대상의 종류
    assert tr.FORWARD_KINDS == ("용해번호", "자재Lot", "식별표", "피스", "생산Lot", "용접사", "WPS", "용접재료", "PWHT차지")
    assert tr.BACKWARD_KINDS == ("호기", "생산계획", "생산Lot", "이음")
    e = tr.TrReject("bad_kind", "시작 종류가 아닙니다")
    assert e.code == "bad_kind" and e.message and "bad_kind" in str(e)


@pytest.mark.parametrize("fn,arg", [("trace_forward", {"kind": "계측기", "key": "X"}), ("trace_backward", {"kind": "용해번호", "key": "X"})])
def test_bad_kind(db, fn, arg):  # 06 7.4·7.5: 종류가 목록에 없으면 거절
    with db() as s, pytest.raises(tr.TrReject) as ei:
        getattr(tr, fn)(arg, {}, session=s)
    assert ei.value.code == "bad_kind"


@pytest.mark.parametrize("fn,kind", [("trace_forward", "용해번호"), ("trace_backward", "이음")])
def test_missing_key(db, fn, kind):
    with db() as s, pytest.raises(tr.TrReject) as ei:
        getattr(tr, fn)({"kind": kind, "key": "  "}, session=s)
    assert ei.value.code == "missing_key"


def test_bad_opts(db):  # 06 services.py: from이 to보다 뒤, max_depth 0 이하
    with db() as s:
        with pytest.raises(tr.TrReject) as ei:
            tr.trace_forward({"kind": "용해번호", "key": "X"}, {"from": "2027-02-01", "to": "2027-01-01"}, session=s)
        assert ei.value.code == "bad_opts"
        with pytest.raises(tr.TrReject) as ei:
            tr.trace_forward({"kind": "용해번호", "key": "X"}, {"max_depth": 0}, session=s)
        assert ei.value.code == "bad_opts"


def test_not_found_is_empty_not_error_and_empty_index_warns(db):  # 06 services.py: 못 찾은 것은 거절이 아니라 빈 결과, 색인이 비었으면 warnings
    with db() as s:
        r = tr.trace_forward({"kind": "용해번호", "key": "없는번호"}, {}, session=s)
        assert r["start_nodes"] == [] and r["nodes"] == [] and r["joints"] == [] and r["units"] == [] and r["remains"] == []
        assert r["as_of"] is None and any("비어" in w for w in r["warnings"])
        b = tr.trace_backward({"kind": "이음", "key": "없는이음"}, session=s)
        assert b["target"] is None and b["materials"] == [] and b["nodes"] == []
