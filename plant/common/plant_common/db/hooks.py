"""세션 훅: 공통 컬럼 채우기와 변경 이력 자동 기록(ERP 01 7.8절).

- 새 행: `company_seq`(비었으면), `created_by/at`, `updated_by/at`을 실행 문맥으로 채운다.
- 고친 행: `updated_by/at`을 채운다.
- 모델에 `__change_log__ = True`가 있으면 추가·수정·삭제를 같은 트랜잭션에서
  시스템의 데이터 변경 기록 테이블(바인딩 `data_change_log`)에 남긴다.
  `__change_log_exclude__ = {"pw_hash", ...}`로 남기지 않을 칸을 정한다.
"""

from __future__ import annotations

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from .. import clock
from .. import context as ctxmod

_MARK = "_plant_hooks_installed"
_SKIP_ALWAYS = {"created_by", "created_at", "updated_by", "updated_at"}


def install_hooks(session_factory) -> None:
    # 이미 달았는지는 세션 공장 자신에게 표시해 둔다. `id()` 집합으로 기억하면, 버려진
    # 공장의 id가 새 공장에 다시 쓰일 때(테스트마다 DB를 새로 만드는 경우) 훅이 달리지
    # 않는다. `event.contains`도 안에서 id로 찾기 때문에 같은 거짓 양성을 낸다.
    if getattr(session_factory, _MARK, False):
        return
    event.listen(session_factory, "before_flush", _before_flush)
    event.listen(session_factory, "after_flush", _after_flush)
    setattr(session_factory, _MARK, True)


def _before_flush(session: Session, _flush_context, _instances) -> None:
    ctx = ctxmod.current()
    now = clock.now()
    for obj in session.new:
        if hasattr(obj, "company_seq") and getattr(obj, "company_seq", None) is None and type(obj).__tablename__ != "sy_company":
            obj.company_seq = ctx.company_seq
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            obj.created_at = now
        if hasattr(obj, "created_by") and getattr(obj, "created_by", None) is None:
            obj.created_by = ctx.user_seq
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            obj.updated_at = now
        if hasattr(obj, "updated_by") and getattr(obj, "updated_by", None) is None:
            obj.updated_by = ctx.user_seq
    for obj in session.dirty:
        if not session.is_modified(obj, include_collections=False):
            continue
        if hasattr(obj, "updated_at"):
            obj.updated_at = now
        if hasattr(obj, "updated_by"):
            obj.updated_by = ctx.user_seq
    # 변경 이력: 삭제 행은 flush 뒤에는 값이 사라질 수 있으므로 지금 모은다.
    pending = session.info.setdefault("_plant_change_log", [])
    for obj in session.deleted:
        if getattr(type(obj), "__change_log__", False):
            pending.append(("삭제", obj, _snapshot(obj)))
    for obj in session.dirty:
        if getattr(type(obj), "__change_log__", False) and session.is_modified(obj, include_collections=False):
            diff = _diff(obj)
            if diff:
                pending.append(("수정", obj, diff))
    for obj in session.new:
        if getattr(type(obj), "__change_log__", False):
            pending.append(("추가", obj, None))


def _after_flush(session: Session, _flush_context) -> None:
    pending = session.info.pop("_plant_change_log", [])
    if not pending:
        return
    from ..audit import write_change_rows

    rows = []
    for kind, obj, changes in pending:
        if kind == "추가":
            changes = {k: [None, v] for k, v in _snapshot(obj).items() if v is not None}
        rows.append((type(obj).__tablename__, row_key(obj), kind, changes))
    write_change_rows(session, rows)


def _excluded(obj) -> set[str]:
    return _SKIP_ALWAYS | set(getattr(type(obj), "__change_log_exclude__", ()))


def _snapshot(obj) -> dict:
    mapper = inspect(type(obj))
    out = {}
    skip = _excluded(obj)
    for col in mapper.column_attrs:
        if col.key in skip:
            continue
        out[col.key] = getattr(obj, col.key, None)
    return out


def _diff(obj) -> dict:
    state = inspect(obj)
    skip = _excluded(obj)
    out = {}
    for attr in state.mapper.column_attrs:
        if attr.key in skip:
            continue
        hist = state.attrs[attr.key].history
        if hist.has_changes():
            before = hist.deleted[0] if hist.deleted else None
            after = hist.added[0] if hist.added else None
            if before != after:
                out[attr.key] = [before, after]
    return out


def row_key(obj) -> str:
    """기본 키 값을 `,`로 이은 문자열. 변경내역 팝업이 이 값으로 찾는다."""
    ident = inspect(obj).identity
    if ident is None:
        mapper = inspect(type(obj))
        ident = tuple(getattr(obj, c.key) for c in mapper.primary_key)
    return ",".join(str(v) for v in ident)
