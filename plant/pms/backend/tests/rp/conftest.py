"""06 테스트는 자기 프로젝트(P1 견본 등)만으로 집계·대시보드 숫자를 본다. 시연 seed(`HRS-260202-001`과 ERP가 보낸 다른 네 프로젝트)의 집계·비용·공수 행은 지우고,
일별 집계가 시연 프로젝트를 대상으로 삼지 않게 02 `list_projects`에서 뺀다(시연 프로젝트의 06 숫자는 `tests/test_demo_seed.py`가 본다)."""

import pytest
from sqlalchemy import delete, select

from pms.db import Base

DEMO_NO = "HRS-260202-001"
# ERP가 실제로 보낸 시연 프로젝트 다섯(시연 seed). 06 시험은 자기 프로젝트만 본다
DEMO_NOS = {DEMO_NO, "BLR-260701-002", "HRS-260901-001", "HRS-261211-001", "HRS-250502-001"}


@pytest.fixture(autouse=True)
def _without_demo_in_rp(app, db, monkeypatch):
    from pms.modules.pj import services as pj

    with db() as s:
        for t in reversed(Base.metadata.sorted_tables):
            if t.name.startswith(("rp_", "ct_", "rs_")):
                s.execute(delete(t))
    orig = pj.list_projects
    monkeypatch.setattr(pj, "list_projects", lambda *a, **kw: [r for r in orig(*a, **kw) if r["erp_pjt_no"] not in DEMO_NOS])
    yield
