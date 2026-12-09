"""03이 등록하는 처리의 자리 (그룹웨어 02 9.4절). 03은 아직 없고 02는 03을 직접 import하지 않는다(개요 5.2절).

03이 자기 모듈을 불러올 때 `register_ap_hook(이름, 함수)`로 등록한다. 등록이 없을 때의 동작(02가 정한 기본값):

| 이름 | 03이 줄 것 | 등록이 없으면 |
|---|---|---|
| `ap_on_absence_change` | `fn(emp_no, kind('시작'·'끝남'), absence{absence_seq, from_date, to_date, delegate_emp_no})` → `{moved, notified}` | 건너뜀. `{moved: 0, notified: 0}` |
| `ap_doc_brief` | `fn(doc_id)` → `{doc_id, doc_no, form_seq, title, status, completed_at, sec_grade}` 또는 None | None(근거 문서를 확인할 수 없음 → 전결 규정 확정이 막힌다) |
| `ap_waiting_steps_of` | `fn(emp_no)` → `[{doc_seq, doc_id, title, form_name, line_kind, since}]` | 빈 목록(차례인 문서 0건) |
| `ap_delegated_actions` | `fn(absence_seq)` → `[{acted_at, doc_id, form_name, title, action, actor_emp_no}]` | 빈 목록(대결 처리 0건) |
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

AP_HOOKS: dict[str, Callable[..., Any]] = {}
NAMES = ("ap_on_absence_change", "ap_doc_brief", "ap_waiting_steps_of", "ap_delegated_actions")
DEFAULTS: dict[str, Any] = {"ap_on_absence_change": {"moved": 0, "notified": 0}, "ap_doc_brief": None,
                            "ap_waiting_steps_of": [], "ap_delegated_actions": []}


def register_ap_hook(name: str, fn: Callable[..., Any] | None) -> None:
    """`fn=None`이면 등록을 지운다(시험용)."""
    if name not in NAMES:
        raise ValueError(f"03 처리 이름이 아닙니다: {name}")
    if fn is None:
        AP_HOOKS.pop(name, None)
    else:
        AP_HOOKS[name] = fn


def call_ap(name: str, *args: Any) -> Any:
    fn = AP_HOOKS.get(name)
    if fn is None:
        d = DEFAULTS[name]
        return dict(d) if isinstance(d, dict) else (list(d) if isinstance(d, list) else d)
    return fn(*args)
