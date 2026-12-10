"""첨부 묶음과 파일 (ERP 개요 4.6절, ERP 01 5.0절·6.10절).

업무 문서는 머리에 `attach_group_seq` 한 칸만 둔다. 첫 파일을 올릴 때 묶음을 만든다.

```python
gseq, serl = add_file(doc.attach_group_seq, "성적서.pdf", data, src=("pj_budget", doc.budget_seq),
                      sec_grade=3, data_origin=1, doc_grade=doc.sec_grade)
doc.attach_group_seq = gseq
```

- 파일 등급은 문서 등급보다 낮게 둘 수 없다.
- 지우기는 삭제 표시만 한다. 파일은 기록 보관 정리 때 지운다.
- 파일 키는 `{attach_group_seq}-{serl}`(ERP 01 9.5절 파일 조회 주소).
- 묶음은 처음 만든 문서의 테이블(`src_table`)을 기억한다. 문서를 저장할 때 머리의 `attach_group_seq`를
  `claim(묶음, 테이블, 문서 키, user_seq=요청자)`로 확인한다: 다른 테이블의 묶음이거나 이미 다른 문서에 붙은 묶음이면 거절한다.
  아직 어느 문서에도 붙지 않은 묶음은 만든 사람만 붙일 수 있다(남의 미저장 첨부 가로채기 방지).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock
from . import context as ctxmod
from .db.engine import current_session
from .errors import Invalid, NotFound
from .system import cfg


def _dir() -> Path:
    d = cfg().attach_dir
    if not d:
        raise RuntimeError("첨부 파일 폴더(SystemConfig.attach_dir)가 없습니다.")
    p = Path(d)
    p.mkdir(parents=True, exist_ok=True)
    return p


def file_key(group_seq: int, serl: int) -> str:
    return f"{group_seq}-{serl}"


def parse_file_key(key: str) -> tuple[int, int]:
    try:
        g, s = key.split("-", 1)
        return int(g), int(s)
    except ValueError:
        raise NotFound("없는 파일입니다.") from None


def add_file(group_seq: int | None, file_name: str, data: bytes, *, src: tuple[str, int | None] | None = None,
             sec_grade: Any = None, data_origin: Any = None, doc_grade: Any = None,
             content_type: str | None = None, session: Session | None = None) -> tuple[int, int]:
    s = session or current_session()
    gb, fb = cfg().b("attach_group"), cfg().b("attach_file")
    if doc_grade is not None and sec_grade is not None and sec_grade < doc_grade:
        raise Invalid("파일 등급은 문서 등급보다 낮게 둘 수 없습니다.")
    if group_seq is None:
        g = gb.new(src_table=src[0] if src else None, src_seq=src[1] if src else None, created_at=clock.now())
        s.add(g)
        s.flush()
        group_seq = gb.get(g, "attach_group_seq")
    serl = int(s.scalar(select(func.max(fb.col("serl"))).where(fb.col("attach_group_seq") == group_seq)) or 0) + 1
    digest = hashlib.sha256(data).hexdigest()
    storage_key = f"{group_seq}/{serl}-{digest[:16]}"
    path = _dir() / storage_key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    s.add(fb.new(attach_group_seq=group_seq, serl=serl, file_name=file_name[:200], file_size=len(data),
                 content_type=content_type, storage_key=storage_key, file_hash=digest, sec_grade=sec_grade,
                 data_origin=data_origin, is_deleted=False, created_at=clock.now()))
    s.flush()
    return group_seq, serl


def group(group_seq: int, *, session: Session | None = None) -> Any | None:
    s = session or current_session()
    return s.get(cfg().b("attach_group").model, group_seq)


def claim(group_seq: int | None, table: str, seq: int, *, user_seq: int | None = None,
          session: Session | None = None) -> None:
    """문서 저장 때 부른다. 묶음이 이 테이블의 것이고 다른 문서에 붙지 않았는지 확인하고 원천 키를 채운다.

    아직 어느 문서에도 붙지 않은(`src_seq`가 없는) 묶음은 **만든 사람**(`created_by`)만 붙일 수 있다.
    저장을 요청한 사람은 `user_seq`로 넘기고, 넘기지 않으면 실행 문맥(`context.current().user_seq`)의 사용자를 쓴다.
    둘 다 없으면(예약 작업·연동 같은 시스템 처리) 만든 사람 확인을 하지 않는다.
    """
    if not group_seq:
        return
    s = session or current_session()
    gb = cfg().b("attach_group")
    g = s.get(gb.model, group_seq)
    if g is None:
        raise Invalid("없는 첨부 묶음입니다.")
    if gb.get(g, "src_table") != table:
        raise Invalid("다른 문서의 첨부 묶음입니다.")
    cur = gb.get(g, "src_seq")
    if cur is not None and cur != seq:
        raise Invalid("다른 문서에 붙은 첨부 묶음입니다.")
    if cur is None:
        who = user_seq if user_seq is not None else ctxmod.current().user_seq
        owner = gb.get(g, "created_by")
        if who is not None and owner != who:
            raise Invalid("다른 사람이 올린 첨부 묶음은 붙일 수 없습니다.")
    gb.set(g, "src_seq", seq)


def list_files(group_seq: int | None, *, session: Session | None = None) -> list[Any]:
    if not group_seq:
        return []
    s = session or current_session()
    fb = cfg().b("attach_file")
    return list(s.scalars(select(fb.model).where(fb.col("attach_group_seq") == group_seq)
                          .where(fb.col("is_deleted") == False).order_by(fb.col("serl"))))  # noqa: E712


def read_file(group_seq: int, serl: int, *, session: Session | None = None) -> tuple[Any, bytes]:
    s = session or current_session()
    fb = cfg().b("attach_file")
    row = s.get(fb.model, (group_seq, serl))
    if row is None or fb.get(row, "is_deleted"):
        raise NotFound("없는 파일입니다.")
    return row, (_dir() / fb.get(row, "storage_key")).read_bytes()


def delete_file(group_seq: int, serl: int, *, session: Session | None = None) -> None:
    s = session or current_session()
    fb = cfg().b("attach_file")
    row = s.get(fb.model, (group_seq, serl))
    if row is None:
        raise NotFound("없는 파일입니다.")
    fb.set(row, "is_deleted", True)


def purge_deleted(*, session: Session | None = None) -> int:
    """기록 보관 정리: 삭제 표시된 파일의 실제 파일을 지운다."""
    s = session or current_session()
    fb = cfg().b("attach_file")
    n = 0
    for row in s.scalars(select(fb.model).where(fb.col("is_deleted") == True)):  # noqa: E712
        p = _dir() / (fb.get(row, "storage_key") or "")
        if p.is_file():
            os.remove(p)
            n += 1
    return n
