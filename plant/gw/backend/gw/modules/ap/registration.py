"""앱이 뜰 때 한 번 일어나는 등록(02 `register_ap_hook`, `register_form_usage_check`, `@og_listener`, `@nt_remind_check`).
`jobs/register.py`가 불러오는 것만으로 `install()`이 돈다(`autodiscover`). 여러 번 불러도 겹쳐 걸리지 않는다."""

from __future__ import annotations

from gw.core import og_listener, purge
from gw.modules.al.hooks import register_ap_hook
from gw.modules.fm.services import register_form_usage_check

from . import hooks, reads
from .delegation import ap_on_absence_change
from .org_change import ap_on_org_change
from .view import view_ok

_LISTENER_DONE = False


def install() -> None:
    global _LISTENER_DONE
    register_ap_hook("ap_on_absence_change", ap_on_absence_change)
    register_ap_hook("ap_doc_brief", reads.ap_doc_brief)
    register_ap_hook("ap_waiting_steps_of", reads.ap_waiting_steps_of)
    register_ap_hook("ap_delegated_actions", reads.ap_delegated_actions)
    register_form_usage_check("doc_counts", reads.ap_form_doc_counts)
    # 3.3절 기록 정리: 문서 열람 이력(10년)에 열람·인쇄 기록을 함께 건다. 처리 이력(`ap_action_log`)은 정리 안 함이라 등록하지 않는다(01 3.8절)
    purge("ap_view_log", "viewed_at", "문서 열람 이력")
    purge("ap_print_log", "printed_at", "문서 열람 이력")
    hooks.register_view_check(view_ok)  # 7.6절 열람 판정 → `draft_save`·`ap_submit`의 참조문서 거르기
    if not _LISTENER_DONE:
        og_listener(["퇴직", "휴직", "복직"])(ap_on_org_change)
        _LISTENER_DONE = True
