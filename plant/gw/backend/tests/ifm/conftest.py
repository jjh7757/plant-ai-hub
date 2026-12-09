"""ifm 시험 공통: 시험이 끝나면 시험용 수신 주소·결과 리스너·알림 훅을 비운다(다른 시험에 새지 않게)."""

from __future__ import annotations

import pytest

from gw.modules.ifm import inbound, notify, outbound


@pytest.fixture(autouse=True)
def _clean_registry():
    before_ep = dict(inbound.ENDPOINTS)
    before_ls = {k: list(v) for k, v in outbound.LISTENERS.items()}
    notified: list = []
    notify.NOTIFY_HOOKS.append(lambda rule, ctx: notified.append((rule, ctx)))
    yield notified
    notify.NOTIFY_HOOKS.clear()
    inbound.ENDPOINTS.clear()
    inbound.ENDPOINTS.update(before_ep)
    outbound.LISTENERS.clear()
    outbound.LISTENERS.update(before_ls)


@pytest.fixture()
def notified(_clean_registry):
    return _clean_registry
