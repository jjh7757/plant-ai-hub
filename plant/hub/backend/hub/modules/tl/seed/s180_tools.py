"""도구 정의(AI 01 4.1절). 원본은 `tl/registry.py`이고 이 표는 화면(H04·H05)이 보여 주기 위한 사본이다."""

from __future__ import annotations

import json

from ..models import TlTool
from ..registry import TOOLS

ORDER = 180


def run(s):
    for t in TOOLS.values():
        s.add(TlTool(tool_cd=t.tool_cd, description=t.description, arg_schema=json.dumps(t.schema, ensure_ascii=False),
                     need_delegation=t.need_delegation, source=t.source, result_grade=t.result_grade, use_yn=True))
