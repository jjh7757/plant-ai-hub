"""02 시험의 공용 픽스처. `no_hold`: 05 `hold_check`를 대기 없음으로 바꿔 끼운다(시험 작업지시에는 ITP가 없어 실제 판정은 대기다).
`hold_fake`: 대기할 작업지시를 시험이 고른다."""

from __future__ import annotations

import pytest


@pytest.fixture()
def no_hold(monkeypatch):
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


@pytest.fixture()
def hold_fake(monkeypatch):
    """`hold_fake["waiting"].add(wo_seq)`로 그 작업지시만 H 대기로 만든다. 나머지는 대기 없음."""
    from mes.modules.qi import services as qi_s

    state = {"waiting": set()}
    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {
        "waiting": wo_seq in state["waiting"], "points": [],
        "message": "ITP 미확정 ITP-T-1" if wo_seq in state["waiting"] else ""})
    return state
