"""md seed(`seed/sNNN_*.py`)가 함께 쓰는 값과 도우미. seed 폴더에 두면 실행기가 seed로 모으므로 한 단계 위에 둔다."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime

from plant_common.context import use

from ..sy.services import system_user

# 수신본 행 표시(7.8절 "MES 단독 시험용 seed"): 마지막 수신 요청ID와 원천 변경시각.
# 원천 변경시각은 아주 이르게 둬서, 시험·시연의 수신(`changed_at`)이 건너뛰어지지 않게 한다.
SEED_REQUEST_ID = "SEED"
SEED_CHANGED_AT = datetime(2025, 12, 1, 0, 0, 0)


def received(**values) -> dict:
    """수신본 행의 공통 칸."""
    return {"erp_changed_at": SEED_CHANGED_AT, "if_request_id": SEED_REQUEST_ID, "erp_deleted": False, **values}


@contextmanager
def as_erp(s):
    """수신본 행의 `created_by`를 `SYSTEM-ERP`로 쓰는 문맥."""
    with use(user_seq=system_user("SYSTEM-ERP", session=s), actor_kind="if", actor_label="seed(ERP 수신본 견본)"):
        yield
