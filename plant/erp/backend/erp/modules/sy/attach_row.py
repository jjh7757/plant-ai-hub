"""행 첨부(규격 2.5절)의 서버 처리: 화면이 `row_attach`로 밝힌 테이블의 행(예: 수입검사입력의 Lot)에 파일을 올리고 본다.

첨부 API(`api.py`)와 시연 seed가 같이 쓴다. 화면 권한 → 행 찾기 → 화면의 `row_attach_check`(행 단위 권한·상태 규칙)
→ 파일 등급 하한(`row_attach_grade`) 순서이고, 올릴 때 행에 묶음이 없으면 새 묶음을 만들어 그 행의 `attach_group_seq`에 **바로** 건다
(머리 첨부처럼 저장 버튼을 기다리지 않는다 — 행이 가리키는 문서는 이미 저장돼 있다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import attach as attachmod
from plant_common.audit import log_change
from plant_common.errors import FieldError, Forbidden, Invalid, NotFound
from plant_common.screen import REGISTRY
from plant_common.web import Principal

from ...db import Base
from .services import screen_auth


def load_row(s, user: Principal, program_id: str, row_key, group_seq: int | None, *, op: str):
    """화면 권한 + `row_key`가 가리키는 문서 행 + 화면의 행 단위 검사. (화면, 행 첨부 정의, 행 dict)를 돌려준다.

    `op`는 `read`·`add`·`delete`. `group_seq`를 주면 그 행의 묶음과 같아야 한다(다른 문서의 묶음으로 파일을 보거나 지우지 못하게)."""
    scr = REGISTRY.get(program_id)
    ra = getattr(scr, "row_attach", None)
    if scr is None or ra is None or not ra.table:
        raise Forbidden("이 화면에는 행 첨부가 없습니다.")
    auth = screen_auth(s, user, program_id)
    if not auth.can_read or (op != "read" and not auth.can_rw):
        raise Forbidden(f"'{scr.name}' 화면의 {'읽고쓰기' if op != 'read' else '읽기'} 권한이 없습니다.")
    t = Base.metadata.tables[ra.table]
    col = t.c[ra.key_col]
    try:
        key = int(row_key) if col.type.python_type is int else row_key
    except (TypeError, ValueError):
        raise NotFound("없는 문서입니다.") from None
    row = s.execute(select(t).where(col == key)).mappings().first()
    if row is None:
        raise NotFound("없는 문서입니다.")
    row = dict(row)
    if group_seq is not None and row.get("attach_group_seq") != group_seq:
        raise Forbidden("이 문서의 첨부 묶음이 아닙니다.")
    check = getattr(scr, "row_attach_check", None)
    if check is not None:
        check(s, user, row, op)
    return scr, ra, row


def add_row_file(s, user: Principal, program_id: str, row_key, file_name: str, data: bytes, *, sec_grade: int | None,
                 data_origin: int | None, content_type: str | None = None) -> tuple[int, int]:
    """행 첨부 올리기. 행에 묶음이 있으면 거기에, 없으면 새 묶음을 만들어 행의 `attach_group_seq`에 건다. (묶음, 순번)을 돌려준다."""
    scr, ra, row = load_row(s, user, program_id, row_key, None, op="add")
    grade_fn = getattr(scr, "row_attach_grade", None)
    floor = grade_fn(s, row) if grade_fn is not None else None
    if floor is not None and (sec_grade is None or sec_grade < floor):
        raise Invalid("파일 등급은 문서 등급보다 낮게 둘 수 없습니다.",
                      [FieldError("attach", None, "sec_grade", f"파일 등급은 이 문서의 등급({floor}) 이상이어야 합니다.")])
    gseq, serl = attachmod.add_file(row.get("attach_group_seq"), file_name or "file", data, src=(ra.table, row[ra.key_col]),
                                    sec_grade=sec_grade, data_origin=data_origin, doc_grade=floor, content_type=content_type, session=s)
    if not row.get("attach_group_seq"):
        t = Base.metadata.tables[ra.table]
        s.execute(t.update().where(t.c[ra.key_col] == row[ra.key_col]).values(attach_group_seq=gseq))
        log_change(ra.table, str(row[ra.key_col]), "수정", {"attach_group_seq": [None, gseq]}, session=s)
    log_change("sy_attach_file", f"{gseq},{serl}", "추가", {"file_name": [None, file_name]}, session=s)
    return gseq, serl
