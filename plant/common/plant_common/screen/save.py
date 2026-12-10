"""저장 도우미 (화면 정의 규격 2.2절).

- 저장 한 번 = 트랜잭션 하나. 라우터가 열고 닫는다. 화면 코드는 커밋하지 않는다.
- 읽기 전용 항목은 요청 값을 믿지 않는다: `apply()`가 `readonly` 칸을 건너뛴다.
- `key_edit` 칸은 새 행에서만 바뀐다.
- 머리의 `updated_at`이 DB와 다르면 409(`check_updated_at`).
- 머리 + 시트: `save_rows()`가 `_state` A/U/D를 처리한다.

```python
cust = s.get(DaCust, head["cust_seq"]) if head.get("cust_seq") else DaCust()
check_updated_at(cust, head.get("updated_at"))
apply(cust, head, self.head.fields, is_new=cust.cust_seq is None)
s.add(cust); s.flush()
save_rows(s, DaCustPerson, sheets.get("person", []), parent={"cust_seq": cust.cust_seq},
          fields=self.sheet("person").columns, block="person")
```
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session, object_session

from ..errors import Conflict, Errors, Forbidden
from .model import Field

STATE_ADD, STATE_UPDATE, STATE_DELETE = "A", "U", "D"


def is_blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def required_errors(fields: list[Field], data: dict, block: str, row: int | None, errs: Errors) -> None:
    for f in fields:
        if f.required and not f.readonly and not f.hidden and is_blank(data.get(f.name)):
            errs.add(block, row, f.name, f"{f.label}은(는) 필수 항목입니다.")


def _columns(obj: Any) -> set[str]:
    return {c.key for c in inspect(type(obj)).column_attrs}


def apply(obj: Any, data: dict, fields: list[Field], *, is_new: bool, also: tuple[str, ...] = ()) -> Any:
    """화면 값을 모델에 옮긴다. 읽기 전용 칸은 건너뛰고, `key_edit` 칸은 새 행에서만 옮긴다.

    `also`: 정의에는 읽기 전용이지만 이번 저장에서 서버가 정한 값으로 옮길 칸(드물다).
    """
    cols = _columns(obj)
    pk, auto = _pk_names(obj)
    for f in fields:
        if f.name not in cols or f.name not in data:
            continue
        if (f.readonly and f.name not in also) or (f.key_edit and not is_new):
            continue
        if f.name in pk:
            # 기본키: 기존 행의 키는 요청 값으로 바꾸지 않는다. 새 행에서도 서버가 정한 키(자동 증가, 부모 키·채번으로
            # 이미 채운 값)는 요청 값으로 덮지 않는다.
            if not is_new or f.name in auto or getattr(obj, f.name, None) is not None:
                continue
        setattr(obj, f.name, data[f.name])
    return obj


def _pk_names(obj: Any) -> tuple[set[str], set[str]]:
    """(기본키 칼럼의 속성 이름들, 그 가운데 DB가 자동으로 채우는 칼럼)."""
    mapper = inspect(type(obj))
    pk = {mapper.get_property_by_column(c).key for c in mapper.primary_key}
    ac = getattr(mapper.local_table, "autoincrement_column", None)
    auto = {mapper.get_property_by_column(ac).key} if ac is not None and ac in mapper.primary_key else set()
    return pk, auto


def check_updated_at(obj: Any, sent: Any) -> None:
    """낙관적 잠금: 요청의 `updated_at`이 DB 값과 다르면 다른 사람이 먼저 고친 것이다.

    같은 행이 한 요청의 여러 시트에 나오면(예: 품목자산분류의 처리계정·코드도움 시트) 앞 시트의 저장이 이 트랜잭션에서
    `updated_at`을 이미 바꿨을 수 있다. 그래서 이 트랜잭션이 그 행을 처음 볼 때의 값과 비교한다.
    """
    if obj is None or sent in (None, ""):
        return
    current = getattr(obj, "updated_at", None)
    sess = object_session(obj)
    ident = inspect(obj).identity
    if sess is not None and ident is not None:
        seen = sess.info.setdefault("_plant_orig_updated_at", {})
        current = seen.setdefault((type(obj), ident), current)
    if current is None:
        return
    if isinstance(sent, str):
        try:
            sent = datetime.fromisoformat(sent)
        except ValueError:
            raise Conflict("다른 사람이 먼저 고쳤습니다. 다시 조회한 뒤 저장하십시오.") from None
    if current.replace(microsecond=0) != sent.replace(microsecond=0):
        raise Conflict("다른 사람이 먼저 고쳤습니다. 다시 조회한 뒤 저장하십시오.")


def next_serl(session: Session, model: type, parent: dict, serl: str = "serl") -> int:
    q = select(func.max(getattr(model, serl)))
    for k, v in parent.items():
        q = q.where(getattr(model, k) == v)
    return int(session.scalar(q) or 0) + 1


def save_rows(
    session: Session,
    model: type,
    rows: list[dict],
    *,
    parent: dict,
    fields: list[Field],
    block: str,
    serl: str | None = "serl",
    key: list[str] | None = None,
    validate: Callable[[dict, int, Errors], None] | None = None,
    before_delete: Callable[[Any, int], None] | None = None,
    after_apply: Callable[[Any, dict, int], None] | None = None,
) -> list[Any]:
    """명세 시트의 `_state` 행을 저장한다.

    - 키: `parent`의 칸 + (`serl` 또는 `key`). 새 행의 `serl`은 최대값 + 1.
    - `validate(row, i, errs)`: 행 검사. 필수 검사는 라우터가 이미 했다.
    - `before_delete(obj, i)`: 지우기 전 검사(다른 문서가 쓰는지 등). 막을 때는 예외를 던진다.
    - 지운 행을 뺀 저장된 행 객체 목록을 돌려준다.
    """
    errs = Errors()
    keys = key or ([serl] if serl else [])
    out: list[Any] = []
    pending_serl: int | None = None
    for i, row in enumerate(rows):
        state = row.get("_state")
        if state not in (STATE_ADD, STATE_UPDATE, STATE_DELETE):
            continue
        if validate and state != STATE_DELETE:
            validate(row, i, errs)
    errs.raise_if_any()
    for i, row in enumerate(rows):
        state = row.get("_state")
        if state not in (STATE_ADD, STATE_UPDATE, STATE_DELETE):
            continue
        if state == STATE_ADD:
            obj = model(**parent)
            if serl and row.get(serl) in (None, ""):
                if pending_serl is None:
                    pending_serl = next_serl(session, model, parent, serl)
                else:
                    pending_serl += 1
                setattr(obj, serl, pending_serl)
            elif serl:
                setattr(obj, serl, row.get(serl))
            apply(obj, row, fields, is_new=True, also=tuple(k for k in keys if k != serl))
            if after_apply:
                after_apply(obj, row, i)
            session.add(obj)
            out.append(obj)
            continue
        ident = {**parent, **{k: row.get(k) for k in keys}}
        obj = session.get(model, _ident_tuple(model, ident))
        if obj is not None and not _belongs(obj, parent):
            obj = None  # 키는 맞지만 다른 문서(부모)의 행이다. 없는 행과 똑같이 거절한다.
        if obj is None:
            errs.add(block, i, keys[0] if keys else None, "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
            continue
        if state == STATE_DELETE:
            if before_delete:
                before_delete(obj, i)
            session.delete(obj)
        else:
            check_updated_at(obj, row.get("updated_at"))
            apply(obj, row, fields, is_new=False)
            if after_apply:
                after_apply(obj, row, i)
            out.append(obj)
    errs.raise_if_any()
    session.flush()
    return out


def _belongs(obj: Any, parent: dict) -> bool:
    """고치거나 지울 행이 `parent`가 가리키는 문서의 행인가.

    기본키에 부모 칸이 없는 테이블(일련번호 하나가 키)은 키만으로 행을 찾으므로, 요청이 다른 문서의 행 키를 넣으면
    그 행이 잡힌다. 부모 칸을 서버 값과 대조해 막는다.
    """
    for k, v in parent.items():
        cur = getattr(obj, k, None)
        if cur != v and str(cur) != str(v):
            return False
    return True


def _ident_tuple(model: type, values: dict) -> tuple:
    pk = inspect(model).primary_key
    return tuple(values.get(c.key) for c in pk)


# ---------- 금액 권한 (ERP 01 7.1절 금액 행) ----------
def amount_names(fields: list[Field]) -> set[str]:
    return {f.name for f in fields if f.amount}


def strip_amount_block(fields: list[Field], data: dict, *, is_new: bool, block: str, row: int | None) -> dict:
    """금액 권한이 없는 사용자의 요청에서 `amount=True` 칸을 버린다.

    조회 응답이 그 칸을 가리므로 화면은 값을 모른다. 요청에 값이 와도 믿지 않는다: 고치는 행은 기존 값이 남고
    새 행은 그 칸의 기본값(없으면 서버가 계산하는 값)만 쓴다. 금액이 필수이고 기본값이 없는 칸이 있는 새 행은
    입력할 수 없으므로 403이다.
    """
    out = dict(data)
    for f in fields:
        if not f.amount:
            continue
        if is_new and f.required and not f.readonly and f.default is None:
            raise Forbidden(f"금액 권한이 없어 입력할 수 없습니다. ({f.label})")
        out.pop(f.name, None)
    return out


def strip_amount(scr: Any, head: dict | None, sheets: dict | None) -> tuple[dict | None, dict | None]:
    """`parse_save`와 처리 버튼이 같이 쓰는 한 자리. 화면의 `save`·`action`이 부르기 전에 한 번 적용한다."""
    h = head
    if scr.head is not None and isinstance(head, dict):
        is_new = head.get("_state") == STATE_ADD or all(is_blank(head.get(k)) for k in scr.head.key)
        if head.get("_state") == STATE_DELETE:
            is_new = False
        h = strip_amount_block(scr.head.fields, head, is_new=is_new, block="head", row=None)
    out = sheets
    if isinstance(sheets, dict):
        out = {}
        for sid, rows in sheets.items():
            try:
                cols = scr.sheet(sid).columns
            except KeyError:
                out[sid] = rows  # 없는 시트는 뒤에서 422
                continue
            if not isinstance(rows, list):
                out[sid] = rows
                continue
            out[sid] = [
                strip_amount_block(cols, r, is_new=r.get("_state") == STATE_ADD, block=sid, row=i)
                if isinstance(r, dict) and r.get("_state") != STATE_DELETE else r
                for i, r in enumerate(rows)
            ]
    return h, out
