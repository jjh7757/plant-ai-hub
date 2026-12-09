"""조회 응답에 코드도움 칸의 보이는 코드·이름을 채우는 도우미(ERP `erp/lookups.py`와 같은 약속).

`type: help` 칸 `xxx_seq`의 응답에는 `xxx_cd`(작업자·품목은 `xxx_no`)와 `xxx_nm`이 함께 온다(화면 정의 규격 2.5절).

```python
from mes.lookups import fill_help
fill_help(s, rows, "plant_seq", "plant")        # plant_cd, plant_nm
fill_help(s, rows, "leader_worker_seq", "worker")  # leader_worker_no, leader_worker_nm
```
종류를 더할 때는 자기 모듈에서 `register_lookup("wps", WdWps, "wps_seq", "wps_no", "wps_name", code_suffix="_no")`.
기본 종류: plant, worker, crew, wc, dept, cust, item, proc (모두 md 테이블).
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
    from .modules.md.models import MdCrew, MdCust, MdDept, MdItem, MdPlant, MdProc, MdWorkcenter, MdWorker

    register_lookup("plant", MdPlant, "plant_seq", "biz_unit_cd", "plant_name")
    register_lookup("worker", MdWorker, "worker_seq", "emp_no", "worker_name", code_suffix="_no")
    register_lookup("crew", MdCrew, "crew_seq", "crew_cd", "crew_name")
    register_lookup("wc", MdWorkcenter, "wc_seq", "wc_cd", "wc_name")
    register_lookup("dept", MdDept, "dept_seq", "dept_cd", "dept_name")
    register_lookup("cust", MdCust, "cust_seq", "cust_cd", "cust_name")
    register_lookup("item", MdItem, "item_seq", "item_no", "item_name", code_suffix="_no")
    register_lookup("proc", MdProc, "proc_seq", "proc_cd", "proc_name")


_register_defaults()
