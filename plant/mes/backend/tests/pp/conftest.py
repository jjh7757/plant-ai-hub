"""03 실적 시험의 픽스처. `no_hold`: 05 `hold_check`를 대기 없음으로 바꿔 끼운다(시험 작업지시에는 ITP가 없다).
`no_weld`: 04 `wo_weld_done`을 `done`으로(용접 공정의 공정완료 시험이 04 구현 여부에 흔들리지 않게)."""

from __future__ import annotations

import pytest


@pytest.fixture()
def no_hold(monkeypatch):
    from mes.modules.qi import services as qi_s

    monkeypatch.setattr(qi_s, "hold_check", lambda wo_seq, *, session=None: {"waiting": False, "points": [], "message": ""})


@pytest.fixture()
def weld_done(monkeypatch):
    """04 `wo_weld_done`의 결과를 바꾼다: `weld_done({"done": False, …})`."""
    from mes.modules.wd import services as wd_s

    state = {"v": {"done": True, "welded": 1, "total": 1, "pending_joints": [], "message": ""}}
    monkeypatch.setattr(wd_s, "wo_weld_done", lambda wo_seq, *, session=None: dict(state["v"]))

    def set_(v: dict) -> None:
        state["v"] = v

    return set_
