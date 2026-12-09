"""조회 응답에 코드도움 칸의 보이는 코드·이름을 채우는 도우미.

화면 정의 규격 1.2절: `type: help` 칸은 응답에 보이는 코드와 이름이 함께 온다. 이 저장소의 약속은
칸 이름에서 `_seq`를 뗀 앞부분에 `_cd`(사원은 `_no`)와 `_nm`을 붙이는 것이다.
`charge_dept_seq` → `charge_dept_cd`, `charge_dept_nm`. `charge_emp_seq` → `charge_emp_no`, `charge_emp_nm`.

```python
rows = [...dict...]
fill_help(s, rows, "charge_dept_seq", "dept")
```
종류를 더할 때는 자기 모듈에서 `register_lookup("item", DaItem, "item_seq", "item_no", "item_name", code_suffix="_no")`.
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
    from .modules.da.models import DaBizUnit, DaCust, DaDept
    from .modules.hr.models import HrEmp

    register_lookup("biz_unit", DaBizUnit, "biz_unit_seq", "biz_unit_cd", "biz_unit_name")
    register_lookup("dept", DaDept, "dept_seq", "dept_cd", "dept_name")
    register_lookup("emp", HrEmp, "emp_seq", "emp_no", "emp_name", code_suffix="_no")
    register_lookup("cust", DaCust, "cust_seq", "cust_cd", "cust_name")


_register_defaults()
