"""05 계측기(`cl`)가 다른 문서에 주는 처리 검사(9.4절). 판정 갈래는 `test_gauge_valid.py`."""

from __future__ import annotations

import inspect
from datetime import date

from mes.modules.cl import services as cl


def test_gauge_valid_implemented_returns_design_keys(db):  # 9.4절 출력의 키. 등록되지 않은 번호도 예외 없이 거짓
    with db() as s:
        r = cl.gauge_valid("TG-NONE", date(2027, 1, 18), session=s)
    assert set(r) == {"valid", "gauge_name", "calib_date", "due_date", "cert_no", "message", "block"} and r["valid"] is False


def test_signature_matches_design():  # 05 9.4: `gauge_valid(gauge_no, d)`, 끝에 `*, session=None`(+ 선택 `notify_ctx` — `CL-BLOCKED`를 막는 쪽이 낼 때)
    got = [(p.name, p.kind.name) for p in inspect.signature(cl.gauge_valid).parameters.values()]
    assert got == [("gauge_no", "POSITIONAL_OR_KEYWORD"), ("d", "POSITIONAL_OR_KEYWORD"), ("session", "KEYWORD_ONLY"), ("notify_ctx", "KEYWORD_ONLY")]
    assert cl.__all__ == ["gauge_valid", "cl_notify_blocked"]
