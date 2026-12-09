"""일일 알림 규칙 MF-02·MF-04의 대상 추출 처리 등록 (설계서 05 7.8절, 01 4.7절). 09:00 `NT.DAILY`가 규칙의 `extractor` 칸 이름(seed `s520_rules.py`)으로 부른다.

본문은 `services.mf_extract_mat_alert`·`mf_extract_due_soon`(`mat_alert.py`·`due.py`)이다. MF-03은 `MF.DAILY`가 `nt_put`으로 직접 넣는다.
"""

from __future__ import annotations

from datetime import date

from plant_common.db.engine import current_session

from ...sy.notify import nt_extractor
from .. import services


@nt_extractor("mf_extract_mat_alert")
def mat_alert_targets(base_date: date) -> list[tuple]:
    return services.mf_extract_mat_alert(current_session(), base_date=base_date)


@nt_extractor("mf_extract_due_soon")
def due_soon_targets(base_date: date) -> list[tuple]:
    return services.mf_extract_due_soon(current_session(), base_date=base_date)
