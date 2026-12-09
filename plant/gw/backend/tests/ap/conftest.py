"""ap 시험 도우미 (상위 `tests/conftest.py`는 고치지 않는다). 03 등록(02 자리·양식 사용 검사)은 시험마다 다시 한다.
04가 없으므로 가짜 `ex_*` 훅(`ex`)을 등록해 연동 문서의 길을 시험한다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from gw.modules.al import hooks as al_hooks
from gw.modules.ap import hooks, registration


@pytest.fixture(autouse=True)
def _ap_registered():
    registration.install()
    saved = dict(hooks.EX_HOOKS)
    hooks.EX_HOOKS.clear()
    hooks.VIEW_CHECK.clear()
    yield
    hooks.EX_HOOKS.clear()
    hooks.EX_HOOKS.update(saved)
    hooks.VIEW_CHECK.clear()


@pytest.fixture()
def ex():
    """가짜 04. `ex.drafts[draft_seq]`에 작성 건을 넣고, `ex.emitted`에 `ex_emit` 호출이 쌓인다. `ex.fail_on = '상신'`이면 그 사건에서 예외."""
    f = SimpleNamespace(drafts={}, emitted=[], fail_on=None, states={})

    def emit(doc_seq, event, actor, comment, ctx):
        if f.fail_on == event:
            raise RuntimeError("ex_emit 실패(시험)")
        f.emitted.append((doc_seq, event, actor, comment, dict(ctx)))

    def draft_get(seq):
        return f.drafts.get(seq)

    def draft_check(seq, user_seq=None, at=None):
        st = f.states.get(seq, "ok")
        return {"ok": st == "ok", "reason": None if st == "ok" else st, "submit_deadline": None}

    hooks.register_ex_hook("ex_emit", emit)
    hooks.register_ex_hook("ex_draft_get", draft_get)
    hooks.register_ex_hook("ex_draft_check", draft_check)
    return f
