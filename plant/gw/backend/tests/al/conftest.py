"""al 시험 도우미 (상위 `tests/conftest.py`는 고치지 않는다).

- 알림 자리(`NOTIFY_HOOKS`)와 03 등록 자리(`AP_HOOKS`)는 시험마다 비운다.
- `notices`: `_notify`가 불린 자리를 모은다(`{rule_cd, recipients, target, params, dedup_key}`).
- `ap`: 03을 흉내 낸다(`register_ap_hook`). `ap.waiting[emp_no]`·`ap.briefs[doc_id]`·`ap.actions[absence_seq]`를 채우고 `ap.absence_calls`를 본다.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from gw.modules.al import hooks, notify


@pytest.fixture(autouse=True)
def _isolate_al():
    saved_ap, saved_hooks = dict(hooks.AP_HOOKS), list(notify.NOTIFY_HOOKS)
    hooks.AP_HOOKS.clear()
    notify.NOTIFY_HOOKS.clear()
    yield
    hooks.AP_HOOKS.clear()
    hooks.AP_HOOKS.update(saved_ap)
    notify.NOTIFY_HOOKS[:] = saved_hooks


@pytest.fixture()
def notices():
    got: list[dict] = []
    notify.NOTIFY_HOOKS.append(lambda rule_cd, ctx: got.append({"rule_cd": rule_cd, **{k: v for k, v in ctx.items() if k != "session"}}))
    return got


@pytest.fixture()
def ap():
    f = SimpleNamespace(absence_calls=[], waiting={}, briefs={}, actions={}, moved=0)

    def on_change(emp_no, kind, absence):
        f.absence_calls.append((emp_no, kind, dict(absence)))
        return {"moved": f.moved, "notified": f.moved}

    hooks.register_ap_hook("ap_on_absence_change", on_change)
    hooks.register_ap_hook("ap_doc_brief", lambda doc_id: f.briefs.get(doc_id))
    hooks.register_ap_hook("ap_waiting_steps_of", lambda emp_no: list(f.waiting.get(emp_no, [])))
    hooks.register_ap_hook("ap_delegated_actions", lambda seq: list(f.actions.get(seq, [])))
    return f
