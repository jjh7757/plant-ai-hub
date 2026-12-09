"""코드도움 등록과 검색 (화면 정의 규격 2절 `GET /api/v1/sy/codehelp/{종류}`).

종류 하나 = `modules/{약칭}/codehelps/{종류}.py` 한 파일.

```python
@codehelp("cust", columns=[("cust_cd", "거래처코드"), ("cust_name", "거래처명"), ("biz_reg_no", "사업자번호")],
          value="cust_seq")
def cust_help(h: HelpRequest) -> list[dict]:
    q = select(DaCust).where(DaCust.trade_status == code("1104", "거래중"))
    if h.q:
        q = q.where(DaCust.cust_name.contains(h.q) | DaCust.cust_cd.contains(h.q))
    return [{"cust_seq": c.cust_seq, "cust_cd": c.cust_cd, "cust_name": c.cust_name, ...} for c in h.session.scalars(q.limit(h.limit))]
```

- 응답의 행에는 내부 키(`value`), 보이는 코드, 이름이 모두 있어야 한다. 화면 틀은 `help_map`으로 그 값들을 화면 항목에 채운다.
- 사용 중지·거래중지·중지 품목·종료 부서·퇴직 사원은 새 입력의 코드도움에 내지 않는다(ERP 01 5.0절).
- 코드권한(7.2절, 2차)이 걸리면 `h.code_auth`로 거른다. 1차는 항상 None(제한 없음)이다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from ..web.principal import Principal


@dataclass
class HelpRequest:
    session: Session
    user: Principal
    q: str
    program_id: str | None
    ctx: dict[str, Any]
    limit: int = 200
    # 코드권한으로 허용된 값의 집합(None = 제한 없음). 2차에 코드권한 판정이 채운다(ERP 01 7.2절).
    code_auth: set[int] | None = None


@dataclass
class HelpDef:
    kind: str
    columns: list[tuple[str, str]]
    value: str
    fn: Callable[[HelpRequest], list[dict]]
    code_auth_kind: str | None = None
    meta: dict = field(default_factory=dict)


HELPS: dict[str, HelpDef] = {}


def codehelp(kind: str, *, columns: list[tuple[str, str]], value: str, code_auth_kind: str | None = None):
    """코드도움 장식자. `code_auth_kind`: 이 코드에 걸 수 있는 코드권한 종류 이름(예 "거래처")."""

    def deco(fn: Callable[[HelpRequest], list[dict]]):
        if kind in HELPS and HELPS[kind].fn.__module__ != fn.__module__:
            raise ValueError(f"코드도움 '{kind}'가 이미 등록되어 있습니다({HELPS[kind].fn.__module__}).")
        HELPS[kind] = HelpDef(kind, columns, value, fn, code_auth_kind)
        return fn

    return deco


def search(kind: str, req: HelpRequest) -> dict:
    from ..errors import NotFound
    from .values import to_json_value

    h = HELPS.get(kind)
    if h is None:
        raise NotFound(f"코드도움 '{kind}'가 없습니다.")
    rows = h.fn(req)
    return {
        "columns": [{"name": n, "label": label} for n, label in h.columns],
        "value": h.value,
        "rows": [to_json_value(r) for r in rows],
    }
