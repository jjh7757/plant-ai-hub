"""본문이 아직 없는 "다른 모듈이 부르는 처리"(`@pending`)는 2차 것만 남아 있어야 한다(`pms/pending.py`).

1차 범위의 처리에 `@pending`이 남아 있으면 그 처리를 부르는 쪽은 "아무 일도 없었다" 기본값을 받는다 — 테스트는 통과해도 기능은 빈 것이다.
"""

from __future__ import annotations

import importlib

from pms.pending import PENDING

# 2차 범위라 서명만 둔 처리(설계서: 02 9.2절 `insert_tasks` = 05-12 모듈 일괄 생성, 06 3.5절 `rp_load_calc`·`rp_weekly_remind`)
PHASE2 = {
    "pms.modules.pj.services.insert_tasks",
    "pms.modules.rp.services.rp_load_calc",
    "pms.modules.rp.services.rp_weekly_remind",
}


def test_only_phase2_services_are_pending():
    for m in ("sy", "pj", "wk", "gr", "mf", "rp"):
        importlib.import_module(f"pms.modules.{m}.services")
    assert set(PENDING) == PHASE2
