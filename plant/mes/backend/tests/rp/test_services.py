"""06 현황(`rp`)은 다른 문서에 주는 처리가 없다(9.3절 표에 `rp` 행이 없다). 이 폴더의 `services.py`도 만들지 않는다."""

from __future__ import annotations

import importlib.util


def test_rp_gives_no_services():  # 06 9.3
    assert importlib.util.find_spec("mes.modules.rp.services") is None
