"""06 현황(`rp`) 시험의 픽스처. `no_hold`: 05 `hold_check`를 대기 없음으로 바꿔 끼운다(시험 작업지시에는 ITP가 없어 그대로면 모두 `ITP 미확정` 대기다).
`hold_for(wo_nos)`: 그 작업지시만 대기로 만든다."""

from __future__ import annotations

import pytest

from plant_common import clock

from .helpers import NOW


@pytest.fixture(autouse=True)
def frozen():
    """시각을 2027-01-19 10:00(오늘)으로 고정한다. 그보다 앞 날이 `지난 날`이다. conftest가 테스트 끝에 푼다."""
    clock.set_frozen(NOW)


@pytest.fixture(autouse=True)
def no_hold(monkeypatch):
    from mes.modules.rp import calc_services as calc

    monkeypatch.setattr(calc, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


@pytest.fixture()
def hold_for(monkeypatch):
    from mes.modules.rp import calc_services as calc
    from mes.modules.wo.models import WoWorkorder

    def set_(wo_nos: set[str]) -> None:
        def fake(wo_seq, *, session=None):
            w = session.get(WoWorkorder, wo_seq)
            if w.erp_wo_no in wo_nos:
                return {"waiting": True, "message": "H 포인트 대기: 용접부 육안(자체)",
                        "points": [{"act_name": "용접부 육안", "insp_party": None, "point_kind": None, "req_no": "QR-T-1"}]}
            return {"waiting": False, "points": [], "message": ""}

        monkeypatch.setattr(calc, "hold_check", fake)

    return set_
