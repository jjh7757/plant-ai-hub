"""결재 연동 공통 처리의 틀: 문서 종류별 처리 등록 (ERP 01 7.9절, 9.6절).

전자결재문서설정(`sy_appr_doc_cfg`)의 칸이 처리 이름을 가리킨다.

| 칸 | 등록 장식자 | 언제 부르나 | 돌려줄 것 |
|---|---|---|---|
| 출력서비스명 | `@appr_body("이름")` | [결재상신] | `ApprBody` |
| 확정명 | `@appr_confirm("이름")` | 결재 완료(IF-GW-03 완료), [확정재실행] | 처리결과 필드 dict. 실패면 `AppError` |
| 진행명 | `@appr_progress("이름")` | 상신 통지 | 없음 |
| (확정취소) | `@appr_cancel("확정명")` | 확정취소 | 없음. 막을 때 `AppError` |
| (확정 실패 뒤) | `@appr_confirm_failed("확정명")` | 확정 처리가 `AppError`로 실패해 그 쓰기를 되돌린 **뒤**, 같은 바깥 트랜잭션에서 | 없음. 원천 문서에 실패 사유를 남길 때 쓴다 |

```python
@appr_body("PjtBudgetPrint")
def budget_body(session, doc_seq) -> ApprBody: ...

@appr_confirm("예산확정")
def budget_confirm(session, doc_seq, confirmer_user_seq) -> dict:
    ...  # 확정 처리. 확정권한 검사는 하지 않는다(결재가 이미 승인했다, 4.5절)
    return {"budget_no": b.budget_no, "rev": b.rev}
```

등록은 모듈의 `approvals/` 폴더 파일에서 한다(`autodiscover`가 불러온다). 흐름 자체(회차, 잠금,
이벤트 반영, IF-GW-04 회신)는 시스템 쪽 엔진(ERP `modules/sy/appr.py`)이 한다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session


@dataclass
class ApprBody:
    head: list[dict]  # [{key, label, value}]
    spec: dict  # {cols: [{key, label, type}], rows: [...], total: {...}}
    amount: int  # 부가세를 뺀 원화 결재 금액(본문 머리표의 결재금액 칸과 같아야 한다)
    title_values: dict[str, Any] = field(default_factory=dict)  # 제목형식의 {자리표시자} 값
    pjt_no: str | None = None
    pjt_pm_emp_no: str | None = None
    sec_grade: Any = None
    data_origin: Any = None
    attach_group_seq: int | None = None


BODY: dict[str, Callable[[Session, int], ApprBody]] = {}
CONFIRM: dict[str, Callable[[Session, int, int | None], dict | None]] = {}
PROGRESS: dict[str, Callable[[Session, int], None]] = {}
CANCEL: dict[str, Callable[[Session, int, int | None], None]] = {}
# 확정 실패 뒤 처리: (세션, 문서 키, 사유). 확정 처리의 savepoint가 되돌려진 뒤에 부르므로 여기서 쓴 값은 남는다
CONFIRM_FAILED: dict[str, Callable[[Session, int, str], None]] = {}


def _reg(table: dict, name: str):
    def deco(fn):
        if name in table and table[name].__module__ != fn.__module__:
            raise ValueError(f"결재 처리 '{name}'이 이미 등록되어 있습니다({table[name].__module__}).")
        table[name] = fn
        return fn

    return deco


def appr_body(name: str):
    return _reg(BODY, name)


def appr_confirm(name: str):
    return _reg(CONFIRM, name)


def appr_progress(name: str):
    return _reg(PROGRESS, name)


def appr_cancel(name: str):
    return _reg(CANCEL, name)


def appr_confirm_failed(name: str):
    """확정 실패 뒤 처리 등록. 이름은 `@appr_confirm`과 같은 확정명이다.

    ```python
    @appr_confirm_failed("구매품의확정")
    def appro_confirm_failed(session, doc_seq, reason) -> None:
        session.get(PuAppro, doc_seq).confirm_fail_msg = reason[:500]
    ```
    """
    return _reg(CONFIRM_FAILED, name)


def format_title(fmt: str, values: dict[str, Any]) -> str:
    """제목형식 `{문서명}_{부서}_{문서번호}`의 자리표시자를 채운다. 모르는 자리는 빈칸."""
    out = fmt or ""
    for k, v in values.items():
        out = out.replace("{" + k + "}", "" if v is None else str(v))
    import re

    return re.sub(r"\{[^}]*\}", "", out)
