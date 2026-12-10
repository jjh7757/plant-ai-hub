"""조회 응답에 코드도움 칸의 보이는 코드·이름을 채우는 도우미.

화면 정의 규격 1.2절: `type: help` 칸은 응답에 보이는 코드와 이름이 함께 온다. 이 저장소의 약속은
칸 이름에서 `_seq`를 뗀 앞부분에 `_cd`(사용자는 `_no`)와 `_nm`을 붙이는 것이다.
`resp_dept_seq` → `resp_dept_cd`, `resp_dept_nm`. `pm_user_seq` → `pm_user_no`, `pm_user_nm`.

```python
rows = [...dict...]
fill_help(s, rows, "resp_dept_seq", "dept")
```
종류를 더할 때는 자기 모듈에서 `register_lookup("project", PjProject, "pjt_seq", "pjt_no", "pjt_name", code_suffix="_no")`.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass
class Lookup:
    model: type
    seq: str
    cd: str
    nm: str
    code_suffix: str = "_cd"


LOOKUPS: dict[str, Lookup] = {}


def register_lookup(kind: str, model: type, seq: str, cd: str, nm: str, *, code_suffix: str = "_cd") -> None:
    LOOKUPS[kind] = Lookup(model, seq, cd, nm, code_suffix)


def base_of(field: str) -> str:
    return field[:-4] if field.endswith("_seq") else field


def fill_help(s: Session, rows: list[dict], field: str, kind: str) -> list[dict]:
    lk = LOOKUPS[kind]
    ids = {r.get(field) for r in rows if r.get(field) is not None}
    found = {}
    if ids:
        col = getattr(lk.model, lk.seq)
        for obj in s.scalars(select(lk.model).where(col.in_(ids))):
            found[getattr(obj, lk.seq)] = (getattr(obj, lk.cd), getattr(obj, lk.nm))
    base = base_of(field)
    for r in rows:
        cd, nm = found.get(r.get(field), (None, None))
        r[f"{base}{lk.code_suffix}"] = cd
        r[f"{base}_nm"] = nm
    return rows


def _register_defaults() -> None:
    from .modules.sy.models import SyBizUnit, SyDept, SyUser

    register_lookup("biz_unit", SyBizUnit, "biz_unit_seq", "biz_unit_cd", "biz_unit_name")
    register_lookup("dept", SyDept, "dept_seq", "dept_cd", "dept_name")
    # 사용자의 보이는 코드는 사번(= 사용자ID `login_id`)이다. 칸 이름 규칙은 `_no`(user_seq → user_no, user_nm)
    register_lookup("user", SyUser, "user_seq", "login_id", "user_name", code_suffix="_no")


_register_defaults()
