"""04(ERP 연동)가 등록하는 처리의 자리와 열람 판정의 자리 (그룹웨어 03 9.4절). 견본은 `al/hooks.py`.

04의 모듈(`gw.modules.ex`)은 직접 import하지 않는다(개요 5.2절). 04가 자기 모듈을 불러올 때 `register_ex_hook(이름, 함수)`로 등록한다.
등록이 없을 때의 동작(03이 정한 기본값):

| 이름 | 04가 줄 것 | 등록이 없으면 |
|---|---|---|
| `ex_draft_get` | `fn(draft_seq)` → 작성 건 dict(9.4절 표) 또는 None | **오류**(연동 작성은 04 없이 못 한다) |
| `ex_draft_check` | `fn(draft_seq, user_seq=None, at=None)` → `{ok, reason, submit_deadline}` | **오류** |
| `ex_emit` | `fn(doc_seq, event, actor_emp_no, comment, ctx)` → 없음. 실패하면 예외 | 아무것도 안 함(일반 문서와 같다) |
| `ex_source_of` | `fn(doc_seq)` → dict 또는 None | None |
| `ex_result_of` | `fn(doc_seq)` → 회신 목록 | 빈 목록 |
| `ex_rounds_of` | `fn(doc_seq)` → 회차 목록 | 빈 목록 |
| `ex_notify_state` | `fn(doc_seq)` → dict 또는 None | None(일반 문서) |
| `ex_is_erp_form` | `fn(form_seq)` → `{is_erp, doc_kind_cd, map_use}` | `{is_erp: False}` |

열람 판정(7.6절 `ap_can_view`)은 다음 에이전트가 만든다. 만들면 `register_view_check(fn)`으로 이어 붙인다. `fn(doc_seq, emp_no)` → 참/거짓.
등록이 없으면 상신 때 참조문서를 거르지 않는다(보고).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from plant_common.errors import Invalid

EX_HOOKS: dict[str, Callable[..., Any]] = {}
NAMES = ("ex_draft_get", "ex_draft_check", "ex_emit", "ex_source_of", "ex_result_of", "ex_rounds_of", "ex_notify_state",
         "ex_is_erp_form")
REQUIRED = ("ex_draft_get", "ex_draft_check")
DEFAULTS: dict[str, Any] = {"ex_emit": None, "ex_source_of": None, "ex_result_of": [], "ex_rounds_of": [],
                            "ex_notify_state": None,
                            "ex_is_erp_form": {"is_erp": False, "doc_kind_cd": None, "map_use": None}}

VIEW_CHECK: list[Callable[[int, str], bool]] = []


def register_ex_hook(name: str, fn: Callable[..., Any] | None) -> None:
    """`fn=None`이면 등록을 지운다(시험용)."""
    if name not in NAMES:
        raise ValueError(f"04 처리 이름이 아닙니다: {name}")
    if fn is None:
        EX_HOOKS.pop(name, None)
    else:
        EX_HOOKS[name] = fn


def has_ex(name: str) -> bool:
    return name in EX_HOOKS


def call_ex(name: str, *args: Any, **kw: Any) -> Any:
    fn = EX_HOOKS.get(name)
    if fn is None:
        if name in REQUIRED:
            raise Invalid(f"ERP 연동 처리({name})가 등록되어 있지 않아 연동 작성을 할 수 없습니다.")
        d = DEFAULTS[name]
        return dict(d) if isinstance(d, dict) else (list(d) if isinstance(d, list) else d)
    return fn(*args, **kw)


def register_view_check(fn: Callable[[int, str], bool] | None) -> None:
    VIEW_CHECK.clear()
    if fn is not None:
        VIEW_CHECK.append(fn)


def view_ok(doc_seq: int, emp_no: str) -> bool:
    """등록된 열람 판정이 있으면 그 답, 없으면 참(상신 때 참조문서를 거르지 않는다)."""
    return VIEW_CHECK[0](doc_seq, emp_no) if VIEW_CHECK else True
