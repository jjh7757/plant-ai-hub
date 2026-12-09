"""사용자정의코드 (ERP 개요 4.5절, ERP 01 6.5절).

상태·구분 칸에는 `"확정"` 같은 이름을 박지 않고 코드값을 저장한다.

```python
from plant_common.codes import code, code_name
row.status = code("1018", "확정")      # → "1018002"
code_name(row.status)                  # → "확정"
codes_of("1018")                       # → [{"code", "name", "sort_order", "use_yn"}, ...]
```

코드는 처음 쓸 때 한 번 읽어 기억한다. 코드를 고치는 화면은 저장 뒤 `invalidate()`를 부른다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db.engine import current_session, has_current_session
from .system import cfg

_by_name: dict[tuple[str, str], str] = {}
_by_code: dict[str, str] = {}
_lists: dict[str, list[dict]] = {}
_loaded = False


def invalidate() -> None:
    global _loaded
    _by_name.clear()
    _by_code.clear()
    _lists.clear()
    _loaded = False


def _load(session: Session | None) -> None:
    global _loaded
    if _loaded:
        return
    c = cfg()
    b = c.b("minor_code")
    own = None
    if session is None:
        if has_current_session():
            session = current_session()
        else:
            own = session = c.database.new_session()
    try:
        order = [b.col("major")]
        if b.has("sort_order"):
            order.append(b.col("sort_order"))
        order.append(b.col("code"))
        for row in session.scalars(select(b.model).order_by(*order)):
            cd = b.get(row, "code").strip()
            major = cd[:4]
            name = b.get(row, "name")
            _by_name[(major, name)] = cd
            _by_code[cd] = name
            _lists.setdefault(major, []).append(
                {
                    "code": cd,
                    "name": name,
                    "sort_order": b.get(row, "sort_order"),
                    "use_yn": bool(b.get(row, "use_yn", True)),
                }
            )
        _loaded = True
    finally:
        if own is not None:
            own.close()


def code(major_cd: str, name: str, *, session: Session | None = None) -> str:
    """대분류와 소분류 이름으로 코드값을 찾는다. 없으면 오류(설계서와 seed가 어긋난 것)."""
    _load(session)
    try:
        return _by_name[(major_cd, name)]
    except KeyError:
        invalidate()
        _load(session)
        try:
            return _by_name[(major_cd, name)]
        except KeyError:
            raise LookupError(f"사용자정의코드 {major_cd}에 '{name}'이 없습니다.") from None


def code_or_none(major_cd: str, name: str | None, *, session: Session | None = None) -> str | None:
    if not name:
        return None
    try:
        return code(major_cd, name, session=session)
    except LookupError:
        return None


def code_name(cd: str | None, *, session: Session | None = None) -> str | None:
    if not cd:
        return None
    _load(session)
    return _by_code.get(cd.strip())


def codes_of(major_cd: str, *, session: Session | None = None, only_used: bool = False) -> list[dict]:
    _load(session)
    rows = _lists.get(major_cd, [])
    return [r for r in rows if r["use_yn"]] if only_used else list(rows)


def is_code_of(cd: str | None, major_cd: str) -> bool:
    return bool(cd) and cd.startswith(major_cd) and code_name(cd) is not None
