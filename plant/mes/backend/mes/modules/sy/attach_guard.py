"""첨부 묶음이 달린 문서의 공장·등급 가드 (MES 01 7.11절, 12절 2026-12-10 행).

첨부 API(`attach_api`)와 POP 첨부 쪽 이미지(`pop/docs.py`)는 묶음이 "그 화면 표의 문서 것"인지만 보지 않고, **그 문서가
사용자의 데이터 범위 안에 있는지**도 본다.

- 관리 화면: 문서의 공장이 읽기 공장(목록·내려받기·보기) / 쓰기 공장(올리기·삭제) 안이어야 하고, 문서 등급이 열람 상한 이하여야 한다.
- POP: 문서의 공장이 단말의 공장이어야 하고(공장 칸이 없는 문서는 생략), 문서 등급이 작업자의 열람 상한 이하여야 한다.
  POP이 첨부 쪽 이미지를 내주는 표만 `register_attach_guard(..., pop=True)`로 열어 둔다(그 밖의 표는 POP에서 닫힘).

## 모듈이 하는 일

원천 표마다 "문서 행 → (공장, 등급)"을 푸는 함수를 `{약칭}/attach_guard.py`에 등록하고, 그 모듈의 `__init__.py` 또는
`screens/__init__.py`에서 import 한다.

```python
from ..sy.attach_guard import DocScope, register_attach_guard

def _gauge_doc(s, doc):                       # doc: 문서 행 dict. 추가 조건은 여기서 Forbidden을 던진다
    g = s.get(ClGauge, doc["gauge_seq"])
    return DocScope(plant_seq=g.plant_seq) if g else None   # None = 풀 수 없음 → 닫힘

register_attach_guard("cl_calib", _gauge_doc)
```

`DocScope`의 선택 칸(2026-12-10 더함, 추가만): `locked`(바꿀 수 없는 이유 문구. 있으면 올리기·삭제가 409로 이 문구를 돌려준다. 읽기는 그대로. None이면 열림),
`need_func`(올리기·삭제에 필요한 기능코드. 없으면 403. 화면 권한과 별개로 그 문서가 속한 모듈의 기능 권한을 본다).
파일 하나 단위로 삭제 표시를 막아야 하면(발행본이 가리키는 파일 등) `register_delete_guard(fn)`을 등록한다: `fn(s, group_seq, serl)`이 문구를 돌려주면 그 파일은 삭제 표시할 수 없다(409).

등록이 없는 표는 그 표의 칸으로 자동 판정한다: `plant_seq`·`sec_grade` 칸이 있으면 그것으로, 둘 다 없으면 닫는다(403).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Mapping

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from plant_common.errors import Conflict, Forbidden

from ...db import Base
from .services import can_view_doc, data_scope, has_func


@dataclass(frozen=True)
class DocScope:
    """문서가 놓인 범위. `plant_seq`가 None이면 공장 구분이 없는 문서(등급만 본다)."""

    plant_seq: int | None = None
    sec_grade: str | None = None
    locked: str | None = None  # 닫힌 문서(발행·무효 등): 이유 문구. 올리기·삭제를 409로 막는다
    need_func: str | None = None  # 올리기·삭제에 필요한 기능코드


Resolver = Callable[[Session, Mapping], "DocScope | None"]
_GUARDS: dict[str, tuple[Resolver | None, bool]] = {}


DeleteGuard = Callable[[Session, int, int], "str | None"]
_DELETE_GUARDS: list[DeleteGuard] = []


def register_delete_guard(fn: DeleteGuard) -> None:
    """파일 단위 삭제 가드 등록(중복 등록은 한 번만). `fn(s, group_seq, serl)`이 문구를 돌려주면 그 파일은 삭제 표시를 할 수 없다."""
    if fn not in _DELETE_GUARDS:
        _DELETE_GUARDS.append(fn)


def delete_blocked(s: Session, group_seq: int, serl: int) -> str | None:
    """등록된 삭제 가드 중 하나라도 막으면 그 문구, 아니면 None."""
    for fn in _DELETE_GUARDS:
        why = fn(s, group_seq, serl)
        if why:
            return why
    return None


def register_attach_guard(src_table: str, fn: Resolver | None = None, *, pop: bool = False) -> None:
    """원천 표의 "문서 행 → `DocScope`" 풀이를 등록한다. `fn`이 None이면 자동 판정(표의 `plant_seq`·`sec_grade` 칸).
    `pop=True`면 POP 첨부 쪽 이미지에서도 이 표의 묶음을 연다."""
    _GUARDS[src_table] = (fn, pop)


def file_key_cols(table) -> list:
    """첨부 묶음 칸: 이름이 `attach_group_seq`로 끝나는 모든 칸."""
    return [c for c in table.c if c.name.endswith("attach_group_seq")]


def find_doc(s: Session, table_name: str, group_seq: int) -> dict | None:
    """묶음이 달린 문서 행(없으면 None)."""
    t = Base.metadata.tables.get(table_name)
    if t is None:
        return None
    cols = file_key_cols(t)
    if not cols:
        return None
    row = s.execute(select(t).where(or_(*[c == group_seq for c in cols]))).mappings().first()
    return dict(row) if row else None


def doc_scope(s: Session, table_name: str, doc: Mapping, group_seq: int | None = None) -> DocScope:
    """문서의 범위. 풀 수 없으면 403(닫는 쪽). 한 문서에 묶음이 여럿이면(본문·발췌본) 풀이 함수가 `doc["_group_seq"]`로 어느 묶음인지 안다."""
    fn = _GUARDS.get(table_name, (None, False))[0]
    if fn is not None:
        sc = fn(s, {**doc, "_group_seq": group_seq})
    elif "plant_seq" in doc or "sec_grade" in doc:
        sc = DocScope(plant_seq=doc.get("plant_seq"), sec_grade=doc.get("sec_grade"))
    else:
        sc = None
    if sc is None:
        raise Forbidden("이 문서의 공장·등급을 알 수 없어 첨부를 열 수 없습니다.")
    return sc


def assert_admin_scope(s: Session, user, table_name: str, doc: Mapping | None, *, write: bool, group_seq: int | None = None) -> None:
    """관리 화면: 문서 공장이 데이터 범위(읽기 또는 쓰기) 안, 문서 등급이 열람 상한 이하. 문서가 없으면(새 묶음) 통과."""
    if not doc:
        return
    sc = doc_scope(s, table_name, doc, group_seq)
    if sc.plant_seq is not None:
        allowed = data_scope(user, "공장", session=s)["write" if write else "read"]
        if sc.plant_seq not in allowed:
            raise Forbidden(f"이 문서 공장의 첨부를 {'바꿀' if write else '볼'} 데이터 권한이 없습니다.")
    if sc.sec_grade and can_view_doc(user, sc.sec_grade, "관리화면", session=s).result == "거부":
        raise Forbidden("문서 등급이 열람 상한을 넘습니다.")
    if write:
        if sc.locked:
            raise Conflict(sc.locked)
        if sc.need_func and not has_func(user, sc.need_func, session=s):
            raise Forbidden(f"기능 권한({sc.need_func})이 없어 이 문서의 첨부를 바꿀 수 없습니다.")


def assert_pop_scope(s: Session, group_seq: int, src_table: str | None, worker_seq: int, term_plant_seq: int) -> None:
    """POP: 묶음의 문서가 이 단말의 공장이고 작업자의 열람 상한 이하. POP이 여는 표가 아니거나 문서를 못 찾으면 403.
    `src_table`이 없는 묶음(시드 등)은 POP이 여는 표에서 찾는다."""
    open_tables = [t for t, (_fn, pop) in _GUARDS.items() if pop]
    cands = [src_table] if src_table else open_tables
    for tn in cands:
        if tn not in open_tables:
            continue
        doc = find_doc(s, tn, group_seq)
        if doc is None:
            continue
        sc = doc_scope(s, tn, doc, group_seq)
        if sc.plant_seq is not None and sc.plant_seq != term_plant_seq:
            raise Forbidden("이 단말 공장의 문서가 아닙니다.")
        if sc.sec_grade and can_view_doc(worker_seq, sc.sec_grade, "POP", session=s).result == "거부":
            raise Forbidden("문서 등급이 열람 상한을 넘습니다.")
        return
    raise Forbidden("POP에서 열 수 없는 첨부입니다.")
