"""앱이 뜰 때 한 번 일어나는 등록: 03이 부르는 04의 처리(`register_ex_hook`)와 02가 부르는 처리(`register_form_usage_check`).
`jobs/register.py`가 불러오는 것만으로 `install()`이 돈다(`autodiscover`). 여러 번 불러도 겹쳐 걸리지 않는다.

등록하는 것: `ex_draft_get`·`ex_draft_check`·`ex_emit`·`ex_source_of`·`ex_result_of`·`ex_rounds_of`·`ex_notify_state`(03), `ex_form_open_drafts`→`open_drafts`·
`ex_is_erp_form`→`is_erp`(02). IF-GW-03 송신 결과 리스너와 IF-GW-04·05 수신 주소는 `interfaces/`가 불러올 때 등록된다.
"""

from __future__ import annotations

from gw.core import purge
from gw.modules.ap.hooks import register_ex_hook
from gw.modules.fm.services import register_form_usage_check

from . import drafts, events, results, status


def install() -> None:
    register_ex_hook("ex_draft_get", drafts.ex_draft_get)
    register_ex_hook("ex_draft_check", drafts.ex_draft_check)
    register_ex_hook("ex_emit", events.ex_emit)
    register_ex_hook("ex_source_of", status.ex_source_of)
    register_ex_hook("ex_result_of", results.ex_result_of)
    register_ex_hook("ex_rounds_of", status.ex_rounds_of)
    register_ex_hook("ex_notify_state", events.ex_notify_state)
    # 3.5절 기록 정리: 작성 화면 열기 기록(2년)과 IF-GW-02 받기 거절(연동 기록 1년). `ex_event`·`ex_reply`·`ex_link`는 결재 문서의 일부라 정리하지 않는다
    purge("ex_open_log", "opened_at", "작성 화면 열기 기록")
    purge("ex_draft_reject", "received_at", "연동 기록")
    register_form_usage_check("open_drafts", drafts.ex_form_open_drafts)
    register_form_usage_check("is_erp", drafts.ex_is_erp_form)
